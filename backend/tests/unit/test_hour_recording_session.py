"""Hour-scale live recording buffer regression with synthetic PCM audio."""

import io
import wave
from uuid import uuid4

from app.services.recording import RecordingSession


def test_hour_live_pcm_recording_remains_complete():
    session = RecordingSession(
        session_id=uuid4(), visit_id=uuid4(), patient_id=uuid4(), doctor_id=uuid4(),
        language="en", sample_rate=16000, audio_format="pcm16",
    )
    one_minute_silence = bytes(16000 * 2 * 60)
    for sequence in range(60):
        session.add_audio_chunk(one_minute_silence, sequence=sequence)

    assert session.buffered_seconds == 3600.0
    with wave.open(io.BytesIO(session.get_audio_data(as_wav=True)), "rb") as recorded:
        assert recorded.getframerate() == 16000
        assert recorded.getnframes() / recorded.getframerate() == 3600.0
