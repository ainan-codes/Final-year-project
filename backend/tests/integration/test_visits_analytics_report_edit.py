"""Integration tests covering visits, strict extraction, report editing, binary PDF, verification, and analytics."""

import io
import math
import struct
import wave

import pytest
from httpx import AsyncClient


def _make_sine_wav(duration_sec: float = 0.6, sample_rate: int = 16000) -> bytes:
    """Create a minimal valid PCM16 WAV buffer for endpoint upload testing."""
    num_samples = int(duration_sec * sample_rate)
    samples = [
        int(6000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
        for i in range(num_samples)
    ]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<" + "h" * len(samples), *samples))
    return buf.getvalue()


@pytest.mark.asyncio
class TestClinicianAndVisitsAndReportsEndToEnd:
    """End-to-end backend workflows covering offline capabilities & clinical safety."""

    async def test_profile_update_visits_strict_extraction_report_edit_and_analytics(
        self,
        authenticated_client: AsyncClient,
        client: AsyncClient,
    ):
        # 1. Clinician profile update persists cleanly
        patch_me = await authenticated_client.patch(
            "/api/v1/auth/me",
            json={
                "hospital_name": "Sunrise Care Clinic",
                "qualification": "MBBS, MD",
            },
        )
        assert patch_me.status_code == 200
        assert patch_me.json()["hospital_name"] == "Sunrise Care Clinic"

        # 2. Recording engine status reports honest offline telemetry
        eng = await client.get("/api/v1/recording/engine-status")
        assert eng.status_code == 200
        eng_data = eng.json()
        assert eng_data["strict_no_suggestions"] is True
        assert "stt_model" in eng_data

        # 3. Create patient + visit
        p_resp = await authenticated_client.post(
            "/api/v1/patients",
            json={
                "first_name": "Aarav",
                "last_name": "Mehta",
                "phone_primary": "+919876540001",
                "gender": "male",
            },
        )
        assert p_resp.status_code == 201
        patient_id = p_resp.json()["id"]

        v_resp = await authenticated_client.post(
            "/api/v1/visits",
            json={
                "patient_id": patient_id,
                "chief_complaint": "Fever and dry cough for 3 days",
            },
        )
        assert v_resp.status_code == 201
        visit_id = v_resp.json()["id"]

        # 4. Strict extraction WITHOUT any prescribed medicines MUST NOT invent tablets
        no_meds_ext = await authenticated_client.post(
            f"/api/v1/extraction/visit/{visit_id}/extract",
            json={
                "transcript": "Patient reports fever and headache since two days. BP is 120/80. Drink plenty of water and rest.",
                "language": "en",
            },
        )
        assert no_meds_ext.status_code == 200
        no_meds_data = no_meds_ext.json()["extraction"]
        assert (no_meds_data["prescription"]["medications"] or []) == []
        assert no_meds_data["vitals"]["blood_pressure"] == "120/80"

        # 5. Strict extraction WITH explicitly stated doctor tablets, doses, X times/day
        with_meds_ext = await authenticated_client.post(
            f"/api/v1/extraction/visit/{visit_id}/extract",
            json={
                "transcript": (
                    "Patient has acute viral fever and throat pain for 3 days. BP 130/84, Pulse 88. "
                    "Diagnosis is Acute Viral Pharyngitis. "
                    "Take Tablet Paracetamol 500mg three times a day after food for 5 days. "
                    "Take Capsule Pantoprazole 40mg once daily empty stomach for 5 days. "
                    "Order Complete Blood Count."
                ),
                "language": "en",
            },
        )
        assert with_meds_ext.status_code == 200
        ext = with_meds_ext.json()["extraction"]
        meds = ext["prescription"]["medications"]
        names = [m["name"].lower() for m in meds]
        assert any("paracetamol" in n for n in names)
        assert any("pantoprazole" in n for n in names)
        assert ext["prescription"]["medications"][0]["times_per_day"] == 3
        assert "Complete Blood Count (CBC)" in (ext["prescription"]["investigations"] or [])

        # 6. Generate report, list reports, verify online, download real binary %PDF
        gen = await authenticated_client.post(
            "/api/v1/reports/generate",
            json={"visit_id": visit_id, "report_type": "full"},
        )
        assert gen.status_code == 201
        report_id = gen.json()["report_id"]
        report_number = gen.json()["report_number"]

        listed = await authenticated_client.get("/api/v1/reports")
        assert listed.status_code == 200
        assert listed.json()["total"] >= 1
        assert listed.json()["results"][0]["patient_name"] == "Aarav Mehta"

        pdf_resp = await authenticated_client.get(f"/api/v1/reports/{report_id}/download")
        assert pdf_resp.status_code == 200
        assert pdf_resp.headers["content-type"] == "application/pdf"
        assert pdf_resp.content.startswith(b"%PDF")

        # 7. Edit report post-consultation: add custom tablet (4 times a day) + Hindi instructions
        patched = await authenticated_client.patch(
            f"/api/v1/reports/{report_id}",
            json={
                "diagnosis": "Viral URTI",
                "icd_code": "J06.9",
                "vitals": "BP 130/84, Pulse 88, Temp 100.4 F",
                "medications": [
                    {
                        "name": "Paracetamol",
                        "type": "tablet",
                        "dosage": "650mg",
                        "frequency": "4 times a day",
                        "times_per_day": 4,
                        "timing": "6hrly",
                        "relation_to_food": "after",
                        "duration_days": 5,
                        "instructions_hindi": "खाना खाने के बाद दिन में 4 बार",
                    }
                ],
                "investigations": ["CBC", "CRP"],
                "status": "signed",
            },
        )
        assert patched.status_code == 200
        p_data = patched.json()
        assert p_data["diagnosis"] == "Viral URTI"
        assert p_data["status"] == "signed"
        assert len(p_data["medications"]) == 1
        assert p_data["medications"][0]["times_per_day"] == 4

        html_prev = await authenticated_client.get(f"/api/v1/reports/{report_id}/preview")
        assert html_prev.status_code == 200
        assert "650mg" in html_prev.text
        assert "4x/day" in html_prev.text

        # 8. Public verification endpoint works for valid and rejects fake report_number
        ok_verify = await client.get(f"/api/v1/reports/verify/{report_number}")
        assert ok_verify.status_code == 200
        assert ok_verify.json()["valid"] is True
        assert ok_verify.json()["hospital_name"] == "Sunrise Care Clinic"

        bad_verify = await client.get("/api/v1/reports/verify/RPT-2099-99999")
        assert bad_verify.status_code == 404

        # 9. Transcribe audio file endpoint accepts real WAV cleanly
        wav_bytes = _make_sine_wav()
        trans_resp = await authenticated_client.post(
            "/api/v1/recording/transcribe",
            files={"file": ("sample.wav", wav_bytes, "audio/wav")},
            data={"language": "en"},
        )
        assert trans_resp.status_code == 200
        assert "transcript" in trans_resp.json()

        # 10. Real DB analytics summary reflects created records
        ana = await authenticated_client.get("/api/v1/analytics/summary?range=30d")
        assert ana.status_code == 200
        ana_data = ana.json()
        assert ana_data["total_patients"] >= 1
        assert ana_data["total_visits"] >= 1
        assert ana_data["total_reports"] >= 1
        assert ana_data["signed_reports"] >= 1
