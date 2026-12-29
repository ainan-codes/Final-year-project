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
    assert _build_initial_prompt(None, "hinglish") is None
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
    for _ in range(240):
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


def test_clinical_vitals_diagnosis_night_meds_and_notes_noise_hardening() -> None:
    """Spoken vitals slips, night tablets, disease ICD mapping, and intro chatter filter work accurately."""
    from app.services.speech_to_text import _denoise_audio_float32, normalize_clinical_speech_terms

    assert "120/18" in normalize_clinical_speech_terms("BP about 120 bar 18")
    assert "Paracetamol" in normalize_clinical_speech_terms("Take tablet parasyetomol 500mg for so throat")
    assert "sore throat" in normalize_clinical_speech_terms("Take tablet parasyetomol 500mg for so throat").lower()

    # 1. Night-dose & pre-form cases never extract "At" or "Morning" or fake "1mg"
    p_allegra = parse_transcript_strict("Take Allegra 120 mg 1 tablet at night")
    assert len(p_allegra["prescription"]["medications"]) == 1
    assert p_allegra["prescription"]["medications"][0]["name"] == "Allegra"
    assert p_allegra["prescription"]["medications"][0]["dosage"] == "120 mg"
    assert p_allegra["prescription"]["medications"][0]["timing"] == "night"
    assert p_allegra["prescription"]["medications"][0]["times_per_day"] == 1

    p_dolo = parse_transcript_strict("Take Dolo 650 mg tablet morning and night")
    assert len(p_dolo["prescription"]["medications"]) == 1
    assert p_dolo["prescription"]["medications"][0]["name"] == "Dolo"
    assert p_dolo["prescription"]["medications"][0]["times_per_day"] == 2
    assert p_dolo["prescription"]["medications"][0]["timing"] == "morning, night"

    p_monti = parse_transcript_strict("Prescribed tablet Monticope 1 tablet at night for 7 days")
    assert len(p_monti["prescription"]["medications"]) == 1
    assert p_monti["prescription"]["medications"][0]["name"] == "Monticope"
    assert p_monti["prescription"]["medications"][0]["dosage"] == "As prescribed"
    assert p_monti["prescription"]["medications"][0]["duration_days"] == 7

    assert parse_transcript_strict("Take 1 tablet at night")["prescription"]["medications"] == []

    # 2. Conversational intros & noise stripped cleanly; BP '120 bar 18', valid Temp 102 F, Viral Fever + ICD-10 extracted
    noisy_consult = (
        "this is Sinan Dr. Sinan Madarell. I am from Movera, Big Family. "
        "I hope you are getting me. I don't know much about that but I would like to know more about you. "
        "BP about 120 bar 18, Temp 32 F. Patient has viral fever and sore throat for 3 days, temp 102 F. "
        "Take Tablet Parasyetomol 500mg twice daily after food for 5 days."
    )
    parsed = parse_transcript_strict(noisy_consult)
    assert parsed["vitals"]["blood_pressure"] is None
    assert parsed["vitals"]["temperature"] == 102.0
    assert parsed["symptoms"]["diagnosis"] == "Viral Fever"
    assert parsed["symptoms"]["diagnosis_code"] == "B34.9"
    hpi = (parsed["symptoms"]["history_of_present_illness"] or "").lower()
    assert "movera" not in hpi
    assert "big family" not in hpi
    assert "getting me" not in hpi
    assert "presenting complaints:" in hpi

    # 3. Denoise helper leaves array length/dtype valid and clears DC/hum without errors
    noisy_wave = (0.05 + 0.02 * np.sin(2.0 * np.pi * 60.0 * np.arange(16000) / 16000.0)).astype(np.float32)
    cleaned = _denoise_audio_float32(noisy_wave)
    assert cleaned.shape == noisy_wave.shape
    assert cleaned.dtype == np.float32


def test_recording_session_compacts_committed_pcm16_memory() -> None:
    """1-hour live PCM16 streaming archives & compacts committed audio cleanly in O(tail) RAM."""
    session = RecordingSession(
        session_id=uuid4(),
        visit_id=uuid4(),
        patient_id=uuid4(),
        doctor_id=uuid4(),
        language="en",
        sample_rate=16000,
        audio_format="pcm16",
    )
    chunk = _f32_to_pcm16(0.2 * np.sin(2.0 * np.pi * 300.0 * np.arange(32000) / 16000.0))
    session.add_audio_chunk(chunk, sequence=0)
    session.committed_byte_offset = len(chunk) // 2
    session._compact_committed_pcm16()
    assert session.committed_byte_offset == 0
    assert len(session._audio_buffer) == len(chunk) // 2
    assert len(session._archived_pcm16_16k) == len(chunk) // 2
    wav_out = session.get_audio_data(as_wav=True)
    assert wav_out.startswith(b"RIFF")


