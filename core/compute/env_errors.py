"""Typed errors for the env-var subsystem, each carrying the HTTP status the
API boundary should surface. Keeps route handlers free of status literals."""

from __future__ import annotations


class EnvVarError(Exception):
    """Base env-var error. ``status_code`` maps to the HTTP response."""

    status_code: int = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class EnvValidationError(EnvVarError):
    """Invalid key/value/scope input."""

    status_code = 422


class ReservedKeyError(EnvValidationError):
    """Key collides with the reserved/system registry (named 422)."""

    status_code = 422


class CapExceededError(EnvValidationError):
    """Per-level count cap would be exceeded."""

    status_code = 422


class DuplicateKeyError(EnvVarError):
    """Duplicate (scope_level, scope_ref, key) — surfaced as a 409."""

    status_code = 409


class EnvNotFoundError(EnvVarError):
    """No such env-var row."""

    status_code = 404


class EnvForbiddenError(EnvVarError):
    """Caller is not an admin at the target scope."""

    status_code = 403


class SecretStorageDisabledError(EnvVarError):
    """A secret write was attempted with no wrapping key configured."""

    status_code = 503


class EnvInjectionError(EnvVarError):
    """The merged env block for an instance exceeds the total-size limit.
    Surfaced on the provisioning panel rather than yielding an unbootable
    pod."""

    status_code = 422
