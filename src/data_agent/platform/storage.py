"""MinIO (S3) storage for original skill files.

Reuses the shared MinIO instance, storing uploads in a dedicated bucket
(default ``data-agent``). All methods are blocking; callers inside the async
API should offload them via ``run_in_threadpool``.
"""

from __future__ import annotations

from io import BytesIO

from minio import Minio
from minio.error import S3Error

from ..config import Settings

# Bucket names cannot contain underscores/uppercase; ``data-agent`` is valid.


class MinioStorage:
    def __init__(self, settings: Settings) -> None:
        self.bucket = settings.minio_bucket
        self.client = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key,
            secure=settings.minio_secure,
        )

    def ensure_bucket(self) -> None:
        if not self.client.bucket_exists(self.bucket):
            self.client.make_bucket(self.bucket)

    def put_bytes(self, key: str, data: bytes, content_type: str) -> str:
        self.client.put_object(
            self.bucket,
            key,
            BytesIO(data),
            length=len(data),
            content_type=content_type,
        )
        return key

    def get_bytes(self, key: str) -> bytes:
        response = self.client.get_object(self.bucket, key)
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()

    def remove(self, key: str) -> None:
        try:
            self.client.remove_object(self.bucket, key)
        except S3Error:
            # Missing object is fine; deletion should be idempotent.
            pass


__all__ = ["MinioStorage"]
