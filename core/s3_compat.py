"""Send ``Content-MD5`` with bulk S3 deletes (CAT-295).

Since 1.36 botocore checks a ``DeleteObjects`` request with a CRC32 header instead
of ``Content-MD5``. Our MinIO accepts only the old header and answers
``MissingContentMD5``, so every delete that PyIceberg makes through s3fs failed:
files of a commit that did not go through, expired snapshots and dropped tables
stayed in the bucket. S3 itself accepts both headers.

botocore gives its built-in handlers to every session it makes, those of
aiobotocore and s3fs included, so adding one covers a client that s3fs makes
again later. It has to be there before the session is.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Any

EVENT = "before-call.s3.DeleteObjects"


def add_content_md5(params: dict[str, Any], **_: Any) -> None:
    body = params.get("body") or b""
    if isinstance(body, str):
        body = body.encode("utf-8")
    digest = hashlib.md5(body, usedforsecurity=False).digest()
    params["headers"]["Content-MD5"] = base64.b64encode(digest).decode("ascii")


def install() -> None:
    """Register the handler for every session made from now on. Safe to repeat."""
    try:
        from botocore import handlers
    except ImportError:  # local catalogs without S3
        return
    if (EVENT, add_content_md5) not in handlers.BUILTIN_HANDLERS:
        handlers.BUILTIN_HANDLERS.append((EVENT, add_content_md5))
