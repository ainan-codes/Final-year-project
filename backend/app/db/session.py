"""Database session configuration with async support."""

from typing import Any, AsyncGenerator

from sqlalchemy import select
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


async def init_db() -> None:
    """Create database schema on SQLite/local startups and seed demo doctor if enabled."""
    import app.models  # noqa: F401 - register all ORM models with Base.metadata
    from app.models.base import Base

    if settings.is_sqlite:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    if settings.AUTO_SEED_DEMO_DATA:
        await _seed_default_doctor()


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
