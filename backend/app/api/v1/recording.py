"""Recording API endpoints including real-time WebSocket Whisper streaming."""

import asyncio
import base64
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Optional
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)

from app.api.deps import CurrentUser, DBSession
from app.core.config import settings
from app.core.logging import get_logger
from app.core.security import verify_token
from app.schemas.recording import (
    RecordingResponse,
    RecordingSessionResponse,
    RecordingSessionStart,
    RecordingStop,
    RecordingStopResponse,
    RecordingUpdate,
)
from app.services.llm import get_llm_engine_status
from app.services.recording import RecordingService, session_manager
from app.services.speech_to_text import get_stt_service

try:
    from sarvamai import SarvamAI
    SARVAM_AVAILABLE = True
except ImportError:
    SARVAM_AVAILABLE = False

logger = get_logger(__name__)

router = APIRouter(prefix="/recording", tags=["Recording"])

_TRANSCRIPTION_JOBS: dict[str, dict[str, Any]] = {}
_TRANSCRIPTION_TASKS: set[asyncio.Task[None]] = set()
_ALLOWED_WHISPER_MODELS = {
    "tiny",
    "base",
    "small",
    "medium",
    "large-v3",
    "large-v3-turbo",
    "whisper-large-v3-turbo",
}
_ALLOWED_AUDIO_EXTENSIONS = {
    ".wav", ".mp3", ".webm", ".ogg", ".m4a", ".flac", ".aac", ".mp4", ".opus", ".mpeg", ".mpga",
}


def _prune_old_jobs() -> None:
    """Keep completed/failed async transcription jobs bounded in memory."""
    now = time.time()
    stale = [
        jid
        for jid, info in _TRANSCRIPTION_JOBS.items()
        if info.get("status") in {"completed", "failed"} and (now - info.get("updated_ts", now)) > 7200
    ]
    for jid in stale:
        _TRANSCRIPTION_JOBS.pop(jid, None)


async def _stream_upload_to_tempfile(file: UploadFile) -> tuple[Path, int]:
    """Stream uploaded audio cleanly to disk in 1MB chunks (supports 1-hour+ files without OOM)."""
    max_bytes = max(50, int(getattr(settings, "MAX_AUDIO_UPLOAD_MB", 1024))) * 1024 * 1024
    raw_name = Path(file.filename or "audio.wav").name
    suffix = (Path(raw_name).suffix or ".wav").lower()
    if suffix not in _ALLOWED_AUDIO_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported audio format '{suffix}'. Upload WAV, WebM, MP3, OGG, M4A, FLAC, or AAC.",
        )
    fd, tmp_name = tempfile.mkstemp(prefix="medilab_upload_", suffix=suffix)
    tmp_path = Path(tmp_name)
    total_bytes = 0
    try:
        with os.fdopen(fd, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"Audio file exceeds maximum allowed size of {settings.MAX_AUDIO_UPLOAD_MB} MB",
                    )
                out.write(chunk)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise
    return tmp_path, total_bytes


def _normalize_model_choice(model_size: Optional[str]) -> Optional[str]:
    clean = (model_size or "").strip().lower()
    if clean in _ALLOWED_WHISPER_MODELS:
        return clean
    return None


@router.get("/engine-status")
async def get_recording_engine_status():
    """Return honest local/cloud STT and clinical extractor engine capabilities."""
    stt_status = get_stt_service("en").get_status()
    llm_status = await get_llm_engine_status()
    return {
        **stt_status,
        **llm_status,
    }


@router.post("/transcribe")
async def transcribe_audio_file(
    current_user: CurrentUser,
    file: UploadFile = File(...),
    language: str = Form(default="en"),
    model_size: Optional[str] = Form(default=None),
):
    """Upload and transcribe an audio file (WAV, WebM, MP3, OGG, M4A; supports long recordings via batched Whisper)."""
    tmp_path, total_bytes = await _stream_upload_to_tempfile(file)
    try:
        if total_bytes == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded audio file is empty",
            )

        stt_service = get_stt_service(language)
        result = await stt_service.transcribe_audio_file(
            tmp_path,
            language=language,
            model_size=_normalize_model_choice(model_size),
        )
        payload = result.to_dict()
        payload["transcript"] = result.text
        return payload
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


