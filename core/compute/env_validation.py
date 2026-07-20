"""Input validation at the env-var API boundary (WS spec 2e20b90c).

All limits are injected (they originate from Helm values via config), never
hard-coded here. Fails fast with clear, named messages.
"""

from __future__ import annotations

import re

from core.compute import reserved_env
from core.compute.env_errors import EnvValidationError, ReservedKeyError
from models.env_vars import EnvScopeLevel

# Key grammar: shell-safe env name. Case-sensitive.
_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def validate_key(key: str, *, max_len: int) -> None:
    """Validate an env key: grammar, length, and reserved-registry rejection.

    Raises :class:`ReservedKeyError` (422, names the registry) for reserved
    keys and :class:`EnvValidationError` (422) for grammar/length problems.
    """
    if not key:
        raise EnvValidationError("key is required")
    if len(key) > max_len:
        raise EnvValidationError(f"key exceeds {max_len} characters")
    if not _KEY_RE.match(key):
        raise EnvValidationError(
            "key must match ^[A-Za-z_][A-Za-z0-9_]*$ (letters, digits, "
            "underscore; not starting with a digit)"
        )
    reason = reserved_env.reserved_reason(key)
    if reason:
        raise ReservedKeyError(reason)


def validate_value(value: str, *, max_bytes: int) -> None:
    """Validate a value: UTF-8, no NUL bytes, newlines allowed, size cap.

    Empty string is a valid value (a real ``KEY=``), so it passes.
    """
    if value is None:
        raise EnvValidationError("value must not be null (use empty string for KEY=)")
    if "\x00" in value:
        raise EnvValidationError("value must not contain NUL bytes")
    size = len(value.encode("utf-8"))
    if size > max_bytes:
        raise EnvValidationError(f"value exceeds {max_bytes} bytes (got {size})")


def normalize_scope_ref(scope_level: EnvScopeLevel, scope_ref: "str | None") -> "str | None":
    """Validate + normalize scope_ref for the level. Returns the canonical
    scope_ref (``None`` for platform)."""
    ref = (scope_ref or "").strip()
    if scope_level == EnvScopeLevel.PLATFORM:
        if ref:
            raise EnvValidationError("platform scope takes no scope_ref")
        return None
    if not ref:
        raise EnvValidationError(f"{scope_level.value} scope requires a scope_ref")
    if scope_level == EnvScopeLevel.WORKSPACE:
        if "/" in ref:
            raise EnvValidationError(
                "workspace scope_ref must be a workspace slug (no '/')"
            )
        return ref
    if scope_level == EnvScopeLevel.PROJECT:
        parts = ref.split("/")
        if len(parts) != 2 or not all(parts):
            raise EnvValidationError(
                "project scope_ref must be '{workspace}/{project}'"
            )
        return ref
    raise EnvValidationError(f"unknown scope_level: {scope_level!r}")
