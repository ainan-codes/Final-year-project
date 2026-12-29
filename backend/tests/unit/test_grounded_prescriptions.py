"""Synthetic regression set for current medication orders and rendering."""
from unittest.mock import AsyncMock

import pytest

from app.schemas.report import DietPlanInfo, DoctorInfo, HospitalInfo, PatientInfo, PrescriptionInfo, ReportTemplateContext
from app.services.llm import filter_clinical_transcript, parse_transcript_strict, _merge_and_sanitize_clinical_bundles
from app.services.report import ReportService, _normalize_med_dict


# Expected active oral medication names. Labels describe transcript content only.
CASES = [
    ("Doctor: Take Paracetamol 500 mg twice daily.", ["Paracetamol"]),
    ("Doctor: Continue Metformin 500 mg after meals.", ["Metformin"]),
    ("Patient: Can I take Aspirin daily?", []),
    ("Patient: I take tablet Aspirin every morning.", []),
    ("Patient: I have a fever. I take tablet Aspirin every morning.", []),
    ("Doctor: Do you take tablet Aspirin daily?", []),
    ("Doctor: Stop tablet Metformin 500 mg.", []),
    ("Doctor: Do not take tablet Ibuprofen.", []),
    ("Doctor: Allergic reaction to tablet Aspirin.", []),
    ("Doctor: We could consider tablet Aspirin later.", []),
    ("Patient: I have chest pain. Doctor: Take tablet Cetirizine 10 mg.", ["Cetirizine"]),
    ("Doctor: Take Aspirin 75 mg. Doctor: Discontinue Aspirin.", []),
    ("Doctor: Good morning. Patient: The traffic was heavy.", []),
    ("Doctor: Take Norvexa 2 mg at night.", ["Norvexa"]),
    ("Doctor: Take Dolo 650 mg and Cetirizine 10 mg at night.", ["Dolo", "Cetirizine"]),
    ("Doctor: Take Aspirin. Patient: Should I also take Dolo?", ["Aspirin"]),
]


@pytest.mark.parametrize("transcript, expected", CASES)
def test_prescription_matches_conversation(transcript, expected):
    assert [m["name"] for m in parse_transcript_strict(transcript)["prescription"]["medications"]] == expected


def test_provider_cannot_add_or_change_an_order():
    transcript = "Patient: I take Aspirin. Doctor: Take Paracetamol 500 mg twice daily."
    proposed = {"prescription": {"medications": [
        {"name": "Paracetamol", "dosage": "900 mg", "duration_days": 8},
        {"name": "Aspirin"}, {"name": "Cetirizine"},
    ], "injections": [{"name": "Unspoken injection", "route": "IM"}]}}
    result = _merge_and_sanitize_clinical_bundles([proposed], transcript, filter_clinical_transcript(transcript))
    med, = result["prescription"]["medications"]
    assert med["name"] == "Paracetamol"
    assert med["dosage"] == "500 mg"
    assert med["times_per_day"] == 2
    assert med["timing"] is None and med["duration_days"] is None
    assert not result["prescription"]["injections"]
    assert not _normalize_med_dict(med)["slot_morning"]


def test_repeated_translated_order_does_not_create_incomplete_duplicate():
    transcript = (
        "Doctor: Prescribe tablet Paracetamol 500 mg twice daily after food for 5 days. "
        "Doctor: Tablet Paracetamol twice daily."
    )
    meds = parse_transcript_strict(transcript)["prescription"]["medications"]
    assert len(meds) == 1
    assert meds[0]["name"] == "Paracetamol" and meds[0]["dosage"] == "500 mg"


def test_stopped_drug_can_be_ordered_again_later():
    transcript = "Doctor: Take Paracetamol 500 mg. Doctor: Stop Paracetamol. Doctor: Take Paracetamol 650 mg."
    meds = parse_transcript_strict(transcript)["prescription"]["medications"]
    assert [(m["name"], m["dosage"]) for m in meds] == [("Paracetamol", "650 mg")]


def test_pdf_preserves_empty_reviewed_prescription():
    context = ReportTemplateContext(
        hospital=HospitalInfo(name="Test clinic"), doctor=DoctorInfo(name="Clinician"),
        patient=PatientInfo(id="TEST", name="Test patient"), prescription=PrescriptionInfo(medications=[]),
        visit_date="2026-12-28", report_id="test", report_number="TEST-1",
        transcript="Patient: Yesterday I took Aspirin.",
    )
    service = ReportService(AsyncMock())
    pdf = service._generate_reportlab_pdf("", context=context)
    assert pdf.startswith(b"%PDF")
    assert context.prescription.medications == []


def test_repeated_hydration_discussion_does_not_become_diet_advice():
    transcript = ("Patient: I have a headache. Doctor: I will check your hydration today.\n" * 360)
    assert parse_transcript_strict(transcript)["diet_plan"]["hydration_advice"] is None


def test_pdf_splits_long_hydration_advice_across_pages():
    context = ReportTemplateContext(
        hospital=HospitalInfo(name="Test clinic"), doctor=DoctorInfo(name="Clinician"),
        patient=PatientInfo(id="TEST", name="Test patient"),
        diet_plan=DietPlanInfo(hydration_advice="Drink water during recovery. " * 1000),
        visit_date="2026-12-28", report_id="test", report_number="TEST-LONG",
    )
    assert ReportService(AsyncMock())._generate_reportlab_pdf("", context=context).startswith(b"%PDF")
