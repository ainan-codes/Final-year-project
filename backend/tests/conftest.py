"""Pytest configuration and isolated async SQLite/Postgres fixtures."""

import asyncio
import os
from typing import AsyncGenerator, Generator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

# Force deterministic offline test environment before app imports (ignores developer .env API keys)
os.environ.setdefault("DEBUG", "false")
os.environ["AUTO_SEED_DEMO_DATA"] = "false"
os.environ["GROQ_API_KEY"] = ""
os.environ["GROQ_API_KEYS"] = ""
os.environ["GEMINI_API_KEY"] = ""
os.environ["GEMINI_API_KEYS"] = ""
os.environ["OLLAMA_BASE_URL"] = ""
os.environ["WHISPER_MODEL"] = "base"
os.environ["STT_PROVIDER_ORDER"] = "local,groq,google"
os.environ["WHISPER_LOCAL_ONLY"] = "true"

from app.core.config import settings
from app.db.session import get_db
from app.main import app
from app.models import Base

if settings.is_sqlite:
    TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"
else:
    TEST_DATABASE_URL = (
        settings.DATABASE_URL.replace("/medinote", "/test_medinote")
        if "test_medinote" not in settings.DATABASE_URL
        else settings.DATABASE_URL
    )


@pytest.fixture(scope="session")
def event_loop() -> Generator[asyncio.AbstractEventLoop, None, None]:
    """Create an event loop for the test session."""
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Create a fresh isolated database and session for every individual test."""
    kwargs: dict = {"echo": False}
    if TEST_DATABASE_URL.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        kwargs["poolclass"] = StaticPool

    engine = create_async_engine(TEST_DATABASE_URL, **kwargs)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )

    async with session_factory() as session:
        yield session

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Create a test HTTP client bound to the isolated test DB session."""

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        yield client

    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def authenticated_client(
    db_session: AsyncSession,
) -> AsyncGenerator[AsyncClient, None]:
    """Create an isolated authenticated test client (without mutating `client` headers)."""

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as auth_client:
        register_data = {
            "email": "test@example.com",
            "password": "TestPass123!",
            "name": "Test Doctor",
        }
        await auth_client.post("/api/v1/auth/register", json=register_data)

        login_data = {
            "username": "test@example.com",
            "password": "TestPass123!",
        }
        response = await auth_client.post(
            "/api/v1/auth/login",
            data=login_data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        tokens = response.json()
        auth_client.headers["Authorization"] = f"Bearer {tokens['access_token']}"

        yield auth_client
