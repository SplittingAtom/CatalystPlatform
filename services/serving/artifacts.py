"""MinIO artifact store for model versions — the control plane is the SOLE
writer (D5). Layout: bucket ``serving``, key ``{ws}/{proj}/{model}/v{N}/model.tar.gz``
(MLflow model directory, tarred). MLServer pods never get S3 credentials;
they pull through the control plane's internal artifact endpoint.

MinIO requires PATH-style addressing (compute agents.py precedent).
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from dataclasses import dataclass
from typing import BinaryIO, Iterator

logger = logging.getLogger(__name__)

ARTIFACT_FILENAME = "model.tar.gz"
_CHUNK = 1024 * 1024


class ArtifactTooLargeError(Exception):
    def __init__(self, limit_bytes: int):
        self.limit_bytes = limit_bytes
        super().__init__(f"artifact exceeds the {limit_bytes // (1024*1024)} MB limit")


class ArtifactDeleteError(Exception):
    """Objects under a prefix could not be removed. ``failed`` maps each key
    that is left to the reason."""

    def __init__(self, prefix: str, failed: dict[str, str]):
        self.prefix = prefix
        self.failed = failed
        first = next(iter(failed.values()), "")
        super().__init__(
            f"{len(failed)} object(s) left under {prefix}: {first}")


@dataclass(frozen=True)
class StagedArtifact:
    """A fully-received upload, spooled to local disk, ready to store."""
    path: str
    size: int
    sha256: str

    def cleanup(self) -> None:
        try:
            os.unlink(self.path)
        except OSError:
            pass


def artifact_key(workspace: str, project: str, model_slug: str, version: int) -> str:
    return f"{workspace}/{project}/{model_slug}/v{version}/{ARTIFACT_FILENAME}"


def stage_upload(stream: BinaryIO, *, max_bytes: int) -> StagedArtifact:
    """Spool an incoming artifact stream to a temp file, enforcing the size
    cap and computing the content hash as it flows."""
    digest = hashlib.sha256()
    size = 0
    fd, path = tempfile.mkstemp(prefix="serving-artifact-", suffix=".tar.gz")
    try:
        with os.fdopen(fd, "wb") as out:
            while True:
                chunk = stream.read(_CHUNK)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise ArtifactTooLargeError(max_bytes)
                digest.update(chunk)
                out.write(chunk)
        return StagedArtifact(path=path, size=size, sha256=digest.hexdigest())
    except Exception:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise


class ArtifactStore:
    def __init__(self, *, endpoint: str, access_key: str, secret_key: str,
                 region: str, bucket: str, create_bucket: bool = True):
        if not (endpoint and access_key and secret_key):
            raise ValueError("artifact store requires S3 endpoint + credentials")
        self._bucket = bucket
        import boto3
        from botocore.config import Config

        self._s3 = boto3.client(
            "s3", endpoint_url=endpoint,
            aws_access_key_id=access_key, aws_secret_access_key=secret_key,
            region_name=region,
            config=Config(s3={"addressing_style": "path"}),
        )
        if create_bucket:
            self._ensure_bucket()

    def _ensure_bucket(self) -> None:
        try:
            self._s3.head_bucket(Bucket=self._bucket)
        except Exception:
            self._s3.create_bucket(Bucket=self._bucket)
            logger.info("created artifact bucket %s", self._bucket)

    def put(self, staged: StagedArtifact, key: str) -> None:
        with open(staged.path, "rb") as f:
            self._s3.upload_fileobj(f, self._bucket, key)

    def stream(self, key: str) -> Iterator[bytes]:
        """Stream an artifact's bytes (internal pull endpoint)."""
        obj = self._s3.get_object(Bucket=self._bucket, Key=key)
        body = obj["Body"]
        while True:
            chunk = body.read(_CHUNK)
            if not chunk:
                break
            yield chunk

    def size(self, key: str) -> int:
        return int(self._s3.head_object(Bucket=self._bucket, Key=key)["ContentLength"])

    def list_keys(self, prefix: str = "") -> list[tuple[str, int]]:
        """(key, size) of every object under a prefix. Read-only."""
        found: list[tuple[str, int]] = []
        paginator = self._s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self._bucket, Prefix=prefix):
            found.extend((o["Key"], int(o.get("Size", 0)))
                         for o in page.get("Contents", []))
        return found

    def delete_prefix(self, prefix: str) -> int:
        """Delete every object under a prefix (model teardown). Returns count.

        One DeleteObject call per key, not the bulk DeleteObjects: the live
        MinIO answers the bulk call from boto3 1.43 with MissingContentMD5
        (boto3 sends a CRC32 checksum, this MinIO wants Content-MD5), while
        the single-key call needs no checksum (CAT-405). A model has one file
        per version, so the extra requests do not matter.

        Raises ``ArtifactDeleteError`` when anything is left: a key whose
        delete failed, or one that is still listed afterwards. Calling it
        again is safe and removes what is left.
        """
        if not prefix:
            raise ValueError("refusing to delete with an empty prefix")
        deleted = 0
        failed: dict[str, str] = {}
        for key, _ in self.list_keys(prefix):
            try:
                self._s3.delete_object(Bucket=self._bucket, Key=key)
                deleted += 1
            except Exception as e:
                failed[key] = str(e)
        for key, _ in self.list_keys(prefix):
            failed.setdefault(key, "still present after delete")
        if failed:
            raise ArtifactDeleteError(prefix, failed)
        return deleted
