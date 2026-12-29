"""Opaque authorization codes and tokens.

A value is ``<prefix><43 url-safe characters>`` (256 random bits). Only its
SHA-256 is stored. A fast hash is right here, unlike for API keys: the value
is random and full-length, so there is nothing to brute-force, and the hash
is the lookup key on every introspection.
"""

from __future__ import annotations

import hashlib
import secrets

ACCESS = "access"
REFRESH = "refresh"
INTERNAL = "internal"
CODE = "code"

PREFIXES = {
    ACCESS: "cmcp_at_",
    REFRESH: "cmcp_rt_",
    INTERNAL: "cmcp_it_",
    CODE: "cmcp_ac_",
}
FAMILY_PREFIX = "cmcp_"
ACCESS_PREFIX = PREFIXES[ACCESS]
INTERNAL_PREFIX = PREFIXES[INTERNAL]
_SECRET_LENGTH = 43  # secrets.token_urlsafe(32)
MAX_LENGTH = 64


def generate(kind: str) -> str:
    return PREFIXES[kind] + secrets.token_urlsafe(32)


def hash_value(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def kind_of(value: object) -> str | None:
    """The kind a well-formed value claims by its prefix, else None.

    A cheap shape check that lets callers skip the database for anything that
    cannot be one of ours. It proves nothing about validity.
    """
    if not isinstance(value, str) or len(value) > MAX_LENGTH:
        return None
    for kind, prefix in PREFIXES.items():
        if value.startswith(prefix) and len(value) == len(prefix) + _SECRET_LENGTH:
            return kind
    return None


def is_kind(value: object, kind: str) -> bool:
    return kind_of(value) == kind