@router.post("/transcribe-sarvam")
async def transcribe_with_sarvam(
    current_user: CurrentUser,
    file: UploadFile = File(...),
    language: str = Form(default="en-IN"),
):
    """Transcribe using Sarvam AI for real-time extraction with clinical context"""
    
    if not SARVAM_AVAILABLE:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Sarvam AI SDK not available. Install with: pip install sarvamai"
        )
    
    if not settings.SARVAM_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Sarvam API key not configured"
        )
    
    # Stream file to temp
    tmp_path, total_bytes = await _stream_upload_to_tempfile(file)
    
    if total_bytes == 0:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded audio file is empty"
        )
    
    try:
        # Initialize Sarvam
        sarvam = SarvamAI(api_subscription_key=settings.SARVAM_API_KEY)
        
        # For now, we'll use Sarvam for clinical extraction on transcribed text
        # First transcribe with existing Whisper
        stt_service = get_stt_service(language)
        transcription_result = await stt_service.transcribe_audio_file(
            tmp_path,
            language=language,
            model_size="small"
        )
        
        transcript_text = transcription_result.text
        
        # Then use Sarvam Chat for clinical extraction
        logger.info(f"Using Sarvam for clinical extraction on {len(transcript_text)} chars")
        
        response = sarvam.chat.completions(
            model="sarvam-105b",
            messages=[
                {
                    "role": "system",
                    "content": "You are a medical assistant. Extract ALL clinical information including EVERY medication with exact dosage, frequency, duration."
                },
                {
                    "role": "user",
                    "content": f"""Extract complete clinical data from this consultation. CRITICAL: Extract EVERY medication mentioned.

{transcript_text}

Return ONLY valid JSON (no markdown):
{{
  "chief_complaint": "...",
  "symptoms": ["..."],
  "physical_findings": "...",
  "diagnosis": "...",
  "medications": [
    {{"name": "...", "dosage": "...", "frequency": "...", "duration_days": 0, "timing": "..."}}
  ],
  "vitals": {{"bp": "", "temp": "", "hr": "", "spo2": ""}},
  "instructions": "...",
  "follow_up": "..."
}}"""
                }
            ],
            temperature=0.3,
            max_tokens=1500
        )
        
        extraction = None
        if hasattr(response, 'choices') and response.choices:
            extraction_text = response.choices[0].message.content
            try:
                import json as json_lib
                extraction = json_lib.loads(extraction_text)
            except:
                extraction = extraction_text
        
        return {
            "status": "success",
            "engine": "sarvam",
            "language": language,
            "transcript": transcript_text,
            "extraction": extraction,
            "transcript_length": len(transcript_text),
            "file_size_bytes": total_bytes
        }
        
    except Exception as e:
        logger.error(f"Sarvam transcription error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Sarvam transcription failed: {str(e)}"
        )
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


