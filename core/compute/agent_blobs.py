"""MinIO blob store for large agent payloads (spec fc2ee8af D4).

Message payloads above the threshold are offloaded to ``agents-blobs/`` with
a Helm/env-set lifecycle (default 90 days) and referenced by ``blob_ref``.
Credentials come from the platform's S3 env; a missing configuration is
reported, never silently ignored.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Optional

logger = logging.getLogger(__name__)

DEFAULT_BUCKET = "agents-blobs"
DEFAULT_RETENTION_DAYS = 90
DEFAULT_THRESHOLD_BYTES = 65_536


class BlobStoreError(RuntimeError):
    pass


@dataclass(frozen=True)
class BlobConfig:
    endpoint: str
    access_key: str
    secret_key: str
    bucket: str
    retention_days: int
    threshold_bytes: int
    region: str

    @classmethod
    def from_env(cls, env: Optional[dict[str, str]] = None) -> Optional["BlobConfig"]:
        e = os.environ if env is None else env
        endpoint = e.get("MINIO_ENDPOINT") or e.get("S3_ENDPOINT") or ""
        access = e.get("MINIO_ACCESS_KEY") or e.get("S3_ACCESS_KEY") or ""
        secret = e.get("MINIO_SECRET_KEY") or e.get("S3_SECRET_KEY") or ""
        if not (endpoint and access and secret):
            return None
        try:
            retention = int(e.get("AGENTS_BLOB_RETENTION_DAYS", DEFAULT_RETENTION_DAYS))
            threshold = int(e.get("AGENTS_BLOB_THRESHOLD_BYTES", DEFAULT_THRESHOLD_BYTES))
        except ValueError as err:
            raise BlobStoreError(f"invalid AGENTS_BLOB_* setting: {err}") from err
        return cls(
            endpoint=endpoint, access_key=access, secret_key=secret,
            bucket=e.get("AGENTS_BLOB_BUCKET", DEFAULT_BUCKET),
            retention_days=retention, threshold_bytes=threshold,
            region=e.get("S3_REGION", "us-east-1"),
        )


class BlobStore:
    """Thin boto3 wrapper; ``put`` returns the object key, ``get`` the bytes."""

    def __init__(self, config: BlobConfig, client: Any = None) -> None:
        self.config = config
        self._client = client
        self._bucket_ready = False

    @property
    def threshold_bytes(self) -> int:
        return self.config.threshold_bytes

    def _s3(self) -> Any:
        if self._client is None:
            import boto3  # type: ignore
            from botocore.config import Config  # type: ignore
            self._client = boto3.client(
                "s3", endpoint_url=self.config.endpoint, aws_access_key_id=self.config.access_key,
                aws_secret_access_key=self.config.secret_key, region_name=self.config.region,
                config=Config(s3={"addressing_style": "path"}, connect_timeout=5, read_timeout=30,
                              retries={"max_attempts": 2}),
            )
        return self._client

    def _ensure_bucket(self) -> None:
        if self._bucket_ready:
            return
        s3 = self._s3()
        try:
            s3.head_bucket(Bucket=self.config.bucket)
        except Exception as e:
            # Only a missing bucket is created; auth/network errors propagate.
            code = str(getattr(getattr(e, "response", None), "get", lambda *_: {})("Error", {}).get("Code", ""))
            status = getattr(e, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode") if hasattr(e, "response") else None
            if code not in ("404", "NoSuchBucket", "NotFound") and status != 404:
                raise
            s3.create_bucket(Bucket=self.config.bucket)
        try:  # idempotent: (re)assert the retention rule on existing buckets too
            s3.put_bucket_lifecycle_configuration(
                Bucket=self.config.bucket,
                LifecycleConfiguration={"Rules": [{"ID": "expire-blobs", "Status": "Enabled", "Filter": {"Prefix": ""},
                                                   "Expiration": {"Days": self.config.retention_days}}]})
        except Exception as e:  # lifecycle is best-effort; the bucket still works
            logger.warning("could not set lifecycle on %s: %s", self.config.bucket, e)
        self._bucket_ready = True

    def put(self, key: str, body: bytes, *, content_type: str = "application/json") -> str:
        try:
            self._ensure_bucket()
            self._s3().put_object(Bucket=self.config.bucket, Key=key, Body=body, ContentType=content_type)
        except Exception as e:
            raise BlobStoreError(f"blob upload failed for {key}: {e}") from e
        return f"{self.config.bucket}/{key}"

    def get(self, blob_ref: str) -> bytes:
        bucket, _, key = blob_ref.partition("/")
        try:
            return self._s3().get_object(Bucket=bucket, Key=key)["Body"].read()
        except Exception as e:
            raise BlobStoreError(f"blob download failed for {blob_ref}: {e}") from e
