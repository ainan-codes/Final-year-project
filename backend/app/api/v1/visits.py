"""Visit management API endpoints."""

from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DBSession
from app.models.patient import Patient
from app.models.visit import Visit
from app.repositories.visit import VisitRepository
from app.schemas.visit import VisitCreate, VisitListResponse, VisitResponse, VisitUpdate

router = APIRouter(prefix="/visits", tags=["Visits"])


@router.post("", response_model=VisitResponse, status_code=status.HTTP_201_CREATED)
async def create_visit(
    data: VisitCreate,
    current_user: CurrentUser,
    db: DBSession,
):
    """Create a real consultation visit linked to an existing patient and current doctor."""
    patient_res = await db.execute(select(Patient).where(Patient.id == data.patient_id))
    patient = patient_res.scalar_one_or_none()
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Patient {data.patient_id} not found",
        )

    visit_repo = VisitRepository(db)
    visit_number = await visit_repo.generate_visit_number()

    visit = Visit(
        visit_number=visit_number,
        patient_id=data.patient_id,
        doctor_id=current_user.id,
        visit_date=datetime.now(timezone.utc),
        chief_complaint=data.chief_complaint,
        symptoms=[s.model_dump() for s in data.symptoms] if data.symptoms else None,
        diagnosis=data.diagnosis,
        notes=data.notes,
        vitals=data.vitals.model_dump(exclude_none=True) if data.vitals else None,
        status="in_progress",
    )
    db.add(visit)
    await db.commit()
    await db.refresh(visit)
    return VisitResponse.model_validate(visit, from_attributes=True)


@router.get("", response_model=VisitListResponse)
async def list_visits(
    current_user: CurrentUser,
    db: DBSession,
    patient_id: Optional[UUID] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
):
    """List consultation visits with pagination and optional patient/status filters."""
    query = select(Visit).where(Visit.doctor_id == current_user.id)
    count_query = select(func.count(Visit.id)).where(Visit.doctor_id == current_user.id)

    if patient_id:
        query = query.where(Visit.patient_id == patient_id)
        count_query = count_query.where(Visit.patient_id == patient_id)
    if status_filter:
        query = query.where(Visit.status == status_filter)
        count_query = count_query.where(Visit.status == status_filter)

    total = (await db.execute(count_query)).scalar() or 0
    rows = (
        await db.execute(query.order_by(Visit.visit_date.desc()).offset(skip).limit(limit))
    ).scalars().all()

    return VisitListResponse(
        results=[VisitResponse.model_validate(v, from_attributes=True) for v in rows],
        total=total,
        skip=skip,
        limit=limit,
    )


@router.get("/{visit_id}")
async def get_visit(
    visit_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
) -> dict[str, Any]:
    """Get a single consultation visit with patient, recording, prescription, and report links."""
    result = await db.execute(
        select(Visit)
        .options(
            selectinload(Visit.patient),
            selectinload(Visit.doctor),
            selectinload(Visit.recording),
            selectinload(Visit.prescription),
            selectinload(Visit.diet_plan),
            selectinload(Visit.care_instructions),
            selectinload(Visit.reports),
        )
        .where(Visit.id == visit_id)
    )
    visit = result.scalar_one_or_none()
    if not visit:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Visit {visit_id} not found",
        )
    if visit.doctor_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this consultation visit",
        )

    latest_report = visit.reports[0] if visit.reports else None
    vitals_dict = dict(visit.vitals) if isinstance(visit.vitals, dict) else {}
    return {
        "id": str(visit.id),
        "visit_number": visit.visit_number,
        "patient_id": str(visit.patient_id),
        "doctor_id": str(visit.doctor_id),
        "visit_date": visit.visit_date.isoformat() if visit.visit_date else None,
        "chief_complaint": visit.chief_complaint,
        "symptoms": visit.symptoms,
        "diagnosis": visit.diagnosis,
        "diagnosis_code": vitals_dict.get("icd_code"),
        "notes": visit.notes,
        "vitals": visit.vitals,
        "status": visit.status,
        "created_at": visit.created_at.isoformat() if visit.created_at else None,
        "patient": {
            "id": str(visit.patient.id),
            "patient_id": visit.patient.patient_id,
            "name": visit.patient.name,
            "age": visit.patient.age,
            "gender": visit.patient.gender,
            "phone": visit.patient.phone,
            "allergies": visit.patient.allergies or [],
            "chronic_conditions": visit.patient.chronic_conditions or [],
        }
        if visit.patient
        else None,
        "doctor": {
            "id": str(visit.doctor.id),
            "name": visit.doctor.name,
            "hospital_name": visit.doctor.hospital_name,
        }
        if visit.doctor
        else None,
        "has_recording": visit.recording is not None,
        "recording_id": str(visit.recording.id) if visit.recording else None,
        "recording_language": visit.recording.language if visit.recording else None,
        "transcript": visit.source_transcript or (visit.recording.transcript if visit.recording else None),
        "has_prescription": visit.prescription is not None,
        "medications": visit.prescription.medications if visit.prescription else [],
        "investigations": visit.prescription.investigations if visit.prescription else [],
        "follow_up_notes": visit.prescription.follow_up_notes if visit.prescription else None,
        "has_diet_plan": visit.diet_plan is not None,
        "diet_plan": {
            "hydration_advice": visit.diet_plan.hydration_advice,
            "foods_to_avoid": visit.diet_plan.foods_to_avoid,
        }
        if visit.diet_plan
        else None,
        "has_care_instructions": visit.care_instructions is not None,
        "care_instructions": {
            "lifestyle_recommendations": visit.care_instructions.lifestyle_recommendations,
            "warning_signs": visit.care_instructions.warning_signs,
            "additional_notes": visit.care_instructions.additional_notes,
        }
        if visit.care_instructions
        else None,
        "latest_report_id": str(latest_report.id) if latest_report else None,
        "latest_report_number": latest_report.report_number if latest_report else None,
        "reports": [
            {
                "id": str(r.id),
                "report_number": r.report_number,
                "report_type": r.report_type,
                "status": r.status,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in (visit.reports or [])
        ],
    }


@router.patch("/{visit_id}", response_model=VisitResponse)
async def update_visit(
    visit_id: UUID,
    data: VisitUpdate,
    current_user: CurrentUser,
    db: DBSession,
):
    """Update clinical visit metadata, vitals, diagnosis, or status."""
    result = await db.execute(select(Visit).where(Visit.id == visit_id))
    visit = result.scalar_one_or_none()
    if not visit:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Visit {visit_id} not found",
        )
    if visit.doctor_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to modify this consultation visit",
        )

    updates = data.model_dump(exclude_unset=True)
    if "symptoms" in updates and updates["symptoms"] is not None:
        updates["symptoms"] = [s.model_dump() if hasattr(s, "model_dump") else s for s in updates["symptoms"]]
    if "vitals" in updates and updates["vitals"] is not None:
        v_obj = updates["vitals"]
        updates["vitals"] = v_obj.model_dump(exclude_none=True) if hasattr(v_obj, "model_dump") else v_obj

    for field, val in updates.items():
        setattr(visit, field, val)

    await db.commit()
    await db.refresh(visit)
    return VisitResponse.model_validate(visit, from_attributes=True)