@router.post("/transcribe-async", status_code=status.HTTP_202_ACCEPTED)
async def start_async_transcription(
    current_user: CurrentUser,
    file: UploadFile = File(...),
    language: str = Form(default="en"),
    model_size: Optional[str] = Form(default=None),
):
    """Queue a streaming background Whisper transcription job (zero timeout even for 1-hour+ recordings)."""
    _prune_old_jobs()
    tmp_path, total_bytes = await _stream_upload_to_tempfile(file)
    if total_bytes == 0:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded audio file is empty",
        )

    job_id = str(uuid4())
    chosen_model = _normalize_model_choice(model_size)
    if not chosen_model:
        stt_svc = get_stt_service(language)
        if (
            settings.groq_api_keys_list
            and not getattr(settings, "WHISPER_LOCAL_ONLY", False)
            and settings.stt_provider_order_list[0] == "groq"
        ):
            chosen_model = "large-v3-turbo"
        else:
            chosen_model = stt_svc.whisper_service.model_size
    job_state: dict[str, Any] = {
        "job_id": job_id,
        "doctor_id": str(current_user.id),
        "filename": file.filename or "audio.wav",
        "file_size_bytes": total_bytes,
        "language": language,
        "model_size": chosen_model,
        "status": "queued",
        "stage": "Queued for audio decoding",
        "progress_pct": 2,
        "processed_seconds": 0.0,
        "total_seconds": 0.0,
        "preview_text": "",
        "result": None,
        "error": None,
        "updated_ts": time.time(),
    }
    _TRANSCRIPTION_JOBS[job_id] = job_state

    def _on_progress(processed_sec: float, total_sec: float, latest_text: str) -> None:
        info = _TRANSCRIPTION_JOBS.get(job_id)
        if not info:
            return
        info["status"] = "transcribing"
        info["processed_seconds"] = round(float(processed_sec), 1)
        info["total_seconds"] = round(float(total_sec), 1)
        if total_sec > 0:
            pct = max(5, min(98, int((processed_sec / total_sec) * 100)))
            info["progress_pct"] = pct
            info["stage"] = f"Transcribing with Whisper {chosen_model} ({pct}%)"
        if latest_text:
            prev = info.get("preview_text") or ""
            merged = f"{prev} {latest_text}".strip()
            info["preview_text"] = merged[-600:]
        info["updated_ts"] = time.time()

    async def _run_job() -> None:
        try:
            job_state["status"] = "decoding"
            job_state["stage"] = "Decoding audio stream..."
            job_state["progress_pct"] = 4
            job_state["updated_ts"] = time.time()

            stt_service = get_stt_service(language)
            result = await stt_service.transcribe_audio_file(
                tmp_path,
                language=language,
                model_size=chosen_model,
                progress_callback=_on_progress,
            )
            payload = result.to_dict()
            payload["transcript"] = result.text
            job_state["status"] = "completed"
            job_state["stage"] = "Transcription complete"
            job_state["progress_pct"] = 100
            job_state["total_seconds"] = float(result.duration_seconds or job_state["total_seconds"] or 0.0)
            job_state["processed_seconds"] = job_state["total_seconds"]
            job_state["result"] = payload
            job_state["updated_ts"] = time.time()
        except Exception as exc:
            logger.error("Async audio transcription failed: %s", exc)
            job_state["status"] = "failed"
            job_state["stage"] = "Transcription failed"
            job_state["error"] = str(exc)
            job_state["updated_ts"] = time.time()
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    task = asyncio.create_task(_run_job())
    _TRANSCRIPTION_TASKS.add(task)
    task.add_done_callback(_TRANSCRIPTION_TASKS.discard)

    return {
        "job_id": job_id,
        "status": "queued",
        "model_size": chosen_model,
        "poll_url": f"/api/v1/recording/transcribe-jobs/{job_id}",
    }


@router.get("/transcribe-jobs/{job_id}")
async def get_transcription_job_status(
    job_id: str,
    current_user: CurrentUser,
):
    """Poll live progress and final transcript of an async audio upload job."""
    job = _TRANSCRIPTION_JOBS.get(job_id)
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transcription job not found or expired",
        )
    if job.get("doctor_id") != str(current_user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this transcription job",
        )
    return {
        "job_id": job["job_id"],
        "status": job["status"],
        "stage": job["stage"],
        "progress_pct": job["progress_pct"],
        "processed_seconds": job["processed_seconds"],
        "total_seconds": job["total_seconds"],
        "model_size": job["model_size"],
        "preview_text": job["preview_text"],
        "result": job["result"],
        "error": job["error"],
    }


@router.post("/start", response_model=RecordingSessionResponse, status_code=status.HTTP_201_CREATED)
async def start_recording_session(
    data: RecordingSessionStart,
    current_user: CurrentUser,
    db: DBSession,
):
    """Start a new real-time recording session and return its WebSocket endpoint."""
    service = RecordingService(db)

    try:
        session = await service.start_session(
            patient_id=data.patient_id,
            doctor_id=current_user.id,
            visit_id=data.visit_id,
            language=data.language,
            sample_rate=data.sample_rate,
            audio_format=data.audio_format,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        )

    return RecordingSessionResponse(
        session_id=session.session_id,
        visit_id=session.visit_id,
        websocket_url=f"/api/v1/recording/ws/{session.session_id}",
        language=session.language,
        audio_format=session.audio_format,
        sample_rate=session.sample_rate,
    )


