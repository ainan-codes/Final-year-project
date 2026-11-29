"""Report schemas."""

from datetime import datetime
from enum import Enum
from typing import Any, Optional, Union
from uuid import UUID

from pydantic import BaseModel, Field


class ReportType(str, Enum):
    """Supported report types."""

    FULL = "full"
    PRESCRIPTION = "prescription"
    DIET = "diet"
    CARE = "care"
    PRESCRIPTION_ONLY = "prescription_only"
    DIET_ONLY = "diet_only"
    CARE_ONLY = "care_only"


class ReportRequest(BaseModel):
    """Schema for requesting report generation."""

    visit_id: UUID
    report_type: str = Field(
        default="full",
        pattern="^(full|prescription|diet|care|prescription_only|diet_only|care_only)$",
    )
    format: str = Field(default="pdf", pattern="^(pdf|html)$")
    include_sections: Optional[list[str]] = None
    include_prescription: bool = True
    include_diet_plan: bool = True
    include_care_instructions: bool = True
    include_hindi: bool = True
    qr_verification: bool = True


class ReportUpdate(BaseModel):
    """Schema for editing clinical content and medications on a generated report."""

    diagnosis: Optional[str] = None
    icd_code: Optional[str] = None
    chief_complaint: Optional[str] = None
    vitals: Optional[Union[dict[str, Any], str]] = None
    clinical_notes: Optional[str] = None
    medications: Optional[list[dict[str, Any]]] = None
    injections: Optional[list[dict[str, Any]]] = None
    investigations: Optional[list[str]] = None
    dietary_advice: Optional[Union[str, dict[str, Any], list[str]]] = None
    care_instructions: Optional[Union[str, list[str]]] = None
    follow_up: Optional[str] = None
    red_flags: Optional[Union[str, list[str]]] = None
    status: Optional[str] = Field(None, pattern="^(pending|draft|completed|signed|failed)$")


class ReportMetadata(BaseModel):
    """Metadata embedded in or returned alongside a generated report."""

    report_id: str
    generated_at: datetime
    doctor_name: str
    patient_name: str
    hospital_name: Optional[str] = None
    patient_id: Optional[str] = None
    qr_code_url: Optional[str] = None


class ReportGenerateResponse(BaseModel):
    """Response schema for report generation."""

    report_id: UUID
    report_number: str
    download_url: str
    preview_url: str
    expires_at: Optional[datetime] = None


class ReportResponse(BaseModel):
    """Response schema for a report (with optional hydrated clinical context)."""

    id: UUID
    report_number: Optional[str] = None
    report_id: Optional[str] = None
    visit_id: UUID
    report_type: str
    pdf_url: Optional[str] = None
    preview_url: Optional[str] = None
    pdf_download_url: Optional[str] = None
    qr_code_data: Optional[str] = None
    checksum: Optional[str] = None
    status: str
    file_path: Optional[str] = None
    created_at: datetime
    downloaded_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None

    # Hydrated clinical snapshot for list & editor pages
    patient_id: Optional[UUID] = None
    patient_name: Optional[str] = None
    patient_id_code: Optional[str] = None
    patient_age: Optional[int] = None
    patient_gender: Optional[str] = None
    patient_phone: Optional[str] = None
    doctor_name: Optional[str] = None
    hospital_name: Optional[str] = None
    visit_date: Optional[datetime] = None
    chief_complaint: Optional[str] = None
    diagnosis: Optional[str] = None
    icd_code: Optional[str] = None
    vitals: Optional[dict[str, Any]] = None
    clinical_notes: Optional[str] = None
    medications: list[dict[str, Any]] = Field(default_factory=list)
    injections: Optional[list[dict[str, Any]]] = None
    investigations: list[str] = Field(default_factory=list)
    dietary_advice: Optional[str] = None
    diet_plan: Optional[dict[str, Any]] = None
    care_instructions: Optional[str] = None
    care_details: Optional[dict[str, Any]] = None
    follow_up: Optional[str] = None
    red_flags: list[str] = Field(default_factory=list)
    transcript: Optional[str] = None

    model_config = {"from_attributes": True}


class ReportListResponse(BaseModel):
    """Response schema for report list."""

    results: list[ReportResponse]
    total: int
    skip: int = 0
    limit: int = 20


# Template context schemas

class HospitalInfo(BaseModel):
    """Hospital/clinic information for report header."""

    name: str
    address: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    logo_url: Optional[str] = None


