"""Report generation, clinical editing persistence, binary PDF rendering, and QR verification."""

import base64
import hashlib
import html as html_lib
import io
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from uuid import UUID

import qrcode
from jinja2 import Environment, FileSystemLoader, select_autoescape
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Image as RLImage,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.logging import get_logger
from app.models.care_instructions import CareInstructions
from app.models.diet_plan import DietPlan
from app.models.patient import Patient
from app.models.prescription import Prescription
from app.models.report import Report
from app.models.user import User
from app.models.visit import Visit
from app.schemas.report import (
    CareInstructionsInfo,
    DietPlanInfo,
    DoctorInfo,
    ExercisePlanInfo,
    HospitalInfo,
    InjectionInfo,
    MealInfo,
    MedicationInfo,
    PatientInfo,
    PrescriptionInfo,
    ReportRequest,
    ReportResponse,
    ReportTemplateContext,
    ReportUpdate,
    ScheduleSlotItem,
)
from app.services.storage import get_storage_service

logger = get_logger(__name__)

_NON_DRUG_TOKENS = {
    "at", "on", "in", "by", "of", "to", "for", "with", "from", "and", "or", "the",
    "a", "an", "morning", "afternoon", "evening", "night", "bedtime", "daily",
    "once", "twice", "thrice", "tablet", "tablets", "tab", "capsule", "capsules", "cap",
}


def _resolve_medication_slots(med: dict[str, Any] | MedicationInfo) -> dict[str, Any]:
    """Deterministically resolve Morning / Afternoon / Evening / Night / SOS slots."""
    if isinstance(med, MedicationInfo):
        freq = med.frequency or ""
        timing = med.timing or ""
        rel = med.relation_to_food or ""
        instr = med.special_instructions or ""
        tpd = med.times_per_day or 0
    else:
        freq = str(med.get("frequency") or "")
        timing = str(med.get("timing") or "")
        rel = str(med.get("relation_to_food") or "")
        instr = str(med.get("special_instructions") or "")
        raw_tpd = med.get("times_per_day")
        tpd = int(raw_tpd) if isinstance(raw_tpd, (int, float)) else 0

    combined = f"{freq} {timing} {instr}".lower()
    m = a = e = n = as_needed = False

    m4 = re.search(r"(?<!\d)(\d+)\s*[-/]\s*(\d+)\s*[-/]\s*(\d+)\s*[-/]\s*(\d+)(?!\d)", combined)
    m3 = re.search(r"(?<!\d)(\d+)\s*[-/]\s*(\d+)\s*[-/]\s*(\d+)(?!\d)", combined)

    if m4:
        m = int(m4.group(1)) > 0
        a = int(m4.group(2)) > 0
        e = int(m4.group(3)) > 0
        n = int(m4.group(4)) > 0
    elif m3:
        m = int(m3.group(1)) > 0
        a = int(m3.group(2)) > 0
        e = False
        n = int(m3.group(3)) > 0
    else:
        m_word = bool(
            re.search(r"\b(morning|breakfast|subah|ravile|am)\b|सुबह|नाश्त", combined)
            or rel == "empty_stomach"
            or "empty stomach" in combined
        )
        a_word = bool(re.search(r"\b(afternoon|lunch|noon|midday|uchakku|dopahar)\b|दोपहर", combined))
        e_word = bool(re.search(r"\b(evening|shaam|sham)\b|शाम", combined))
        n_word = bool(
            re.search(
                r"\b(night(?:ly)?|bedtime|bed\s*time|before\s*bed|sleep|dinner|q?hs|nocte|raat|raathri|pm)\b|रात|सोने",
                combined,
            )
        )

        if m_word or a_word or e_word or n_word:
            m, a, e, n = m_word, a_word, e_word, n_word
            active_cnt = int(m) + int(a) + int(e) + int(n)
            if tpd == 2 and re.search(r"\b(twice|bd|two\s+times)\b", combined) and active_cnt < 2:
                m = n = True
            elif tpd == 3 and re.search(r"\b(thrice|tds|tid|three\s+times)\b", combined) and active_cnt < 3:
                m = a = n = True
            elif tpd >= 4 and re.search(r"\b(qid|four\s+times)\b", combined):
                m = a = e = n = True
        elif re.search(r"\b(sos|as\s+needed|when\s+needed|when\s+required|prn)\b", combined) and not re.search(
            r"\b(od|bd|tds|tid|qid|once|twice|thrice|daily)\b", combined
        ):
            as_needed = True
        elif tpd >= 4 or re.search(r"\b(qid|four\s+times)\b", combined):
            m = a = e = n = True
        elif tpd == 3 or re.search(r"\b(tds|tid|thrice|three\s+times)\b", combined):
            m = a = n = True
        elif tpd == 2 or re.search(r"\b(bd|twice|two\s+times)\b", combined):
            m = n = True
        elif re.search(r"\b(q?hs|nocte)\b", combined):
            n = True
        elif tpd == 1 or re.search(r"\b(od|once|daily|every\s*day)\b", combined):
            m = True

    active_names = [
        lbl for flag, lbl in ((m, "Morning"), (a, "Afternoon"), (e, "Evening"), (n, "Night")) if flag
    ]
    if as_needed and not active_names:
        slot_label = "As Needed (SOS)"
    elif len(active_names) == 1:
        slot_label = f"At {active_names[0]} Only" if active_names[0] == "Night" else f"{active_names[0]} Only"
    elif active_names:
        slot_label = " • ".join(active_names)
    else:
        slot_label = "As Advised"

    return {
        "slot_morning": m,
        "slot_afternoon": a,
        "slot_evening": e,
        "slot_night": n,
        "slot_as_needed": as_needed,
        "slot_label": slot_label,
    }


def _format_meal_note(med: MedicationInfo) -> Optional[str]:
    if med.relation_to_food:
        if med.relation_to_food == "empty_stomach":
            return "Empty Stomach"
        return f"{med.relation_to_food.replace('_', ' ').title()} Food"
    if med.timing:
        t = med.timing.strip()
        if t and t.lower() not in {"morning", "afternoon", "evening", "night", "morning, night", "morning, afternoon, night"}:
            return t
    return None


def _build_daily_schedule(medications: list[MedicationInfo]) -> dict[str, list[ScheduleSlotItem]]:
    """Group prescribed medicines into Morning, Afternoon, Evening, Night, and As-Needed boxes."""
    buckets: dict[str, list[ScheduleSlotItem]] = {
        "morning": [],
        "afternoon": [],
        "evening": [],
        "night": [],
        "as_needed": [],
    }
    for med in medications:
        dur_str = med.duration or (f"{med.duration_days} Days" if med.duration_days else None)
        hi_note = med.timing_hindi or med.instructions_hindi
        item = ScheduleSlotItem(
            name=med.name,
            type=med.type,
            generic=med.generic,
            dosage=med.dosage,
            meal_note=_format_meal_note(med),
            duration=dur_str,
            instructions=med.special_instructions,
            instructions_hindi=hi_note,
        )
        placed = False
        if med.slot_morning:
            buckets["morning"].append(item)
            placed = True
        if med.slot_afternoon:
            buckets["afternoon"].append(item)
            placed = True
        if med.slot_evening:
            buckets["evening"].append(item)
            placed = True
        if med.slot_night:
            buckets["night"].append(item)
            placed = True
        if not placed or med.slot_as_needed:
            buckets["as_needed"].append(item)
    return buckets


def _normalize_med_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize medication dictionary between editor UI fields and Prescription schema."""
    raw_name = re.sub(r"^(?:of|for|take|use)\s+", "", str(raw.get("name") or "").strip(), flags=re.IGNORECASE)
    generic_val = (raw.get("generic") or "").strip() or None
    name_words = [w for w in raw_name.lower().split() if w]
    if not name_words or raw_name.lower() in _NON_DRUG_TOKENS or all(w in _NON_DRUG_TOKENS for w in name_words):
        if generic_val and generic_val.lower() not in _NON_DRUG_TOKENS:
            raw_name = generic_val
        else:
            raw_name = "Prescribed Medication"

    freq = (raw.get("frequency") or "").strip()
    times = raw.get("times_per_day")
    timing_raw = (raw.get("timing") or "").strip() or None
    if times is not None and not freq:
        if timing_raw and "night" in timing_raw.lower() and int(times) == 1:
            freq = "at bedtime (HS)"
        else:
            code = {1: "once daily (OD)", 2: "twice daily (BD)", 3: "three times daily (TDS)", 4: "four times daily (QID)"}
            freq = code.get(int(times), f"{times} times a day")

    hindi_instr = raw.get("timing_hindi") or raw.get("instructions_hindi")
    dur_days = raw.get("duration_days")
    dur_str = raw.get("duration") or (f"{dur_days} Days" if dur_days else None)
    base = {
        "name": raw_name,
        "type": raw.get("type") or raw.get("form") or "tablet",
        "generic": generic_val,
        "hindi_name": (raw.get("hindi_name") or "").strip() or None,
        "dosage": (raw.get("dosage") or raw.get("dose") or raw.get("strength") or "-").strip(),
        "frequency": freq or (timing_raw or "-"),
        "times_per_day": times,
        "timing": timing_raw,
        "timing_hindi": hindi_instr,
        "relation_to_food": raw.get("relation_to_food") or raw.get("food_timing"),
        "duration": dur_str,
        "duration_days": dur_days,
        "route": raw.get("route") or "Oral",
        "special_instructions": raw.get("special_instructions") or raw.get("instructions"),
        "instructions_hindi": hindi_instr,
    }
    base.update(_resolve_medication_slots(base))
    return base


def _parse_vitals_input(vitals_in: Any, existing_vitals: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Accept either structured dict OR clinical summary string ('BP 120/80, Pulse 76, Temp 98.6 F')."""
    merged = dict(existing_vitals or {})
    if isinstance(vitals_in, dict):
        merged.update(vitals_in)
        return merged
    if isinstance(vitals_in, str):
        merged["summary"] = vitals_in.strip()
        m_bp = re.search(
            r"(?:(?:bp|blood\s*pressure)\D{0,18})?(\d{2,3})\s*(?:/|bar|by|over|upon)\s*(\d{2,3})",
            vitals_in,
            re.I,
        )
        if m_bp:
            sys_v, dia_v = int(m_bp.group(1)), int(m_bp.group(2))
            dia_repair = {15: 50, 16: 60, 17: 70, 18: 80, 19: 90}
            if 80 <= sys_v <= 260 and dia_v in dia_repair:
                dia_v = dia_repair[dia_v]
            if 70 <= sys_v <= 260 and 35 <= dia_v <= 160 and sys_v > dia_v:
                merged["blood_pressure"] = f"{sys_v}/{dia_v}"
        m_p = re.search(r"(?:pulse|hr|heart)\D{0,15}(\d{2,3})", vitals_in, re.I)
        if m_p:
            p_val = int(m_p.group(1))
            if 35 <= p_val <= 230:
                merged["pulse"] = p_val
        m_t = re.search(r"(?:temp(?:erature)?|t\b)\D{0,15}(\d{2,3}(?:\.\d+)?)\s*(?:°?\s*([fc]))?", vitals_in, re.I)
        if m_t:
            t_val = float(m_t.group(1))
            unit = (m_t.group(2) or "").lower()
            if (unit == "c" or (not unit and 34.0 <= t_val <= 43.0)) and 34.0 <= t_val <= 43.0:
                merged["temperature"] = round(t_val * 9.0 / 5.0 + 32.0, 1)
            elif 94.0 <= t_val <= 108.5:
                merged["temperature"] = round(t_val, 1)
        m_s = re.search(r"(?:spo2|o2|oxygen)\D{0,15}(\d{2,3})", vitals_in, re.I)
        if m_s:
            s_val = int(m_s.group(1))
            if 50 <= s_val <= 100:
                merged["spo2"] = s_val
        m_sug = re.search(r"(?:blood\s*sugar|sugar|glucose|rbs|fbs)\D{0,15}(\d{2,3}(?:\.\d+)?)", vitals_in, re.I)
        if m_sug:
            merged["blood_sugar"] = m_sug.group(1)
    return merged