@router.post("/{session_id}/stop", response_model=RecordingStopResponse)
async def stop_recording_session(
    session_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
    data: RecordingStop = RecordingStop(),
):
    """Stop a recording session, run final Whisper tail pass, and persist audio + transcript."""
    active_sess = session_manager.get_session(session_id)
    if active_sess and active_sess.doctor_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to stop another clinician's recording session",
        )

    service = RecordingService(db)

    try:
        result = await service.stop_session(
            session_id=session_id,
            save_audio=data.save_audio,
            transcript_override=data.transcript_override,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        )

    return RecordingStopResponse(**result)


@router.get("/visit/{visit_id}", response_model=RecordingResponse)
async def get_recording_by_visit(
    visit_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
):
    """Get recording for a specific visit (placed before /{recording_id} for clean routing)."""
    service = RecordingService(db)
    recording = await service.get_recording_by_visit(visit_id)

    if not recording:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording for visit {visit_id} not found",
        )
    if recording.doctor_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this recording",
        )

    return RecordingResponse.model_validate(recording, from_attributes=True)


@router.get("/{recording_id}", response_model=RecordingResponse)
async def get_recording(
    recording_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
):
    """Get a recording by ID."""
    service = RecordingService(db)
    recording = await service.get_recording(recording_id)

    if not recording:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording {recording_id} not found",
        )
    if recording.doctor_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this recording",
        )

    return RecordingResponse.model_validate(recording, from_attributes=True)


@router.patch("/{recording_id}", response_model=RecordingResponse)
async def update_recording(
    recording_id: UUID,
    data: RecordingUpdate,
    current_user: CurrentUser,
    db: DBSession,
):
    """Update a recording (transcript edits, status)."""
    service = RecordingService(db)
    existing = await service.get_recording(recording_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording {recording_id} not found",
        )
    if existing.doctor_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to modify this recording",
        )
    recording = await service.update_recording(
        recording_id=recording_id,
        transcript=data.transcript,
        status=data.status,
    )

    if not recording:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording {recording_id} not found",
        )

    return RecordingResponse.model_validate(recording, from_attributes=True)


@router.delete("/{recording_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_recording(
    recording_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
):
    """Delete a recording."""
    service = RecordingService(db)
    existing = await service.get_recording(recording_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording {recording_id} not found",
        )
    if existing.doctor_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to delete this recording",
        )
    await service.delete_recording(recording_id)

    return None


@router.get("/{recording_id}/audio-url")
async def get_audio_download_url(
    recording_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
):
    """Get audio storage URL for a recording."""
    service = RecordingService(db)
    existing = await service.get_recording(recording_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording {recording_id} not found",
        )
    if existing.doctor_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this recording audio",
        )
    url = await service.get_audio_url(recording_id)

    if not url:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Audio for recording {recording_id} not found",
        )

    return {"audio_url": url}


