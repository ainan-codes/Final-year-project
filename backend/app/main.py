"""MediNote-AI Backend Application Entry Point."""

import asyncio
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.logging import get_logger, setup_logging
from app.core.middleware import RequestLoggingMiddleware, SecurityHeadersMiddleware
from app.db.session import init_db

# Setup logging
setup_logging()
logger = get_logger(__name__)


async def _warmup_whisper_background() -> None:
    """Pre-load streaming and primary Whisper models + CTranslate2 buffers in background."""
    try:
        from app.services.speech_to_text import get_stt_service

        stt = get_stt_service("en")
        await asyncio.to_thread(stt.stream_whisper_service.warmup)
        logger.info(
            "Whisper streaming model warmed in memory",
            model=stt.stream_whisper_service.model_size,
            device=stt.stream_whisper_service.device,
        )
        if stt.whisper_service.model_size != stt.stream_whisper_service.model_size:
            await asyncio.to_thread(stt.whisper_service.warmup)
            logger.info(
                "Whisper high-accuracy model warmed in memory",
                model=stt.whisper_service.model_size,
                device=stt.whisper_service.device,
            )
    except Exception as exc:
        logger.warning("Background Whisper warmup skipped", error=str(exc))


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler."""
    logger.info(
        "Starting application",
        app_name=settings.APP_NAME,
        version=settings.APP_VERSION,
        debug=settings.DEBUG,
    )
    await init_db()
    warmup_task = None
    if "pytest" not in sys.modules:
        warmup_task = asyncio.create_task(_warmup_whisper_background())
    yield
    if warmup_task and not warmup_task.done():
        warmup_task.cancel()
    logger.info("Shutting down application")


# Create FastAPI application
app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="AI-Powered Healthcare Documentation Platform",
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
    openapi_url="/api/v1/openapi.json" if settings.DEBUG else None,
    lifespan=lifespan,
)

# Add middlewares
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RequestLoggingMiddleware)

# Configure CORS safely (explicit dev/configured origins; avoid wildcard with credentials)
_dev_cors_origins = list(
    dict.fromkeys(
        [
            *settings.cors_origins_list,
            settings.FRONTEND_URL.rstrip("/"),
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:3001",
            "http://127.0.0.1:3001",
        ]
    )
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_dev_cors_origins if settings.DEBUG else settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "Origin", "X-Requested-With", "Cache-Control"],
)

# Include API routes
app.include_router(api_router, prefix="/api/v1")


@app.get("/")
async def root():
    """Root endpoint."""
    return {
        "name": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "status": "running",
        "docs": "/docs" if settings.DEBUG else None,
    }


@app.get("/health")
async def health_check():
    """Health check endpoint for load balancers and monitoring."""
    return {
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "version": settings.APP_VERSION,
    }
