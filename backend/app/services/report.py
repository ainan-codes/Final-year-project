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
)
from app.services.storage import get_storage_service

logger = get_logger(__name__)


def _normalize_med_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize medication dictionary between editor UI fields and Prescription schema."""
    freq = raw.get("frequency") or ""
    times = raw.get("times_per_day")
    if times is not None and not freq:
        code = {1: "once daily (OD)", 2: "twice daily (BD)", 3: "three times daily (TDS)", 4: "four times daily (QID)"}
        freq = code.get(int(times), f"{times} times a day")
    hindi_instr = raw.get("timing_hindi") or raw.get("instructions_hindi")
    dur_days = raw.get("duration_days")
    dur_str = raw.get("duration") or (f"{dur_days} Days" if dur_days else None)
    return {
        "name": (raw.get("name") or "Medication").strip(),
        "type": raw.get("type") or "tablet",
        "generic": (raw.get("generic") or "").strip() or None,
        "hindi_name": (raw.get("hindi_name") or "").strip() or None,
        "dosage": (raw.get("dosage") or raw.get("dose") or "-").strip(),
        "frequency": freq or "-",
        "times_per_day": times,
        "timing": raw.get("timing"),
        "timing_hindi": hindi_instr,
        "relation_to_food": raw.get("relation_to_food") or raw.get("food_timing"),
        "duration": dur_str,
        "duration_days": dur_days,
        "route": raw.get("route") or "Oral",
        "special_instructions": raw.get("special_instructions") or raw.get("instructions"),
        "instructions_hindi": hindi_instr,
    }


def _parse_vitals_input(vitals_in: Any, existing_vitals: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Accept either structured dict OR clinical summary string ('BP 120/80, Pulse 76, Temp 98.6 F')."""
    merged = dict(existing_vitals or {})
    if isinstance(vitals_in, dict):
        merged.update(vitals_in)
        return merged
    if isinstance(vitals_in, str):
        merged["summary"] = vitals_in.strip()
        m_bp = re.search(r"(\d{2,3}\s*/\s*\d{2,3})", vitals_in)
        if m_bp:
            merged["blood_pressure"] = m_bp.group(1).replace(" ", "")
        m_p = re.search(r"(?:pulse|hr|heart)\D*(\d{2,3})", vitals_in, re.I)
        if m_p:
            merged["pulse"] = int(m_p.group(1))
        m_t = re.search(r"(?:temp|t)\D*(\d{2,3}(?:\.\d+)?)", vitals_in, re.I)
        if m_t:
            merged["temperature"] = float(m_t.group(1))
        m_s = re.search(r"(?:spo2|o2)\D*(\d{2,3})", vitals_in, re.I)
        if m_s:
            merged["spo2"] = int(m_s.group(1))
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
            if diet.foods_to_avoid:
                diet_parts.append("Avoid: " + ", ".join(diet.foods_to_avoid))
            if diet.breakfast and diet.breakfast.get("items"):
                diet_parts.append("; ".join(diet.breakfast["items"]))
        diet_str = "\n".join(p for p in diet_parts if p).strip() or None

        care_parts: list[str] = []
        red_flags_list: list[str] = []
        if care:
            if care.lifestyle_recommendations:
                care_parts.extend(care.lifestyle_recommendations)
            if care.additional_notes:
                care_parts.append(care.additional_notes)
            if care.warning_signs:
                red_flags_list.extend(care.warning_signs)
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
                diet.hydration_advice = "\n".join(lines) if lines else None
                if not lines:
                    diet.foods_to_avoid = None
                    diet.breakfast = None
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
            prescription_info = PrescriptionInfo(
                medications=[
                    MedicationInfo(**_normalize_med_dict(m))
                    for m in (rx.medications or [])
                ],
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
        tpd = med.times_per_day or 0
        freq_l = f"{med.frequency or ''} {med.timing or ''}".lower()
        has_m = tpd >= 1 or any(k in freq_l for k in ("od", "bd", "tds", "qid", "morning", "twice", "once"))
        has_a = tpd >= 3 or any(k in freq_l for k in ("tds", "qid", "afternoon", "three", "four"))
        has_e = tpd >= 4 or any(k in freq_l for k in ("qid", "evening", "four"))
        has_n = tpd >= 2 or any(k in freq_l for k in ("bd", "tds", "qid", "hs", "night", "bedtime", "twice"))
        if "night" in freq_l and tpd == 1:
            has_m = False
        slots = [
            "<b>M</b>" if has_m else "<font color='#9CA3AF'>m</font>",
            "<b>A</b>" if has_a else "<font color='#9CA3AF'>a</font>",
            "<b>E</b>" if has_e else "<font color='#9CA3AF'>e</font>",
            "<b>N</b>" if has_n else "<font color='#9CA3AF'>n</font>",
        ]
        return " ".join(slots)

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
                ("GLUCOSE", "blood_sugar", "mg/dL"),
            ]:
                if v.get(key) is not None and str(v.get(key)).strip():
                    v_cells.append(
                        Paragraph(
                            f"<font size='6.5' color='#5A5D55'><b>{lbl}</b></font><br/><b>{self._esc(v[key])}</b> <font size='7' color='#5A5D55'>{unit}</font>",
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
            else:
                story.append(Paragraph("<i>No pharmacological medications prescribed during this visit.</i>", sub_style))

            if rx.injections:
                story.append(Spacer(1, 5))
                story.append(Paragraph("<b>Injections &amp; Procedures:</b> " + "; ".join(f"{self._esc(i.name)} {self._esc(i.dosage or '')}".strip() for i in rx.injections), body_style))

            if rx.investigations:
                story.append(Spacer(1, 5))
                story.append(Paragraph("<b>Investigations Ordered Checklist:</b> " + "  |  ".join(f"[ ] {self._esc(t)}" for t in rx.investigations), body_style))

        # 7. Diet & Care & Red Flags
        if context.include_diet and context.diet_plan:
            dp = context.diet_plan
            lines = []
            if dp.hydration_advice:
                lines.append(self._esc(dp.hydration_advice))
            if dp.foods_to_avoid:
                lines.append("Avoid during recovery: " + ", ".join(self._esc(x) for x in dp.foods_to_avoid))
            if lines:
                story.append(Paragraph("Clinical Nutrition &amp; Hydration", section_style))
                for ln in lines:
                    story.append(Paragraph(f"• {ln}", body_style))

        if context.include_care and context.care_instructions:
            ci = context.care_instructions
            if ci.lifestyle_recommendations:
                story.append(Paragraph("Home Care &amp; Lifestyle Plan", section_style))
                for rec in ci.lifestyle_recommendations:
                    story.append(Paragraph(f"+ {self._esc(rec)}", body_style))
            if ci.warning_signs:
                story.append(Spacer(1, 4))
                warn_lines = "<br/>".join(f"! {self._esc(ws)}" for ws in ci.warning_signs)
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
