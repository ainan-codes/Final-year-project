"""Comprehensive 75+ test matrix for dummy audio, multilingual speech, and mid-stream switching."""

import base64
import io
import math
import wave
from pathlib import Path
from typing import AsyncGenerator

import numpy as np
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from starlette.testclient import TestClient

from app.core.config import settings
from app.db.session import get_db
from app.main import app
from app.models import Base
from app.services.llm import parse_transcript_strict
from app.services.recording import RecordingSession
from app.services.speech_to_text import (
    decode_audio_bytes_to_float32,
    pcm16_to_wav_bytes,
    resolve_whisper_language,
)

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "audio"


def _make_pcm16_silence(seconds: float, sample_rate: int = 16000) -> bytes:
    return b"\x00\x00" * max(1, int(seconds * sample_rate))


def _make_pcm16_tone(freq_hz: float, seconds: float, amp: float = 0.25, sample_rate: int = 16000) -> bytes:
    n = int(seconds * sample_rate)
    t = np.arange(n, dtype=np.float32) / float(sample_rate)
    sig = amp * np.sin(2.0 * math.pi * freq_hz * t)
    return (np.clip(sig, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def _make_pcm16_noise(seconds: float, rms: float = 0.001, sample_rate: int = 16000) -> bytes:
    rng = np.random.default_rng(42)
    n = int(seconds * sample_rate)
    noise = rng.normal(0.0, rms, size=n).astype(np.float32)
    return (np.clip(noise, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def _make_pcm16_square_clipping(seconds: float, freq_hz: float = 320.0, sample_rate: int = 16000) -> bytes:
    n = int(seconds * sample_rate)
    t = np.arange(n, dtype=np.float32) / float(sample_rate)
    sq = np.where(np.sin(2.0 * math.pi * freq_hz * t) >= 0, 1.0, -1.0)
    return (sq * 32767.0).astype("<i2").tobytes()


def _wav_bytes_to_pcm16_16k(wav_bytes: bytes) -> bytes:
    f32, _ = decode_audio_bytes_to_float32(wav_bytes, allow_raw_pcm=False)
    return (np.clip(f32, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def _wav_bytes_to_pcm16_at_rate(wav_bytes: bytes, target_rate: int) -> bytes:
    f32, _ = decode_audio_bytes_to_float32(wav_bytes, allow_raw_pcm=False)
    if target_rate != 16000 and f32.size > 0:
        new_len = max(1, int(round(f32.size * float(target_rate) / 16000.0)))
        x_old = np.linspace(0.0, 1.0, num=f32.size, endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
        f32 = np.interp(x_new, x_old, f32).astype(np.float32)
    return (np.clip(f32, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


async def _create_patient(client: AsyncClient, phone: str = "+919876540001") -> str:
    resp = await client.post(
        "/api/v1/patients",
        json={
            "first_name": "Asha",
            "last_name": "Nair",
            "phone_primary": phone,
            "gender": "female",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


# ============================================================================
# 1. Language Resolution & Schema Acceptance Matrix (16 Checks)
# ============================================================================


@pytest.mark.parametrize(
    ("raw_lang", "expected"),
    [
        ("en", "en"),
        ("en-IN", "en"),
        ("hi", "hi"),
        ("hi-IN", "hi"),
        ("hinglish", None),
        ("auto", None),
        ("ta", "ta"),
        ("ta-IN", "ta"),
        ("te", "te"),
        ("ml", "ml"),
        ("kn", "kn"),
        ("bn", "bn"),
        ("mr", "mr"),
        ("gu", "gu"),
        ("pa", "pa"),
        ("ur", "ur"),
    ],
)
def test_resolve_whisper_language_matrix(raw_lang: str, expected: str | None) -> None:
    """Every supported consultation language normalizes without raising ValueError."""
    assert resolve_whisper_language(raw_lang) == expected


@pytest.mark.parametrize(
    "lang_code",
    ["en", "hi", "hinglish", "auto", "ta", "te", "ml", "kn", "bn", "mr", "gu", "pa", "ur", "hi-IN"],
)
@pytest.mark.asyncio
async def test_recording_start_accepts_all_multilingual_codes(
    authenticated_client: AsyncClient, lang_code: str
) -> None:
    """POST /recording/start accepts all 10+ Indic, English, Hinglish, and auto codes cleanly."""
    suffix = str(abs(hash(lang_code)) % 10**6).zfill(6)
    patient_id = await _create_patient(authenticated_client, phone=f"+919700{suffix}")
    resp = await authenticated_client.post(
        "/api/v1/recording/start",
        json={
            "patient_id": patient_id,
            "language": lang_code,
            "sample_rate": 16000,
            "audio_format": "pcm16",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["language"] == lang_code
    assert body["audio_format"] == "pcm16"
    await authenticated_client.post(f"/api/v1/recording/{body['session_id']}/stop", json={"save_audio": False})


@pytest.mark.asyncio
async def test_recording_start_rejects_unsupported_language(authenticated_client: AsyncClient) -> None:
    patient_id = await _create_patient(authenticated_client, phone="+919876549999")
    resp = await authenticated_client.post(
        "/api/v1/recording/start",
        json={"patient_id": patient_id, "language": "klingon"},
    )
    assert resp.status_code == 422


# ============================================================================
# 2. Dummy Audio, Edge Cases, Corrupt Headers & Zero-Hallucination (16 Checks)
# ============================================================================


@pytest.mark.asyncio
async def test_transcribe_empty_bytes_returns_400(authenticated_client: AsyncClient) -> None:
    resp = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": ("empty.wav", b"", "audio/wav")},
        data={"language": "en"},
    )
    assert resp.status_code == 400


@pytest.mark.parametrize(
    ("case_name", "payload"),
    [
        ("silence_0_5s_16k", pcm16_to_wav_bytes(_make_pcm16_silence(0.5, 16000), 16000)),
        ("silence_3s_48k", pcm16_to_wav_bytes(_make_pcm16_silence(3.0, 48000), 48000)),
        ("ultra_short_40ms", pcm16_to_wav_bytes(_make_pcm16_tone(440.0, 0.04, 0.5), 16000)),
        ("low_noise_floor", pcm16_to_wav_bytes(_make_pcm16_noise(2.0, rms=0.001), 16000)),
        ("corrupt_riff_header", b"RIFF\x14\x00\x00\x00WAVEfmt_corrupted_bytes"),
        ("truncated_webm", b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01"),
        ("plain_text_as_wav", b"THIS IS JUST PLAIN TEXT NOT AN AUDIO STREAM"),
        ("json_disguised_as_ogg", b'{"fake": "not audio bytes"}'),
    ],
    ids=[
        "silence_0_5s_16k",
        "silence_3s_48k",
        "ultra_short_40ms",
        "low_noise_floor",
        "corrupt_riff_header",
        "truncated_webm",
        "plain_text_as_wav",
        "json_disguised_as_ogg",
    ],
)
@pytest.mark.asyncio
async def test_dummy_and_corrupt_audio_returns_empty_safely(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    case_name: str,
    payload: bytes,
) -> None:
    """Dummy silent, sub-threshold, corrupt, and non-audio uploads never crash or hallucinate."""
    monkeypatch.setattr(settings, "WHISPER_MODEL", "tiny")
    resp = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": (f"{case_name}.wav", payload, "audio/wav")},
        data={"language": "en"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["text"].strip() == ""


@pytest.mark.parametrize(
    ("tone_name", "wav_bytes"),
    [
        ("pure_440hz_sine", pcm16_to_wav_bytes(_make_pcm16_tone(440.0, 2.5, 0.3), 16000)),
        ("clipping_square_wave", pcm16_to_wav_bytes(_make_pcm16_square_clipping(2.0, 350.0), 16000)),
        (
            "dtmf_dual_tone",
            pcm16_to_wav_bytes(
                _make_pcm16_tone(697.0, 1.5, 0.25) if False else (
                    (np.clip(
                        0.2 * np.sin(2 * math.pi * 697 * np.arange(24000) / 16000.0)
                        + 0.2 * np.sin(2 * math.pi * 1209 * np.arange(24000) / 16000.0),
                        -1.0,
                        1.0,
                    ) * 32767.0).astype("<i2").tobytes()
                ),
                16000,
            ),
        ),
    ],
    ids=["pure_440hz_sine", "clipping_square_wave", "dtmf_dual_tone"],
)
@pytest.mark.asyncio
async def test_synthetic_dummy_waveforms_never_invent_medications(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tone_name: str,
    wav_bytes: bytes,
) -> None:
    """Synthesized sine/DTMF/square waveforms must never produce fake clinical drugs."""
    monkeypatch.setattr(settings, "WHISPER_MODEL", "tiny")
    resp = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": (f"{tone_name}.wav", wav_bytes, "audio/wav")},
        data={"language": "en"},
    )
    assert resp.status_code == 200, resp.text
    transcript = resp.json()["text"]
    parsed = parse_transcript_strict(transcript)
    assert parsed["prescription"]["medications"] == []


@pytest.mark.asyncio
async def test_non_medical_spoken_chatter_extracts_zero_drugs(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real neural non-medical speech transcribes cleanly and extracts ZERO medications."""
    monkeypatch.setattr(settings, "WHISPER_MODEL", "tiny")
    wav_bytes = (FIXTURES_DIR / "non_medical_chatter.wav").read_bytes()
    resp = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": ("non_medical_chatter.wav", wav_bytes, "audio/wav")},
        data={"language": "en"},
    )
    assert resp.status_code == 200
    txt = resp.json()["text"]
    assert "morning" in txt.lower() or "weather" in txt.lower()
    ext = await authenticated_client.post(
        "/api/v1/extraction/full",
        json={"transcript": txt, "language": "en"},
    )
    assert ext.status_code == 200
    assert (ext.json().get("prescription") or {}).get("medications", []) == []


# ============================================================================
# 3. Multilingual Neural Speech & Container Formats Matrix (20 Checks)
# ============================================================================


@pytest.mark.parametrize(
    ("fixture_name", "lang", "mime"),
    [
        ("en_fever_rx.wav", "en", "audio/wav"),
        ("en_fever_rx.mp3", "en", "audio/mpeg"),
        ("en_fever_rx.ogg", "en", "audio/ogg"),
        ("en_fever_rx.webm", "en", "audio/webm"),
        ("en_fever_rx.m4a", "en", "audio/mp4"),
        ("en_fever_rx_48k_stereo.wav", "en", "audio/wav"),
    ],
)
@pytest.mark.asyncio
async def test_all_audio_container_formats_and_rates_transcribe_accurately(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    fixture_name: str,
    lang: str,
    mime: str,
) -> None:
    """WAV, MP3, OGG Opus, WebM Opus, M4A AAC, and 48kHz stereo WAV decode and transcribe accurately."""
    monkeypatch.setattr(settings, "WHISPER_MODEL", "tiny")
    payload = (FIXTURES_DIR / fixture_name).read_bytes()
    resp = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": (fixture_name, payload, mime)},
        data={"language": lang},
    )
    assert resp.status_code == 200, resp.text
    text_low = resp.json()["text"].lower()
    assert "fever" in text_low
    assert "paracetamol" in text_low or "500" in text_low


@pytest.mark.parametrize(
    ("fixture_name", "lang"),
    [
        ("hi_bukhar_rx.wav", "hi"),
        ("hinglish_mix_rx.wav", "hinglish"),
        ("hinglish_mix_rx.wav", "auto"),
        ("ta_consult.wav", "ta"),
        ("te_consult.wav", "te"),
        ("bn_consult.wav", "bn"),
        ("mr_consult.wav", "mr"),
        ("gu_consult.wav", "gu"),
        ("kn_consult.wav", "kn"),
        ("ml_consult.wav", "ml"),
        ("ur_consult.wav", "ur"),
    ],
)
@pytest.mark.asyncio
async def test_multilingual_neural_speech_transcribe_across_all_languages(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    fixture_name: str,
    lang: str,
) -> None:
    """Real neural speech across 11 Indian languages + Hinglish + Auto transcribes without errors or loops."""
    monkeypatch.setattr(settings, "WHISPER_MODEL", "tiny")
    payload = (FIXTURES_DIR / fixture_name).read_bytes()
    resp = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": (fixture_name, payload, "audio/wav")},
        data={"language": lang},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["text"].strip() != ""
    assert len(body["text"]) < 500, f"Unexpected Whisper repetition loop in {fixture_name}: {body['text']}"


@pytest.mark.asyncio
async def test_english_hindi_hinglish_extraction_accuracy_from_real_audio(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Spoken English, Hindi, and Hinglish clinical files extract exact drugs, dosages, timing, and duration."""
    # A final clinical transcript uses the base model; tiny is only the live draft tier.
    monkeypatch.setattr(settings, "WHISPER_MODEL", "base")

    # 1. Hinglish neural audio -> Dolo 650, 3 times/day, after food, 3 days
    hinglish_wav = (FIXTURES_DIR / "hinglish_mix_rx.wav").read_bytes()
    r_hinglish = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": ("hinglish_mix_rx.wav", hinglish_wav, "audio/wav")},
        data={"language": "hinglish"},
    )
    assert r_hinglish.status_code == 200
    h_txt = r_hinglish.json()["text"]
    ext_h = await authenticated_client.post(
        "/api/v1/extraction/full",
        json={"transcript": h_txt, "language": "hinglish"},
    )
    assert ext_h.status_code == 200
    h_meds = ext_h.json()["prescription"]["medications"]
    assert any("dolo" in m["name"].lower() for m in h_meds), h_meds
    assert h_meds[0]["times_per_day"] == 3
    assert h_meds[0]["relation_to_food"] == "after"
    assert h_meds[0]["duration_days"] == 3

    # 2. Pure Hindi Devanagari direct extraction
    devanagari_text = (
        "मरीज़ को तीन दिन से तेज़ बुखार और खांसी है। "
        "टैबलेट पैरासिटामोल 500 एमजी दिन में दो बार खाने के बाद पांच दिन तक लें। "
        "खूब गर्म पानी पिएं और आराम करें।"
    )
    ext_dev = await authenticated_client.post(
        "/api/v1/extraction/full",
        json={"transcript": devanagari_text, "language": "hi"},
    )
    assert ext_dev.status_code == 200
    d_body = ext_dev.json()
    d_syms = [s["description"] for s in d_body["symptoms"]["symptoms"]]
    assert "Fever" in d_syms and "Cough" in d_syms
    d_meds = d_body["prescription"]["medications"]
    assert any("paracetamol" in m["name"].lower() for m in d_meds), d_meds
    assert d_meds[0]["times_per_day"] == 2
    assert d_meds[0]["relation_to_food"] == "after"
    assert d_meds[0]["duration_days"] == 5


# ============================================================================
# 4. In-Between Audio, Language, Rate, Format & Pause Switching (15 Checks)
# ============================================================================


@pytest.mark.asyncio
async def test_recording_session_midstream_rate_and_format_normalization() -> None:
    """Switching sample rates (48kHz -> 16kHz) and formats (pcm16 -> wav) preserves duration and valid WAV."""
    from uuid import uuid4

    session = RecordingSession(
        session_id=uuid4(),
        visit_id=uuid4(),
        patient_id=uuid4(),
        doctor_id=uuid4(),
        language="en",
        sample_rate=48000,
        audio_format="pcm16",
    )
    tone_48k = _make_pcm16_tone(440.0, 1.0, 0.25, sample_rate=48000)
    session.add_audio_chunk(tone_48k, sequence=0)
    assert abs(session.buffered_seconds - 1.0) < 0.05

    info = session.switch_configuration(fmt="pcm16", sample_rate=16000, language="hi")
    assert info["switched"] is True
    assert info["from"]["language"] == "en"
    assert info["to"]["language"] == "hi"
    assert len(session.language_history) == 2

    tone_16k = _make_pcm16_tone(520.0, 1.5, 0.25, sample_rate=16000)
    session.add_audio_chunk(tone_16k, sequence=1)
    assert abs(session.buffered_seconds - 2.5) < 0.1

    wav_clip = pcm16_to_wav_bytes(_make_pcm16_tone(660.0, 1.0, 0.25, sample_rate=16000), 16000)
    session.switch_configuration(fmt="wav", sample_rate=16000, language="hinglish")
    session.add_audio_chunk(wav_clip, sequence=2)

    combined_wav = session.get_audio_data(as_wav=True)
    with wave.open(io.BytesIO(combined_wav), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 16000
        assert wf.getsampwidth() == 2
        total_secs = wf.getnframes() / 16000.0
    assert abs(total_secs - 3.5) < 0.15


def _setup_sync_ws_client(monkeypatch: pytest.MonkeyPatch):
    """Build an isolated Starlette TestClient with an in-loop SQLite DB for real ASGI WebSocket tests."""
    monkeypatch.setattr(settings, "WHISPER_MODEL", "base")
    monkeypatch.setattr(settings, "WHISPER_STREAM_MODEL", "tiny")

    sync_engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SessionLocal = async_sessionmaker(sync_engine, class_=AsyncSession, expire_on_commit=False)

    async def override_db() -> AsyncGenerator[AsyncSession, None]:
        async with SessionLocal() as sess:
            yield sess

    app.dependency_overrides[get_db] = override_db
    tc = TestClient(app)

    async def _init_schema():
        async with sync_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    with tc:
        tc.portal.call(_init_schema)
        tc.post(
            "/api/v1/auth/register",
            json={"email": "wsdoc@hospital.com", "password": "WsDocPass123!", "name": "WS Doctor"},
        )
        tok = tc.post(
            "/api/v1/auth/login",
            data={"username": "wsdoc@hospital.com", "password": "WsDocPass123!"},
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}
        pat_id = tc.post(
            "/api/v1/patients",
            json={"first_name": "Kiran", "last_name": "Rao", "phone_primary": "+919811112222"},
            headers=headers,
        ).json()["id"]
        yield tc, headers, pat_id

    app.dependency_overrides.clear()


def test_websocket_midstream_language_rate_format_pause_and_silence_switching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Live ASGI WebSocket test validating:
    1) Invalid session & malformed JSON error recovery + ping/pong
    2) Dummy silence chunks followed by English 16k PCM16 speech
    3) Pause + flush + mid-stream config switch (en -> hi @ 48kHz) + Resume
    4) Hindi speech @ 48kHz + switch (hi -> hinglish @ 16kHz WAV container chunk)
    5) Clean stop + DB persistence + playable combined WAV + End-to-End Extraction -> PDF Report -> QR Verify
    """
    for tc, headers, pat_id in _setup_sync_ws_client(monkeypatch):
        # Invalid session WS returns error and closes cleanly
        with tc.websocket_connect("/api/v1/recording/ws/00000000-0000-0000-0000-000000000000") as bad_ws:
            err_msg = bad_ws.receive_json()
            assert err_msg["type"] == "error"

        start_res = tc.post(
            "/api/v1/recording/start",
            json={"patient_id": pat_id, "language": "en", "sample_rate": 16000, "audio_format": "pcm16"},
            headers=headers,
        )
        assert start_res.status_code == 201
        session_id = start_res.json()["session_id"]
        visit_id = start_res.json()["visit_id"]

        en_pcm16 = _wav_bytes_to_pcm16_16k((FIXTURES_DIR / "en_fever_rx.wav").read_bytes())[: 16000 * 2 * 6]
        hi_pcm48 = _wav_bytes_to_pcm16_at_rate(
            (FIXTURES_DIR / "hi_bukhar_rx.wav").read_bytes(), 48000
        )[: 48000 * 2 * 6]
        hinglish_wav = (FIXTURES_DIR / "hinglish_mix_rx.wav").read_bytes()
        ws_token = headers["Authorization"].split()[-1]

        with tc.websocket_connect(f"/api/v1/recording/ws/{session_id}?token={ws_token}") as ws:
            # Malformed JSON must error gracefully without dropping socket
            ws.send_text("{not-valid-json")
            assert ws.receive_json()["type"] == "error"
            ws.send_json({"type": "ping"})
            assert ws.receive_json()["type"] == "pong"

            # Phase 1: Initial config + 1.5s dummy silence + English 16k PCM16 binary stream
            ws.send_json({"type": "config", "format": "pcm16", "sample_rate": 16000, "language": "en"})
            cfg1 = ws.receive_json()
            assert cfg1["type"] == "configured" and cfg1["language"] == "en"

            ws.send_bytes(_make_pcm16_silence(1.5, 16000))
            assert ws.receive_json()["type"] == "chunk_received"

            half = len(en_pcm16) // 2
            ws.send_bytes(en_pcm16[:half])
            ws.send_bytes(en_pcm16[half:])

            # Phase 2: Pause mid-consultation -> commits English tail immediately
            ws.send_json({"type": "pause"})
            paused_msg = None
            for _ in range(12):
                msg = ws.receive_json()
                if msg["type"] == "paused":
                    paused_msg = msg
                    break
            assert paused_msg is not None
            assert len(paused_msg["full_text"]) > 5

            # Phase 3: Switch language + sample rate mid-stream (en@16k -> hi@48k) and resume
            ws.send_json({"type": "config", "format": "pcm16", "sample_rate": 48000, "language": "hi"})
            cfg2 = ws.receive_json()
            assert cfg2["type"] == "configured"
            assert cfg2["language"] == "hi"
            assert cfg2["sample_rate"] == 48000
            assert cfg2["switched"] is True
            assert cfg2["switched_from"] == "en"

            ws.send_json({"type": "resume"})
            assert ws.receive_json()["type"] == "resumed"

            # Send 48kHz Hindi PCM chunks
            half_hi = len(hi_pcm48) // 2
            ws.send_bytes(hi_pcm48[:half_hi])
            ws.send_bytes(hi_pcm48[half_hi:])

            # Phase 4: Inline audio_chunk format & language switch (hi@48k pcm16 -> hinglish@16k wav container)
            ws.send_json({
                "type": "audio_chunk",
                "format": "wav",
                "sample_rate": 16000,
                "language": "hinglish",
                "sequence": 99,
                "data": base64.b64encode(hinglish_wav).decode("ascii"),
            })
            # Stop stream and await completed payload
            ws.send_json({"type": "stop"})
            completed = None
            for _ in range(25):
                msg = ws.receive_json()
                if msg["type"] == "completed":
                    completed = msg
                    break
            assert completed is not None
            full_text = completed["full_text"]
            assert "fever" in full_text.lower() or "patient" in full_text.lower()
            assert "dolo" in full_text.lower() or "doctor" in full_text.lower()
            assert completed["duration_seconds"] >= 10
            segs = completed["segments"]
            assert len(segs) >= 2
            for idx in range(len(segs) - 1):
                assert segs[idx + 1]["start"] >= segs[idx]["start"] - 0.5

        # Stop HTTP endpoint persists recording + unified playable WAV
        stop_res = tc.post(
            f"/api/v1/recording/{session_id}/stop",
            json={"save_audio": True},
            headers=headers,
        )
        assert stop_res.status_code == 200, stop_res.text
        stop_body = stop_res.json()
        assert stop_body["status"] == "completed"
        assert stop_body["audio_url"]
        assert "dolo" in stop_body["transcript"].lower() or "fever" in stop_body["transcript"].lower()

        # Run strict extraction + report generation + verification on switched multi-language visit
        ext_res = tc.post(
            f"/api/v1/extraction/visit/{visit_id}/extract",
            json={"transcript": stop_body["transcript"], "language": "hinglish"},
            headers=headers,
        )
        assert ext_res.status_code == 200, ext_res.text

        rpt_res = tc.post(
            "/api/v1/reports/generate",
            json={"visit_id": visit_id, "report_type": "full", "format": "pdf"},
            headers=headers,
        )
        assert rpt_res.status_code == 201, rpt_res.text
        rpt = rpt_res.json()

        pdf_res = tc.get(f"/api/v1/reports/{rpt['report_id']}/download", headers=headers)
        assert pdf_res.status_code == 200 and pdf_res.content.startswith(b"%PDF-")

        verify_res = tc.get(f"/api/v1/reports/verify/{rpt['report_number']}")
        assert verify_res.status_code == 200 and verify_res.json()["valid"] is True


# ============================================================================
# 5. Sample-Rate/Stereo, Corrupt Container, Multilingual Extraction & Switch Matrix (46 Checks)
# ============================================================================


def _make_wav_bytes_with_params(sample_rate: int, channels: int, seconds: float = 0.6) -> bytes:
    n_frames = int(sample_rate * seconds)
    t = np.arange(n_frames, dtype=np.float32) / float(sample_rate)
    mono = (0.35 * np.sin(2.0 * math.pi * 440.0 * t) * 32767.0).astype("<i2")
    if channels == 2:
        interleaved = np.column_stack([mono, mono]).astype("<i2").tobytes()
    else:
        interleaved = mono.tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(interleaved)
    return buf.getvalue()


@pytest.mark.parametrize("sample_rate", [8000, 16000, 22050, 44100, 48000])
@pytest.mark.parametrize("channels", [1, 2])
def test_wav_resampling_and_stereo_folddown_matrix(sample_rate: int, channels: int) -> None:
    """Every common mic sample rate and mono/stereo channel layout resamples cleanly to 16kHz mono."""
    raw_wav = _make_wav_bytes_with_params(sample_rate, channels, seconds=0.6)
    audio, duration = decode_audio_bytes_to_float32(raw_wav, allow_raw_pcm=False)
    assert abs(duration - 0.6) < 0.05
    assert audio.ndim == 1
    assert abs((audio.size / 16000.0) - 0.6) < 0.05


@pytest.mark.parametrize(
    "corrupt_payload",
    [
        b"",
        b"RIFF\x00\x00\x00\x00WAVEfmt ",
        b"<html><body>Not audio</body></html>",
        b'{"transcript": "hello world"}',
        b"Patient complains of fever and cough. Take Paracetamol 500 mg.",
        b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n",
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR",
        b"\xff\xfb\x90\x00" + b"\x00" * 12,
    ],
    ids=[f"corrupt_{i}" for i in range(8)],
)
def test_corrupt_and_non_audio_decode_safely(corrupt_payload: bytes) -> None:
    """Non-audio & truncated container bytes never decode into fake PCM static."""
    audio, duration = decode_audio_bytes_to_float32(corrupt_payload, allow_raw_pcm=False)
    assert duration == 0.0
    assert audio.size == 0


@pytest.mark.parametrize(
    ("transcript", "expected_symptom", "expected_med", "expected_freq", "expected_food", "expected_days"),
    [
        ("Patient has high fever and cough. Take Paracetamol 500 mg twice daily after food for 5 days.", "Fever", "Paracetamol", 2, "after", 5),
        ("Complains of severe headache. Tab Dolo 650 mg three times a day after meal for 3 days.", "Headache", "Dolo", 3, "after", 3),
        ("Sore throat and runny nose. Azithromycin 500 mg once daily after food for 5 days.", "Sore Throat", "Azithromycin", 1, "after", 5),
        ("Acidity and stomach pain. Capsule Pantoprazole 40 mg before breakfast for 7 days.", "Abdominal Pain", "Pantoprazole", 1, "empty_stomach", 7),
        ("Allergic sneezing. Cetirizine 10 mg once at bedtime for 10 days.", None, "Cetirizine", 1, None, 10),
        ("मरीज़ को तेज़ बुखार है। पैरासिटामोल 500 एमजी दिन में दो बार खाने के बाद पांच दिन तक लें।", "Fever", "Paracetamol", 2, "after", 5),
        ("खांसी और गले में दर्द है। टैबलेट एज़िथ्रोमाइसिन 500 एमजी खाने के बाद 3 दिन लें।", "Cough", "Azithromycin", None, "after", 3),
        ("सर दर्द और चक्कर आ रहे हैं। डोलो 650 गोली खाने के बाद तीन दिन लें।", "Headache", "Dolo", None, "after", 3),
        ("पेट दर्द और गैस की शिकायत है। पैंटोप्राज़ोल 40 एमजी खाली पेट 7 दिन लें।", "Abdominal Pain", "Pantoprazole", None, "empty_stomach", 7),
        ("Mariz ko do din se bookhar aur khan si hai. Paracetamol 500 mg 2 bar khane ke baad 5 dintak lena hai.", "Fever", "Paracetamol", 2, "after", 5),
        ("Patient ko bukar hai. Tablet, Dolo 650 mg subah shaam khani ke baad 4 din tak lein.", "Fever", "Dolo", 2, "after", 4),
        ("Throat irritation and body ache. Ibuprofen 400 mg twice daily after food for 3 days.", "Body Ache", "Ibuprofen", 2, "after", 3),
        ("Persistent dry cough with chest congestion. Montelukast 10 mg once daily after dinner for 10 days.", "Cough", "Montelukast", 1, "after", 10),
        ("Nausea and vomiting since morning. Ondansetron 4 mg twice daily before meals for 2 days.", "Nausea", "Ondansetron", 2, "before", 2),
        ("Blood sugar elevated. Metformin 500 mg twice daily after meals for 30 days.", None, "Metformin", 2, "after", 30),
        ("BP is 150 over 96. Amlodipine 5 mg once daily in the morning for 30 days.", None, "Amlodipine", 1, None, 30),
        ("Shortness of breath and wheezing reported. Salbutamol inhaler when required.", "Breathlessness", None, None, None, None),
        ("Joint pain in knees and fatigue. Calcium 500 mg once daily after lunch for 15 days.", "Fatigue", "Calcium", 1, "after", 15),
        ("Hello doctor, good morning, the traffic outside is very heavy today.", None, None, None, None, None),
        ("नमस्ते डॉक्टर, बाहर बहुत बारिश हो रही है और मौसम सुहावना है।", None, None, None, None, None),
    ],
    ids=[f"extract_{i:02d}" for i in range(20)],
)
def test_multilingual_clinical_extraction_matrix(
    transcript: str,
    expected_symptom: str | None,
    expected_med: str | None,
    expected_freq: int | None,
    expected_food: str | None,
    expected_days: int | None,
) -> None:
    """Strict multilingual parser extracts English, Devanagari Hindi, and Hinglish findings without hallucination."""
    parsed = parse_transcript_strict(transcript)
    symptoms = [s["description"].lower() for s in ((parsed.get("symptoms") or {}).get("symptoms") or [])]
    meds = (parsed.get("prescription") or {}).get("medications") or []

    if expected_symptom is None and expected_med is None:
        assert meds == []
        return

    if expected_symptom is not None:
        assert any(expected_symptom.lower() in s for s in symptoms), f"{expected_symptom} not in {symptoms}"

    if expected_med is not None:
        matched = [m for m in meds if expected_med.lower() in m["name"].lower()]
        assert matched, f"{expected_med} not in {meds}"
        med = matched[0]
        if expected_freq is not None:
            assert med["times_per_day"] == expected_freq, med
        if expected_food is not None:
            assert med["relation_to_food"] == expected_food, med
        if expected_days is not None:
            assert med["duration_days"] == expected_days, med


@pytest.mark.parametrize(
    ("switches", "expected_switched_flags", "expected_history_len"),
    [
        ([("en", 16000, "pcm16")], [False], 1),
        ([("hi", 16000, "pcm16")], [True], 2),
        ([("hinglish", 16000, "pcm16"), ("auto", 16000, "pcm16")], [True, True], 3),
        ([("en", 48000, "pcm16"), ("hi", 16000, "wav")], [True, True], 2),
        ([("ta", 16000, "pcm16"), ("te", 22050, "pcm16"), ("kn", 16000, "pcm16")], [True, True, True], 4),
        ([("hi", 16000, "pcm16"), ("hi", 16000, "pcm16")], [True, False], 2),
        ([("auto", 44100, "pcm16"), ("en", 16000, "pcm16"), ("hinglish", 48000, "wav")], [True, True, True], 4),
    ],
    ids=[f"switch_{i}" for i in range(7)],
)
def test_recording_session_switch_state_matrix(
    switches: list[tuple[str, int, str]],
    expected_switched_flags: list[bool],
    expected_history_len: int,
) -> None:
    """Mid-stream language/rate/format transitions track history accurately and skip duplicate switches."""
    from uuid import uuid4

    session = RecordingSession(
        session_id=uuid4(),
        visit_id=uuid4(),
        patient_id=uuid4(),
        doctor_id=uuid4(),
        language="en",
        sample_rate=16000,
        audio_format="pcm16",
    )
    session.add_audio_chunk(_make_pcm16_tone(440.0, 0.4, 0.2, 16000), sequence=0)

    flags: list[bool] = []
    for idx, (lang, rate, fmt) in enumerate(switches, start=1):
        res = session.switch_configuration(fmt=fmt, sample_rate=rate, language=lang)
        flags.append(bool(res["switched"]))
        if fmt == "wav":
            session.add_audio_chunk(pcm16_to_wav_bytes(_make_pcm16_tone(500.0, 0.4, 0.2, rate), rate), sequence=idx)
        else:
            session.add_audio_chunk(_make_pcm16_tone(500.0, 0.4, 0.2, rate), sequence=idx)

    assert flags == expected_switched_flags
    assert len(session.language_history) == expected_history_len
    combined = session.get_audio_data(as_wav=True)
    with wave.open(io.BytesIO(combined), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 16000
        assert wf.getnframes() > int(16000 * 0.4)


@pytest.mark.asyncio
async def test_stitched_en_pause_hi_real_audio_fixture(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real stitched EN -> pause -> HI WAV fixture transcribes cleanly in auto/hinglish modes."""
    monkeypatch.setattr(settings, "WHISPER_MODEL", "tiny")
    payload = (FIXTURES_DIR / "switch_en_pause_hi.wav").read_bytes()
    for mode in ("auto", "hinglish"):
        resp = await authenticated_client.post(
            "/api/v1/recording/transcribe",
            files={"file": ("switch_en_pause_hi.wav", payload, "audio/wav")},
            data={"language": mode},
        )
        assert resp.status_code == 200, resp.text
        text = resp.json()["text"].strip()
        assert len(text) > 5 and len(text) < 600, f"Unexpected output ({mode}): {text}"