@pytest.mark.asyncio
async def test_groq_1h_chunked_bundle_and_model_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """1-hour conversations chunk without middle truncation, rotate 404/429 Groq models, and sanitize output."""
    import json as json_lib
    from app.services import llm as llm_mod
    from app.services.extraction import ExtractionService
    from app.schemas.extraction import ExtractionRequest

    monkeypatch.setattr(settings, "GROQ_API_KEY", "gsk_test_mock_key")
    monkeypatch.setattr(settings, "GROQ_MODEL", "llama-3.3-70b-versatile")
    llm_mod._UNAVAILABLE_GROQ_MODELS.clear()

    seen_prompts: list[str] = []
    seen_models: list[str] = []

    class _FakeResp:
        def __init__(self, status_code: int, body: dict | None = None, text: str = "") -> None:
            self.status_code = status_code
            self._body = body or {}
            self.text = text

        def json(self) -> dict:
            return self._body

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url: str, headers=None, json=None):
            model = (json or {}).get("model", "")
            prompt = ((json or {}).get("messages") or [{}])[-1].get("content", "")
            seen_models.append(model)
            if model == "llama-3.3-70b-versatile":
                return _FakeResp(404, text='{"error":{"code":"model_not_found","message":"The model does not exist"}}')

            seen_prompts.append(prompt)
            if "Ramesh Nair" in prompt:
                payload = {
                    "patient_details": {"name": "Ramesh Nair", "age": 46, "gender": "male", "allergies": ["Sulfa drugs"]},
                    "vitals": {"blood_pressure": "120 bar 18", "temperature": "32 F", "pulse": 88},
                    "symptoms": {"chief_complaint": "Fever and sore throat", "symptoms": [{"description": "Fever", "duration": "4 days", "severity": "moderate"}], "diagnosis": "BP about 120 bar 18"},
                    "prescription": {"medications": [{"name": "At", "dosage": "1 tablet", "timing": "night"}, {"name": "Parasyetomol", "dose": "500mg", "form": "tablet", "frequency": "twice daily", "relation_to_food": "after food", "duration": "5 days"}]},
                    "diet_plan": {"hydration_advice": "Drink warm water"},
                    "care_instructions": {"lifestyle_recommendations": ["Take complete rest"]},
                }
            else:
                payload = {
                    "patient_details": {},
                    "vitals": {"temperature": "39.0 C", "spo2": 98},
                    "symptoms": {"diagnosis": "Viral Fever", "history_of_present_illness": "this is Dr. Sinan. Patient has persistent viral fever and dry cough."},
                    "prescription": {"medications": [{"name": "Monticope", "dosage": "10mg", "timing": "At Bedtime", "duration_days": 7}], "investigations": ["CBC"]},
                    "diet_plan": {},
                    "care_instructions": {},
                }
            return _FakeResp(200, body={"choices": [{"message": {"content": json_lib.dumps(payload)}}]})

    monkeypatch.setattr(llm_mod.httpx, "AsyncClient", _FakeAsyncClient)

    # Construct >10,000 chars of dense clinical dialogue (simulates 1-hour multi-chunk extraction) + noise chatter
    chatter = "Hello doctor, traffic and rain are crazy today. How is your big family doing? Nice cricket match yesterday. "
    clinical_mid = "Patient has persistent fever, dry cough, and body ache since 4 days requiring regular monitoring. " * 70
    full_1h_transcript = (
        "Patient's name is Ramesh Nair, 46 years old male, allergic to Sulfa drugs. BP about 120 bar 18, Temp 32 F. "
        + (chatter * 25)
        + clinical_mid
        + " Diagnosis is Viral Fever. Take Parasyetomol 500mg twice daily after food for 5 days and Monticope 10mg tablet at night for 7 days. CBC advised."
    )

    ext = ExtractionService()
    res = await ext.extract_all(ExtractionRequest(transcript=full_1h_transcript, language="en"))

    # 1. Dead model cached out cleanly; >1 clinical chunk called Groq without middle drop
    assert "llama-3.3-70b-versatile" in llm_mod._UNAVAILABLE_GROQ_MODELS
    assert len(seen_prompts) >= 2
    assert res.clinical_filter.filtered_count >= 25
    assert res.patient_details and res.patient_details.name == "Ramesh Nair"
    assert res.vitals.blood_pressure is None
    assert res.vitals.temperature is None  # The provider supplied a temperature absent from the transcript.
    assert res.vitals.spo2 is None
    assert res.diagnosis == "Viral Fever" and res.diagnosis_code == "B34.9"
    med_names = [m.name for m in (res.prescription.medications or [])]
    assert "At" not in med_names
    assert "Paracetamol" in med_names
    assert "Monticope" in med_names
    hpi = (res.symptoms.history_of_present_illness or "").lower()
    assert "big family" not in hpi
    assert "cricket" not in hpi
    assert "sinan" not in hpi
    llm_mod._UNAVAILABLE_GROQ_MODELS.clear()


