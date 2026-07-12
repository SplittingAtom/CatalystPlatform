"""Identifier validation for the Iceberg REST surface.

The Iceberg REST spec allows arbitrary UTF-8 identifiers, so by default only
baseline safety rules apply (non-empty, length cap, no control characters or
separator abuse, no dots — Catalyst joins identifier parts with dots).

The legacy Catalyst naming discipline (lowercase, letter-first, [a-z0-9_])
is available as an opt-in governance option via ICEBERG_STRICT_IDENTIFIERS
(decision Q8 of the "July Iceberg improvements" spec: default OFF).
"""

import os
import re
from typing import Optional

STRICT_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")

MAX_IDENTIFIER_LENGTH = 255

# \x00 breaks C-string boundaries downstream; \x1f is the spec's namespace
# separator — allowing it inside a part is separator injection.
_FORBIDDEN_CHARS = ("\x00", "\x1f")


def strict_identifiers_enabled() -> bool:
    """Whether the opt-in lowercase-only strict mode is active."""
    raw = os.getenv("ICEBERG_STRICT_IDENTIFIERS", "")
    return raw.strip().lower() in ("1", "true", "yes", "on")


def identifier_error(part: str, kind: str) -> Optional[str]:
    """Validate one identifier part (namespace component or table name).

    Args:
        part: The identifier part to validate
        kind: Human label used in the error message (e.g. "Table name")

    Returns:
        An error message when invalid, None when valid.
    """
    if not part:
        return f"{kind} cannot be empty"
    if len(part) > MAX_IDENTIFIER_LENGTH:
        return f"{kind} exceeds {MAX_IDENTIFIER_LENGTH} characters"
    for char in _FORBIDDEN_CHARS:
        if char in part:
            return f"{kind} contains forbidden control characters"
    if "." in part:
        return (
            f"{kind} must not contain '.' — Catalyst uses dots to join "
            "catalog.namespace.table identifiers"
        )
    if strict_identifiers_enabled() and not STRICT_PATTERN.match(part):
        return (
            f"{kind} '{part}' is rejected by strict identifier mode: must be "
            "lowercase, start with a letter, and contain only letters, "
            "numbers, and underscores (ICEBERG_STRICT_IDENTIFIERS is enabled)"
        )
    return None
