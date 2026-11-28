"""Storage service for file operations using MinIO/S3 with automatic local filesystem fallback."""

import io
import mimetypes
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import BinaryIO, Optional

try:
    from minio import Minio
    from minio.error import S3Error
except ImportError:  # pragma: no cover - optional object storage dependency
    Minio = None  # type: ignore[assignment,misc]
    S3Error = Exception  # type: ignore[assignment,misc]

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class StorageService:
    """Service for file storage operations with local filesystem offline support."""

    def __init__(self) -> None:
        self.bucket = settings.MINIO_BUCKET
        self.local_root = Path(settings.LOCAL_STORAGE_PATH).resolve()
        self.local_root.mkdir(parents=True, exist_ok=True)
        self.backend_mode = "local"
        self.client: Optional[Minio] = None

        configured = (settings.STORAGE_BACKEND or "auto").strip().lower()
        if configured in {"minio", "s3", "auto"} and Minio is not None:
            try:
                client = Minio(
                    settings.MINIO_ENDPOINT,
                    access_key=settings.MINIO_ACCESS_KEY,
                    secret_key=settings.MINIO_SECRET_KEY,
                    secure=settings.MINIO_SECURE,
                )
                if configured in {"minio", "s3"}:
                    self.client = client
                    self.backend_mode = "minio"
                    self._ensure_bucket_exists()
                else:
                    # Probe connectivity quickly only if endpoint is explicitly active
                    if self._probe_minio(client):
                        self.client = client
                        self.backend_mode = "minio"
            except Exception as exc:
                logger.warning("Falling back to local filesystem storage", error=str(exc))
                self.client = None
                self.backend_mode = "local"

    def _probe_minio(self, client: Minio) -> bool:
        """Return True if MinIO is reachable right now; otherwise use local storage."""
        import socket

        host, _, port_str = settings.MINIO_ENDPOINT.partition(":")
        port = int(port_str) if port_str.isdigit() else (443 if settings.MINIO_SECURE else 9000)
        try:
            with socket.create_connection((host, port), timeout=0.35):
                pass
            if not client.bucket_exists(self.bucket):
                client.make_bucket(self.bucket)
            return True
        except Exception:
            return False

    def _ensure_bucket_exists(self) -> None:
        """Ensure the MinIO bucket exists; fall back to local storage if unavailable."""
        if self.client is None:
            return
        try:
            if not self.client.bucket_exists(self.bucket):
                self.client.make_bucket(self.bucket)
        except Exception as exc:
            logger.warning("MinIO unreachable; switching to local storage", error=str(exc))
            self.client = None
            self.backend_mode = "local"

    def _generate_path(self, prefix: str, filename: str) -> str:
        """Generate a unique file path with date-based organization."""
        today = datetime.now()
        unique_id = str(uuid.uuid4())[:8]
        ext = Path(filename).suffix or ""
        return f"{prefix}/{today.year}/{today.month:02d}/{today.day:02d}/{unique_id}{ext}"

    def _local_path_for(self, object_name: str) -> Path:
        """Resolve an object name safely within local_root."""
        safe_rel = Path(object_name.lstrip("/\\"))
        resolved = (self.local_root / safe_rel).resolve()
        if self.local_root not in resolved.parents and resolved != self.local_root:
            raise ValueError(f"Unsafe storage object path: {object_name}")
        return resolved

    def _write_local(self, object_name: str, data: bytes) -> str:
        target = self._local_path_for(object_name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return object_name

    def _to_bytes(self, file_data: BinaryIO | bytes) -> bytes:
        if isinstance(file_data, bytes):
            return file_data
        file_data.seek(0)
        return file_data.read()

    async def _upload(
        self,
        prefix: str,
        file_data: BinaryIO | bytes,
        filename: str,
        content_type: str,
    ) -> str:
        object_name = self._generate_path(prefix, filename)
        payload = self._to_bytes(file_data)

        if self.client is not None:
            try:
                stream = io.BytesIO(payload)
                self.client.put_object(
                    self.bucket,
                    object_name,
                    stream,
                    len(payload),
                    content_type=content_type,
                )
                return object_name
            except Exception as exc:
                logger.warning("MinIO upload failed; storing locally", error=str(exc))

        return self._write_local(object_name, payload)

    async def upload_audio(
        self,
        file_data: BinaryIO | bytes,
        filename: str,
        content_type: str = "audio/wav",
    ) -> str:
        """Upload an audio file and return the object path."""
        return await self._upload("recordings", file_data, filename, content_type)

    async def upload_report(
        self,
        file_data: BinaryIO | bytes,
        filename: str,
        content_type: str = "application/pdf",
    ) -> str:
        """Upload a report file and return the object path."""
        return await self._upload("reports", file_data, filename, content_type)

    async def download_file(self, object_name: str) -> bytes:
        """Download a file from MinIO or local storage."""
        local_target = self._local_path_for(object_name)
        if local_target.exists():
            return local_target.read_bytes()

        if self.client is not None:
            try:
                response = self.client.get_object(self.bucket, object_name)
                data = response.read()
                response.close()
                response.release_conn()
                return data
            except S3Error as e:
                raise FileNotFoundError(f"File not found: {object_name}") from e

        raise FileNotFoundError(f"File not found: {object_name}")

    async def delete_file(self, object_name: str) -> bool:
        """Delete a file from storage."""
        deleted = False
        local_target = self._local_path_for(object_name)
        if local_target.exists():
            local_target.unlink()
            deleted = True
        if self.client is not None:
            try:
                self.client.remove_object(self.bucket, object_name)
                deleted = True
            except S3Error:
                pass
        return deleted

    async def get_presigned_url(
        self,
        object_name: str,
        expiry_hours: int = 1,
    ) -> str:
        """Get a presigned URL (MinIO) or local storage identifier."""
        if self.client is not None:
            try:
                return self.client.presigned_get_object(
                    self.bucket,
                    object_name,
                    expires=timedelta(hours=expiry_hours),
                )
            except Exception:
                pass
        return object_name

    async def get_file_info(self, object_name: str) -> Optional[dict]:
        """Get file metadata."""
        local_target = self._local_path_for(object_name)
        if local_target.exists():
            stat = local_target.stat()
            guessed, _ = mimetypes.guess_type(str(local_target))
            return {
                "size": stat.st_size,
                "content_type": guessed or "application/octet-stream",
                "last_modified": datetime.fromtimestamp(stat.st_mtime),
                "etag": None,
            }
        if self.client is not None:
            try:
                stat = self.client.stat_object(self.bucket, object_name)
                return {
                    "size": stat.size,
                    "content_type": stat.content_type,
                    "last_modified": stat.last_modified,
                    "etag": stat.etag,
                }
            except S3Error:
                return None
        return None


_storage_service: Optional[StorageService] = None


def get_storage_service() -> StorageService:
    """Get the storage service singleton."""
    global _storage_service
    if _storage_service is None:
        _storage_service = StorageService()
    return _storage_service
