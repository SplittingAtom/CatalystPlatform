"""Inline STS session policies scoped to one Iceberg table (CAT-287).

MinIO's AssumeRole returns credentials whose rights are the INTERSECTION of
the signing user's policy and the inline session policy built here, so the
session policy only ever narrows. A read policy allows listing and reading
under the table's location (data + metadata); a write policy additionally
allows putting/deleting objects there (commit paths).

Everything here is pure: no I/O, no clock. Inputs are validated and anything
that would widen the scope (an empty prefix = whole bucket, or IAM wildcard
characters inside the prefix) is rejected with ``ValueError``.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from enum import Enum
from typing import Optional
from urllib.parse import urlparse

_S3_SCHEMES = frozenset({"s3", "s3a", "s3n"})
# Characters with meaning in IAM resource ARNs / condition values.
_FORBIDDEN_PREFIX_CHARS = frozenset("*?$")

READ_OBJECT_ACTIONS = ("s3:GetObject",)
WRITE_OBJECT_ACTIONS = (
    "s3:PutObject",
    "s3:DeleteObject",
    "s3:AbortMultipartUpload",
    "s3:ListMultipartUploadParts",
)
BUCKET_READ_ACTIONS = ("s3:ListBucket",)


class AccessMode(str, Enum):
    """What the vended credentials may do under the table prefix."""

    READ = "read"
    WRITE = "write"


@dataclass(frozen=True)
class S3Prefix:
    """A bucket plus a non-empty key prefix without leading/trailing slashes."""

    bucket: str
    prefix: str

    @property
    def uri(self) -> str:
        return f"s3://{self.bucket}/{self.prefix}"


@dataclass(frozen=True)
class TableScope:
    """The prefixes a table's credentials may reach.

    ``location`` gets the requested access mode. ``extra_read`` holds
    read-only prefixes outside the location (a metadata file registered
    elsewhere in the bucket).
    """

    location: S3Prefix
    extra_read: tuple[S3Prefix, ...] = ()


def parse_s3_prefix(uri: str) -> S3Prefix:
    """Parse ``s3://bucket/key/prefix`` into a validated :class:`S3Prefix`."""
    if not isinstance(uri, str) or not uri.strip():
        raise ValueError("table location is empty")
    parsed = urlparse(uri.strip())
    if parsed.scheme.lower() not in _S3_SCHEMES or not parsed.netloc:
        raise ValueError("table location is not an s3:// URI")
    if parsed.query or parsed.fragment or parsed.params:
        raise ValueError("table location contains query or fragment characters")
    prefix = posixpath.normpath("/" + parsed.path).strip("/")
    if not prefix or prefix == ".":
        raise ValueError("table location is a bucket root; refusing a bucket-wide policy")
    if parsed.path.strip("/") != prefix:
        raise ValueError("table location contains relative path segments")
    if any(ch in _FORBIDDEN_PREFIX_CHARS for ch in parsed.netloc + prefix):
        raise ValueError("table location contains policy wildcard characters")
    return S3Prefix(bucket=parsed.netloc, prefix=prefix)


def _is_under(child: S3Prefix, parent: S3Prefix) -> bool:
    return child.bucket == parent.bucket and (
        child.prefix == parent.prefix or child.prefix.startswith(parent.prefix + "/")
    )


def table_scope(location: str, metadata_location: Optional[str] = None) -> TableScope:
    """Scope for a table at ``location``.

    The current metadata file normally lives under ``<location>/metadata``;
    when it does not (registered tables), its directory is added read-only.
    """
    loc = parse_s3_prefix(location)
    if not metadata_location:
        return TableScope(location=loc)
    meta_dir = posixpath.dirname(metadata_location.rstrip("/"))
    meta = parse_s3_prefix(meta_dir)
    if _is_under(meta, loc):
        return TableScope(location=loc)
    return TableScope(location=loc, extra_read=(meta,))


def _object_statement(actions: tuple[str, ...], prefixes: tuple[S3Prefix, ...]) -> dict:
    return {
        "Effect": "Allow",
        "Action": list(actions),
        "Resource": [f"arn:aws:s3:::{p.bucket}/{p.prefix}/*" for p in prefixes],
    }


def _list_statements(actions: tuple[str, ...], prefixes: tuple[S3Prefix, ...]) -> list[dict]:
    by_bucket: dict[str, list[str]] = {}
    for p in prefixes:
        # Only "<prefix>/" forms: the bare prefix would also match sibling
        # keys such as "<prefix>_other/..." and leak their names (L1).
        by_bucket.setdefault(p.bucket, []).extend([f"{p.prefix}/", f"{p.prefix}/*"])
    return [
        {
            "Effect": "Allow",
            "Action": list(actions),
            "Resource": [f"arn:aws:s3:::{bucket}"],
            "Condition": {"StringLike": {"s3:prefix": values}},
        }
        for bucket, values in sorted(by_bucket.items())
    ]


def build_session_policy(scope: TableScope, mode: AccessMode) -> dict:
    """IAM session policy document for ``scope`` in ``mode``."""
    readable = (scope.location, *scope.extra_read)
    statements = [
        _object_statement(READ_OBJECT_ACTIONS, readable),
        *_list_statements(BUCKET_READ_ACTIONS, readable),
    ]
    if mode is AccessMode.WRITE:
        # No bucket-level multipart listing: it is not prefix-scopable and
        # would leak other tables' in-flight key names.
        statements.append(_object_statement(WRITE_OBJECT_ACTIONS, (scope.location,)))
    return {"Version": "2012-10-17", "Statement": statements}