@router.websocket("/ws/{session_id}")
async def websocket_recording(
    websocket: WebSocket,
    session_id: UUID,
    token: Optional[str] = Query(default=None),
):
    """
    Real-time bidirectional WebSocket for continuous consultation audio streaming.

    Accepts:
    - Binary raw PCM16 16kHz mono frames OR binary WebM chunks
    - JSON `{ "type": "config", "format": "pcm16", "sample_rate": 16000, "language": "hi" }`
    - JSON `{ "type": "audio_chunk", "data": "<base64>", "format": "pcm16", "sequence": N }`
    - JSON `{ "type": "stop" }` | `{ "type": "ping" }`
    Emits:
    - `{ "type": "chunk_received", "sequence": N, "buffered_seconds": float }`
    - `{ "type": "transcript", "text": str, "full_text": str, "language": str, "is_final": bool, "latency_ms": int, "segments": [...] }`
    """
    await websocket.accept()

    session = session_manager.get_session(session_id)
    if not session:
        await websocket.send_json({"type": "error", "message": "Invalid or expired recording session"})
        await websocket.close(code=4004)
        return

    user_id = verify_token(token, token_type="access") if token else None
    if not user_id or str(session.doctor_id) != str(user_id):
        await websocket.send_json({"type": "error", "message": "Unauthorized WebSocket recording session"})
        await websocket.close(code=4003)
        return

    stt_task: Optional[asyncio.Task[None]] = None

    async def _run_stt_update(force_commit: bool = False) -> None:
        try:
            transcript_payload = await session.transcribe_incremental(force_commit=force_commit)
            if transcript_payload:
                await websocket.send_json(transcript_payload)
        except Exception as exc:
            logger.warning("WebSocket live transcription error: %s", exc)
            try:
                await websocket.send_json({"type": "error", "message": str(exc)})
            except Exception:
                pass

    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break

            if "bytes" in message and message["bytes"] is not None:
                chunk_bytes = message["bytes"]
                seq = session.chunk_count
                session.add_audio_chunk(chunk_bytes, seq)
                await websocket.send_json(
                    {
                        "type": "chunk_received",
                        "sequence": seq,
                        "buffered_seconds": session.buffered_seconds,
                    }
                )
                if not session.is_transcribing and (stt_task is None or stt_task.done()):
                    stt_task = asyncio.create_task(_run_stt_update(force_commit=False))

            elif "text" in message and message["text"] is not None:
                try:
                    data = json.loads(message["text"])
                except json.JSONDecodeError:
                    await websocket.send_json({"type": "error", "message": "Invalid JSON message"})
                    continue

                msg_type = data.get("type")
                if msg_type == "config":
                    next_fmt = data.get("format")
                    next_rate = data.get("sample_rate")
                    next_lang = data.get("language")
                    needs_flush = bool(session._audio_buffer) and (
                        (next_fmt and next_fmt != session.audio_format)
                        or (next_rate and next_rate != session.sample_rate)
                        or (next_lang and next_lang != session.language)
                    )
                    if needs_flush:
                        if stt_task and not stt_task.done():
                            await stt_task
                        await _run_stt_update(force_commit=True)

                    switch_info = session.switch_configuration(
                        fmt=next_fmt,
                        sample_rate=next_rate,
                        language=next_lang,
                    )
                    await websocket.send_json(
                        {
                            "type": "configured",
                            "format": session.audio_format,
                            "sample_rate": session.sample_rate,
                            "language": session.language,
                            "switched": switch_info["switched"],
                            "switched_from": switch_info["from"]["language"],
                            "language_history": session.language_history,
                            "full_text": session.full_transcript,
                        }
                    )
                elif msg_type == "audio_chunk":
                    next_fmt = data.get("format")
                    next_rate = data.get("sample_rate")
                    next_lang = data.get("language")
                    if (
                        (next_fmt and next_fmt != session.audio_format)
                        or (next_rate and next_rate != session.sample_rate)
                        or (next_lang and next_lang != session.language)
                    ):
                        if session._audio_buffer:
                            if stt_task and not stt_task.done():
                                await stt_task
                            await _run_stt_update(force_commit=True)
                        session.switch_configuration(
                            fmt=next_fmt,
                            sample_rate=next_rate,
                            language=next_lang,
                        )
                    b64 = data.get("data", "")
                    chunk_bytes = base64.b64decode(b64) if b64 else b""
                    seq = int(data.get("sequence", session.chunk_count))
                    session.add_audio_chunk(chunk_bytes, seq)
                    await websocket.send_json(
                        {
                            "type": "chunk_received",
                            "sequence": seq,
                            "buffered_seconds": session.buffered_seconds,
                        }
                    )
                    if not session.is_transcribing and (stt_task is None or stt_task.done()):
                        stt_task = asyncio.create_task(_run_stt_update(force_commit=False))
                elif msg_type == "pause":
                    if stt_task and not stt_task.done():
                        await stt_task
                    await _run_stt_update(force_commit=True)
                    await websocket.send_json(
                        {
                            "type": "paused",
                            "full_text": session.full_transcript,
                            "buffered_seconds": session.buffered_seconds,
                        }
                    )
                elif msg_type == "resume":
                    await websocket.send_json(
                        {
                            "type": "resumed",
                            "language": session.language,
                        }
                    )
                elif msg_type == "ping":
                    await websocket.send_json({"type": "pong"})
                elif msg_type == "stop":
                    if stt_task and not stt_task.done():
                        await stt_task
                    await _run_stt_update(force_commit=True)
                    await websocket.send_json(
                        {
                            "type": "completed",
                            "full_text": session.full_transcript,
                            "segments": session.all_segments,
                            "duration_seconds": session.duration_seconds,
                        }
                    )
                    break

    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("Recording WebSocket closed unexpectedly: %s", exc)
    finally:
        if stt_task and not stt_task.done():
            stt_task.cancel()
