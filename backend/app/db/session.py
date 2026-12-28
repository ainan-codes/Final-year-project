"""Database session configuration with async support."""

from typing import Any, AsyncGenerator

from sqlalchemy import inspect, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings


def _build_engine_kwargs() -> dict[str, Any]:
    """Build dialect-appropriate async engine options."""
    kwargs: dict[str, Any] = {
        "echo": settings.DEBUG,
        "future": True,
        "pool_pre_ping": not settings.is_sqlite,
    }
    if settings.is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False}
        kwargs["poolclass"] = NullPool
    else:
        kwargs["connect_args"] = {"timeout": 1.0}
        if settings.DEBUG:
            kwargs["poolclass"] = NullPool
    return kwargs


# Create async engine
engine = create_async_engine(
    settings.DATABASE_URL,
    **_build_engine_kwargs(),
)

# Session factory
async_session_maker = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


async def _migrate_sqlite_patient_phone_index(conn: Any) -> None:
    """Drop legacy unique constraint on patients.phone_primary so archived patients do not block reuse."""
    from sqlalchemy import text

    idx_rows = (
        await conn.execute(
            text(
                "SELECT name, sql FROM sqlite_master "
                "WHERE type='index' AND tbl_name='patients'"
            )
        )
    ).fetchall()
    for idx_name, idx_sql in idx_rows:
        if idx_name == "ix_patients_phone_primary" and idx_sql and "UNIQUE" in idx_sql.upper():
            await conn.execute(text("DROP INDEX IF EXISTS ix_patients_phone_primary"))
            await conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_patients_phone_primary ON patients (phone_primary)")
            )


async def init_db() -> None:
    """Create database schema on SQLite/local startups and seed demo doctor if enabled."""
    import app.models  # noqa: F401 - register all ORM models with Base.metadata
    from app.models.base import Base

    if settings.is_sqlite:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            columns = await conn.run_sync(lambda db: inspect(db).get_columns("visits"))
            if "source_transcript" not in {column["name"] for column in columns}:
                await conn.execute(text("ALTER TABLE visits ADD COLUMN source_transcript TEXT"))
            await _migrate_sqlite_patient_phone_index(conn)

    if settings.AUTO_SEED_DEMO_DATA:
        await _seed_default_doctor()
        await _seed_default_patients()


async def _seed_default_doctor() -> None:
    """Ensure the default clinician account exists in the database for local/offline mode."""
    from app.core.security import get_password_hash
    from app.models.user import User

    async with async_session_maker() as session:
        result = await session.execute(select(User).where(User.email == "doctor@hospital.com"))
        if result.scalar_one_or_none() is None:
            doctor = User(
                email="doctor@hospital.com",
                hashed_password=get_password_hash("DoctorPass123!"),
                name="Dr. Rajesh Sharma",
                phone="+919876543210",
                hospital_name="MediNote Care Clinic",
                hospital_address="123 Health Avenue, Bengaluru",
                qualification="MBBS, MD (General Medicine)",
                registration_number="MCI-12345",
                department="Internal Medicine",
                is_active=True,
                is_verified=True,
            )
            session.add(doctor)
            await session.commit()


async def _seed_default_patients() -> None:
    """Seed starter demo patients on first fresh launch so charts work immediately without Docker."""
    from datetime import date
    from app.models.patient import Patient

    async with async_session_maker() as session:
        existing = await session.execute(select(Patient.id).limit(1))
        if existing.scalar_one_or_none() is not None:
            return

        starter_patients = [
            Patient(
                patient_id="PAT-2026-00001",
                first_name="Rahul",
                last_name="Sharma",
                date_of_birth=date(1988, 5, 14),
                gender="male",
                blood_group="O+",
                phone_primary="+919811100001",
                email="rahul.sharma@example.com",
                allergies=["Penicillin"],
                chronic_conditions=["Mild Asthma"],
                current_medications=[],
                status="active",
            ),
            Patient(
                patient_id="PAT-2026-00002",
                first_name="Priya",
                last_name="Nair",
                date_of_birth=date(1993, 9, 21),
                gender="female",
                blood_group="B+",
                phone_primary="+919811100002",
                email="priya.nair@example.com",
                allergies=[],
                chronic_conditions=[],
                current_medications=[],
                status="active",
            ),
        ]
        session.add_all(starter_patients)
        await session.commit()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency to get database session."""
    async with async_session_maker() as session:
        try:
            yield session
        except Exception:
            try:
                await session.rollback()
            except Exception:
                pass
            raise
        finally:
            try:
                await session.close()
            except Exception:
                pass