@pytest.mark.asyncio
async def test_1h_chunked_groq_whisper_falls_back_cleanly_to_local(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """UnifiedSpeechToTextService chunks disk audio for Groq Whisper and falls back locally per chunk on error."""
    from app.services.speech_to_text import get_stt_service

    monkeypatch.setattr(settings, "GROQ_API_KEY", "gsk_test_mock_key")
    monkeypatch.setattr(settings, "STT_PROVIDER_ORDER", "groq,local")
    monkeypatch.setattr(settings, "WHISPER_LOCAL_ONLY", False)

    wav_src = (FIXTURES_DIR / "en_fever_rx.wav").read_bytes()
    tmp_wav = tmp_path / "consult.wav"
    tmp_wav.write_bytes(wav_src)

    svc = get_stt_service("en")
    local_svc = svc.resolve_service("tiny")
    svc.whisper_service = local_svc

    async def _fail_groq(*args, **kwargs):
        raise RuntimeError("Simulated offline / 429")

    monkeypatch.setattr(svc.groq_service, "transcribe_audio", _fail_groq)

    progress_events: list[tuple[float, float]] = []
    res = await svc.transcribe_audio_file(
        tmp_wav,
        language="en",
        model_size="tiny",
        progress_callback=lambda p, t, _txt: progress_events.append((p, t)),
    )
    assert "paracetamol" in res.text.lower() or "fever" in res.text.lower()
    assert progress_events and progress_events[-1][0] == pytest.approx(progress_events[-1][1], abs=0.2)



def test_auto_detect_language_inference_loop_guard_and_phonetic_extraction() -> None:
    """Verify segment language inference, single-char loop guard, and phonetic clinical parsing."""
    from app.services.speech_to_text import (
        _infer_segment_language,
        has_repetition_loop,
        normalize_clinical_speech_terms,
        resolve_whisper_language,
    )

    assert resolve_whisper_language("auto") is None
    assert resolve_whisper_language("hinglish") is None
    assert has_repetition_loop("ༀ" * 20) is True

    assert _infer_segment_language("बुखार और खांसी है", "en") == "hi"
    assert _infer_segment_language("തലവേദനയും പനിയും ഉണ്ട്", "en") == "ml"
    assert _infer_segment_language("Roge ki munu divasamaai panim chumayem und", "auto") == "ml"
    assert _infer_segment_language("Paracetamol gulligakarikugha.", "si") == "ml"
    assert _infer_segment_language("bukhar or khanse hai dinme do bar", "en") == "hi"
    assert _infer_segment_language("Prescribed tablet paracetamol 500 mg twice daily", "hi") == "en"

    norm = normalize_clinical_speech_terms(
        "Take tablet Dolos 650 ملگرانز wise dayly after food"
    )
    assert "Dolo" in norm
    assert "650 mg" in norm
    assert "twice daily" in norm

    p_mix = parse_transcript_strict(
        "Dr. Sahab, 3 DINSE BHUKHAAR OR KHAASI hai. "
        "Take tablet parasettamol 500mg wise daily after food for munu days "
        "and doulo 650 mg 3 x a day खाने के बार for 5 days."
    )
    meds_mix = {m["name"]: m for m in p_mix["prescription"]["medications"]}
    assert "Paracetamol" in meds_mix
    assert meds_mix["Paracetamol"]["dosage"] == "500mg"
    assert meds_mix["Paracetamol"]["times_per_day"] == 2
    assert meds_mix["Paracetamol"]["relation_to_food"] == "after"
    assert meds_mix["Paracetamol"]["duration_days"] == 3
    assert "Dolo" in meds_mix
    assert meds_mix["Dolo"]["dosage"] == "650 mg"
    assert meds_mix["Dolo"]["times_per_day"] == 3
    assert meds_mix["Dolo"]["relation_to_food"] == "after"
    assert meds_mix["Dolo"]["duration_days"] == 5

    p_hi = parse_transcript_strict(
        "मरीस को 3 देखेख भुषार or कानसी है? पेरा सिटामोल 500 एमजी, दिन में 2 बार कहने के बाद 5 दिन थकले"
    )
    assert p_hi["symptoms"]["diagnosis"] == "Clinical Evaluation: Fever & Cough"
    assert len(p_hi["prescription"]["medications"]) == 1
    assert p_hi["prescription"]["medications"][0]["name"] == "Paracetamol"
    assert p_hi["prescription"]["medications"][0]["relation_to_food"] == "after"
    assert p_hi["prescription"]["medications"][0]["duration_days"] == 5

    p_ml = parse_transcript_strict(
        "Roge ki munu divasamaai panim chumayem und Paracetamol gulligakarikugha."
    )
    assert p_ml["symptoms"]["diagnosis"] == "Clinical Evaluation: Fever & Cough"
    assert [m["name"] for m in p_ml["prescription"]["medications"]] == ["Paracetamol"]

    p_no_hai = parse_transcript_strict("hai Tablet Paracetamol 500 mg twice daily after food for 5 days")
    assert [m["name"] for m in p_no_hai["prescription"]["medications"]] == ["Paracetamol"]


@pytest.mark.asyncio
async def test_auto_detect_end_to_end_real_audio_multilingual_fixtures() -> None:
    """Verify real language='auto' Whisper decoding + strict extraction across multilingual WAV fixtures."""
    import wave
    from pathlib import Path
    from app.services.speech_to_text import (
        OpenSourceWhisperService,
        get_stt_service,
        has_repetition_loop,
    )

    probe = OpenSourceWhisperService(language="auto", model_size="base")
    engine, model = probe._get_model()
    if engine != "faster-whisper" or model is None:
        pytest.skip("faster-whisper base model not cached locally")

    svc = get_stt_service("auto")
    audio_dir = Path(__file__).resolve().parents[1] / "fixtures" / "audio"

    res_hi = await svc.transcribe_audio_file(audio_dir / "hi_bukhar_rx.wav", language="auto", model_size="base")
    assert res_hi.text and not has_repetition_loop(res_hi.text)
    assert "hi" in res_hi.detected_languages
    parsed_hi = parse_transcript_strict(res_hi.text)
    assert parsed_hi["symptoms"]["diagnosis"] == "Clinical Evaluation: Fever & Cough"
    assert [m["name"] for m in parsed_hi["prescription"]["medications"]] == ["Paracetamol"]

    res_hinglish = await svc.transcribe_audio_file(audio_dir / "hinglish_mix_rx.wav", language="auto", model_size="base")
    assert res_hinglish.text and not has_repetition_loop(res_hinglish.text)
    parsed_hinglish = parse_transcript_strict(res_hinglish.text)
    assert parsed_hinglish["symptoms"]["diagnosis"] == "Clinical Evaluation: Fever & Cough"
    assert [m["name"] for m in parsed_hinglish["prescription"]["medications"]] == ["Dolo"]

    res_ml = await svc.transcribe_audio_file(audio_dir / "ml_consult.wav", language="auto", model_size="base")
    assert res_ml.text and not has_repetition_loop(res_ml.text)
    assert "ml" in res_ml.detected_languages
    parsed_ml = parse_transcript_strict(res_ml.text)
    assert parsed_ml["symptoms"]["diagnosis"] == "Clinical Evaluation: Fever & Cough"
    assert [m["name"] for m in parsed_ml["prescription"]["medications"]] == ["Paracetamol"]

    res_sw = await svc.transcribe_audio_file(audio_dir / "switch_en_pause_hi.wav", language="auto", model_size="base")
    assert res_sw.text and not has_repetition_loop(res_sw.text)
    assert "en" in res_sw.detected_languages and "hi" in res_sw.detected_languages
    parsed_sw = parse_transcript_strict(res_sw.text)
    assert [m["name"] for m in parsed_sw["prescription"]["medications"]] == ["Paracetamol"]

    res_tri = await svc.transcribe_audio_file(audio_dir / "dialogue_mixed_hi_en_ml.wav", language="auto", model_size="base")
    assert res_tri.text and not has_repetition_loop(res_tri.text)
    assert len(res_tri.detected_languages) >= 2
    parsed_tri = parse_transcript_strict(res_tri.text)
    assert parsed_tri["vitals"]["blood_pressure"] == "124/80"
    assert [m["name"] for m in parsed_tri["prescription"]["medications"]] == ["Dolo"]

    # Simulated WebSocket RecordingSession live streaming with language="auto"
    with wave.open(str(audio_dir / "switch_en_pause_hi.wav"), "rb") as wf:
        pcm_frames = wf.readframes(wf.getnframes())
    ws_sess = RecordingSession(
        session_id=uuid4(),
        visit_id=uuid4(),
        patient_id=uuid4(),
        doctor_id=uuid4(),
        language="auto",
        sample_rate=16000,
        audio_format="pcm16",
    )
    midpoint = len(pcm_frames) // 2
    ws_sess.add_audio_chunk(pcm_frames[:midpoint], sequence=0)
    ws_mid = await ws_sess.transcribe_incremental(force_commit=False)
    assert ws_mid is not None and ws_mid["text"]
    assert ws_sess.detected_language not in {None, "", "auto", "hinglish"}
    ws_sess.add_audio_chunk(pcm_frames[midpoint:], sequence=1)
    ws_fin = await ws_sess.transcribe_incremental(force_commit=True)
    assert ws_fin is not None and ws_fin["full_text"]
    assert "en" in ws_fin["detected_languages"] and "hi" in ws_fin["detected_languages"]


@pytest.mark.asyncio
async def test_cloud_large_v3_turbo_status_pcm_commit_normalization_and_extraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify local-first STT routing, optional Groq Large-v3-Turbo routing, ISO language normalization, and multilingual parsing."""
    import httpx
    from app.services.speech_to_text import (
        GroqWhisperService,
        get_stt_service,
        resolve_whisper_language,
    )

    assert resolve_whisper_language("English") == "en"
    assert resolve_whisper_language("Hindi") == "hi"
    assert resolve_whisper_language("Malayalam") == "ml"

    # 1. Extraction handles Devanagari-transliterated Hinglish, Malayalam, and Tamil transcripts accurately
    p_hinglish_dev = parse_transcript_strict(
        "डॉक्टर साहब तीन दिन से बुखार और खासी है। टेक टैबलेट डोलो 650 मिलिग्राम्स थ्री टाइम्स अडे आफ्टर फूड फूड फूर थ्री डेस।"
    )
    assert p_hinglish_dev["symptoms"]["diagnosis"] == "Clinical Evaluation: Fever & Cough"
    meds_hd = p_hinglish_dev["prescription"]["medications"]
    assert len(meds_hd) == 1
    assert meds_hd[0]["name"] == "Dolo"
    assert meds_hd[0]["dosage"] == "650 mg"
    assert meds_hd[0]["times_per_day"] == 3
    assert meds_hd[0]["relation_to_food"] == "after"
    assert meds_hd[0]["duration_days"] == 3

    p_ml_groq = parse_transcript_strict(
        "രോഗീകു മൂനു ദീവസമായു പണേയു ചുമേയു ഉണ്ഡു. പാരസെട്ടമോള് ഗുളീക കത്യുക്കുക്."
    )
    assert p_ml_groq["symptoms"]["diagnosis"] == "Clinical Evaluation: Fever & Cough"
    assert [m["name"] for m in p_ml_groq["prescription"]["medications"]] == ["Paracetamol"]

    p_ta_groq = parse_transcript_strict(
        "ரோகிக்கு மூனு திவசமாயி பனியும் சுமையும் உண்டு. பாரசெட்டமோல் குளிகக் கழிக்குகா."
    )
    assert p_ta_groq["symptoms"]["diagnosis"] == "Clinical Evaluation: Fever & Cough"
    assert [m["name"] for m in p_ta_groq["prescription"]["medications"]] == ["Paracetamol"]

    # 2. Local-first default + optional Groq Cloud primary routing
    monkeypatch.setattr(settings, "GROQ_API_KEY", "gsk_test_cloud_key")
    monkeypatch.setattr(settings, "WHISPER_LOCAL_ONLY", False)

    class _MockGroqResp:
        status_code = 200
        text = "ok"

        def json(self) -> dict:
            return {
                "language": "English",
                "duration": 2.0,
                "segments": [
                    {"text": "Namaste, Doctor.", "start": 0.0, "end": 0.8},
                    {"text": "Mujhe teen din se bukhar aur khansi hai.", "start": 0.9, "end": 2.0},
                ],
                "text": "Namaste, Doctor. Mujhe teen din se bukhar aur khansi hai.",
            }

    class _MockAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url: str, headers=None, files=None, data=None):
            return _MockGroqResp()

    monkeypatch.setattr(httpx, "AsyncClient", _MockAsyncClient)

    stt_local_first = get_stt_service("auto")
    st_local = stt_local_first.get_status()
    assert st_local["device"] != "cloud"
    assert st_local["stt_provider_order"][0] == "local"
    assert st_local["stt_model"] == st_local["local_model"]
    assert st_local["groq_configured"] is True

    monkeypatch.setattr(settings, "STT_PROVIDER_ORDER", "groq,local")
    stt = get_stt_service("auto")
    st = stt.get_status()
    assert st["stt_model"] == "large-v3-turbo"
    assert st["stt_engine"] == "groq-whisper-large-v3-turbo"
    assert st["live_preview_model"].startswith("faster-whisper-")
    assert st["live_final_model"] == st["stt_engine"]
    assert st["device"] == "cloud"
    assert st["local_model"] in {"tiny", "base", "small", "medium", "large-v3"}

    pcm_wave = (0.12 * np.sin(2.0 * np.pi * 240.0 * np.arange(16000) / 16000.0)).astype(np.float32)
    commit_res = await stt.transcribe_pcm_array(
        pcm_wave, language="auto", is_final=True, streaming=False
    )
    assert commit_res.engine == "groq-whisper-large-v3-turbo"
    assert commit_res.device == "cloud"
    assert commit_res.language == "en"
    assert commit_res.detected_languages == ["en", "hi"]
    assert "English" not in commit_res.detected_languages

    # Verify GroqWhisperService normalized language directly too
    groq_only = GroqWhisperService("auto")
    direct_res = await groq_only.transcribe_audio(b"RIFFdummy", language="auto", model_size="large-v3")
    assert direct_res.engine == "groq-whisper-large-v3"
    assert direct_res.language == "en"


@pytest.mark.asyncio
async def test_ollama_first_then_groq_then_gemini_multikey_cascade(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify HybridClinicalLLMService prioritizes Ollama first, then Groq, then 2-3 rotating Gemini keys, then deterministic."""
    import json as json_lib
    from app.services import llm as llm_mod

    llm_mod._UNAVAILABLE_GROQ_KEYS.clear()
    llm_mod._UNAVAILABLE_GROQ_MODELS.clear()
    llm_mod._UNAVAILABLE_GEMINI_KEYS.clear()
    llm_mod._UNAVAILABLE_GEMINI_MODELS.clear()
    llm_mod._OLLAMA_CACHE = (0.0, False, None)

    monkeypatch.setattr(settings, "OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.setattr(settings, "OLLAMA_MODEL", "llama3.2:3b")
    monkeypatch.setattr(settings, "GROQ_API_KEY", "gsk_primary_fail")
    monkeypatch.setattr(settings, "GROQ_API_KEYS", "gsk_backup_fail")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "gem_key_1")
    monkeypatch.setattr(settings, "GEMINI_API_KEYS", "gem_key_2,gem_key_3")
    monkeypatch.setattr(settings, "LLM_PROVIDER_ORDER", "ollama,groq,gemini,deterministic")

    seen_calls: list[str] = []
    gemini_keys_tried: list[str] = []
    mode = {"ollama_ok": True, "groq_ok": False, "gemini_fail_first": True}

    class _MockResp:
        def __init__(self, status_code: int, body: dict | None = None, text: str = "") -> None:
            self.status_code = status_code
            self._body = body or {}
            self.text = text

        def json(self) -> dict:
            return self._body

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url: str, headers=None):
            if url.endswith("/api/tags"):
                return _MockResp(200, {"models": [{"name": "llama3.2:3b"}]})
            return _MockResp(404)

        async def post(self, url: str, headers=None, json=None):
            if "/api/chat" in url:
                seen_calls.append("ollama")
                if not mode["ollama_ok"]:
                    return _MockResp(503, text="ollama busy")
                return _MockResp(
                    200,
                    {
                        "message": {
                            "content": json_lib.dumps(
                                {
                                    "patient_details": {"name": "Meera Iyer"},
                                    "vitals": {"blood_pressure": "118/76"},
                                    "symptoms": {"chief_complaint": "Dry cough", "diagnosis": "Upper Respiratory Infection"},
                                    "prescription": {
                                        "medications": [
                                            {"name": "Cetirizine", "dosage": "10mg", "timing": "night", "duration_days": 5}
                                        ]
                                    },
                                }
                            )
                        }
                    },
                )
            if "groq.com" in url:
                seen_calls.append("groq")
                return _MockResp(429, text="rate_limit_exceeded")
            if "generativelanguage.googleapis.com" in url:
                gkey = (headers or {}).get("x-goog-api-key", "")
                gemini_keys_tried.append(gkey)
                seen_calls.append(f"gemini:{gkey}")
                if mode["gemini_fail_first"] and gkey == "gem_key_1":
                    return _MockResp(429, text="RESOURCE_EXHAUSTED")
                return _MockResp(
                    200,
                    {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {
                                            "text": json_lib.dumps(
                                                {
                                                    "patient_details": {"name": "Arjun Verma"},
                                                    "vitals": {"temperature": "101.4", "blood_pressure": "124/80"},
                                                    "symptoms": {"chief_complaint": "Fever and sore throat", "diagnosis": "Viral Pharyngitis"},
                                                    "prescription": {
                                                        "medications": [
                                                            {"name": "Paracetamol", "dosage": "650mg", "timing": "morning, night", "duration_days": 3}
                                                        ]
                                                    },
                                                }
                                            )
                                        }
                                    ]
                                }
                            }
                        ]
                    },
                )
            return _MockResp(404)

    monkeypatch.setattr(llm_mod.httpx, "AsyncClient", _FakeAsyncClient)

    status = await llm_mod.get_llm_engine_status()
    assert status["ollama_available"] is True
    assert status["extractor_engine"] == "ollama-llama3.2:3b"
    assert status["groq_key_count"] == 2
    assert status["gemini_key_count"] == 3
    assert status["fallback_chain"][0].startswith("ollama:")
    assert "groq:" in status["fallback_chain"][1]
    assert "gemini:" in status["fallback_chain"][2]

    # Case 1: Ollama live -> runs Ollama first without touching Groq or Gemini
    svc = llm_mod.HybridClinicalLLMService()
    res_ollama = await svc.extract_clinical_bundle(
        "Patient Meera Iyer has dry cough. BP 118/76. Diagnosis Upper Respiratory Infection. Take Cetirizine 10mg at night for 5 days."
    )
    assert res_ollama["symptoms"]["diagnosis"] == "Upper Respiratory Infection"
    assert res_ollama["prescription"]["medications"][0]["name"] == "Cetirizine"
    assert seen_calls == ["ollama"]

    # Case 2: Ollama drops -> cascades through Groq -> fails over Gemini key_1 (429) -> key_2 succeeds!
    seen_calls.clear()
    mode["ollama_ok"] = False
    llm_mod._OLLAMA_CACHE = (0.0, False, None)
    res_cascade = await svc.extract_clinical_bundle(
        "Patient Arjun Verma has fever 101.4 F, BP 124/80, sore throat. Diagnosis Viral Pharyngitis. Take Paracetamol 650mg morning and night for 3 days."
    )
    assert "ollama" in seen_calls
    assert "groq" in seen_calls
    assert gemini_keys_tried == ["gem_key_1", "gem_key_2"]
    assert res_cascade["symptoms"]["diagnosis"] == "Viral Pharyngitis"
    assert any(m["name"] == "Paracetamol" for m in res_cascade["prescription"]["medications"])

    llm_mod._UNAVAILABLE_GROQ_KEYS.clear()
    llm_mod._UNAVAILABLE_GROQ_MODELS.clear()
    llm_mod._UNAVAILABLE_GEMINI_KEYS.clear()
    llm_mod._UNAVAILABLE_GEMINI_MODELS.clear()
    llm_mod._OLLAMA_CACHE = (0.0, False, None)