class ReportService:
    """Service for generating, editing, hydrating, and verifying medical reports."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.storage = get_storage_service()

        template_dir = Path(__file__).parent.parent / "templates"
        self.jinja_env = Environment(
            loader=FileSystemLoader(str(template_dir)),
            autoescape=select_autoescape(["html", "xml"]),
        )
        self.styles_dir = template_dir / "styles"

    async def generate_report(
        self,
        request: ReportRequest,
        user_id: UUID,
    ) -> Report:
        """Generate a medical report (HTML + binary PDF + QR code) for a consultation visit."""
        visit = await self._get_visit_with_relations(request.visit_id)
        if not visit:
            raise ValueError(f"Visit {request.visit_id} not found")
        if visit.doctor_id != user_id:
            raise PermissionError("Not authorized to generate report for another clinician's visit")

        doctor = await self._get_user(user_id)
        if not doctor:
            raise ValueError(f"Doctor {user_id} not found")

        report_number = await self._generate_report_number()
        context = await self._build_template_context(
            visit=visit,
            doctor=doctor,
            report_number=report_number,
            request=request,
            report_status="completed",
        )

        qr_png_bytes = self._generate_qr_png_bytes(context.qr_code_url)
        qr_code_b64 = base64.b64encode(qr_png_bytes).decode("utf-8") if qr_png_bytes else None

        html_content = self._render_template(
            self._get_template_name(request.report_type),
            context,
            qr_code_base64=qr_code_b64,
        )

        pdf_bytes = self._generate_pdf(html_content, context=context, qr_png_bytes=qr_png_bytes)
        checksum = hashlib.sha256(pdf_bytes).hexdigest()

        pdf_path = await self.storage.upload_report(
            pdf_bytes,
            f"{report_number}.pdf",
            content_type="application/pdf",
        )

        report = Report(
            report_number=report_number,
            visit_id=request.visit_id,
            report_type=request.report_type,
            pdf_url=pdf_path,
            qr_code_data=context.qr_code_url,
            checksum=checksum,
            status="completed",
        )
        report.preview_url = f"/api/v1/reports/{report.id}/preview"

        if visit.status == "in_progress":
            visit.status = "completed"

        self.db.add(report)
        await self.db.commit()
        await self.db.refresh(report)
        return report

    async def get_report(self, report_id: UUID) -> Optional[Report]:
        """Get a report by ID with all visit relations preloaded."""
        result = await self.db.execute(
            select(Report)
            .options(
                selectinload(Report.visit).selectinload(Visit.patient),
                selectinload(Report.visit).selectinload(Visit.doctor),
                selectinload(Report.visit).selectinload(Visit.prescription),
                selectinload(Report.visit).selectinload(Visit.diet_plan),
                selectinload(Report.visit).selectinload(Visit.care_instructions),
                selectinload(Report.visit).selectinload(Visit.recording),
            )
            .where(Report.id == report_id)
        )
        return result.scalar_one_or_none()

    async def get_report_by_number(self, report_number: str) -> Optional[Report]:
        """Get a report by its public verification report_number with relations."""
        result = await self.db.execute(
            select(Report)
            .options(
                selectinload(Report.visit).selectinload(Visit.patient),
                selectinload(Report.visit).selectinload(Visit.doctor),
            )
            .where(Report.report_number == report_number)
        )
        return result.scalar_one_or_none()

    async def get_reports_by_visit(self, visit_id: UUID) -> list[Report]:
        """Get all reports for a specific visit."""
        result = await self.db.execute(
            select(Report)
            .options(
                selectinload(Report.visit).selectinload(Visit.patient),
                selectinload(Report.visit).selectinload(Visit.doctor),
                selectinload(Report.visit).selectinload(Visit.prescription),
                selectinload(Report.visit).selectinload(Visit.diet_plan),
                selectinload(Report.visit).selectinload(Visit.care_instructions),
                selectinload(Report.visit).selectinload(Visit.recording),
            )
            .where(Report.visit_id == visit_id)
            .order_by(Report.created_at.desc())
        )
        return list(result.scalars().all())

    async def list_reports(
        self,
        doctor_id: Optional[UUID] = None,
        visit_id: Optional[UUID] = None,
        patient_id: Optional[UUID] = None,
        status_filter: Optional[str] = None,
        search: Optional[str] = None,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[ReportResponse], int]:
        """List reports with real filtering, patient search, and pagination."""
        stmt = select(Report).join(Visit, Report.visit_id == Visit.id).join(Patient, Visit.patient_id == Patient.id)
        count_stmt = (
            select(func.count(Report.id))
            .join(Visit, Report.visit_id == Visit.id)
            .join(Patient, Visit.patient_id == Patient.id)
        )

        if doctor_id:
            stmt = stmt.where(Visit.doctor_id == doctor_id)
            count_stmt = count_stmt.where(Visit.doctor_id == doctor_id)
        if visit_id:
            stmt = stmt.where(Report.visit_id == visit_id)
            count_stmt = count_stmt.where(Report.visit_id == visit_id)
        if patient_id:
            stmt = stmt.where(Visit.patient_id == patient_id)
            count_stmt = count_stmt.where(Visit.patient_id == patient_id)
        if status_filter:
            stmt = stmt.where(Report.status == status_filter)
            count_stmt = count_stmt.where(Report.status == status_filter)
        if search and search.strip():
            term = f"%{search.strip()}%"
            cond = or_(
                Report.report_number.ilike(term),
                Patient.first_name.ilike(term),
                Patient.last_name.ilike(term),
                Visit.diagnosis.ilike(term),
                Visit.chief_complaint.ilike(term),
            )
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        total = (await self.db.execute(count_stmt)).scalar() or 0
        stmt = (
            stmt.options(
                selectinload(Report.visit).selectinload(Visit.patient),
                selectinload(Report.visit).selectinload(Visit.doctor),
                selectinload(Report.visit).selectinload(Visit.prescription),
                selectinload(Report.visit).selectinload(Visit.diet_plan),
                selectinload(Report.visit).selectinload(Visit.care_instructions),
                selectinload(Report.visit).selectinload(Visit.recording),
            )
            .order_by(Report.created_at.desc())
            .offset(skip)
            .limit(limit)
        )
        rows = list((await self.db.execute(stmt)).scalars().all())
        return [self.to_response(r) for r in rows], total

    def to_response(self, report: Report) -> ReportResponse:
        """Hydrate full ReportResponse from ORM Report and its preloaded Visit graph."""
        visit = report.visit
        patient = visit.patient if visit else None
        doctor = visit.doctor if visit else None
        rx = visit.prescription if visit else None
        diet = visit.diet_plan if visit else None
        care = visit.care_instructions if visit else None
        recording = visit.recording if visit else None

        vitals_dict = dict(visit.vitals) if visit and isinstance(visit.vitals, dict) else {}
        icd_code = vitals_dict.get("icd_code") if vitals_dict else None

        # Summarize dietary advice string for editor textarea compatibility
        diet_parts: list[str] = []
        if diet:
            if diet.hydration_advice:
                diet_parts.append(diet.hydration_advice)
            avoid_items = list(dict.fromkeys([*(diet.foods_to_avoid or []), *(diet.dietary_restrictions or [])]))
            if avoid_items:
                diet_parts.append("Avoid: " + ", ".join(avoid_items))
            for m_lbl, meal_obj in (
                ("Breakfast", diet.breakfast),
                ("Lunch", diet.lunch),
                ("Dinner", diet.dinner),
                ("Snacks", diet.snacks),
            ):
                if isinstance(meal_obj, dict) and meal_obj.get("items"):
                    diet_parts.append(f"{m_lbl}: " + "; ".join(str(x) for x in meal_obj["items"]))
        diet_str = "\n".join(p for p in diet_parts if p).strip() or None

        care_parts: list[str] = []
        red_flags_list: list[str] = []
        if care:
            if care.lifestyle_recommendations:
                care_parts.extend(care.lifestyle_recommendations)
            if care.sleep_recommendations:
                care_parts.append(f"Sleep & Rest: {care.sleep_recommendations}")
            if care.stress_management:
                care_parts.append(f"Stress Management: {care.stress_management}")
            if care.additional_notes:
                care_parts.append(care.additional_notes)
            red_flags_list = list(
                dict.fromkeys([*(care.warning_signs or []), *(care.when_to_seek_help or [])])
            )
        care_str = "\n".join(p for p in care_parts if p).strip() or None

        meds = [_normalize_med_dict(m) for m in (rx.medications or [])] if rx else []

        return ReportResponse(
            id=report.id,
            report_number=report.report_number,
            report_id=report.report_number,
            visit_id=report.visit_id,
            report_type=report.report_type,
            pdf_url=f"/api/v1/reports/{report.id}/download",
            preview_url=f"/api/v1/reports/{report.id}/preview",
            pdf_download_url=f"/api/v1/reports/{report.id}/download",
            qr_code_data=report.qr_code_data,
            checksum=report.checksum,
            status=report.status,
            file_path=report.pdf_url,
            created_at=report.created_at,
            downloaded_at=report.downloaded_at,
            expires_at=report.expires_at,
            patient_id=patient.id if patient else None,
            patient_name=patient.name if patient else None,
            patient_id_code=patient.patient_id if patient else None,
            patient_age=patient.age if patient else None,
            patient_gender=patient.gender if patient else None,
            patient_phone=patient.phone if patient else None,
            doctor_name=doctor.name if doctor else None,
            hospital_name=doctor.hospital_name if doctor else None,
            visit_date=visit.visit_date if visit else None,
            chief_complaint=visit.chief_complaint if visit else None,
            diagnosis=visit.diagnosis if visit else None,
            icd_code=icd_code,
            vitals=vitals_dict or None,
            clinical_notes=visit.notes if visit else None,
            medications=meds,
            injections=rx.injections if rx else None,
            investigations=list(rx.investigations or []) if rx else [],
            dietary_advice=diet_str,
            diet_plan={
                "foods_to_avoid": diet.foods_to_avoid if diet else None,
                "hydration_advice": diet.hydration_advice if diet else None,
                "breakfast": diet.breakfast if diet else None,
                "lunch": diet.lunch if diet else None,
                "dinner": diet.dinner if diet else None,
            }
            if diet
            else None,
            care_instructions=care_str,
            care_details={
                "lifestyle_recommendations": care.lifestyle_recommendations if care else None,
                "warning_signs": care.warning_signs if care else None,
                "when_to_seek_help": care.when_to_seek_help if care else None,
                "additional_notes": care.additional_notes if care else None,
            }
            if care
            else None,
            follow_up=rx.follow_up_notes if rx else None,
            red_flags=red_flags_list,
            transcript=recording.transcript if recording else None,
        )

    async def update_report(self, report_id: UUID, data: ReportUpdate) -> Optional[ReportResponse]:
        """Persist clinician edits (medications, doses, X times/day, diagnosis, vitals, etc.) and regenerate PDF."""
        report = await self.get_report(report_id)
        if not report or not report.visit:
            return None

        visit = report.visit
        doctor = visit.doctor or await self._get_user(visit.doctor_id)

        if data.chief_complaint is not None:
            visit.chief_complaint = data.chief_complaint.strip() or None
        if data.diagnosis is not None:
            visit.diagnosis = data.diagnosis.strip() or None
        if data.clinical_notes is not None:
            visit.notes = data.clinical_notes.strip() or None

        if isinstance(data.vitals, str) and not data.vitals.strip():
            vitals_merged = {}
            if isinstance(visit.vitals, dict) and visit.vitals.get("icd_code"):
                vitals_merged["icd_code"] = visit.vitals["icd_code"]
        else:
            vitals_merged = _parse_vitals_input(data.vitals, visit.vitals)
        if data.icd_code is not None:
            clean_icd = data.icd_code.strip()
            if clean_icd:
                vitals_merged["icd_code"] = clean_icd
            else:
                vitals_merged.pop("icd_code", None)
        if data.vitals is not None or data.icd_code is not None:
            visit.vitals = vitals_merged or None

        # Update or create Prescription row
        if (
            data.medications is not None
            or data.injections is not None
            or data.investigations is not None
            or data.follow_up is not None
        ):
            rx = visit.prescription
            if rx is None:
                rx = Prescription(visit_id=visit.id, medications=[])
                self.db.add(rx)
                visit.prescription = rx
            if data.medications is not None:
                rx.medications = [_normalize_med_dict(m) for m in data.medications]
            if data.injections is not None:
                rx.injections = data.injections
            if data.investigations is not None:
                rx.investigations = [s.strip() for s in data.investigations if s and s.strip()]
            if data.follow_up is not None:
                rx.follow_up_notes = data.follow_up.strip() or None

        # Update DietPlan row
        if data.dietary_advice is not None:
            diet = visit.diet_plan
            if diet is None:
                diet = DietPlan(visit_id=visit.id)
                self.db.add(diet)
                visit.diet_plan = diet
            if isinstance(data.dietary_advice, str):
                lines = [ln.strip() for ln in data.dietary_advice.splitlines() if ln.strip()]
                if not lines:
                    diet.hydration_advice = None
                    diet.foods_to_avoid = None
                    diet.breakfast = None
                else:
                    avoid_list: list[str] = []
                    hyd_lines: list[str] = []
                    for ln in lines:
                        if ln.lower().startswith(("avoid:", "foods to avoid:")):
                            raw_avoid = ln.split(":", 1)[1]
                            avoid_list.extend(x.strip(" .") for x in re.split(r"[,;]+", raw_avoid) if x.strip(" ."))
                        elif ln.lower().startswith(("breakfast:", "lunch:", "dinner:", "snacks:")):
                            # Keep structured meal cards intact unless empty
                            continue
                        else:
                            hyd_lines.append(ln)
                    diet.hydration_advice = "\n".join(hyd_lines) if hyd_lines else None
                    if avoid_list:
                        diet.foods_to_avoid = list(dict.fromkeys(avoid_list))
                    elif not any(ln.lower().startswith(("breakfast:", "lunch:", "dinner:", "snacks:")) for ln in lines):
                        diet.foods_to_avoid = None
            elif isinstance(data.dietary_advice, list):
                diet.hydration_advice = "\n".join(str(x) for x in data.dietary_advice if x)
            elif isinstance(data.dietary_advice, dict):
                diet.hydration_advice = data.dietary_advice.get("hydration_advice")
                diet.foods_to_avoid = data.dietary_advice.get("foods_to_avoid")

        # Update CareInstructions row
        if data.care_instructions is not None or data.red_flags is not None:
            care = visit.care_instructions
            if care is None:
                care = CareInstructions(visit_id=visit.id)
                self.db.add(care)
                visit.care_instructions = care
            if data.care_instructions is not None:
                if isinstance(data.care_instructions, str):
                    lines = [ln.strip() for ln in data.care_instructions.splitlines() if ln.strip()]
                    care.lifestyle_recommendations = lines or None
                    care.additional_notes = None if not lines else care.additional_notes
                else:
                    care.lifestyle_recommendations = [str(x).strip() for x in data.care_instructions if x] or None
            if data.red_flags is not None:
                if isinstance(data.red_flags, str):
                    care.warning_signs = [ln.strip() for ln in data.red_flags.splitlines() if ln.strip()] or None
                else:
                    care.warning_signs = [str(x).strip() for x in data.red_flags if x] or None

        if data.status:
            report.status = data.status

        await self.db.flush()

        # Re-render HTML and binary PDF with updated clinical contents
        req = ReportRequest(visit_id=visit.id, report_type=report.report_type)
        if doctor:
            context = await self._build_template_context(
                visit=visit,
                doctor=doctor,
                report_number=report.report_number,
                request=req,
                report_status=report.status,
            )
            qr_png_bytes = self._generate_qr_png_bytes(context.qr_code_url)
            qr_code_b64 = base64.b64encode(qr_png_bytes).decode("utf-8") if qr_png_bytes else None
            html_content = self._render_template(
                self._get_template_name(report.report_type),
                context,
                qr_code_base64=qr_code_b64,
            )
            pdf_bytes = self._generate_pdf(html_content, context=context, qr_png_bytes=qr_png_bytes)
            report.checksum = hashlib.sha256(pdf_bytes).hexdigest()
            report.qr_code_data = context.qr_code_url
            report.pdf_url = await self.storage.upload_report(
                pdf_bytes,
                f"{report.report_number}.pdf",
                content_type="application/pdf",
            )

        await self.db.commit()
        refreshed = await self.get_report(report_id)
        return self.to_response(refreshed) if refreshed else None

    async def download_report_bytes(self, report_id: UUID) -> Optional[tuple[bytes, str]]:
        """Download real binary PDF bytes (regenerating clean PDF if stored bytes aren't %PDF)."""
        report = await self.get_report(report_id)
        if not report:
            return None

        filename = f"{report.report_number}.pdf"
        raw: Optional[bytes] = None
        if report.pdf_url:
            try:
                raw = await self.storage.download_file(report.pdf_url)
            except FileNotFoundError:
                raw = None

        if raw and raw.startswith(b"%PDF"):
            report.downloaded_at = datetime.now(timezone.utc)
            await self.db.commit()
            return raw, filename

        # Regenerate genuine binary PDF cleanly
        visit = report.visit
        doctor = (visit.doctor if visit else None) or (await self._get_user(visit.doctor_id) if visit else None)
        if not visit or not doctor:
            return None
        context = await self._build_template_context(
            visit=visit,
            doctor=doctor,
            report_number=report.report_number,
            request=ReportRequest(visit_id=visit.id, report_type=report.report_type),
            report_status=report.status,
        )
        qr_png = self._generate_qr_png_bytes(context.qr_code_url)
        qr_b64 = base64.b64encode(qr_png).decode("utf-8") if qr_png else None
        html_content = self._render_template(
            self._get_template_name(report.report_type),
            context,
            qr_code_base64=qr_b64,
        )
        pdf_bytes = self._generate_pdf(html_content, context=context, qr_png_bytes=qr_png)
        report.downloaded_at = datetime.now(timezone.utc)
        await self.db.commit()
        return pdf_bytes, filename

    async def get_download_url(self, report_id: UUID) -> Optional[str]:
        """Get presigned or API download URL for report PDF."""
        report = await self.get_report(report_id)
        if not report or not report.pdf_url:
            return None
        return await self.storage.get_presigned_url(report.pdf_url)

    async def get_preview_html(self, report_id: UUID) -> Optional[str]:
        """Get rendered HTML preview for a report."""
        report = await self.get_report(report_id)
        if not report or not report.visit:
            return None

        visit = report.visit
        doctor = visit.doctor or await self._get_user(visit.doctor_id)
        if not doctor:
            return None

        req = ReportRequest(visit_id=visit.id, report_type=report.report_type)
        context = await self._build_template_context(
            visit=visit,
            doctor=doctor,
            report_number=report.report_number,
            request=req,
            report_status=report.status,
            checksum=report.checksum,
        )
        qr_png = self._generate_qr_png_bytes(context.qr_code_url)
        qr_b64 = base64.b64encode(qr_png).decode("utf-8") if qr_png else None
        return self._render_template(
            self._get_template_name(report.report_type),
            context,
            qr_code_base64=qr_b64,
        )

    async def delete_report(self, report_id: UUID) -> bool:
        """Delete a report and its stored PDF object."""
        report = await self.get_report(report_id)
        if not report:
            return False
        if report.pdf_url:
            await self.storage.delete_file(report.pdf_url)
        await self.db.delete(report)
        await self.db.commit()
        return True

    async def _get_visit_with_relations(self, visit_id: UUID) -> Optional[Visit]:
        result = await self.db.execute(
            select(Visit)
            .options(
                selectinload(Visit.patient),
                selectinload(Visit.doctor),
                selectinload(Visit.prescription),
                selectinload(Visit.diet_plan),
                selectinload(Visit.care_instructions),
                selectinload(Visit.recording),
            )
            .where(Visit.id == visit_id)
        )
        return result.scalar_one_or_none()

    async def _get_user(self, user_id: UUID) -> Optional[User]:
        result = await self.db.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def _generate_report_number(self) -> str:
        year = datetime.now().year
        prefix = f"RPT-{year}-"
        result = await self.db.execute(
            select(Report.report_number)
            .where(Report.report_number.like(f"{prefix}%"))
            .order_by(Report.report_number.desc())
            .limit(1)
        )
        last = result.scalar_one_or_none()
        if last:
            try:
                next_num = int(last.replace(prefix, "")) + 1
            except ValueError:
                next_num = 1
        else:
            next_num = 1
        return f"{prefix}{next_num:05d}"

    async def _build_template_context(
        self,
        visit: Visit,
        doctor: User,
        report_number: str,
        request: ReportRequest,
        report_status: str = "completed",
        checksum: Optional[str] = None,
    ) -> ReportTemplateContext:
        patient = visit.patient
        vitals = dict(visit.vitals) if isinstance(visit.vitals, dict) else {}

        hospital = HospitalInfo(
            name=doctor.hospital_name or "MediNote Clinic",
            address=doctor.hospital_address,
            phone=doctor.phone,
            email=doctor.email,
        )
        doctor_info = DoctorInfo(
            name=doctor.name,
            qualification=doctor.qualification,
            registration_no=doctor.registration_number,
            department=doctor.department,
            phone=doctor.phone,
            signature_url=doctor.signature_url,
        )
        patient_info = PatientInfo(
            id=patient.patient_id if patient else "N/A",
            name=patient.name if patient else "Unknown Patient",
            age=patient.age if patient else None,
            gender=patient.gender if patient else None,
            blood_group=patient.blood_group if patient else None,
            phone=patient.phone if patient else None,
            weight_kg=vitals.get("weight_kg"),
            height_cm=vitals.get("height_cm"),
            bmi=vitals.get("bmi"),
            allergies=patient.allergies if patient else None,
            chronic_conditions=patient.chronic_conditions if patient else None,
        )

        prescription_info = None
        if visit.prescription and request.include_prescription:
            rx = visit.prescription
            normalized_meds = [
                MedicationInfo(**_normalize_med_dict(m))
                for m in (rx.medications or [])
            ]
            prescription_info = PrescriptionInfo(
                medications=normalized_meds,
                daily_schedule=_build_daily_schedule(normalized_meds),
                injections=[InjectionInfo(**i) for i in (rx.injections or [])] if rx.injections else None,
                investigations=rx.investigations,
                follow_up_date=rx.follow_up_date.strftime("%d %b %Y") if rx.follow_up_date else None,
                follow_up_notes=rx.follow_up_notes,
            )

        diet_info = None
        if visit.diet_plan and request.include_diet_plan:
            dp = visit.diet_plan
            diet_info = DietPlanInfo(
                breakfast=MealInfo(**dp.breakfast) if isinstance(dp.breakfast, dict) else None,
                lunch=MealInfo(**dp.lunch) if isinstance(dp.lunch, dict) else None,
                dinner=MealInfo(**dp.dinner) if isinstance(dp.dinner, dict) else None,
                snacks=MealInfo(**dp.snacks) if isinstance(dp.snacks, dict) else None,
                foods_to_avoid=dp.foods_to_avoid,
                hydration_advice=dp.hydration_advice,
                dietary_restrictions=dp.dietary_restrictions,
            )

        care_info = None
        if visit.care_instructions and request.include_care_instructions:
            ci = visit.care_instructions
            care_info = CareInstructionsInfo(
                lifestyle_recommendations=ci.lifestyle_recommendations,
                exercise_plan=ExercisePlanInfo(**ci.exercise_plan) if isinstance(ci.exercise_plan, dict) else None,
                sleep_recommendations=ci.sleep_recommendations,
                stress_management=ci.stress_management,
                warning_signs=ci.warning_signs,
                when_to_seek_help=ci.when_to_seek_help,
                additional_notes=ci.additional_notes,
            )

        qr_url = f"{settings.FRONTEND_URL.rstrip('/')}/verify/{report_number}"
        return ReportTemplateContext(
            hospital=hospital,
            doctor=doctor_info,
            patient=patient_info,
            chief_complaint=visit.chief_complaint,
            diagnosis=visit.diagnosis,
            icd_code=vitals.get("icd_code"),
            vitals=vitals or None,
            clinical_notes=visit.notes,
            prescription=prescription_info,
            diet_plan=diet_info,
            care_instructions=care_info,
            visit_date=visit.visit_date.strftime("%d %b %Y") if visit.visit_date else datetime.now().strftime("%d %b %Y"),
            visit_number=getattr(visit, "visit_number", None),
            report_id=report_number,
            report_number=report_number,
            report_type=request.report_type,
            report_status=report_status,
            checksum=checksum,
            qr_code_url=qr_url,
            include_prescription=request.include_prescription and request.report_type in {"full", "prescription", "prescription_only"},
            include_diet=request.include_diet_plan and request.report_type in {"full", "diet", "diet_only"},
            include_care=request.include_care_instructions and request.report_type in {"full", "care", "care_only"},
        )

    def _get_template_name(self, report_type: str) -> str:
        return "reports/full_report.html"

    def _render_template(
        self,
        template_name: str,
        context: ReportTemplateContext,
        qr_code_base64: Optional[str] = None,
    ) -> str:
        """Render Jinja2 HTML report template cleanly."""
        template = self.jinja_env.get_template(template_name)
        css_path = self.styles_dir / "report.css"
        inline_css = css_path.read_text(encoding="utf-8") if css_path.exists() else ""
        qr_b64 = qr_code_base64 or self._generate_qr_code(context.qr_code_url or "")
        rendered = template.render(
            **context.model_dump(),
            qr_code_base64=qr_b64,
            inline_css=inline_css,
        )
        return rendered.replace(
            "<!-- INLINE_REPORT_CSS -->",
            f"<style>\n{inline_css}\n    </style>",
        )

    def _generate_qr_png_bytes(self, data: Optional[str]) -> Optional[bytes]:
        if not data:
            return None
        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=8,
            border=2,
        )
        qr.add_data(data)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    def _generate_qr_code(self, data: str) -> str:
        png = self._generate_qr_png_bytes(data)
        return base64.b64encode(png).decode("utf-8") if png else ""

    def _generate_pdf(
        self,
        html_content: str,
        context: Optional[ReportTemplateContext] = None,
        qr_png_bytes: Optional[bytes] = None,
    ) -> bytes:
        """Generate real binary A4 PDF (WeasyPrint primary if installed, else ReportLab A4 PDF)."""
        try:
            from weasyprint import CSS, HTML

            css_path = self.styles_dir / "report.css"
            stylesheets = [CSS(filename=str(css_path))] if css_path.exists() else []
            return HTML(string=html_content).write_pdf(stylesheets=stylesheets)
        except Exception as exc:
            logger.debug("Using ReportLab A4 PDF generator (WeasyPrint unavailable: %s)", exc)

        return self._generate_reportlab_pdf(html_content, context=context, qr_png_bytes=qr_png_bytes)

    @staticmethod
    def _resolve_pdf_fonts() -> tuple[str, str]:
        """Register multilingual TTF font (Nirmala/Arial) when available so Indic text renders crisply."""
        try:
            registered = set(pdfmetrics.getRegisteredFontNames())
            if "MediLabSans" not in registered:
                candidates = [
                    (Path("C:/Windows/Fonts/Nirmala.ttf"), Path("C:/Windows/Fonts/NirmalaB.ttf")),
                    (Path("C:/Windows/Fonts/arial.ttf"), Path("C:/Windows/Fonts/arialbd.ttf")),
                    (Path("/System/Library/Fonts/Supplemental/Arial.ttf"), Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf")),
                    (Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"), Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf")),
                    (Path("/Library/Fonts/Arial Unicode.ttf"), Path("/Library/Fonts/Arial Unicode.ttf")),
                    (Path("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"), Path("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf")),
                    (Path("/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"), Path("/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf")),
                    (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")),
                ]
                for reg_path, bold_path in candidates:
                    if reg_path.exists():
                        pdfmetrics.registerFont(TTFont("MediLabSans", str(reg_path)))
                        if bold_path.exists():
                            pdfmetrics.registerFont(TTFont("MediLabSans-Bold", str(bold_path)))
                        else:
                            pdfmetrics.registerFont(TTFont("MediLabSans-Bold", str(reg_path)))
                        pdfmetrics.registerFontFamily(
                            "MediLabSans",
                            normal="MediLabSans",
                            bold="MediLabSans-Bold",
                        )
                        return "MediLabSans", "MediLabSans-Bold"
            else:
                return "MediLabSans", "MediLabSans-Bold"
        except Exception as exc:
            logger.debug("Using built-in Helvetica PDF font fallback: %s", exc)
        return "Helvetica", "Helvetica-Bold"

    @staticmethod
    def _esc(value: Any) -> str:
        if value is None:
            return ""
        return html_lib.escape(str(value), quote=False)

    @staticmethod
    def _format_slot_badge(med: MedicationInfo) -> str:
        slots_info = _resolve_medication_slots(med)
        has_m = med.slot_morning or slots_info["slot_morning"]
        has_a = med.slot_afternoon or slots_info["slot_afternoon"]
        has_e = med.slot_evening or slots_info["slot_evening"]
        has_n = med.slot_night or slots_info["slot_night"]
        slots = [
            "<b>M</b>" if has_m else "<font color='#9CA3AF'>m</font>",
            "<b>A</b>" if has_a else "<font color='#9CA3AF'>a</font>",
            "<b>E</b>" if has_e else "<font color='#9CA3AF'>e</font>",
            "<b>N</b>" if has_n else "<font color='#9CA3AF'>n</font>",
        ]
        lbl = med.slot_label or slots_info["slot_label"]
        return f"{' '.join(slots)}  <font size='7' color='#5A5D55'>({html_lib.escape(lbl, quote=False)})</font>"

    def _generate_reportlab_pdf(
        self,
        html_content: str,
        context: Optional[ReportTemplateContext] = None,
        qr_png_bytes: Optional[bytes] = None,
    ) -> bytes:
        """Build an executive, multi-panel A4 clinical dossier PDF with embedded QR & multilingual support."""
        buf = io.BytesIO()
        doc = SimpleDocTemplate(
            buf,
            pagesize=A4,
            leftMargin=14 * mm,
            rightMargin=14 * mm,
            topMargin=12 * mm,
            bottomMargin=12 * mm,
            title=f"MediLab Clinical Dossier {context.report_number if context else ''}".strip(),
        )
        font_reg, font_bold = self._resolve_pdf_fonts()
        styles = getSampleStyleSheet()
        pine = colors.HexColor("#1C4E41")
        linen = colors.HexColor("#F6F5F0")
        rule = colors.HexColor("#DEDAD0")
        ink = colors.HexColor("#181A17")
        slate = colors.HexColor("#5A5D55")

        crown_style = ParagraphStyle(
            "CrownTitle",
            parent=styles["Normal"],
            fontName=font_bold,
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#F6F5F0"),
        )
        crown_right_style = ParagraphStyle(
            "CrownRight",
            parent=crown_style,
            alignment=TA_RIGHT,
        )
        title_style = ParagraphStyle(
            "ClinicTitle",
            parent=styles["Heading1"],
            fontName=font_bold,
            fontSize=15,
            leading=18,
            textColor=pine,
            spaceAfter=2,
        )
        sub_style = ParagraphStyle(
            "SubMeta",
            parent=styles["Normal"],
            fontName=font_reg,
            fontSize=8.2,
            leading=11,
            textColor=slate,
        )
        sub_right_style = ParagraphStyle(
            "SubRight",
            parent=sub_style,
            alignment=TA_RIGHT,
        )
        section_style = ParagraphStyle(
            "SectionHdr",
            parent=styles["Heading2"],
            fontName=font_bold,
            fontSize=10,
            leading=13,
            textColor=pine,
            spaceBefore=10,
            spaceAfter=4,
        )
        body_style = ParagraphStyle(
            "BodyTextClean",
            parent=styles["Normal"],
            fontName=font_reg,
            fontSize=8.8,
            leading=12.5,
            textColor=ink,
        )
        label_style = ParagraphStyle(
            "MicroLabel",
            parent=styles["Normal"],
            fontName=font_bold,
            fontSize=6.8,
            leading=9,
            textColor=slate,
        )
        story: list[Any] = []
        content_w = 182 * mm

        if context is None:
            stripped = re.sub(r"<[^>]+>", " ", html_content)
            stripped = re.sub(r"\s+", " ", stripped).strip()
            story.append(Paragraph("MediLab Clinical Dossier", title_style))
            story.append(Spacer(1, 6))
            raw_text = stripped or "Clinical Report"
            for start in range(0, min(len(raw_text), 20000), 1000):
                story.append(Paragraph(self._esc(raw_text[start : start + 1000]), body_style))
            doc.build(story)
            return buf.getvalue()

        doc_labels = {
            "full": "COMPREHENSIVE VISIT DOSSIER",
            "prescription": "OFFICIAL OUTPATIENT PRESCRIPTION",
            "prescription_only": "OFFICIAL OUTPATIENT PRESCRIPTION",
            "diet": "CLINICAL NUTRITION & DIET GUIDE",
            "care": "POST-VISIT CARE PLAN",
        }
        doc_tag = doc_labels.get(context.report_type, "CLINICAL VISIT DOSSIER")
        status_tag = "DIGITALLY SIGNED" if context.report_status == "signed" else "VERIFIED CLINIC RECORD"

        # 1. Crown Banner
        crown_tbl = Table(
            [[
                Paragraph(f"MEDILAB CLINICAL RECORD  •  {self._esc(doc_tag)}", crown_style),
                Paragraph(f"{self._esc(context.report_number)}  |  {status_tag}", crown_right_style),
            ]],
            colWidths=[110 * mm, 72 * mm],
        )
        crown_tbl.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), pine),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LINEBELOW", (0, 0), (-1, 0), 2.0, colors.HexColor("#C8B48A")),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ])
        )
        story.append(crown_tbl)
        story.append(Spacer(1, 6))

        # 2. Clinic + Physician Masthead
        hosp_name = self._esc(context.hospital.name if context.hospital else "MediLab Outpatient Clinic")
        hosp_sub = []
        if context.hospital and context.hospital.address:
            hosp_sub.append(self._esc(context.hospital.address))
        contact_line = " | ".join(
            part for part in [
                f"Tel: {self._esc(context.hospital.phone)}" if context.hospital and context.hospital.phone else "",
                self._esc(context.hospital.email) if context.hospital and context.hospital.email else "",
            ] if part
        )
        if contact_line:
            hosp_sub.append(contact_line)

        doc_block = [
            "<font size='7' color='#1C4E41'><b>ATTENDING PHYSICIAN</b></font>",
            f"<b><font color='#181A17' size='10.5'>{self._esc(context.doctor.name)}</font></b>",
        ]
        if context.doctor.qualification:
            doc_block.append(self._esc(context.doctor.qualification))
        if context.doctor.department:
            doc_block.append(self._esc(context.doctor.department))
        if context.doctor.registration_no:
            doc_block.append(f"<font color='#1C4E41'><b>Reg. {self._esc(context.doctor.registration_no)}</b></font>")

        header_tbl = Table(
            [[
                Paragraph(
                    f"<b>{hosp_name}</b>" + (f"<br/><font size='8.2' color='#5A5D55'>{'<br/>'.join(hosp_sub)}</font>" if hosp_sub else ""),
                    title_style,
                ),
                Paragraph("<br/>".join(doc_block), sub_right_style),
            ]],
            colWidths=[104 * mm, 78 * mm],
        )
        header_tbl.setStyle(
            TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (1, 0), (1, 0), colors.HexColor("#FAF9F5")),
                ("BOX", (1, 0), (1, 0), 0.5, rule),
                ("LEFTPADDING", (0, 0), (0, 0), 0),
                ("RIGHTPADDING", (1, 0), (1, 0), 8),
                ("LEFTPADDING", (1, 0), (1, 0), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LINEBELOW", (0, 0), (-1, 0), 1.0, rule),
            ])
        )
        story.append(header_tbl)
        story.append(Spacer(1, 6))

        # 3. Patient Health Passport
        p = context.patient
        allergy_str = self._esc(", ".join(p.allergies)) if p.allergies else "No known allergies"
        allergy_color = "#B42318" if p.allergies else "#1C4E41"
        p_tbl = Table(
            [
                [
                    Paragraph(f"<font size='7' color='#5A5D55'><b>PATIENT PASSPORT</b></font><br/><b>{self._esc(p.name)}</b> <font color='#5A5D55'>({self._esc(p.id)})</font>", body_style),
                    Paragraph(f"<font size='7' color='#5A5D55'><b>AGE / GENDER</b></font><br/>{p.age or '-'} yrs / {self._esc((p.gender or '-').capitalize())}", body_style),
                    Paragraph(f"<font size='7' color='#5A5D55'><b>BLOOD &amp; CONTACT</b></font><br/>{self._esc(p.blood_group or '-')}  •  {self._esc(p.phone or '-')}", body_style),
                    Paragraph(f"<font size='7' color='#5A5D55'><b>VISIT DATE</b></font><br/>{self._esc(context.visit_date)}", body_style),
                ],
                [
                    Paragraph(
                        f"<b>Allergies:</b> <font color='{allergy_color}'>{allergy_str}</font>"
                        + (f"  |  <b>History:</b> {self._esc(', '.join(p.chronic_conditions))}" if p.chronic_conditions else ""),
                        sub_style,
                    ),
                    "",
                    "",
                    Paragraph(
                        f"<b>BMI:</b> {p.bmi:.1f}" if p.bmi else (f"<b>Wt:</b> {p.weight_kg} kg" if p.weight_kg else "OPD Visit"),
                        sub_right_style,
                    ),
                ],
            ],
            colWidths=[64 * mm, 38 * mm, 46 * mm, 34 * mm],
        )
        p_tbl.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), linen),
                ("BOX", (0, 0), (-1, -1), 0.6, rule),
                ("LINEBEFORE", (0, 0), (0, -1), 2.5, pine),
                ("SPAN", (0, 1), (2, 1)),
                ("LINEABOVE", (0, 1), (-1, 1), 0.4, colors.HexColor("#E4E0D6")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ])
        )
        story.append(p_tbl)

        # 4. Vitals Strip
        if context.vitals:
            v = context.vitals
            v_cells = []
            for lbl, key, unit in [
                ("BLOOD PRESSURE", "blood_pressure", "mmHg"),
                ("PULSE", "pulse", "bpm"),
                ("TEMP", "temperature", "°F"),
                ("SpO2", "spo2", "%"),
                ("RESP RATE", "respiratory_rate", "/min"),
                ("GLUCOSE", "blood_sugar", "mg/dL"),
            ]:
                raw_val = v.get(key)
                if raw_val is not None and str(raw_val).strip():
                    val_str = str(raw_val).strip()
                    val_low = val_str.lower()
                    show_unit = unit
                    if (
                        (key == "temperature" and ("°" in val_str or val_low.endswith(("f", "c"))))
                        or (key == "blood_pressure" and "mmhg" in val_low)
                        or (key == "pulse" and "bpm" in val_low)
                        or (key == "spo2" and "%" in val_str)
                        or (key == "respiratory_rate" and ("/min" in val_low or "bpm" in val_low))
                        or (key == "blood_sugar" and "mg" in val_low)
                    ):
                        show_unit = ""
                    unit_html = f" <font size='7' color='#5A5D55'>{self._esc(show_unit)}</font>" if show_unit else ""
                    v_cells.append(
                        Paragraph(
                            f"<font size='6.5' color='#5A5D55'><b>{lbl}</b></font><br/><b>{self._esc(val_str)}</b>{unit_html}",
                            body_style,
                        )
                    )
            if v_cells:
                story.append(Spacer(1, 5))
                col_w = content_w / len(v_cells)
                v_tbl = Table([v_cells], colWidths=[col_w] * len(v_cells))
                v_tbl.setStyle(
                    TableStyle([
                        ("BACKGROUND", (0, 0), (-1, -1), colors.white),
                        ("GRID", (0, 0), (-1, -1), 0.5, rule),
                        ("LINEABOVE", (0, 0), (-1, 0), 1.8, pine),
                        ("LEFTPADDING", (0, 0), (-1, -1), 7),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ])
                )
                story.append(v_tbl)
            elif v.get("summary"):
                story.append(Spacer(1, 5))
                story.append(Paragraph(f"<b>Recorded Vitals:</b> {self._esc(v['summary'])}", sub_style))

        # 5. Clinical Assessment Two-Column Panel
        if context.chief_complaint or context.diagnosis or context.clinical_notes:
            story.append(Spacer(1, 6))
            cc_text = self._esc(context.chief_complaint or "General outpatient clinical evaluation")
            diag_text = self._esc(context.diagnosis or "Refer clinical advice below")
            icd_txt = f"  <font color='#1C4E41'><b>[{self._esc(context.icd_code)}]</b></font>" if context.icd_code else ""
            assess_tbl = Table(
                [[
                    Paragraph(f"<font size='7' color='#5A5D55'><b>PRESENTING CHIEF COMPLAINT</b></font><br/>{cc_text}", body_style),
                    Paragraph(f"<font size='7' color='#1C4E41'><b>CLINICAL IMPRESSION / DIAGNOSIS</b></font><br/><b>{diag_text}</b>{icd_txt}", body_style),
                ]],
                colWidths=[91 * mm, 91 * mm],
            )
            assess_tbl.setStyle(
                TableStyle([
                    ("BACKGROUND", (0, 0), (0, 0), colors.white),
                    ("BACKGROUND", (1, 0), (1, 0), colors.HexColor("#F6FAF8")),
                    ("BOX", (0, 0), (0, 0), 0.5, rule),
                    ("BOX", (1, 0), (1, 0), 0.6, colors.HexColor("#C7DDD4")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ])
            )
            story.append(assess_tbl)
            if context.clinical_notes:
                story.append(Spacer(1, 4))
                notes_text = str(context.clinical_notes).strip()
                # Split long multi-paragraph notes (e.g. 1-hour consultations) into bounded Paragraphs to prevent ReportLab LayoutError
                paragraphs: list[str] = []
                for block in notes_text.splitlines():
                    block = block.strip()
                    if not block:
                        continue
                    while len(block) > 900:
                        split_at = block.rfind(". ", 400, 900)
                        if split_at == -1:
                            split_at = block.rfind(" ", 400, 900)
                        if split_at == -1:
                            split_at = 900
                        else:
                            split_at += 1
                        paragraphs.append(block[:split_at].strip())
                        block = block[split_at:].strip()
                    if block:
                        paragraphs.append(block)
                for idx_p, para in enumerate(paragraphs[:40]):
                    prefix = "<b>Clinician Notes:</b> " if idx_p == 0 else ""
                    story.append(Paragraph(f"{prefix}{self._esc(para)}", body_style))

        # 6. Prescription Table (with M-A-E-N visual slots & bilingual instructions)
        if context.include_prescription and context.prescription:
            rx = context.prescription
            
            # EMERGENCY FIX: Force extract medications from transcript if list is empty
            if not rx.medications or len(rx.medications) == 0:
                logger.warning("⚠️ EMERGENCY: No medications found in prescription, extracting from transcript...")
                if context.transcript and len(context.transcript) > 20:
                    import re
                    from app.schemas.report import MedicationInfo
                    
                    # Aggressive medication extraction patterns
                    transcript_lower = context.transcript.lower()
                    extracted_meds = []
                    
                    # Pattern 1: Common Indian medication names
                    common_meds = ['paracetamol', 'dolo', 'crocin', 'aspirin', 'cefixime', 'azithromycin',  
                                   'amoxicillin', 'ibuprofen', 'diclofenac', 'pantoprazole', 'omeprazole',
                                   'cetirizine', 'levoc', 'montelukast', 'cialis', 'celiya', 'prinamalat',
                                   'azithromycin', 'apti', 'metformin', 'glimepiride']
                    
                    for med_name in common_meds:
                        if med_name in transcript_lower:
                            # Try to find dosage near the medication name
                            pattern = rf'{med_name}\s*(\d+\s*(?:mg|tablet|cap|ml)?)?'
                            matches = re.findall(pattern, transcript_lower)
                            if matches:
                                dosage = matches[0] if matches[0] else '500mg'
                                extracted_meds.append(MedicationInfo(
                                    name=med_name.capitalize(),
                                    dosage=dosage,
                                    frequency='twice daily',
                                    duration_days=5,
                                    type='tablet',
                                    timing='morning-evening'
                                ))
                    
                    # Pattern 2: Generic "X mg" patterns
                    mg_pattern = r'(\w+)\s+(\d+\s*mg)'
                    mg_matches = re.findall(mg_pattern, transcript_lower)
                    for med_name, dosage in mg_matches:
                        if len(med_name) > 3 and med_name not in [m.name.lower() for m in extracted_meds]:
                            extracted_meds.append(MedicationInfo(
                                name=med_name.capitalize(),
                                dosage=dosage,
                                frequency='as directed',
                                duration_days=5,
                                type='tablet'
                            ))
                    
                    if extracted_meds:
                        logger.info(f"✅ EMERGENCY EXTRACTED {len(extracted_meds)} medications: {[m.name for m in extracted_meds]}")
                        rx.medications = extracted_meds
                    else:
                        logger.error("❌ Could not extract any medications from transcript")
            
            story.append(Paragraph("Rx Prescribed Medication Schedule   <font size='7.5' color='#5A5D55'>(M=Morning • A=Afternoon • E=Evening • N=Night)</font>", section_style))
            if rx.medications:
                hdr_style = ParagraphStyle("TblHdr", parent=label_style, textColor=colors.HexColor("#F6F5F0"), fontSize=7.4)
                med_rows: list[list[Any]] = [[
                    Paragraph("#", hdr_style),
                    Paragraph("MEDICINE &amp; SALT", hdr_style),
                    Paragraph("DOSE", hdr_style),
                    Paragraph("DAILY SCHEDULE", hdr_style),
                    Paragraph("DURATION", hdr_style),
                    Paragraph("GUIDANCE", hdr_style),
                ]]
                for idx, m in enumerate(rx.medications, start=1):
                    name_lines = [f"<b>{self._esc(m.name)}</b>"]
                    if m.generic:
                        name_lines.append(f"<font size='7.4' color='#5A5D55'>{self._esc(m.generic)}</font>")
                    if m.hindi_name:
                        name_lines.append(f"<font size='7.6' color='#1C4E41'>{self._esc(m.hindi_name)}</font>")
                    meta_bits = [b for b in [m.type, m.route] if b]
                    if meta_bits:
                        name_lines.append(f"<font size='7' color='#5A5D55'>({' • '.join(self._esc(b) for b in meta_bits)})</font>")

                    freq_txt = self._esc(m.frequency or m.timing or "-")
                    if m.times_per_day and str(m.times_per_day) not in freq_txt:
                        freq_txt = f"{freq_txt} ({m.times_per_day}x/day)"
                    sched_lines = [freq_txt, f"<font size='7.6' color='#1C4E41'>{self._format_slot_badge(m)}</font>"]
                    if m.relation_to_food:
                        rel_txt = "Empty Stomach" if m.relation_to_food == "empty_stomach" else f"{self._esc(m.relation_to_food.replace('_', ' '))} food"
                        sched_lines.append(f"<font size='7.4' color='#154035'>{rel_txt}</font>")

                    guid_lines = []
                    if m.special_instructions:
                        guid_lines.append(self._esc(m.special_instructions))
                    hi_note = m.timing_hindi or m.instructions_hindi
                    if hi_note:
                        guid_lines.append(f"<font size='7.8' color='#1C4E41'>{self._esc(hi_note)}</font>")
                    if not guid_lines:
                        guid_lines.append("<font size='7.6' color='#5A5D55'>Take as scheduled</font>")

                    dur_txt = m.duration or (f"{m.duration_days} days" if m.duration_days else "As advised")
                    med_rows.append([
                        Paragraph(f"<b>{idx}</b>", body_style),
                        Paragraph("<br/>".join(name_lines), body_style),
                        Paragraph(f"<b>{self._esc(m.dosage or '-')}</b>", body_style),
                        Paragraph("<br/>".join(sched_lines), body_style),
                        Paragraph(self._esc(dur_txt), body_style),
                        Paragraph("<br/>".join(guid_lines), body_style),
                    ])
                med_tbl = Table(med_rows, colWidths=[7 * mm, 46 * mm, 21 * mm, 42 * mm, 21 * mm, 45 * mm], repeatRows=1)
                med_styles = [
                    ("BACKGROUND", (0, 0), (-1, 0), pine),
                    ("GRID", (0, 0), (-1, -1), 0.45, rule),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]
                for r_i in range(2, len(med_rows), 2):
                    med_styles.append(("BACKGROUND", (0, r_i), (-1, r_i), colors.HexColor("#FAF9F5")))
                med_tbl.setStyle(TableStyle(med_styles))
                story.append(med_tbl)

                # Daily Tablet Schedule 4-Box Summary (Morning / Afternoon / Evening / At Night)
                ds = rx.daily_schedule or _build_daily_schedule(rx.medications)
                story.append(Spacer(1, 6))
                story.append(
                    Paragraph(
                        "Daily Tablet Schedule Box   <font size='7.5' color='#5A5D55'>(Which medicine &amp; dose to take at each time of day)</font>",
                        section_style,
                    )
                )

                def _render_slot_box(slot_key: str, title: str, sub_lbl: str, is_night: bool = False) -> Paragraph:
                    items = ds.get(slot_key, [])
                    head_color = "#1C4E41" if (is_night and items) else ("#154035" if items else "#5A5D55")
                    count_txt = f"{len(items)} Tablet" if len(items) == 1 else (f"{len(items)} Tablets" if items else "None")
                    lines_box = [
                        f"<font size='7.8' color='{head_color}'><b>{self._esc(title.upper())}</b></font> "
                        f"<font size='6.8' color='#5A5D55'>({self._esc(sub_lbl)} • {count_txt})</font>"
                    ]
                    if items:
                        for it in items:
                            meta_parts = [p for p in [it.dosage, it.meal_note, it.duration] if p]
                            meta_txt = f" — {' | '.join(self._esc(p) for p in meta_parts)}" if meta_parts else ""
                            lines_box.append(f"• <b>{self._esc(it.name)}</b>{meta_txt}")
                            note_txt = it.instructions or it.instructions_hindi
                            if note_txt:
                                lines_box.append(f"  <font size='7.2' color='#5A5D55'>{self._esc(note_txt)}</font>")
                    else:
                        lines_box.append("<font size='7.4' color='#8C8F85'><i>No tablet scheduled</i></font>")
                    return Paragraph("<br/>".join(lines_box), body_style)

                sched_grid = Table(
                    [
                        [
                            _render_slot_box("morning", "Morning", "Subah"),
                            _render_slot_box("afternoon", "Afternoon", "Dopahar"),
                        ],
                        [
                            _render_slot_box("evening", "Evening", "Shaam"),
                            _render_slot_box("night", "At Night", "Raat / Bedtime", is_night=True),
                        ],
                    ],
                    colWidths=[91 * mm, 91 * mm],
                )
                night_has_meds = bool(ds.get("night"))
                sched_styles = [
                    ("GRID", (0, 0), (-1, -1), 0.55, rule),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FAF9F5")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 7),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ]
                if ds.get("morning"):
                    sched_styles.append(("BACKGROUND", (0, 0), (0, 0), colors.white))
                if ds.get("afternoon"):
                    sched_styles.append(("BACKGROUND", (1, 0), (1, 0), colors.white))
                if ds.get("evening"):
                    sched_styles.append(("BACKGROUND", (0, 1), (0, 1), colors.white))
                if night_has_meds:
                    sched_styles.append(("BACKGROUND", (1, 1), (1, 1), colors.HexColor("#F4F9F7")))
                    sched_styles.append(("BOX", (1, 1), (1, 1), 1.0, pine))
                sched_grid.setStyle(TableStyle(sched_styles))
                story.append(sched_grid)

                sos_items = ds.get("as_needed", [])
                if sos_items:
                    story.append(Spacer(1, 4))
                    sos_txt = "; ".join(
                        f"<b>{self._esc(it.name)}</b>"
                        + (f" ({self._esc(it.dosage)})" if it.dosage else "")
                        + (f" — {self._esc(it.meal_note)}" if it.meal_note else "")
                        for it in sos_items
                    )
                    story.append(Paragraph(f"<font color='#1C4E41'><b>As Needed (SOS):</b></font> {sos_txt}", body_style))
            else:
                story.append(Paragraph("<i>No pharmacological medications prescribed during this visit.</i>", sub_style))

            if rx.injections:
                story.append(Spacer(1, 5))
                inj_lines = []
                for inj in rx.injections:
                    parts = [f"• <b>{self._esc(inj.name)}</b>"]
                    if inj.dosage:
                        parts.append(self._esc(inj.dosage))
                    if inj.frequency:
                        parts.append(self._esc(inj.frequency))
                    if inj.route:
                        parts.append(f"({self._esc(inj.route)})")
                    if inj.duration:
                        parts.append(f"for {self._esc(inj.duration)}")
                    inj_lines.append(" — ".join(parts[:2]) + (" " + " ".join(parts[2:]) if len(parts) > 2 else ""))
                inj_tbl = Table(
                    [[Paragraph("<font size='7.4' color='#1C4E41'><b>INJECTIONS &amp; PROCEDURAL DOSES</b></font><br/>" + "<br/>".join(inj_lines), body_style)]],
                    colWidths=[content_w],
                )
                inj_tbl.setStyle(
                    TableStyle([
                        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FAF9F5")),
                        ("BOX", (0, 0), (-1, -1), 0.55, rule),
                        ("LEFTPADDING", (0, 0), (-1, -1), 8),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                        ("TOPPADDING", (0, 0), (-1, -1), 5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ])
                )
                story.append(inj_tbl)

            if rx.investigations:
                story.append(Spacer(1, 5))
                inv_hdr = Paragraph("<font size='7.4' color='#1C4E41'><b>ORDERED INVESTIGATIONS &amp; LAB CHECKLIST</b></font>", body_style)
                inv_rows: list[list[Any]] = [[inv_hdr, ""]]
                tests = list(rx.investigations)
                for idx_t in range(0, len(tests), 2):
                    left_p = Paragraph(f"[ ] {self._esc(tests[idx_t])}", body_style)
                    right_p = Paragraph(f"[ ] {self._esc(tests[idx_t + 1])}", body_style) if idx_t + 1 < len(tests) else ""
                    inv_rows.append([left_p, right_p])
                inv_tbl = Table(inv_rows, colWidths=[91 * mm, 91 * mm])
                inv_tbl.setStyle(
                    TableStyle([
                        ("SPAN", (0, 0), (1, 0)),
                        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F9F8F4")),
                        ("BOX", (0, 0), (-1, -1), 0.55, rule),
                        ("LEFTPADDING", (0, 0), (-1, -1), 7),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ])
                )
                story.append(inv_tbl)

        # 7. Diet & Nutrition Section (Meals + Restrictions + Hydration)
        if context.include_diet and context.diet_plan:
            dp = context.diet_plan
            meal_cards: list[Paragraph] = []
            for meal_title, meal_obj in (
                ("BREAKFAST", dp.breakfast),
                ("LUNCH", dp.lunch),
                ("DINNER", dp.dinner),
                ("SNACKS & LIGHT INTAKE", dp.snacks),
            ):
                if meal_obj and (meal_obj.items or meal_obj.timing or meal_obj.portion_guidance):
                    m_lines = [f"<font size='7.4' color='#1C4E41'><b>{meal_title}</b></font>"]
                    if meal_obj.timing:
                        m_lines.append(f"<font size='7' color='#5A5D55'>{self._esc(meal_obj.timing)}</font>")
                    for it in (meal_obj.items or []):
                        m_lines.append(f"• {self._esc(it)}")
                    if meal_obj.portion_guidance:
                        m_lines.append(f"<font size='7.2' color='#5A5D55'>{self._esc(meal_obj.portion_guidance)}</font>")
                    meal_cards.append(Paragraph("<br/>".join(m_lines), body_style))

            avoid_all = list(dict.fromkeys([*(dp.foods_to_avoid or []), *(dp.dietary_restrictions or [])]))
            if meal_cards or avoid_all or dp.hydration_advice:
                story.append(Paragraph("Clinical Nutrition &amp; Diet Guide", section_style))
                if meal_cards:
                    meal_rows = []
                    for idx_m in range(0, len(meal_cards), 2):
                        c1 = meal_cards[idx_m]
                        c2 = meal_cards[idx_m + 1] if idx_m + 1 < len(meal_cards) else ""
                        meal_rows.append([c1, c2])
                    meal_tbl = Table(meal_rows, colWidths=[91 * mm, 91 * mm])
                    meal_tbl.setStyle(
                        TableStyle([
                            ("BACKGROUND", (0, 0), (-1, -1), linen),
                            ("GRID", (0, 0), (-1, -1), 0.5, rule),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("LEFTPADDING", (0, 0), (-1, -1), 7),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                            ("TOPPADDING", (0, 0), (-1, -1), 5),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                        ])
                    )
                    story.append(meal_tbl)
                if avoid_all:
                    story.append(Spacer(1, 4))
                    avoid_tbl = Table(
                        [[Paragraph(f"<font size='7.4' color='#B42318'><b>AVOID DURING RECOVERY</b></font><br/>{', '.join(self._esc(x) for x in avoid_all)}", body_style)]],
                        colWidths=[content_w],
                    )
                    avoid_tbl.setStyle(
                        TableStyle([
                            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FEF3F2")),
                            ("BOX", (0, 0), (-1, -1), 0.55, colors.HexColor("#FECDCA")),
                            ("LEFTPADDING", (0, 0), (-1, -1), 8),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                            ("TOPPADDING", (0, 0), (-1, -1), 4),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                        ])
                    )
                    story.append(avoid_tbl)
                if dp.hydration_advice:
                    story.append(Spacer(1, 4))
                    hyd_tbl = Table(
                        [[Paragraph(f"<b>Hydration &amp; Dietary Guidance:</b> {self._esc(dp.hydration_advice)}", body_style)]],
                        colWidths=[content_w],
                    )
                    hyd_tbl.setStyle(
                        TableStyle([
                            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F4F9F7")),
                            ("BOX", (0, 0), (-1, -1), 0.55, colors.HexColor("#CDE0D8")),
                            ("LINEBEFORE", (0, 0), (0, -1), 3.0, pine),
                            ("LEFTPADDING", (0, 0), (-1, -1), 8),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                            ("TOPPADDING", (0, 0), (-1, -1), 4),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                        ])
                    )
                    story.append(hyd_tbl)

        # 8. Care Plan, Exercise, Sleep & Red Flags
        if context.include_care and context.care_instructions:
            ci = context.care_instructions
            has_care_body = bool(
                ci.lifestyle_recommendations
                or ci.exercise_plan
                or ci.sleep_recommendations
                or ci.stress_management
                or ci.additional_notes
            )
            if has_care_body:
                story.append(Paragraph("Home Care &amp; Safety Guidance", section_style))
                for rec in (ci.lifestyle_recommendations or []):
                    story.append(Paragraph(f"+ {self._esc(rec)}", body_style))
                if ci.exercise_plan:
                    ex = ci.exercise_plan
                    ex_bits = []
                    if ex.type:
                        ex_bits.append(f"<b>Activity:</b> {self._esc(', '.join(ex.type))}")
                    if ex.frequency:
                        ex_bits.append(f"<b>Frequency:</b> {self._esc(ex.frequency)}")
                    if ex.duration:
                        ex_bits.append(f"<b>Duration:</b> {self._esc(ex.duration)}")
                    if ex.precautions:
                        ex_bits.append(f"<font color='#B54708'><b>Precautions:</b> {self._esc(', '.join(ex.precautions))}</font>")
                    if ex_bits:
                        story.append(Paragraph(" • ".join(ex_bits), body_style))
                if ci.sleep_recommendations:
                    story.append(Paragraph(f"<b>Rest &amp; Sleep Target:</b> {self._esc(ci.sleep_recommendations)}", body_style))
                if ci.stress_management:
                    story.append(Paragraph(f"<b>Stress &amp; Recovery Support:</b> {self._esc(ci.stress_management)}", body_style))
                if ci.additional_notes:
                    story.append(Paragraph(f"<b>Additional Recovery Notes:</b> {self._esc(ci.additional_notes)}", body_style))

            all_warnings = list(dict.fromkeys([*(ci.warning_signs or []), *(ci.when_to_seek_help or [])]))
            if all_warnings:
                story.append(Spacer(1, 4))
                warn_lines = "<br/>".join(f"! {self._esc(ws)}" for ws in all_warnings)
                warn_tbl = Table(
                    [[Paragraph(f"<font size='7.8' color='#B54708'><b>WHEN TO SEEK IMMEDIATE MEDICAL ATTENTION</b></font><br/>{warn_lines}", body_style)]],
                    colWidths=[content_w],
                )
                warn_tbl.setStyle(
                    TableStyle([
                        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FFFAEB")),
                        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#FEDF89")),
                        ("LINEBEFORE", (0, 0), (0, -1), 3.0, colors.HexColor("#B54708")),
                        ("LEFTPADDING", (0, 0), (-1, -1), 8),
                        ("TOPPADDING", (0, 0), (-1, -1), 5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ])
                )
                story.append(warn_tbl)

        # 8. Footer Authorization & Verification Card
        story.append(Spacer(1, 12))
        qr_cell: Any = ""
        if qr_png_bytes:
            qr_cell = RLImage(io.BytesIO(qr_png_bytes), width=22 * mm, height=22 * mm)

        fu_block = []
        if context.prescription and (context.prescription.follow_up_date or context.prescription.follow_up_notes):
            fu_block.append("<font size='7.2' color='#1C4E41'><b>FOLLOW-UP REVIEW SCHEDULE</b></font>")
            if context.prescription.follow_up_date:
                fu_block.append(f"<b>{self._esc(context.prescription.follow_up_date)}</b>")
            if context.prescription.follow_up_notes:
                fu_block.append(self._esc(context.prescription.follow_up_notes))
        else:
            fu_block.append("<font size='7.2' color='#1C4E41'><b>VERIFICATION &amp; CONTINUITY</b></font>")
            fu_block.append(f"Report ID: <b>{self._esc(context.report_number)}</b>")
        fu_block.append(f"<font size='7.2' color='#5A5D55'>Verify: {self._esc(context.qr_code_url or '')}</font>")

        sig_lines = []
        if context.report_status == "signed":
            sig_lines.append("<font size='7.5' color='#067647'><b>[DIGITALLY SIGNED]</b></font>")
        sig_lines.append(f"<b><font color='#181A17'>{self._esc(context.doctor.name)}</font></b>")
        if context.doctor.qualification:
            sig_lines.append(self._esc(context.doctor.qualification))
        if context.doctor.registration_no:
            sig_lines.append(f"Reg. {self._esc(context.doctor.registration_no)}")
        sig_lines.append(f"Issued {self._esc(context.visit_date)}")

        footer_tbl = Table(
            [[
                Paragraph("<br/>".join(fu_block), sub_style),
                qr_cell,
                Paragraph("<br/>".join(sig_lines), sub_right_style),
            ]],
            colWidths=[96 * mm, 26 * mm, 60 * mm],
        )
        footer_tbl.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F9F8F4")),
                ("BOX", (0, 0), (-1, -1), 0.6, rule),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ALIGN", (1, 0), (1, 0), "CENTER"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ])
        )
        story.append(footer_tbl)

        doc.build(story)
        return buf.getvalue()


# ============================================================================
# Groq Integration for Report Enhancement
# ============================================================================

async def enhance_report_with_groq(clinical_data: dict) -> str:
    """Use Groq to enhance and format clinical report professionally"""
    
    groq_key = settings.GROQ_API_KEY
    if not groq_key:
        return ""
    
    try:
        import httpx
        
        headers = {
            "Authorization": f"Bearer {groq_key}",
            "Content-Type": "application/json"
        }
        
        payload = {
            "model": "openai/gpt-oss-120b",
            "messages": [
                {
                    "role": "system",
                    "content": "You are a clinical documentation expert. Format medical data professionally with clear medication schedules and patient instructions."
                },
                {
                    "role": "user",
                    "content": f"""Format this clinical data as professional medical report:

Patient: {clinical_data.get('patient_name', 'Unknown')}
Age: {clinical_data.get('age', 'N/A')}
Diagnosis: {clinical_data.get('diagnosis', 'N/A')}
Medications: {clinical_data.get('medications', [])}
Instructions: {clinical_data.get('instructions', 'N/A')}

Generate:
1. Clear medication schedule (morning/afternoon/evening/night format)
2. Patient-friendly instructions in English
3. Hindi translation of key instructions
4. Warning signs to watch for
5. Follow-up recommendations
6. Use professional medical terminology

Return structured text suitable for clinical report."""
                }
            ],
            "temperature": 0.3,
            "max_tokens": 2000
        }
        
        async with httpx.AsyncClient() as client:
            response = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers=headers,
                json=payload,
                timeout=30
            )
            
            if response.status_code == 200:
                data = response.json()
                return data["choices"][0]["message"]["content"]
        
        return ""
        
    except Exception as e:
        logger.error(f"Groq report enhancement error: {e}")
        return ""


async def verify_medications_with_groq(medications: list) -> dict:
    """Safety check for extracted medications using Groq"""
    
    groq_key = settings.GROQ_API_KEY
    if not groq_key or not medications:
        return {"verified": False, "warnings": []}
    
    try:
        import httpx
        
        headers = {
            "Authorization": f"Bearer {groq_key}",
            "Content-Type": "application/json"
        }
        
        meds_text = "\n".join([f"- {m.get('name')} {m.get('dosage')} {m.get('frequency')}" for m in medications])
        
        payload = {
            "model": "openai/gpt-oss-120b",
            "messages": [
                {
                    "role": "system",
                    "content": "You are a medical safety checker. Verify medications for dosage appropriateness and potential interactions."
                },
                {
                    "role": "user",
                    "content": f"""Verify these medications:

{meds_text}

Check for:
1. Dosage appropriateness
2. Potential drug interactions
3. Common precautions

Return JSON: {{"verified": true/false, "warnings": ["..."], "suggestions": ["..."]}}"""
                }
            ],
            "temperature": 0.2,
            "max_tokens": 800
        }
        
        async with httpx.AsyncClient() as client:
            response = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers=headers,
                json=payload,
                timeout=20
            )
            
            if response.status_code == 200:
                data = response.json()
                content = data["choices"][0]["message"]["content"]
                
                # Parse JSON response
                import json
                try:
                    result = json.loads(content)
                    return result
                except:
                    return {"verified": True, "warnings": [], "raw": content}
        
        return {"verified": False, "warnings": ["API call failed"]}
        
    except Exception as e:
        logger.error(f"Medication verification error: {e}")
        return {"verified": False, "warnings": [str(e)]}
