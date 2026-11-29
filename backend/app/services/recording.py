"""Recording session manager and real-time streaming audio/STT service."""

import asyncio
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.models.patient import Patient
from app.models.recording import Recording
from app.models.visit import Visit
from app.repositories.visit import VisitRepository
from app.services.speech_to_text import (
    compute_rms,
    decode_audio_bytes_to_float32,
    get_stt_service,
    pcm16_bytes_to_float32,
    pcm16_to_wav_bytes,
)
from app.services.storage import get_storage_service
from app.services.translation import get_translation_service
from app.services.sarvam_stt import SarvamSTTService

logger = get_logger(__name__)

TARGET_SAMPLE_RATE = 16000


class RecordingSession:
    """In-memory state for an active consultation recording & live Whisper stream."""

    def __init__(
        self,
        session_id: uuid.UUID,
        visit_id: uuid.UUID,
        patient_id: uuid.UUID,
        doctor_id: uuid.UUID,
        language: str = "en",
        sample_rate: int = 16000,
        audio_format: str = "pcm16",
    ):
        self.session_id = session_id
        self.visit_id = visit_id
        self.patient_id = patient_id
        self.doctor_id = doctor_id
        self.language = language or "en"
        self.detected_language = language or "en"
        self.sample_rate = sample_rate or 16000
        self.audio_format = audio_format or "pcm16"
        self.started_at = datetime.now(timezone.utc)
        self.ended_at: Optional[datetime] = None

        self._audio_buffer = bytearray()
        self._archived_pcm16_16k = bytearray()
        self.language_history: list[dict[str, Any]] = [
            {"language": self.language, "at_second": 0.0}
        ]
        self.chunk_count = 0
        self.committed_byte_offset = 0
        self.committed_sample_offset = 0
        self.last_processed_bytes = 0
        self.last_transcribe_ts = 0.0

        self.committed_segments: list[dict[str, Any]] = []
        self.active_tail_segments: list[dict[str, Any]] = []
        self.active_tail_text: str = ""
        self.last_engine: str = "faster-whisper"

        self.stt_lock = asyncio.Lock()
        self.is_transcribing = False
        self.is_active = True

    def _current_buffer_to_16k_pcm16(self) -> bytes:
        """Convert the current active buffer segment to canonical 16kHz mono PCM16 bytes."""
        raw = bytes(self._audio_buffer)
        if not raw:
            return b""
        if self.audio_format == "pcm16" and self.sample_rate == TARGET_SAMPLE_RATE:
            even_len = len(raw) - (len(raw) % 2)
            return raw[:even_len]
        f32, _ = decode_audio_bytes_to_float32(
            raw,
            assumed_pcm_sample_rate=self.sample_rate,
            allow_raw_pcm=(self.audio_format == "pcm16"),
        )
        if f32.size == 0:
            return b""
        pcm_i16 = (np.clip(f32, -1.0, 1.0) * 32767.0).astype("<i2")
        return pcm_i16.tobytes()

    def configure(self, fmt: Optional[str] = None, sample_rate: Optional[int] = None, language: Optional[str] = None) -> None:
        """Update client stream parameters sent over WebSocket config message."""
        self.switch_configuration(fmt=fmt, sample_rate=sample_rate, language=language)

    def switch_configuration(
        self,
        fmt: Optional[str] = None,
        sample_rate: Optional[int] = None,
        language: Optional[str] = None,
    ) -> dict[str, Any]:
        """Safely archive current audio segment as 16kHz PCM16 before switching stream params."""
        prev = {
            "format": self.audio_format,
            "sample_rate": self.sample_rate,
            "language": self.language,
        }
        next_fmt = fmt if fmt in {"pcm16", "wav", "webm", "ogg"} else self.audio_format
        next_rate = int(sample_rate) if sample_rate and 8000 <= sample_rate <= 48000 else self.sample_rate
        next_lang = language or self.language

        fmt_or_rate_changed = next_fmt != self.audio_format or next_rate != self.sample_rate
        lang_changed = next_lang != self.language

        if self._audio_buffer and (fmt_or_rate_changed or lang_changed):
            archived_pcm = self._current_buffer_to_16k_pcm16()
            if archived_pcm:
                self._archived_pcm16_16k.extend(archived_pcm)
            self._audio_buffer.clear()
            self.committed_byte_offset = 0
            self.committed_sample_offset = 0
            self.last_processed_bytes = 0
            self.active_tail_text = ""
            self.active_tail_segments = []

        self.audio_format = next_fmt
        self.sample_rate = next_rate
        self.language = next_lang
        if lang_changed:
            self.language_history.append(
                {"language": self.language, "at_second": self.buffered_seconds}
            )
        return {
            "switched": fmt_or_rate_changed or lang_changed,
            "from": prev,
            "to": {
                "format": self.audio_format,
                "sample_rate": self.sample_rate,
                "language": self.language,
            },
        }

    def add_audio_chunk(self, data: bytes, sequence: int = 0) -> None:
        """Append incoming audio bytes and detect container vs raw PCM automatically."""
        if not data:
            return
        if len(self._audio_buffer) == 0:
            if data.startswith(b"\x1a\x45\xdf\xa3"):
                self.audio_format = "webm"
            elif data.startswith(b"OggS"):
                self.audio_format = "ogg"
            elif data.startswith(b"RIFF"):
                self.audio_format = "wav"
        self._audio_buffer.extend(data)
        self.chunk_count = max(self.chunk_count + 1, sequence + 1)

    def add_transcript_segment(
        self,
        text: str,
        start: float,
        end: float,
        confidence: float = 0.9,
        is_final: bool = True,
        language: Optional[str] = None,
    ) -> None:
        """Append a finalized transcript segment."""
        clean = (text or "").strip()
        if not clean:
            return
        seg_payload: dict[str, Any] = {
            "text": clean,
            "start": round(float(start), 2),
            "end": round(float(end), 2),
            "confidence": round(float(confidence), 3),
            "is_final": is_final,
        }
        if language:
            seg_payload["language"] = language
        self.committed_segments.append(seg_payload)

    @property
    def detected_languages(self) -> list[str]:
        """Return ordered unique non-auto language codes seen across transcript segments."""
        seen: list[str] = []
        for seg in self.all_segments:
            lang = seg.get("language")
            if lang and lang not in {"auto", "hinglish"} and lang not in seen:
                seen.append(lang)
        if not seen and self.detected_language and self.detected_language not in {"auto", "hinglish"}:
            seen.append(self.detected_language)
        return seen

    @property
    def buffered_seconds(self) -> float:
        """Approximate total duration of archived + active buffered audio in seconds."""
        archived_sec = len(self._archived_pcm16_16k) / float(TARGET_SAMPLE_RATE * 2)
        if self.audio_format == "pcm16" and self.sample_rate > 0:
            active_sec = len(self._audio_buffer) / float(self.sample_rate * 2)
            return round(archived_sec + active_sec, 2)
        if self.ended_at:
            return round(max(archived_sec, (self.ended_at - self.started_at).total_seconds()), 2)
        return round(max(archived_sec, (datetime.now(timezone.utc) - self.started_at).total_seconds()), 2)

    @property
    def full_transcript(self) -> str:
        """Join committed text + current incremental tail cleanly without duplicates."""
        committed_text = " ".join(
            s["text"] for s in self.committed_segments if s.get("text")
        ).strip()
        if self.active_tail_text:
            return f"{committed_text} {self.active_tail_text}".strip() if committed_text else self.active_tail_text
        return committed_text

    @property
    def all_segments(self) -> list[dict[str, Any]]:
        """Combined list of committed + current live segments."""
        return list(self.committed_segments) + list(self.active_tail_segments)

    def _extract_tail_waveform(self) -> tuple[np.ndarray, int, float]:
        """Return (tail_float32_16k, next_cursor, total_duration_sec) in O(tail) time for 1h+ streams."""
        buf_len = len(self._audio_buffer)
        if buf_len == 0:
            return np.zeros(0, dtype=np.float32), 0, 0.0

        if self.audio_format == "pcm16":
            even_len = buf_len - (buf_len % 2)
            tail_bytes = bytes(self._audio_buffer[self.committed_byte_offset:even_len])
            tail_f32 = pcm16_bytes_to_float32(tail_bytes, sample_rate=self.sample_rate)
            total_dur = even_len / float(max(1, self.sample_rate) * 2)
            return tail_f32, even_len, total_dur

        raw = bytes(self._audio_buffer)
        full_f32, total_dur = decode_audio_bytes_to_float32(raw, assumed_pcm_sample_rate=self.sample_rate)
        if full_f32.size <= self.committed_sample_offset:
            return np.zeros(0, dtype=np.float32), int(full_f32.size), total_dur
        tail_f32 = full_f32[self.committed_sample_offset:]
        return tail_f32, int(full_f32.size), total_dur

    def _compact_committed_pcm16(self) -> None:
        """Archive committed PCM16 bytes and prune active buffer so 1h+ streams stay in O(1) memory."""
        if self.audio_format != "pcm16" or self.committed_byte_offset <= 0:
            return
        cut = min(self.committed_byte_offset, len(self._audio_buffer))
        if cut <= 0:
            self.committed_byte_offset = 0
            return
        chunk = bytes(self._audio_buffer[:cut])
        if self.sample_rate != TARGET_SAMPLE_RATE:
            f32 = pcm16_bytes_to_float32(chunk, sample_rate=self.sample_rate)
            chunk = (np.clip(f32, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        self._archived_pcm16_16k.extend(chunk)
        del self._audio_buffer[:cut]
        self.committed_byte_offset = 0
        self.last_processed_bytes = max(0, self.last_processed_bytes - cut)

    async def transcribe_incremental(self, force_commit: bool = False) -> Optional[dict[str, Any]]:
        """
        Transcribe un-committed rolling audio window via dual-tier faster-whisper.

        Streams ultra-fast interim drafts (~1s) while speaking and upgrades committed
        pause/window segments cleanly with the higher-accuracy base/small model so
        medical words, vitals, and 1h+ consultations stay accurate with minimal lag.
        """
        async with self.stt_lock:
            new_bytes_delta = len(self._audio_buffer) - self.last_processed_bytes
            elapsed_since = time.monotonic() - self.last_transcribe_ts

            if not force_commit:
                min_delta = (
                    int(self.sample_rate * 2 * 1.6) if self.audio_format == "pcm16" else 16000
                )
                if new_bytes_delta < min_delta or elapsed_since < 1.5:
                    return None

            tail_f32, next_cursor, _ = self._extract_tail_waveform()
            tail_secs = float(tail_f32.size) / float(TARGET_SAMPLE_RATE)
            if tail_secs < (0.2 if force_commit else 0.9):
                return None

            self.last_processed_bytes = len(self._audio_buffer)
            self.last_transcribe_ts = time.monotonic()

            if compute_rms(tail_f32) < 0.0035:
                # Advance cursor cleanly past sustained silence so dead air doesn't accumulate
                if tail_secs >= 2.0 or force_commit:
                    if self.audio_format == "pcm16":
                        self.committed_byte_offset = next_cursor
                        self._compact_committed_pcm16()
                    else:
                        self.committed_sample_offset = next_cursor
                return None

            trailing_window = tail_f32[-int(TARGET_SAMPLE_RATE * 0.45):] if tail_f32.size >= 7200 else np.zeros(0, dtype=np.float32)
            trailing_silent = trailing_window.size > 0 and compute_rms(trailing_window) < 0.0045
            is_commit_boundary = bool(
                force_commit or (tail_secs >= 6.5) or (tail_secs >= 2.2 and trailing_silent)
            )
            # Use fast tiny stream model for interim live previews; upgrade to base/small on commit boundaries
            use_fast_draft = (not is_commit_boundary) and tail_secs <= 12.0

            stt = get_stt_service(self.language)
            self.is_transcribing = True
            try:
                result = await stt.transcribe_pcm_array(
                    tail_f32,
                    language=self.language,
                    beam_size=1,
                    is_final=is_commit_boundary,
                    streaming=use_fast_draft,
                )
            finally:
                self.is_transcribing = False

            self.last_engine = result.engine
            if result.language and result.language not in {"auto", "hinglish"}:
                self.detected_language = result.language

            archived_sec = len(self._archived_pcm16_16k) / float(TARGET_SAMPLE_RATE * 2)
            offset_sec = archived_sec + (
                self.committed_byte_offset / float(max(1, self.sample_rate) * 2)
                if self.audio_format == "pcm16"
                else self.committed_sample_offset / float(TARGET_SAMPLE_RATE)
            )
            adjusted_segs = [
                {
                    "text": seg["text"],
                    "start": round(offset_sec + float(seg.get("start", 0.0)), 2),
                    "end": round(offset_sec + float(seg.get("end", 0.0)), 2),
                    "confidence": seg.get("confidence", 0.9),
                    "is_final": False,
                    "language": seg.get("language") or result.language or self.detected_language,
                }
                for seg in (result.segments or [])
                if (seg.get("text") or "").strip()
            ]

            tail_text = (result.text or "").strip()
            if not adjusted_segs and tail_text:
                adjusted_segs = [
                    {
                        "text": tail_text,
                        "start": round(offset_sec, 2),
                        "end": round(offset_sec + tail_secs, 2),
                        "confidence": round(result.confidence or 0.9, 3),
                        "is_final": is_commit_boundary,
                        "language": result.language or self.detected_language,
                    }
                ]

            should_commit = bool(is_commit_boundary and tail_text)

            if should_commit:
                for seg in adjusted_segs:
                    seg["is_final"] = True
                    self.committed_segments.append(seg)
                self.active_tail_segments = []
                self.active_tail_text = ""
                if self.audio_format == "pcm16":
                    self.committed_byte_offset = next_cursor
                    self._compact_committed_pcm16()
                else:
                    self.committed_sample_offset = next_cursor
            else:
                self.active_tail_segments = adjusted_segs
                self.active_tail_text = tail_text

            if not tail_text and not force_commit:
                return None

            return {
                "type": "transcript",
                "text": tail_text,
                "full_text": self.full_transcript,
                "is_final": bool(should_commit),
                "confidence": round(float(result.confidence or 0.0), 3),
                "language": self.detected_language,
                "detected_languages": self.detected_languages,
                "engine": result.engine,
                "latency_ms": result.latency_ms,
                "segments": self.all_segments,
            }

    def get_audio_data(self, as_wav: bool = True) -> bytes:
        """Return combined archived + active audio, packaged cleanly into a playable WAV file."""
        if self._archived_pcm16_16k:
            combined_pcm = bytes(self._archived_pcm16_16k) + self._current_buffer_to_16k_pcm16()
            if not combined_pcm:
                return b""
            return pcm16_to_wav_bytes(combined_pcm, sample_rate=TARGET_SAMPLE_RATE, channels=1)

        raw = bytes(self._audio_buffer)
        if not raw:
            return b""
        if self.audio_format == "pcm16" and as_wav:
            return pcm16_to_wav_bytes(raw, sample_rate=self.sample_rate, channels=1)
        return raw

    @property
    def storage_filename_and_type(self) -> tuple[str, str, str]:
        """Return (extension, content_type, db_audio_format) for persistence."""
        if self._archived_pcm16_16k or self.audio_format in {"pcm16", "wav"}:
            return ".wav", "audio/wav", "wav"
        if self.audio_format == "ogg":
            return ".ogg", "audio/ogg", "ogg"
        return ".webm", "audio/webm", "webm"

    @property
    def duration_seconds(self) -> int:
        """Compute accurate duration in seconds across archived and active buffers."""
        archived_sec = len(self._archived_pcm16_16k) / float(TARGET_SAMPLE_RATE * 2)
        if self.audio_format == "pcm16" and len(self._audio_buffer) > 0:
            active_sec = len(self._audio_buffer) / float(self.sample_rate * 2)
            return max(1, int(round(archived_sec + active_sec)))
        if archived_sec > 0:
            return max(1, int(round(archived_sec)))
        end = self.ended_at or datetime.now(timezone.utc)
        return max(0, int((end - self.started_at).total_seconds()))


class RecordingSessionManager:
    """Manages active recording sessions in memory."""

    def __init__(self) -> None:
        self._sessions: dict[uuid.UUID, RecordingSession] = {}

    def create_session(
        self,
        visit_id: uuid.UUID,
        patient_id: uuid.UUID,
        doctor_id: uuid.UUID,
        language: str = "en",
        sample_rate: int = 16000,
        audio_format: str = "pcm16",
    ) -> RecordingSession:
        """Create a new recording session."""
        session_id = uuid.uuid4()
        session = RecordingSession(
            session_id=session_id,
            visit_id=visit_id,
            patient_id=patient_id,
            doctor_id=doctor_id,
            language=language,
            sample_rate=sample_rate,
            audio_format=audio_format,
        )
        self._sessions[session_id] = session
        return session

    def get_session(self, session_id: uuid.UUID) -> Optional[RecordingSession]:
        """Get an active recording session."""
        return self._sessions.get(session_id)

    def end_session(self, session_id: uuid.UUID) -> Optional[RecordingSession]:
        """End and remove a recording session."""
        session = self._sessions.pop(session_id, None)
        if session:
            session.is_active = False
            session.ended_at = datetime.now(timezone.utc)
        return session

    def get_active_sessions(self) -> list[RecordingSession]:
        """Get all active sessions."""
        return [s for s in self._sessions.values() if s.is_active]


session_manager = RecordingSessionManager()


class RecordingService:
    """Service for recording operations and database persistence."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.visit_repo = VisitRepository(db)
        self.storage = get_storage_service()

    async def start_session(
        self,
        patient_id: uuid.UUID,
        doctor_id: uuid.UUID,
        visit_id: Optional[uuid.UUID] = None,
        language: str = "en",
        sample_rate: int = 16000,
        audio_format: str = "pcm16",
    ) -> RecordingSession:
        """Start a new recording session for a patient and optional/existing visit."""
        patient_res = await self.db.execute(select(Patient).where(Patient.id == patient_id))
        patient = patient_res.scalar_one_or_none()
        if not patient:
            raise ValueError(f"Patient {patient_id} not found")

        if visit_id is None:
            visit_number = await self.visit_repo.generate_visit_number()
            visit = Visit(
                visit_number=visit_number,
                patient_id=patient_id,
                doctor_id=doctor_id,
                visit_date=datetime.now(timezone.utc),
                status="in_progress",
            )
            self.db.add(visit)
            await self.db.commit()
            await self.db.refresh(visit)
            visit_id = visit.id
        else:
            visit_res = await self.db.execute(select(Visit).where(Visit.id == visit_id))
            visit = visit_res.scalar_one_or_none()
            if not visit:
                raise ValueError(f"Visit {visit_id} not found")

        return session_manager.create_session(
            visit_id=visit_id,
            patient_id=patient_id,
            doctor_id=doctor_id,
            language=language,
            sample_rate=sample_rate,
            audio_format=audio_format,
        )

    async def process_audio_chunk(
        self,
        session_id: uuid.UUID,
        audio_data: bytes,
        sequence: int,
    ) -> Optional[dict[str, Any]]:
        """Append incoming chunk and run incremental Whisper transcription when ready."""
        session = session_manager.get_session(session_id)
        if not session or not session.is_active:
            return None

        session.add_audio_chunk(audio_data, sequence)
        return await session.transcribe_incremental(force_commit=False)

    async def stop_session(
        self,
        session_id: uuid.UUID,
        save_audio: bool = True,
        transcript_override: Optional[str] = None,
    ) -> dict[str, Any]:
        """Finalize recording, run final tail Whisper pass, upload audio, and persist DB row."""
        session = session_manager.end_session(session_id)
        if not session:
            raise ValueError(f"Session {session_id} not found")

        audio_bytes = session.get_audio_data(as_wav=True)
        ext, content_type, db_format = session.storage_filename_and_type

        audio_url: Optional[str] = None
        if save_audio and audio_bytes:
            audio_url = await self.storage.upload_audio(
                audio_bytes,
                f"{session.session_id}{ext}",
                content_type=content_type,
            )

        # Flush final un-transcribed tail via Whisper if doctor didn't supply manual override
        transcript = (transcript_override or "").strip()
        if not transcript and audio_bytes:
            tail_update = await session.transcribe_incremental(force_commit=True)
            if tail_update and tail_update.get("full_text"):
                transcript = tail_update["full_text"]
            else:
                transcript = session.full_transcript

            # If tail pass didn't emit text (e.g. short clip <= 0.85s), do one full pass
            if not transcript:
                stt_service = get_stt_service(session.language)
                result = await stt_service.transcribe_audio(audio_bytes, session.language)
                session.last_engine = result.engine
                if result.language and result.language not in {"auto", "hinglish"}:
                    session.detected_language = result.language
                if result.text:
                    transcript = result.text.strip()
                    for seg in result.segments or []:
                        session.add_transcript_segment(
                            seg.get("text", ""),
                            seg.get("start", 0.0),
                            seg.get("end", 0.0),
                            seg.get("confidence", 0.9),
                            language=seg.get("language") or result.language,
                        )

        # Optional translation ONLY if Google Cloud credentials exist (never overwrite with mock!)
        if transcript and session.language != "en" and settings.GOOGLE_APPLICATION_CREDENTIALS:
            translation_service = get_translation_service()
            source_lang: Optional[str] = session.language
            if source_lang in {"auto", "hinglish"}:
                langs = session.detected_languages
                source_lang = langs[0] if len(langs) == 1 else None
            if source_lang != "en":
                translated = await translation_service.translate_to_english(
                    transcript, source_lang
                )
                if translated.get("translated_text"):
                    transcript = translated["translated_text"]

        recording_record = Recording(
            visit_id=session.visit_id,
            doctor_id=session.doctor_id,
            audio_url=audio_url or f"local/empty/{session.session_id}{ext}",
            audio_format=db_format,
            duration_seconds=session.duration_seconds,
            file_size_bytes=len(audio_bytes),
            language=session.detected_language or session.language,
            transcript=transcript or "",
            transcript_segments=session.all_segments,
            status="completed",
            processed_at=datetime.now(timezone.utc),
        )
        self.db.add(recording_record)
        try:
            await self.db.commit()
            await self.db.refresh(recording_record)
        except Exception:
            await self.db.rollback()
            raise

        return {
            "session_id": session.session_id,
            "recording_id": recording_record.id,
            "visit_id": session.visit_id,
            "audio_url": audio_url,
            "transcript": transcript or "",
            "detected_language": session.detected_language or session.language,
            "detected_languages": session.detected_languages,
            "segments": session.all_segments,
            "engine": session.last_engine,
            "duration_seconds": session.duration_seconds,
            "status": "completed",
        }

    async def get_recording(self, recording_id: uuid.UUID) -> Optional[Recording]:
        """Get recording by ID."""
        result = await self.db.execute(select(Recording).where(Recording.id == recording_id))
        return result.scalar_one_or_none()

    async def get_recording_by_visit(self, visit_id: uuid.UUID) -> Optional[Recording]:
        """Get latest recording for a visit."""
        result = await self.db.execute(
            select(Recording)
            .where(Recording.visit_id == visit_id)
            .order_by(Recording.created_at.desc())
        )
        return result.scalars().first()

    async def update_recording(
        self,
        recording_id: uuid.UUID,
        transcript: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Optional[Recording]:
        """Update recording transcript or status."""
        recording = await self.get_recording(recording_id)
        if not recording:
            return None

        if transcript is not None:
            recording.transcript = transcript
        if status is not None:
            recording.status = status

        await self.db.commit()
        await self.db.refresh(recording)
        return recording

    async def delete_recording(self, recording_id: uuid.UUID) -> bool:
        """Delete a recording and its stored audio object."""
        recording = await self.get_recording(recording_id)
        if not recording:
            return False

        if recording.audio_url and not recording.audio_url.startswith("local/empty"):
            await self.storage.delete_file(recording.audio_url)

        await self.db.delete(recording)
        await self.db.commit()
        return True

    async def get_audio_url(self, recording_id: uuid.UUID) -> Optional[str]:
        """Get downloadable/presigned URL or storage path for recording audio."""
        recording = await self.get_recording(recording_id)
        if not recording or not recording.audio_url:
            return None
        return await self.storage.get_presigned_url(recording.audio_url)
