"""Provider-neutral identity value types (CAT-196).

Every type is a small frozen dataclass, so nothing provider-specific (GoTrue
dicts, httpx responses, PyJWT exceptions) crosses the IdentityProvider seam.
Mapping fields are copied into read-only proxies on construction, and are kept
out of ``repr`` because they can carry tokens.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Optional

# A mappingproxy default must go through default_factory: Python 3.11 (the
# api image) rejects it as an unhashable "mutable default"; 3.12 does not.
_EMPTY: Mapping[str, Any] = MappingProxyType({})


def _frozen_mapping(value: Optional[Mapping[str, Any]]) -> Mapping[str, Any]:
    if not value:
        return _EMPTY
    return MappingProxyType(dict(value))


class TokenStatus(str, Enum):
    """Outcome of validating a bearer token."""

    ACTIVE = "active"
    INVALID = "invalid"
    EXPIRED = "expired"


@dataclass(frozen=True)
class TokenValidation:
    """Result of ``IdentityProvider.validate_token``.

    Carries what token introspection (CAT-197) needs: the subject (external
    identity id), email, expiry and a clear active/invalid/expired signal.
    Inactive results never carry identity fields. ``status`` is for internal
    decisions and logs only; callers must not tell clients *why* a token is
    inactive.
    """

    status: TokenStatus
    subject: Optional[str] = None
    email: Optional[str] = None
    display_name: Optional[str] = None
    expires_at: Optional[int] = None
    # True only when the token ITSELF carries a provider-asserted verified-email
    # claim. False means "not asserted by the token", not "known unverified";
    # callers needing certainty ask the provider (ExternalIdentity.email_verified).
    email_verified: bool = False
    claims: Mapping[str, Any] = field(default_factory=lambda: _EMPTY, repr=False, compare=False, hash=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "claims", _frozen_mapping(self.claims))

    @property
    def active(self) -> bool:
        return self.status is TokenStatus.ACTIVE

    @classmethod
    def invalid(cls) -> "TokenValidation":
        return cls(status=TokenStatus.INVALID)

    @classmethod
    def expired(cls) -> "TokenValidation":
        return cls(status=TokenStatus.EXPIRED)


@dataclass(frozen=True)
class ExternalIdentity:
    """A user as the identity provider knows them."""

    external_id: str
    email: Optional[str]
    display_name: Optional[str] = None
    # Provider-authoritative: the provider confirmed the user owns ``email``.
    email_verified: bool = False


@dataclass(frozen=True)
class SessionResult:
    """A session-flow reply (login, refresh, current user).

    ``body`` is the provider's JSON reply, passed through to API clients
    unchanged (the UI depends on that shape). It holds tokens, so it is kept
    out of ``repr``. ``subject`` is the external id when known; ``error`` is a
    short provider-supplied failure reason for audit logs.
    """

    status_code: int
    body: Mapping[str, Any] = field(default_factory=lambda: _EMPTY, repr=False, compare=False, hash=False)
    subject: Optional[str] = None
    error: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "body", _frozen_mapping(self.body))

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300


@dataclass(frozen=True)
class OperationResult:
    """Outcome of an admin mutation such as ``set_password``."""

    ok: bool
    error: Optional[str] = None


@dataclass(frozen=True)
class ProviderHealth:
    healthy: bool
    endpoint: Optional[str] = None


class IdentityProviderError(Exception):
    """Base class for identity-provider failures."""


class IdentityProviderUnavailableError(IdentityProviderError):
    """The provider could not be reached or returned an unusable reply."""


class UnknownIdentityProviderError(IdentityProviderError, ValueError):
    """``IDENTITY_PROVIDER`` names a provider that is not registered."""
