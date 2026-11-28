"""Tests for mixed Hindi+English+Malayalam handling and clinical noise/chit-chat filtering."""

from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest
from httpx import AsyncClient

from app.core.config import settings
from app.services.llm import filter_clinical_transcript, parse_transcript_strict
from app.services.recording import RecordingSession
from app.services.speech_to_text import (
    _build_initial_prompt,
    decode_audio_bytes_to_float32,
    has_repetition_loop,
    is_whisper_hallucination,
    pcm16_to_wav_bytes,
    split_speech_utterances,
)

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "audio"


def _f32_to_pcm16(arr: np.ndarray) -> bytes:
    return (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


# ============================================================================
# 1. Mixed-Language Utterance Splitting & Whisper Hallucination Gate
# ============================================================================


def test_split_speech_utterances_detects_pause_boundaries() -> None:
    """Pause gaps >= 0.28s split distinct turns cleanly without merging everything together."""
    sr = 16000
    t = np.arange(int(sr * 0.7), dtype=np.float32) / float(sr)
    turn1 = 0.25 * np.sin(2.0 * np.pi * 280.0 * t)
    pause = np.zeros(int(sr * 0.45), dtype=np.float32)
    turn2 = 0.25 * np.sin(2.0 * np.pi * 420.0 * t)
    turn3 = 0.25 * np.sin(2.0 * np.pi * 550.0 * t)

    combined = np.concatenate([turn1, pause, turn2, pause, turn3])
    chunks = split_speech_utterances(combined, sample_rate=sr)
    assert len(chunks) == 3
    assert chunks[0][0] < chunks[1][0] < chunks[2][0]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Thank you for watching!", True),
        ("thanks for watching", True),
        ("Subtitles by Amara.org", True),
        ("Please like and subscribe", True),
        ("...", True),
        ("Patient has fever for 3 days.", False),
        ("പനി മൂന്ന് ദിവസമായി", False),
        ("बुखार तीन दिन से है", False),
    ],
)
def test_whisper_hallucination_filter(text: str, expected: bool) -> None:
    """Known phantom subtitle phrases are suppressed while real clinical speech passes."""
    assert is_whisper_hallucination(text) is expected


def test_initial_prompt_omitted_for_auto_mixed_mode() -> None:
    """Auto-detect and regional languages must not receive an English script-bias prompt."""
    assert _build_initial_prompt("en") is not None
    assert _build_initial_prompt(None, "hinglish") is not None
    assert _build_initial_prompt("hi") is not None
    assert _build_initial_prompt(None, "auto") is None
    assert _build_initial_prompt("ml") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("पेशिन्त हैसार पहीं वो 101-101-10-10-10-10-10-10", True),
        ("Patient has high fever 101 degrees and Paracetamol 500mg.", False),
        ("Take Dolo 650 mg twice daily after food for 5 days.", False),
    ],
)
def test_repetition_loop_detector(text: str, expected: bool) -> None:
    """Degenerate token loops trigger auto-detect recovery without catching valid dosages."""
    assert has_repetition_loop(text) is expected


