"""Patient service."""

import uuid
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AlreadyExistsError, NotFoundError
from app.models.patient import Patient
from app.models.visit import Visit
from app.repositories.patient import PatientRepository
from app.schemas.patient import PatientCreate, PatientUpdate

class PatientService:
    """Service for patient operations."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.repository = PatientRepository(db)

    async def create(self, data: PatientCreate, doctor_id: UUID) -> Patient:
        """Create a new patient."""
        # Check for duplicate phone number
        is_dup = await self.check_duplicate_phone(data.phone_primary)
        if is_dup:
            raise AlreadyExistsError(
                f"Patient with phone number {data.phone_primary}"
            )

        # Generate patient ID
        patient_id = await self.repository.generate_patient_id()

        # Create patient
        patient_data = data.model_dump()

        # Convert nested schemas to dict
        if patient_data.get("address"):
            patient_data["address"] = (
                patient_data["address"].model_dump()
                if hasattr(patient_data["address"], "model_dump")
                else patient_data["address"]
            )
        if patient_data.get("emergency_contact"):
            patient_data["emergency_contact"] = (
                patient_data["emergency_contact"].model_dump()
                if hasattr(patient_data["emergency_contact"], "model_dump")
                else patient_data["emergency_contact"]
            )

        patient = Patient(
            id=uuid.uuid4(),
            patient_id=patient_id,
            created_at=datetime.now(timezone.utc),
            status="active",
            **patient_data,
        )

        try:
            self.db.add(patient)
            await self.db.commit()
            await self.db.refresh(patient)
        except IntegrityError as exc:
            await self.db.rollback()
            if await self.check_duplicate_phone(data.phone_primary):
                raise AlreadyExistsError(f"Patient with phone number {data.phone_primary}") from exc
            raise

        return patient

    async def get_by_id(self, patient_uuid: UUID) -> Patient:
        """Get patient by UUID."""
        patient = await self.repository.get(patient_uuid)
        if patient:
            return patient
        raise NotFoundError("Patient", str(patient_uuid))

    async def get_by_patient_id(self, patient_id: str) -> Patient:
        """Get patient by patient_id (PAT-YYYY-XXXXX)."""
        patient = await self.repository.get_by_patient_id(patient_id)
        if patient:
            return patient
        raise NotFoundError("Patient", patient_id)

    async def get_all(
        self,
        skip: int = 0,
        limit: int = 20,
        status: Optional[str] = None,
        search: str = "",
    ) -> tuple[list[Patient], int]:
        filters = [Patient.status == status] if status and status != "all" else []
        if status is None:
            filters.append(Patient.status != "archived")
        if term := search.strip():
            filters.append(or_(
                (Patient.first_name + " " + Patient.last_name).icontains(term, autoescape=True),
                Patient.phone_primary.icontains(term, autoescape=True),
                Patient.patient_id.icontains(term, autoescape=True),
            ))
        total = await self.db.scalar(select(func.count(Patient.id)).where(*filters))
        rows = await self.db.scalars(
            select(Patient).where(*filters).order_by(Patient.created_at.desc(), Patient.id)
            .offset(skip).limit(limit)
        )
        return list(rows), total or 0

    async def update(self, patient_uuid: UUID, data: PatientUpdate) -> Patient:
        """Update a patient."""
        patient = await self.get_by_id(patient_uuid)

        # Update fields
        update_data = data.model_dump(exclude_unset=True)

        # Convert nested schemas to dict if present
        if "address" in update_data and update_data["address"]:
            update_data["address"] = (
                update_data["address"].model_dump()
                if hasattr(update_data["address"], "model_dump")
                else update_data["address"]
            )
        if "emergency_contact" in update_data and update_data["emergency_contact"]:
            update_data["emergency_contact"] = (
                update_data["emergency_contact"].model_dump()
                if hasattr(update_data["emergency_contact"], "model_dump")
                else update_data["emergency_contact"]
            )

        for field, value in update_data.items():
            setattr(patient, field, value)

        await self.db.commit()
        await self.db.refresh(patient)

        return patient

    async def delete(self, patient_uuid: UUID) -> None:
        """Delete a patient (soft delete by setting status to archived)."""
        patient = await self.get_by_id(patient_uuid)
        patient.status = "archived"
        await self.db.commit()

    async def search(
        self,
        query: str,
        skip: int = 0,
        limit: int = 20,
        status: Optional[str] = None,
    ) -> tuple[list[Patient], int]:
        return await self.get_all(skip, limit, status, query)

    async def check_duplicate_phone(self, phone: str, exclude_id: Optional[UUID] = None) -> bool:
        """Check if a phone number already exists (handles '+' decoded as space in query params)."""
        cleaned = (phone or "").strip()
        candidates = [cleaned]
        if cleaned and not cleaned.startswith("+") and cleaned.isdigit():
            candidates.append(f"+{cleaned}")
        if (phone or "").startswith(" ") and cleaned:
            candidates.append(f"+{cleaned}")

        for cand in candidates:
            patient = await self.repository.get_by_phone(cand)
            if patient and (not exclude_id or patient.id != exclude_id):
                return True
        return False

    async def get_patient_history(
        self,
        patient_uuid: UUID,
        doctor_id: UUID,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[Visit], int]:
        """Get patient visit history."""
        patient = await self.get_by_id(patient_uuid)

        query = (
            select(Visit)
            .where(Visit.patient_id == patient.id, Visit.doctor_id == doctor_id)
            .order_by(Visit.visit_date.desc())
            .offset(skip)
            .limit(limit)
        )
        result = await self.db.execute(query)
        visits = list(result.scalars().all())

        count_result = await self.db.execute(
            select(func.count())
            .select_from(Visit)
            .where(Visit.patient_id == patient.id, Visit.doctor_id == doctor_id)
        )
        total = count_result.scalar_one()

        return visits, total
