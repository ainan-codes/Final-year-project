"""Application configuration using Pydantic Settings."""

from functools import lru_cache
from typing import Any, Optional

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    APP_NAME: str = "MediNote-AI"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"
    ALLOWED_HOSTS: str = "localhost,127.0.0.1"
    CORS_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000"
    FRONTEND_URL: str = "http://localhost:3000"

    # Database (defaults to local SQLite for zero-Docker offline runs; overridden by env in Docker)
    DATABASE_URL: str = "sqlite+aiosqlite:///./medilab_local.db"
    AUTO_SEED_DEMO_DATA: bool = True

    @field_validator("DEBUG", mode="before")
    @classmethod
    def parse_debug_flag(cls, v: Any) -> bool:
        """Accept common OS DEBUG strings such as 'release' or 'debug' without crashing."""
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            normalized = v.strip().lower()
            if normalized in {"1", "true", "yes", "on", "debug", "dev", "development"}:
                return True
            if normalized in {"0", "false", "no", "off", "release", "prod", "production", ""}:
                return False
        return bool(v)

    # Redis
    REDIS_URL: str = "redis://localhost:6379"

    # Security
    SECRET_KEY: str = "change_this_in_production"
    JWT_SECRET_KEY: str = "change_this_in_production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # External APIs / Local LLM (cascade order configurable via LLM_PROVIDER_ORDER)
    GROQ_API_KEY: Optional[str] = None
    GROQ_API_KEYS: str = ""  # Optional comma/space-separated Groq API keys for failover rotation
    GROQ_MODEL: str = "openai/gpt-oss-120b"
    GROQ_WHISPER_MODEL: str = "whisper-large-v3"
    DEEPGRAM_API_KEY: Optional[str] = None
    DEEPGRAM_API_KEYS: str = ""
    GEMINI_API_KEY: Optional[str] = None
    GEMINI_API_KEYS: str = ""  # Optional comma/space-separated Gemini API keys (2-3 backup keys supported)
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    GOOGLE_APPLICATION_CREDENTIALS: Optional[str] = None
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "llama3.2:3b"
    LLM_PROVIDER_ORDER: str = "ollama,groq,gemini,deterministic"

    # Open-Source Whisper Settings (local-first large-v3 for high-spec laptops; Groq Cloud backup)
    STT_PROVIDER_ORDER: str = "groq,deepgram,sarvam,local,google"
    
    # Sarvam AI Real-time STT
    SARVAM_API_KEY: Optional[str] = None
    SARVAM_MODEL: str = "saarunspeech:latest"
    
    WHISPER_MODEL: str = "large-v3"  # tiny, base, small, medium, large, large-v3 (auto-adapts on low-RAM CPUs)
    WHISPER_AUTO_UPGRADE: bool = True  # Auto-tier between large-v3 (GPU/12GB+ RAM) and small/base on modest CPUs
    WHISPER_STREAM_MODEL: str = "tiny"  # ultra-fast model for low-latency CPU live streaming
    WHISPER_DEVICE: str = "auto"  # auto, cuda, cpu
    WHISPER_COMPUTE_TYPE: str = "auto"  # auto, float16, int8, int8_float32
    WHISPER_LANGUAGE: Optional[str] = None  # None for auto-detect or en, hi, ta, etc.
    WHISPER_BEAM_SIZE: int = 1
    WHISPER_VAD_FILTER: bool = True
    WHISPER_CPU_THREADS: int = 0  # 0 = auto-detect optimal CPU threads (up to 8)
    WHISPER_LOCAL_ONLY: bool = False
    MAX_AUDIO_UPLOAD_MB: int = 1024  # Supports 1+ hour consultation audio uploads cleanly

    # Storage
    STORAGE_BACKEND: str = "auto"  # auto (MinIO with local fallback), local, minio, s3
    LOCAL_STORAGE_PATH: str = "./storage"
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin123"
    MINIO_BUCKET: str = "medinote"
    MINIO_SECURE: bool = False

    # AWS S3 (if using S3)
    AWS_ACCESS_KEY_ID: Optional[str] = None
    AWS_SECRET_ACCESS_KEY: Optional[str] = None
    AWS_REGION: str = "ap-south-1"
    S3_BUCKET: Optional[str] = None

    # Email (optional)
    SMTP_HOST: Optional[str] = None
    SMTP_PORT: int = 587
    SMTP_USER: Optional[str] = None
    SMTP_PASSWORD: Optional[str] = None
    SMTP_FROM: Optional[str] = None

    # Monitoring
    SENTRY_DSN: Optional[str] = None

    @property
    def allowed_hosts_list(self) -> list[str]:
        """Get allowed hosts as a list."""
        return [host.strip() for host in self.ALLOWED_HOSTS.split(",") if host.strip()]

    @property
    def cors_origins_list(self) -> list[str]:
        """Get CORS origins as a list."""
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @staticmethod
    def _split_csv_tokens(primary: Optional[str], extra: str) -> list[str]:
        import re

        tokens: list[str] = []
        if primary and primary.strip():
            tokens.append(primary.strip())
        for part in re.split(r"[\s,;]+", extra or ""):
            clean = part.strip()
            if clean and clean not in tokens:
                tokens.append(clean)
        return tokens

    @property
    def groq_api_keys_list(self) -> list[str]:
        """All configured Groq API keys in failover rotation order."""
        return self._split_csv_tokens(self.GROQ_API_KEY, self.GROQ_API_KEYS)

    @property
    def gemini_api_keys_list(self) -> list[str]:
        """All configured Google Gemini API keys (e.g. 2-3 backup keys) in failover rotation order."""
        return self._split_csv_tokens(self.GEMINI_API_KEY, self.GEMINI_API_KEYS)

    @property
    def deepgram_api_keys_list(self) -> list[str]:
        """Configured Deepgram keys, deduplicated for fallback rotation."""
        return self._split_csv_tokens(self.DEEPGRAM_API_KEY, self.DEEPGRAM_API_KEYS)

    @property
    def llm_provider_order_list(self) -> list[str]:
        """Ordered LLM fallback cascade (defaults to Ollama local -> Groq -> Gemini -> deterministic)."""
        allowed = {"ollama", "groq", "gemini", "deterministic"}
        out: list[str] = []
        for raw in (self.LLM_PROVIDER_ORDER or "").split(","):
            name = raw.strip().lower()
            if name in allowed and name not in out:
                out.append(name)
        for req in ("ollama", "groq", "gemini", "deterministic"):
            if req not in out:
                out.append(req)
        return out

    @property
    def stt_provider_order_list(self) -> list[str]:
        """Ordered STT fallback cascade (defaults to local Whisper -> Groq Cloud -> Google)."""
        allowed = {"local", "groq", "deepgram", "sarvam", "google"}
        out: list[str] = []
        for raw in (self.STT_PROVIDER_ORDER or "").split(","):
            name = raw.strip().lower()
            if name in allowed and name not in out:
                out.append(name)
        for req in ("local", "groq", "deepgram", "sarvam", "google"):
            if req not in out:
                out.append(req)
        return out

    @property
    def is_sqlite(self) -> bool:
        """Return True if configured DATABASE_URL uses SQLite."""
        return self.DATABASE_URL.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()


# Convenience instance
settings = get_settings()