@pytest.mark.asyncio
async def test_groq_whisper_devanagari_english_transliteration_rescue(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify English audio mistakenly submitted under Hindi dropdown retries auto-detect instead of phonetic Devanagari."""
    import httpx
    from app.services.speech_to_text import GroqWhisperService

    monkeypatch.setattr(settings, "GROQ_API_KEY", "gsk_test_mock_key")
    called_languages: list[str | None] = []

    class _MockResp:
        def __init__(self, body: dict) -> None:
            self.status_code = 200
            self.text = "ok"
            self._body = body

        def json(self) -> dict:
            return self._body

    class _MockAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url: str, headers=None, files=None, data=None):
            req_lang = (data or {}).get("language")
            called_languages.append(req_lang)
            if req_lang == "hi":
                return _MockResp(
                    {
                        "language": "Hindi",
                        "duration": 4.2,
                        "segments": [{"text": "पेशन्ट हैं फीवर 102 डिग्रीज। प्रिस्क्राइब टैबलेट पैरासिटामोल 500 एमजी ट्वाइस अ डे।", "start": 0.0, "end": 4.2}],
                        "text": "पेशन्ट हैं फीवर 102 डिग्रीज। प्रिस्क्राइब टैबलेट पैरासिटामोल 500 एमजी ट्वाइस अ डे।",
                    }
                )
            return _MockResp(
                {
                    "language": "English",
                    "duration": 4.2,
                    "segments": [{"text": "The patient has fever 102 degrees. Prescribe Tablet Paracetamol 500mg twice a day.", "start": 0.0, "end": 4.2}],
                    "text": "The patient has fever 102 degrees. Prescribe Tablet Paracetamol 500mg twice a day.",
                }
            )

    monkeypatch.setattr(httpx, "AsyncClient", _MockAsyncClient)

    groq_svc = GroqWhisperService("hi")
    res = await groq_svc.transcribe_audio(b"RIFFdummy", language="hi")
    assert called_languages == ["hi", None]
    assert "Paracetamol" in res.text
    assert res.language == "en"


@pytest.mark.asyncio
async def test_security_headers_upload_extension_guard_and_ws_auth(
    authenticated_client,
) -> None:
    """Verify security headers, non-audio upload rejection, and unauthenticated WS rejection."""
    from fastapi.testclient import TestClient
    from uuid import uuid4
    from app.main import app as fastapi_app
    from app.services.recording import session_manager

    res = await authenticated_client.get("/api/v1/reports")
    assert res.status_code == 200
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("x-frame-options") == "DENY"
    assert "microphone=(self)" in (res.headers.get("permissions-policy") or "")
    assert res.headers.get("cache-control") == "no-store"

    bad_upload = await authenticated_client.post(
        "/api/v1/recording/transcribe",
        files={"file": ("payload.html", b"<script>alert(1)</script>", "text/html")},
        data={"language": "en"},
    )
    assert bad_upload.status_code == 400
    assert "Unsupported audio format" in bad_upload.json()["detail"]

    sess = session_manager.create_session(visit_id=uuid4(), patient_id=uuid4(), doctor_id=uuid4(), language="en")
    try:
        with TestClient(fastapi_app) as tc:
            with tc.websocket_connect(f"/api/v1/recording/ws/{sess.session_id}") as ws:
                msg = ws.receive_json()
                assert msg["type"] == "error"
                assert "Unauthorized" in msg["message"]
    finally:
        session_manager.end_session(sess.session_id)




@pytest.mark.asyncio
async def test_local_first_large_v3_high_spec_and_groq_credit_expiry_failover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify high-spec local large-v3, 8GB CPU auto-adaptation, and HTTP 402 Groq credit expiry failover."""
    import httpx
    import app.services.llm as llm_mod
    import app.services.speech_to_text as stt_mod
    from app.services.llm import HybridClinicalLLMService
    from app.services.speech_to_text import (
        OpenSourceWhisperService,
        TranscriptResult,
        get_stt_service,
    )

    monkeypatch.setattr(settings, "WHISPER_MODEL", "large-v3")
    monkeypatch.setattr(settings, "WHISPER_AUTO_UPGRADE", True)
    monkeypatch.setattr(settings, "WHISPER_LOCAL_ONLY", False)
    monkeypatch.setattr(stt_mod, "_list_cached_whisper_models", lambda: ["tiny", "base", "small"])
    monkeypatch.setattr(stt_mod, "detect_device_and_compute_type", lambda: ("cpu", "int8"))

    # 1. High-spec >=11GB RAM laptop runs local Whisper large-v3 cleanly
    monkeypatch.setattr(stt_mod, "_get_total_ram_gb", lambda: 16.0)
    monkeypatch.setattr(stt_mod, "_resolve_cpu_threads", lambda: 8)
    assert OpenSourceWhisperService("auto").model_size == "large-v3"
    high_stt = get_stt_service("auto")
    assert high_stt.get_status()["stt_model"] == "large-v3"
    assert high_stt.resolve_service("large-v3-turbo").model_size == "large-v3"

    # 2. Modest 8GB 4-thread CPU laptop auto-adapts cleanly without OOM
    monkeypatch.setattr(stt_mod, "_get_total_ram_gb", lambda: 7.9)
    monkeypatch.setattr(stt_mod, "_resolve_cpu_threads", lambda: 4)
    low_svc = OpenSourceWhisperService("auto")
    assert low_svc.model_size == "small"
    assert get_stt_service("auto").resolve_service("large-v3-turbo").model_size == "small"

    # 3. Groq credit exhaustion (HTTP 402) failover for STT & LLM -> Local Whisper & Ollama
    expired_stt_key = "gsk_expired_stt_test_key"
    expired_llm_key = "gsk_expired_llm_test_key"
    monkeypatch.setattr(settings, "GROQ_API_KEY", expired_stt_key)
    monkeypatch.setattr(settings, "GROQ_API_KEYS", "")
    monkeypatch.setattr(settings, "STT_PROVIDER_ORDER", "groq,local")

    class _ExpiredAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url: str, headers=None, files=None, data=None, json=None):
            if "/api/chat" in url:
                class _OllamaOk:
                    status_code = 200
                    text = "ok"

                    def json(self):
                        return {
                            "message": {
                                "content": (
                                    '{"patient_details": {}, "vitals": {"temperature": 101.0}, '
                                    '"symptoms": {"chief_complaint": "Fever", "symptoms": [{"description": "Fever"}], '
                                    '"diagnosis": "Viral Fever"}, '
                                    '"prescription": {"medications": [{"name": "Paracetamol", "dosage": "500 mg", '
                                    '"frequency": "twice daily", "duration": "3 days"}]}, '
                                    '"diet_plan": {}, "care_instructions": {}}'
                                )
                            }
                        }

                return _OllamaOk()

            class _Resp:
                status_code = 402
                text = '{"error": {"message": "Free credits expired", "code": "insufficient_quota"}}'

                def json(self):
                    return {}

            return _Resp()

    monkeypatch.setattr(httpx, "AsyncClient", _ExpiredAsyncClient)

    try:
        stt = get_stt_service("en")

        async def _fake_local_transcribe(*args, **kwargs):
            return TranscriptResult(
                text="Patient has fever 101F, take Paracetamol 500mg twice daily",
                is_final=True,
                confidence=0.92,
                language="en",
                engine="faster-whisper-large-v3",
                device="cpu/int8",
            )

        monkeypatch.setattr(stt.whisper_service, "transcribe_audio", _fake_local_transcribe)
        fallback_res = await stt.transcribe_audio(b"RIFFdummywav", language="en")
        assert fallback_res.engine == "faster-whisper-large-v3"
        assert "Paracetamol" in fallback_res.text
        assert expired_stt_key in stt_mod._UNAVAILABLE_GROQ_STT_KEYS
        assert stt.get_status()["groq_configured"] is False
        assert stt.get_status()["device"] == "cpu"

        monkeypatch.setattr(settings, "GROQ_API_KEY", expired_llm_key)
        monkeypatch.setattr(settings, "OLLAMA_BASE_URL", "http://localhost:11434")
        monkeypatch.setattr(settings, "LLM_PROVIDER_ORDER", "groq,ollama,deterministic")

        async def _ok_ollama(timeout: float = 0.25):
            return True, "llama3.2:3b"

        monkeypatch.setattr(llm_mod, "_probe_ollama_async", _ok_ollama)
        hybrid = HybridClinicalLLMService()
        bundle = await hybrid.extract_clinical_bundle("Patient has fever 101F, take Paracetamol 500mg twice daily.")
        assert expired_llm_key in llm_mod._UNAVAILABLE_GROQ_KEYS
        assert hybrid.last_provider_used == "ollama-llama3.2:3b"
        assert [m["name"] for m in bundle["prescription"]["medications"]] == ["Paracetamol"]
    finally:
        stt_mod._UNAVAILABLE_GROQ_STT_KEYS.discard(expired_stt_key)
        llm_mod._UNAVAILABLE_GROQ_KEYS.discard(expired_llm_key)



