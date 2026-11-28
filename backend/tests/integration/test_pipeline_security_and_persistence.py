"""Integration tests verifying clinician isolation, archival scoping, transcript merging, Rx persistence, and clinical letterhead output."""

from uuid import uuid4

import pytest
from httpx import AsyncClient
from starlette.testclient import TestClient

from app.main import app
from app.services.recording import session_manager


async def _register_second_doctor_headers(client: AsyncClient, suffix: str) -> dict[str, str]:
    email = f"doctor_{suffix}@example.com"
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "OtherDocPass123!",
            "name": "Other Clinician",
            "hospital_name": "Other Care Clinic",
        },
    )
    assert reg.status_code == 201, reg.text
    login = await client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": "OtherDocPass123!"},
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest.mark.asyncio
class TestPipelineSecurityAndPersistence:
    """Verify closed authorization, archival, Rx persistence, and reporting loopholes."""

    async def test_cross_doctor_authorization_isolation_and_analytics_scoping(
        self,
        authenticated_client: AsyncClient,
        client: AsyncClient,
    ):
        # 1. Doctor A sets up patient, visit, active & stopped recording, and report
        p_resp = await authenticated_client.post(
            "/api/v1/patients",
            json={
                "first_name": "Kavita",
                "last_name": "Deshmukh",
                "phone_primary": "+919876548801",
                "gender": "female",
                "allergies": ["Penicillin"],
                "chronic_conditions": ["Hypertension"],
            },
        )
        assert p_resp.status_code == 201
        patient_id = p_resp.json()["id"]

        v_resp = await authenticated_client.post(
            "/api/v1/visits",
            json={
                "patient_id": patient_id,
                "chief_complaint": "Elevated blood pressure and dry cough",
            },
        )
        assert v_resp.status_code == 201
        visit_id = v_resp.json()["id"]

        ext = await authenticated_client.post(
            f"/api/v1/extraction/visit/{visit_id}/extract",
            json={
                "transcript": (
                    "Patient reports dry cough for 4 days. BP 146/92. "
                    "Diagnosis is Essential Hypertension with Dry Cough. "
                    "Take Tablet Amlodipine 5mg once daily morning after food for 30 days."
                ),
                "language": "en",
            },
        )
        assert ext.status_code == 200

        start_rec = await authenticated_client.post(
            "/api/v1/recording/start",
            json={"patient_id": patient_id, "visit_id": visit_id, "language": "en"},
        )
        assert start_rec.status_code == 201
        session_id = start_rec.json()["session_id"]

        # Register Doctor B in same DB session
        doc_b_headers = await _register_second_doctor_headers(client, uuid4().hex[:8])

        # Doctor B CANNOT stop Doctor A's active recording session
        bad_stop = await client.post(
            f"/api/v1/recording/{session_id}/stop",
            json={"save_audio": True},
            headers=doc_b_headers,
        )
        assert bad_stop.status_code == 403

        # Doctor A stops session cleanly with merged transcript_override
        good_stop = await authenticated_client.post(
            f"/api/v1/recording/{session_id}/stop",
            json={
                "save_audio": True,
                "transcript_override": "Live speech line A\nUploaded WAV line B\nResumed speech line C",
            },
        )
        assert good_stop.status_code == 200
        recording_id = good_stop.json()["recording_id"]
        assert "Uploaded WAV line B" in good_stop.json()["transcript"]

        gen = await authenticated_client.post(
            "/api/v1/reports/generate",
            json={"visit_id": visit_id, "report_type": "full"},
        )
        assert gen.status_code == 201
        report_id = gen.json()["report_id"]

        # 2. Doctor B is blocked (403) across ALL visit, extraction, recording, and report endpoints
        forbidden_calls = [
            client.get(f"/api/v1/visits/{visit_id}", headers=doc_b_headers),
            client.patch(
                f"/api/v1/visits/{visit_id}",
                json={"diagnosis": "Hijacked"},
                headers=doc_b_headers,
            ),
            client.post(
                "/api/v1/extraction/full",
                json={"transcript": "Patient has fever for 2 days.", "language": "en", "visit_id": visit_id},
                headers=doc_b_headers,
            ),
            client.post(
                f"/api/v1/extraction/visit/{visit_id}/extract",
                json={"transcript": "Patient has fever for 2 days.", "language": "en"},
                headers=doc_b_headers,
            ),
            client.get(f"/api/v1/recording/visit/{visit_id}", headers=doc_b_headers),
            client.get(f"/api/v1/recording/{recording_id}", headers=doc_b_headers),
            client.patch(
                f"/api/v1/recording/{recording_id}",
                json={"transcript": "Tampered"},
                headers=doc_b_headers,
            ),
            client.get(f"/api/v1/recording/{recording_id}/audio-url", headers=doc_b_headers),
            client.delete(f"/api/v1/recording/{recording_id}", headers=doc_b_headers),
            client.get(f"/api/v1/reports/{report_id}", headers=doc_b_headers),
            client.patch(
                f"/api/v1/reports/{report_id}",
                json={"diagnosis": "Tampered"},
                headers=doc_b_headers,
            ),
            client.get(f"/api/v1/reports/{report_id}/download", headers=doc_b_headers),
            client.get(f"/api/v1/reports/{report_id}/preview", headers=doc_b_headers),
            client.delete(f"/api/v1/reports/{report_id}", headers=doc_b_headers),
            client.post(
                f"/api/v1/reports/visit/{visit_id}/generate-all",
                headers=doc_b_headers,
            ),
        ]
        for coro in forbidden_calls:
            resp = await coro
            assert resp.status_code == 403, f"Expected 403, got {resp.status_code}: {resp.text}"

        # Doctor B's list and analytics endpoints exclude Doctor A's records
        b_visits = await client.get("/api/v1/visits", headers=doc_b_headers)
        assert b_visits.status_code == 200
        assert b_visits.json()["total"] == 0

        b_reports = await client.get("/api/v1/reports", headers=doc_b_headers)
        assert b_reports.status_code == 200
        assert b_reports.json()["total"] == 0

        b_ana = await client.get("/api/v1/analytics/summary?range=30d", headers=doc_b_headers)
        assert b_ana.status_code == 200
        assert b_ana.json()["total_visits"] == 0
        assert b_ana.json()["total_reports"] == 0
        assert b_ana.json()["signed_reports"] == 0

    async def test_archival_scoping_rx_field_clearing_and_clinical_pine_seal(
        self,
        authenticated_client: AsyncClient,
        client: AsyncClient,
    ):
        # 1. Create two patients; archive second patient
        p1 = await authenticated_client.post(
            "/api/v1/patients",
            json={"first_name": "Rohan", "last_name": "Verma", "phone_primary": "+919876548802"},
        )
        p2 = await authenticated_client.post(
            "/api/v1/patients",
            json={
                "first_name": "ArchivedTest",
                "last_name": "Patient",
                "phone_primary": "+919876548803",
            },
        )
        assert p1.status_code == 201 and p2.status_code == 201
        p1_id = p1.json()["id"]
        p2_id = p2.json()["id"]

        arch = await authenticated_client.delete(f"/api/v1/patients/{p2_id}")
        assert arch.status_code in (200, 204)

        active_list = await authenticated_client.get("/api/v1/patients")
        assert active_list.status_code == 200
        assert active_list.json()["total"] == 1
        assert active_list.json()["results"][0]["id"] == p1_id

        search_archived = await authenticated_client.get("/api/v1/patients/search?q=ArchivedTest")
        assert search_archived.status_code == 200
        assert len(search_archived.json()["results"]) == 0

        archived_list = await authenticated_client.get("/api/v1/patients?status=archived")
        assert archived_list.status_code == 200
        assert archived_list.json()["total"] == 1
        assert archived_list.json()["results"][0]["id"] == p2_id

        # 2. Visit -> Extract -> Report generation -> check unsigned vs signed analytics count
        v = await authenticated_client.post(
            "/api/v1/visits",
            json={"patient_id": p1_id, "chief_complaint": "Mild fever"},
        )
        visit_id = v.json()["id"]
        await authenticated_client.post(
            f"/api/v1/extraction/visit/{visit_id}/extract",
            json={
                "transcript": "Patient has mild fever and body ache. Diagnosis Viral Fever. Take Tablet Dolo 650mg twice daily after food for 3 days.",
                "language": "en",
            },
        )
        gen = await authenticated_client.post(
            "/api/v1/reports/generate",
            json={"visit_id": visit_id, "report_type": "full"},
        )
        report_id = gen.json()["report_id"]
        report_number = gen.json()["report_number"]

        ana_unsigned = await authenticated_client.get("/api/v1/analytics/summary?range=30d")
        assert ana_unsigned.status_code == 200
        assert ana_unsigned.json()["total_patients"] == 1
        assert ana_unsigned.json()["total_reports"] == 1
        assert ana_unsigned.json()["signed_reports"] == 0

        verify_unsigned = await client.get(f"/api/v1/reports/verify/{report_number}")
        assert verify_unsigned.status_code == 200
        assert verify_unsigned.json()["signed"] is False

        # 3. Patch report with extended medication fields AND explicit empty string to clear fields
        patched = await authenticated_client.patch(
            f"/api/v1/reports/{report_id}",
            json={
                "diagnosis": "Viral Pyrexia",
                "clinical_notes": "",
                "dietary_advice": "",
                "care_instructions": "",
                "medications": [
                    {
                        "name": "Dolo 650",
                        "generic": "Paracetamol",
                        "hindi_name": "पैरासिटामोल",
                        "type": "tablet",
                        "dosage": "650mg",
                        "route": "Oral",
                        "frequency": "Twice daily",
                        "times_per_day": 2,
                        "timing": "BD",
                        "duration": "3 days",
                        "duration_days": 3,
                        "instructions_hindi": "खाना खाने के बाद दिन में 2 बार",
                    }
                ],
                "status": "signed",
            },
        )
        assert patched.status_code == 200
        pdata = patched.json()
        assert pdata["clinical_notes"] is None
        assert pdata["dietary_advice"] is None
        assert pdata["care_instructions"] is None
        med = pdata["medications"][0]
        assert med["generic"] == "Paracetamol"
        assert med["hindi_name"] == "पैरासिटामोल"
        assert med["route"] == "Oral"
        assert med["duration"] == "3 days"

        # 4. Signed analytics count increments strictly after signing, preview renders Clinical Pine & seal
        ana_signed = await authenticated_client.get("/api/v1/analytics/summary?range=30d")
        assert ana_signed.json()["signed_reports"] == 1

        verify_signed = await client.get(f"/api/v1/reports/verify/{report_number}")
        assert verify_signed.status_code == 200
        assert verify_signed.json()["signed"] is True

        preview = await authenticated_client.get(f"/api/v1/reports/{report_id}/preview")
        assert preview.status_code == 200
        assert "#1c4e41" in preview.text.lower()
        assert "#2563eb" not in preview.text.lower()
        assert "Digitally Signed" in preview.text
        assert "Signed &amp; Locked" in preview.text
        assert "&amp;amp;" not in preview.text
        assert "rx-table-wrap" in preview.text
        assert "Paracetamol" in preview.text

        # Check PDF handles XML-sensitive characters & multilingual Hindi text cleanly
        special_patch = await authenticated_client.patch(
            f"/api/v1/reports/{report_id}",
            json={
                "clinical_notes": "Temp < 101F & resting pulse regular",
                "status": "signed",
            },
        )
        assert special_patch.status_code == 200
        pdf_dl = await authenticated_client.get(f"/api/v1/reports/{report_id}/download")
        assert pdf_dl.status_code == 200
        assert pdf_dl.content.startswith(b"%PDF-")

        # 5. Hydrated visit payload includes patient history, recording metadata, and report links
        v_get = await authenticated_client.get(f"/api/v1/visits/{visit_id}")
        assert v_get.status_code == 200
        v_data = v_get.json()
        assert v_data["latest_report_number"] == report_number
        assert "reports" in v_data and len(v_data["reports"]) == 1
        assert "allergies" in v_data["patient"]

        # 6. Logout endpoint requires auth and succeeds cleanly
        unauth_logout = await client.post("/api/v1/auth/logout")
        assert unauth_logout.status_code == 401
        ok_logout = await authenticated_client.post("/api/v1/auth/logout")
        assert ok_logout.status_code == 200


def test_websocket_rejects_invalid_token_for_active_session():
    session = session_manager.create_session(
        visit_id=uuid4(),
        patient_id=uuid4(),
        doctor_id=uuid4(),
        language="en",
    )
    try:
        with TestClient(app) as tc:
            with tc.websocket_connect(
                f"/api/v1/recording/ws/{session.session_id}?token=invalid.jwt.token"
            ) as ws:
                err = ws.receive_json()
                assert err["type"] == "error"
                assert "Unauthorized" in err["message"]
    finally:
        session_manager.end_session(session.session_id)
