"""The ``IdentityProvider`` interface (CAT-196).

Catalyst's auth surface (``api/middleware/auth.py``, ``api/routes/auth.py``)
talks to whoever authenticates users only through this interface. Supabase
GoTrue is the sole implementation today (``supabase_provider.py``); the
interface exists to decouple, not to replace it.

Contract for implementers:

* Signatures use only the neutral types in ``core.identity.types``.
* ``validate_token`` and ``verify_webhook`` never raise. Any error means
  "not authenticated" (fail closed).
* Session-flow methods raise ``IdentityProviderUnavailableError`` when the
  provider cannot be reached, so callers can answer 503 instead of 401.
* Admin methods take the provider's external user id as a string and return
  None / False / ``OperationResult(ok=False)`` on failure.
* Nothing logs or echoes tokens, passwords or secrets.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar, Mapping, Optional

from core.identity.types import (
    ExternalIdentity,
    OperationResult,
    ProviderHealth,
    SessionResult,
    TokenValidation,
)


class IdentityProvider(ABC):
    """Abstract identity provider."""

    name: ClassVar[str] = "abstract"

    @property
    @abstractmethod
    def public_url(self) -> Optional[str]:
        """Browser-facing base URL of the provider, if it has one."""

    # -- token validation ----------------------------------------------------
    @abstractmethod
    def validate_token(self, token: str) -> TokenValidation:
        """Verify a bearer token locally (signature + expiry). Synchronous; never raises."""

    # -- admin user lifecycle -------------------------------------------------
    @abstractmethod
    async def get_user(self, external_id: str) -> Optional[ExternalIdentity]:
        """Look up a user by external id."""

    @abstractmethod
    async def create_user(
        self, email: str, password: str, display_name: Optional[str] = None
    ) -> Optional[ExternalIdentity]:
        """Create a confirmed user; None if the provider refused."""

    @abstractmethod
    async def set_password(self, external_id: str, new_password: str) -> OperationResult:
        """Set a user's password (admin operation)."""

    @abstractmethod
    async def delete_user(self, external_id: str) -> bool:
        """Delete a user; True only on confirmed deletion."""

    # -- webhooks -------------------------------------------------------------
    @abstractmethod
    def verify_webhook(
        self, headers: Mapping[str, str], body: bytes, *, secret: Optional[str] = None
    ) -> bool:
        """Verify an inbound provider webhook. Never raises.

        ``secret`` overrides the provider's configured secret for callers that
        resolve it themselves. No secret at all means False.
        """

    # -- session flows --------------------------------------------------------
    @abstractmethod
    async def password_login(self, email: str, password: str) -> SessionResult:
        """Exchange email + password for a session."""

    @abstractmethod
    async def refresh_session(self, refresh_token: str) -> SessionResult:
        """Exchange a refresh token for a new session."""

    @abstractmethod
    async def get_session_user(self, access_token: str) -> SessionResult:
        """Return the provider's view of the user that owns ``access_token``."""

    @abstractmethod
    async def verify_password(self, email: str, password: str) -> bool:
        """True only if the credentials are currently valid. Never raises."""

    @abstractmethod
    async def health_check(self) -> ProviderHealth:
        """Report reachability. Never raises."""