class DoctorInfo(BaseModel):
    """Doctor information for report header & signature."""

    name: str
    qualification: Optional[str] = None
    registration_no: Optional[str] = None
    department: Optional[str] = None
    phone: Optional[str] = None
    signature_url: Optional[str] = None


class PatientInfo(BaseModel):
    """Patient information for report header."""

    id: str
    name: str
    age: Optional[int] = None
    gender: Optional[str] = None
    blood_group: Optional[str] = None
    phone: Optional[str] = None
    weight_kg: Optional[float] = None
    height_cm: Optional[float] = None
    bmi: Optional[float] = None
    allergies: Optional[list[str]] = None
    chronic_conditions: Optional[list[str]] = None


class MedicationInfo(BaseModel):
    """Medication item for template context."""

    name: str
    type: Optional[str] = None
    generic: Optional[str] = None
    hindi_name: Optional[str] = None
    dosage: Optional[str] = None
    frequency: Optional[str] = None
    times_per_day: Optional[int] = None
    timing: Optional[str] = None
    timing_hindi: Optional[str] = None
    relation_to_food: Optional[str] = None
    duration: Optional[str] = None
    duration_days: Optional[int] = None
    route: Optional[str] = None
    special_instructions: Optional[str] = None
    instructions_hindi: Optional[str] = None
    slot_morning: bool = False
    slot_afternoon: bool = False
    slot_evening: bool = False
    slot_night: bool = False
    slot_as_needed: bool = False
    slot_label: Optional[str] = None


class ScheduleSlotItem(BaseModel):
    """Compact medication entry inside a Morning/Afternoon/Evening/Night schedule box."""

    name: str
    type: Optional[str] = None
    generic: Optional[str] = None
    dosage: Optional[str] = None
    meal_note: Optional[str] = None
    duration: Optional[str] = None
    instructions: Optional[str] = None
    instructions_hindi: Optional[str] = None


class InjectionInfo(BaseModel):
    """Injection item for template context."""

    name: str
    dosage: Optional[str] = None
    frequency: Optional[str] = None
    route: Optional[str] = None
    duration: Optional[str] = None


class PrescriptionInfo(BaseModel):
    """Prescription info for template context."""

    medications: list[MedicationInfo] = []
    daily_schedule: Optional[dict[str, list[ScheduleSlotItem]]] = None
    injections: Optional[list[InjectionInfo]] = None
    investigations: Optional[list[str]] = None
    follow_up_date: Optional[str] = None
    follow_up_notes: Optional[str] = None


class MealInfo(BaseModel):
    """Meal info for diet plan."""

    items: list[str] = []
    timing: Optional[str] = None
    portion_guidance: Optional[str] = None


class DietPlanInfo(BaseModel):
    """Diet plan info for template context."""

    breakfast: Optional[MealInfo] = None
    lunch: Optional[MealInfo] = None
    dinner: Optional[MealInfo] = None
    snacks: Optional[MealInfo] = None
    foods_to_avoid: Optional[list[str]] = None
    hydration_advice: Optional[str] = None
    dietary_restrictions: Optional[list[str]] = None


class ExercisePlanInfo(BaseModel):
    """Exercise plan info for template context."""

    type: Optional[list[str]] = None
    frequency: Optional[str] = None
    duration: Optional[str] = None
    precautions: Optional[list[str]] = None


class CareInstructionsInfo(BaseModel):
    """Care instructions info for template context."""

    lifestyle_recommendations: Optional[list[str]] = None
    exercise_plan: Optional[ExercisePlanInfo] = None
    sleep_recommendations: Optional[str] = None
    stress_management: Optional[str] = None
    warning_signs: Optional[list[str]] = None
    when_to_seek_help: Optional[list[str]] = None
    additional_notes: Optional[str] = None


class ReportTemplateContext(BaseModel):
    """Complete context passed into report HTML & PDF rendering."""

    hospital: Optional[HospitalInfo] = None
    doctor: DoctorInfo
    patient: PatientInfo
    chief_complaint: Optional[str] = None
    diagnosis: Optional[str] = None
    icd_code: Optional[str] = None
    vitals: Optional[dict[str, Any]] = None
    clinical_notes: Optional[str] = None
    prescription: Optional[PrescriptionInfo] = None
    diet_plan: Optional[DietPlanInfo] = None
    care_instructions: Optional[CareInstructionsInfo] = None
    visit_date: str
    visit_number: Optional[str] = None
    report_id: str
    report_number: str
    report_type: str = "full"
    report_status: str = "completed"
    checksum: Optional[str] = None
    qr_code_url: Optional[str] = None
    include_prescription: bool = True
    include_diet: bool = True
    include_care: bool = True