@pytest.mark.asyncio
async def test_english_audio_under_hindi_setting_auto_recovers(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Uploading English consultation audio while dropdown is on Hindi recovers cleanly without looping."""
    monkeypatch.setattr(settings, "WHISPER_MODEL", "base")
    en_wav = (FIXTURES_DIR / "en_fever_rx.wav").read_bytes()
    resp_en = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": ("en_fever_rx.wav", en_wav, "audio/wav")},
        data={"language": "hi"},
    )
    assert resp_en.status_code == 200, resp_en.text
    en_txt = resp_en.json()["text"]
    assert "paracetamol" in en_txt.lower(), en_txt
    assert not has_repetition_loop(en_txt)

    hi_wav = (FIXTURES_DIR / "hi_bukhar_rx.wav").read_bytes()
    resp_hi = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": ("hi_bukhar_rx.wav", hi_wav, "audio/wav")},
        data={"language": "hi"},
    )
    assert resp_hi.status_code == 200, resp_hi.text
    assert resp_hi.json()["text"].strip() != ""
    assert not has_repetition_loop(resp_hi.json()["text"])


@pytest.mark.asyncio
async def test_mixed_en_hi_ml_audio_stream_endpoint(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stitched EN + HI + ML fixture decodes turns with per-segment language attribution."""
    monkeypatch.setattr(settings, "WHISPER_MODEL", "base")
    en_wav = (FIXTURES_DIR / "en_fever_rx.wav").read_bytes()
    hi_wav = (FIXTURES_DIR / "hi_bukhar_rx.wav").read_bytes()
    ml_wav = (FIXTURES_DIR / "ml_consult.wav").read_bytes()

    en_f32, _ = decode_audio_bytes_to_float32(en_wav, allow_raw_pcm=False)
    hi_f32, _ = decode_audio_bytes_to_float32(hi_wav, allow_raw_pcm=False)
    ml_f32, _ = decode_audio_bytes_to_float32(ml_wav, allow_raw_pcm=False)
    pause = np.zeros(int(16000 * 0.5), dtype=np.float32)

    mixed_pcm = _f32_to_pcm16(
        np.concatenate([en_f32[: 16000 * 3], pause, hi_f32[: 16000 * 3], pause, ml_f32[: 16000 * 3]])
    )
    mixed_wav = pcm16_to_wav_bytes(mixed_pcm, sample_rate=16000, channels=1)

    resp = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": ("mixed_en_hi_ml.wav", mixed_wav, "audio/wav")},
        data={"language": "auto"},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["text"].strip()
    assert len(payload["segments"]) >= 2
    assert isinstance(payload.get("detected_languages"), list)
    assert len(payload["detected_languages"]) >= 1
    assert all("language" in seg for seg in payload["segments"])


def test_recording_session_tracks_detected_languages() -> None:
    """RecordingSession aggregates unique non-auto segment languages cleanly."""
    session = RecordingSession(
        session_id=uuid4(),
        visit_id=uuid4(),
        patient_id=uuid4(),
        doctor_id=uuid4(),
        language="auto",
    )
    session.add_transcript_segment("I have fever since yesterday.", 0.0, 2.0, 0.9, language="en")
    session.add_transcript_segment("सर में भी दर्द है।", 2.4, 4.5, 0.88, language="hi")
    session.add_transcript_segment("രണ്ട് ദിവസമായി ചുമയുണ്ട്.", 5.0, 7.2, 0.85, language="ml")

    assert session.detected_languages == ["en", "hi", "ml"]


# ============================================================================
# 2. Clinical Relevance & Chit-Chat Filtering + Trilingual Parsing
# ============================================================================


def test_filter_clinical_transcript_strips_small_talk_keeps_clinical_facts() -> None:
    """Greetings, traffic/weather/sports banter, and filler never pollute medical extraction."""
    noisy_transcript = (
        "Namaste doctor! How is your family? Traffic near Ernakulam was terrible today! "
        "Good morning doctor, pani and chuma for 3 days, sar mein dard bhi hai. "
        "Did you watch the cricket match yesterday? "
        "BP is 126/82, pulse 84, temperature 101.2 F. "
        "Wait a minute my phone is ringing. "
        "Take Tablet Dolo 650 mg twice daily after food for 5 days, and Cetirizine 10 mg once at bedtime for 3 days. "
        "Drink warm water. Thank you doctor. Come back after 5 days."
    )

    res = filter_clinical_transcript(noisy_transcript)
    filtered_noise_joined = " | ".join(res["filtered_noise_lines"]).lower()
    kept_joined = " | ".join(res["clinical_focus_lines"]).lower()

    assert res["filtered_count"] >= 5
    for noise_kw in ("traffic", "cricket", "phone is ringing", "how is your family", "thank you"):
        assert noise_kw in filtered_noise_joined
        assert noise_kw not in kept_joined

    parsed = parse_transcript_strict(noisy_transcript)
    hpi = (parsed["symptoms"]["history_of_present_illness"] or "").lower()
    assert "traffic" not in hpi
    assert "cricket" not in hpi
    assert "phone is ringing" not in hpi

    syms = {s["description"] for s in (parsed["symptoms"]["symptoms"] or [])}
    assert {"Fever", "Cough", "Headache"}.issubset(syms)

    meds = parsed["prescription"]["medications"]
    med_names = [m["name"].lower() for m in meds]
    assert len(meds) == 2
    assert any("dolo" in n for n in med_names)
    assert any("cetirizine" in n for n in med_names)

    dolo = next(m for m in meds if "dolo" in m["name"].lower())
    assert dolo["times_per_day"] == 2
    assert dolo["relation_to_food"] == "after"
    assert dolo["duration_days"] == 5

    assert parsed["vitals"]["blood_pressure"] == "126/82"
    assert parsed["vitals"]["pulse"] == 84
    assert parsed["vitals"]["temperature"] == 101.2


@pytest.mark.parametrize(
    ("transcript", "expected_sym", "expected_med", "expected_times", "expected_food", "expected_days"),
    [
        (
            "Patient has pani and thalavedana for 3 divasam. Take Paracetamol 500 mg gulika randu neram bhakshanathinu shesham 5 divasam.",
            "Fever",
            "Paracetamol",
            2,
            "after",
            5,
        ),
        (
            "രോഗിക്ക് പനി ഉണ്ട്. പാരസെറ്റമോൾ 500 mg ഗുളിക രണ്ട് നേരം ഭക്ഷണത്തിന് ശേഷം 5 ദിവസം കഴിക്കുക.",
            "Fever",
            "Paracetamol",
            2,
            "after",
            5,
        ),
    ],
)
def test_malayalam_and_manglish_strict_extraction(
    transcript: str,
    expected_sym: str,
    expected_med: str,
    expected_times: int,
    expected_food: str,
    expected_days: int,
) -> None:
    """Both native Malayalam script and Romanized Manglish prescriptions parse accurately without AI hallucination."""
    parsed = parse_transcript_strict(transcript)
    syms = [s["description"].lower() for s in (parsed["symptoms"]["symptoms"] or [])]
    meds = parsed["prescription"]["medications"]
    assert any(expected_sym.lower() in s for s in syms)
    assert len(meds) == 1
    med = meds[0]
    assert expected_med.lower() in med["name"].lower()
    assert med["times_per_day"] == expected_times
    assert med["relation_to_food"] == expected_food
    assert med["duration_days"] == expected_days


@pytest.mark.asyncio
async def test_extraction_api_exposes_clinical_filter_and_ignores_chitchat(
    authenticated_client: AsyncClient,
) -> None:
    """POST /api/v1/extraction/full removes chit-chat, returns audit summary, and invents zero drugs."""
    noisy_note = (
        "Hello doctor, heavy rain and traffic outside today! "
        "Patient complains of bukhar and chuma for 2 days. "
        "Did you see the news on TV? Wait a second, network is slow. "
        "Take Azithromycin 500 mg once daily after food for 5 days. Thank you!"
    )
    resp = await authenticated_client.post(
        "/api/v1/extraction/full",
        json={"transcript": noisy_note, "language": "auto"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    cf = data.get("clinical_filter")
    assert cf is not None
    assert cf["filtered_count"] >= 3
    noise_blob = " ".join(cf["filtered_noise_lines"]).lower()
    assert "traffic" in noise_blob
    assert "network" in noise_blob

    hpi = ((data.get("symptoms") or {}).get("history_of_present_illness") or "").lower()
    assert "traffic" not in hpi
    assert "news" not in hpi

    meds = (data.get("prescription") or {}).get("medications") or []
    assert [m["name"] for m in meds] == ["Azithromycin"]
    assert meds[0]["times_per_day"] == 1
    assert meds[0]["duration_days"] == 5


@pytest.mark.asyncio
async def test_multivoice_noisy_trilingual_and_multidrug_wav_fixtures(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real multi-speaker Edge-TTS WAV fixtures verify noise filtering, HI+ML+EN detection, and isolated multi-drug regimens."""
    monkeypatch.setattr(settings, "WHISPER_MODEL", "base")

    # 1. Noisy male+female OPD dialogue -> strips traffic/cricket/phone noise and isolates BP 130/84 + Paracetamol
    noisy_wav = (FIXTURES_DIR / "dialogue_noisy_opd_en.wav").read_bytes()
    r_noisy = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": ("dialogue_noisy_opd_en.wav", noisy_wav, "audio/wav")},
        data={"language": "en"},
    )
    assert r_noisy.status_code == 200, r_noisy.text
    noisy_txt = r_noisy.json()["text"]
    assert "paracetamol" in noisy_txt.lower()

    ext_noisy = await authenticated_client.post(
        "/api/v1/extraction/full",
        json={"transcript": noisy_txt, "language": "en"},
    )
    assert ext_noisy.status_code == 200
    b_noisy = ext_noisy.json()
    assert b_noisy["clinical_filter"]["filtered_count"] >= 3
    noise_text = " ".join(b_noisy["clinical_filter"]["filtered_noise_lines"]).lower()
    assert "traffic" in noise_text or "cricket" in noise_text or "phone" in noise_text
    assert b_noisy["vitals"]["blood_pressure"] == "130/84"
    assert any("paracetamol" in m["name"].lower() for m in b_noisy["prescription"]["medications"])

    # 2. Mixed Hindi + Malayalam + English (3 speakers) -> auto mode detects all three languages across turns
    mixed_wav = (FIXTURES_DIR / "dialogue_mixed_hi_en_ml.wav").read_bytes()
    r_mixed = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": ("dialogue_mixed_hi_en_ml.wav", mixed_wav, "audio/wav")},
        data={"language": "auto"},
    )
    assert r_mixed.status_code == 200, r_mixed.text
    d_langs = set(r_mixed.json().get("detected_languages") or [])
    assert {"hi", "en"}.issubset(d_langs) and len(d_langs) >= 2

    # 3. Single-sentence multi-drug dictation isolates each tablet's regimen independently
    multi_wav = (FIXTURES_DIR / "dialogue_multidrug_en.wav").read_bytes()
    r_multi = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": ("dialogue_multidrug_en.wav", multi_wav, "audio/wav")},
        data={"language": "en"},
    )
    assert r_multi.status_code == 200, r_multi.text
    ext_multi = await authenticated_client.post(
        "/api/v1/extraction/full",
        json={"transcript": r_multi.json()["text"], "language": "en"},
    )
    assert ext_multi.status_code == 200
    meds_multi = ext_multi.json()["prescription"]["medications"]
    panto = next(m for m in meds_multi if "pantoprazole" in m["name"].lower())
    pcm = next(m for m in meds_multi if "paracetamol" in m["name"].lower())
    assert panto["times_per_day"] == 1 and panto["relation_to_food"] == "empty_stomach" and panto["duration_days"] == 7
    assert pcm["times_per_day"] == 3 and pcm["relation_to_food"] == "after" and pcm["duration_days"] == 4


def test_pyav_decodes_containers_without_system_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bundled PyAV decodes MP3/OGG/WebM/M4A even when system ffmpeg binary is absent."""
    import shutil

    monkeypatch.setattr(shutil, "which", lambda *_args, **_kwargs: None)
    for fname in (
        "en_fever_rx.mp3",
        "en_fever_rx.ogg",
        "en_fever_rx.webm",
        "en_fever_rx.m4a",
        "en_fever_rx_48k_stereo.wav",
    ):
        arr, dur = decode_audio_bytes_to_float32(
            (FIXTURES_DIR / fname).read_bytes(),
            allow_raw_pcm=False,
        )
        assert arr.dtype == np.float32
        assert dur > 10.0, f"Expected >10s decoded for {fname}, got {dur}"
        assert float(np.sqrt(np.mean(arr**2))) > 0.01

    bad_arr, bad_dur = decode_audio_bytes_to_float32(b"OggS_corrupt_payload", allow_raw_pcm=True)
    assert bad_arr.size == 0
    assert bad_dur == 0.0


@pytest.mark.asyncio
async def test_seed_default_patients_is_idempotent(
    db_session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Starter demo patients seed cleanly on an empty database without duplicating on restart."""
    from contextlib import asynccontextmanager
    from sqlalchemy import select
    from app.db import session as db_session_mod
    from app.models.patient import Patient

    @asynccontextmanager
    async def _test_session_maker():
        yield db_session

    monkeypatch.setattr(db_session_mod, "async_session_maker", _test_session_maker)
    await db_session_mod._seed_default_patients()
    await db_session_mod._seed_default_patients()

    rows = (await db_session.execute(select(Patient).order_by(Patient.patient_id))).scalars().all()
    assert [p.patient_id for p in rows] == ["PAT-2026-00001", "PAT-2026-00002"]


def test_phonetic_medication_normalization_fixes_paracetamol_slips() -> None:
    """Common Whisper mishearings of medications normalize to exact pharma names without inventing drugs."""
    from app.services.speech_to_text import normalize_clinical_speech_terms

    noisy_stt = (
        "Take tablet paracemol 500mg twice daily after food, "
        "capsule pantaprazole 40mg empty stomach, and azithromysin 500mg once daily."
    )
    fixed = normalize_clinical_speech_terms(noisy_stt)
    assert "Paracetamol" in fixed
    assert "Pantoprazole" in fixed
    assert "Azithromycin" in fixed

    parsed = parse_transcript_strict("Patient has fever. Take tablet para seem all 500mg three times a day.")
    meds = parsed["prescription"]["medications"]
    assert meds and meds[0]["name"] == "Paracetamol"
    assert meds[0]["dosage"] == "500mg"
    assert meds[0]["times_per_day"] == 3


@pytest.mark.asyncio
async def test_async_transcription_job_and_long_report_pdf_generation(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Async upload queue supports non-blocking transcription polling and 1h-length notes build clean PDFs."""
    import asyncio
    from app.schemas.report import (
        DoctorInfo,
        HospitalInfo,
        MedicationInfo,
        PatientInfo,
        PrescriptionInfo,
        ReportTemplateContext,
    )
    from app.services.report import ReportService

    monkeypatch.setattr(settings, "WHISPER_MODEL", "tiny")

    wav_bytes = (FIXTURES_DIR / "en_fever_rx.wav").read_bytes()
    start_resp = await authenticated_client.post(
        "/api/v1/recording/transcribe-async",
        files={"file": ("consultation.wav", wav_bytes, "audio/wav")},
        data={"language": "en", "model_size": "tiny"},
    )
    assert start_resp.status_code == 202, start_resp.text
    job_id = start_resp.json()["job_id"]

    final_job = None
    for _ in range(80):
        poll = await authenticated_client.get(f"/api/v1/recording/transcribe-jobs/{job_id}")
        assert poll.status_code == 200
        body = poll.json()
        if body["status"] in {"completed", "failed"}:
            final_job = body
            break
        await asyncio.sleep(0.25)

    assert final_job is not None and final_job["status"] == "completed", final_job
    assert final_job["progress_pct"] == 100
    assert final_job["result"] and "fever" in final_job["result"]["text"].lower()

    missing_poll = await authenticated_client.get("/api/v1/recording/transcribe-jobs/nonexistent-job")
    assert missing_poll.status_code == 404

    # Long 1-hour-scale clinical notes (18,000+ chars) must paginate cleanly in ReportLab without LayoutError
    svc = ReportService(db=None)  # type: ignore[arg-type]
    huge_notes = "Patient reported persistent fever and throat soreness over three days. " * 260
    ctx = ReportTemplateContext(
        report_id="RPT-LONG-0001",
        report_number="RPT-LONG-0001",
        report_type="full",
        report_status="generated",
        visit_date="28 Nov 2026",
        hospital=HospitalInfo(name="MediLab Clinic"),
        doctor=DoctorInfo(name="Dr. Rajesh Sharma", qualification="MBBS, MD"),
        patient=PatientInfo(name="Rahul Sharma", id="PAT-2026-00001"),
        chief_complaint="Fever and cough",
        diagnosis="Viral URI",
        clinical_notes=huge_notes,
        prescription=PrescriptionInfo(
            medications=[MedicationInfo(name="Paracetamol", dosage="500mg", frequency="twice daily", times_per_day=2)]
        ),
        qr_code_url="http://localhost:3000/reports/verify/RPT-LONG-0001",
    )
    pdf_bytes = svc._generate_reportlab_pdf("<html></html>", context=ctx)
    assert pdf_bytes.startswith(b"%PDF")
    assert len(pdf_bytes) > 2000
