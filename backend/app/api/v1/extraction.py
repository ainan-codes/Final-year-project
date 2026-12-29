"""AI Extraction API endpoints."""

import logging

from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Body, HTTPException, status
from pydantic import BaseModel

from app.api.deps import CurrentUser, DBSession
from app.schemas.extraction import (
    BMIResult,
    CareInstructionsExtracted,
    DietPlanExtracted,
    ExtractionRequest,
    ExtractionResponse,
    PatientDetailsExtracted,
    PrescriptionExtracted,
    SymptomsExtracted,
)
from app.services.extraction import ExtractionService, calculate_bmi


class VisitExtractBody(BaseModel):
    """Optional request payload when extracting from a live/edited transcript."""

    transcript: Optional[str] = None
    language: Optional[str] = None
    vitals: Optional[dict[str, Any]] = None
    diagnosis: Optional[str] = None
    clinical_notes: Optional[str] = None

router = APIRouter(prefix="/extraction", tags=["AI Extraction"])
logger = logging.getLogger(__name__)


@router.post("/full", response_model=ExtractionResponse)
@router.post("/all", response_model=ExtractionResponse)
async def extract_full(
    request: ExtractionRequest,
    db: DBSession,
    current_user: CurrentUser,
):
    """
    Extract all medical data from a transcript.

    Extracts:
    - Patient details (name, age, gender, vitals, allergies)
    - Symptoms and chief complaint
    - Prescription (medications, injections, investigations, follow-up)
    - Diet plan (meals, foods to avoid, hydration)
    - Care instructions (lifestyle, exercise, warning signs)

    Also calculates BMI if weight and height are found.

    **Request:**
    - **transcript**: The conversation transcript (required, min 10 chars)
    - **visit_id**: Optional visit ID to save extracted data
    - **language**: Language of transcript (default: en)
    - **extract_***: Flags to control what to extract

    **Response:**
    - Extracted data for each category
    - Confidence scores (0-1) for each extraction
    - requires_review flag if confidence is low
    """
    service = ExtractionService(db)

    if request.visit_id:
        from sqlalchemy import select
        from app.models.visit import Visit

        visit_res = await db.execute(select(Visit).where(Visit.id == request.visit_id))
        target_visit = visit_res.scalar_one_or_none()
        if not target_visit:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Visit {request.visit_id} not found",
            )
        if target_visit.doctor_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to modify this consultation visit",
            )

    try:
        extraction = await service.extract_all(request)

        # If visit_id provided, save to database
        if request.visit_id:
            target_visit.source_transcript = request.transcript
            if not await service.save_extraction_to_visit(request.visit_id, extraction):
                raise HTTPException(status_code=500, detail="Could not save the extracted visit")

        return extraction

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Full extraction failed: %s", type(e).__name__)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Extraction failed. Please retry.",
        )


@router.post("/patient-details", response_model=PatientDetailsExtracted)
async def extract_patient_details(
    transcript: str,
    current_user: CurrentUser,
):
    """
    Extract only patient details from a transcript.

    Returns patient name, age, gender, weight, height, allergies, etc.
    """
    service = ExtractionService()
    result, confidence = await service._extract_patient_details(transcript)

    if not result:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Could not extract patient details from transcript",
        )

    return result


@router.post("/symptoms", response_model=SymptomsExtracted)
async def extract_symptoms(
    transcript: str,
    current_user: CurrentUser,
):
    """
    Extract only symptoms from a transcript.

    Returns chief complaint, symptoms list with severity/duration, and history.
    """
    service = ExtractionService()
    result, confidence = await service._extract_symptoms(transcript)

    if not result:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Could not extract symptoms from transcript",
        )

    return result


@router.post("/prescription", response_model=PrescriptionExtracted)
async def extract_prescription(
    transcript: str,
    current_user: CurrentUser,
):
    """
    Extract only prescription from a transcript.

    Returns medications, injections, investigations, and follow-up details.
    """
    service = ExtractionService()
    result, confidence = await service._extract_prescription(transcript)

    if not result:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Could not extract prescription from transcript",
        )

    return result


@router.post("/diet-plan", response_model=DietPlanExtracted)
async def extract_diet_plan(
    transcript: str,
    current_user: CurrentUser,
):
    """
    Extract only diet plan from a transcript.

    Returns meal plans, foods to avoid, and hydration advice.
    """
    service = ExtractionService()
    result, confidence = await service._extract_diet_plan(transcript)

    if not result:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Could not extract diet plan from transcript",
        )

    return result


@router.post("/care-instructions", response_model=CareInstructionsExtracted)
async def extract_care_instructions(
    transcript: str,
    current_user: CurrentUser,
):
    """
    Extract only care instructions from a transcript.

    Returns lifestyle recommendations, exercise plan, and warning signs.
    """
    service = ExtractionService()
    result, confidence = await service._extract_care_instructions(transcript)

    if not result:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Could not extract care instructions from transcript",
        )

    return result


@router.post("/bmi", response_model=BMIResult)
async def calculate_bmi_endpoint(
    weight_kg: float,
    height_cm: float,
    current_user: CurrentUser,
):
    """
    Calculate BMI from weight and height.

    - **weight_kg**: Weight in kilograms (required)
    - **height_cm**: Height in centimeters (required)

    Returns BMI value and category (Underweight/Normal/Overweight/Obese).
    """
    if weight_kg <= 0 or weight_kg > 500:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid weight: must be between 0 and 500 kg",
        )

    if height_cm <= 0 or height_cm > 300:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid height: must be between 0 and 300 cm",
        )

    return calculate_bmi(weight_kg, height_cm)


@router.post("/visit/{visit_id}/extract")
async def extract_and_save_to_visit(
    visit_id: UUID,
    db: DBSession,
    current_user: CurrentUser,
    body: Optional[VisitExtractBody] = Body(default=None),
):
    """
    Extract data from a live/edited transcript or saved visit recording and persist to DB.
    """
    from sqlalchemy import select
    from app.models.recording import Recording
    from app.models.visit import Visit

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
            detail="Not authorized to extract data for this consultation visit",
        )

    transcript_text = (body.transcript or "").strip() if body and body.transcript else ""
    lang = (body.language if body and body.language else None) or "en"

    recording_result = await db.execute(
        select(Recording)
        .where(Recording.visit_id == visit_id)
        .order_by(Recording.created_at.desc())
    )
    recording = recording_result.scalars().first()

    if not transcript_text:
        transcript_text = visit.source_transcript or (recording.transcript if recording else None)
        if not transcript_text:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No transcript found for visit {visit_id}",
            )
        lang = (recording.language if recording else None) or lang
    elif recording and recording.transcript != transcript_text:
        recording.transcript = transcript_text

    if len(transcript_text.strip()) < 10:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Transcript is too short to extract clinical data (minimum 10 characters)",
        )

    request = ExtractionRequest(
        transcript=transcript_text,
        visit_id=visit_id,
        language=lang,
    )

    service = ExtractionService(db)
    extraction = await service.extract_all(request)

    visit.source_transcript = transcript_text
    saved = await service.save_extraction_to_visit(
        visit_id=visit_id,
        extraction=extraction,
        override_vitals=body.vitals if body else None,
        override_diagnosis=body.diagnosis if body else None,
        override_notes=body.clinical_notes if body else None,
    )

    if not saved:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to save extraction results",
        )

    return {
        "visit_id": str(visit_id),
        "extraction": extraction,
        "saved": True,
    }
