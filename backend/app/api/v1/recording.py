"""Recording API endpoints including real-time WebSocket Whisper streaming."""

import asyncio
import base64
import json
from typing import Optional
from uuid import UUID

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

logger = get_logger(__name__)

router = APIRouter(prefix="/recording", tags=["Recording"])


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
):
    """Upload and transcribe an audio file (WAV, WebM, MP3, OGG, M4A) using Whisper."""
    audio_bytes = await file.read()
    if not audio_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded audio file is empty",
        )

    stt_service = get_stt_service(language)
    result = await stt_service.transcribe_audio(audio_bytes, language=language)
    payload = result.to_dict()
    payload["transcript"] = result.text
    return payload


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

    if token:
        user_id = verify_token(token, token_type="access")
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
