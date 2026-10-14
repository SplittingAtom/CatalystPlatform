"""Arrow Flight authentication handler for Catalyst.

Validates Flight credentials through token introspection (CAT-197): the same
``introspect_credential`` service behind ``POST /auth/introspect``, called
in-process. It resolves through the auth middleware's resolution cache, so a
credential is re-checked at most every ``AUTH_RESOLVED_CACHE_TTL`` seconds
(30 s default); a revoked API key stops working within that TTL. JWT
signature and expiry are verified on every call. Contract:
docs/external-integration/auth-introspection.md.
"""

import logging
from typing import Optional

import pyarrow.flight as flight

from api.services.introspection import introspect_credential_sync
from config.settings import get_settings, is_auth_enabled

logger = logging.getLogger(__name__)


class CatalystFlightAuthHandler(flight.ServerAuthHandler):
    """Authentication handler for Arrow Flight server.

    Supports:
    - JWT tokens (Bearer <token>)
    - Service account API keys (sk_live_...)
    - Personal API keys (pk_live_...)

    When authentication is disabled, all requests are allowed.
    """

    def __init__(self):
        super().__init__()
        self._settings = get_settings()

    def authenticate(self, outgoing, incoming) -> bytes:
        """Handle initial authentication handshake.

        This is called once when a client first connects. For token-based auth,
        we typically don't use this - authentication happens per-request via
        is_valid().

        Returns:
            bytes: A token to use for subsequent requests

        Raises:
            flight.FlightUnauthenticatedError: If auth is required but not provided
        """
        # Read incoming credentials if any
        token = incoming.read()
        if token:
            # Client provided credentials during handshake
            # Validate and return a session token
            user_id = self._validate_credentials(token.decode("utf-8"))
            if user_id:
                outgoing.write(user_id.encode("utf-8"))
                return user_id.encode("utf-8")
            else:
                raise flight.FlightUnauthenticatedError("Invalid credentials")

        # No credentials provided - check if auth is required
        if is_auth_enabled() and self._settings.flight.require_auth:
            raise flight.FlightUnauthenticatedError(
                "Authentication required. Provide Bearer token or API key."
            )

        # Auth not required - allow anonymous access
        return b"anonymous"

    def is_valid(self, token: bytes) -> str:
        """Validate token on each request.

        This is called for every Flight RPC to validate the peer's identity.

        Args:
            token: The authentication token from the request

        Returns:
            str: Peer identity (user ID or email)

        Raises:
            flight.FlightUnauthenticatedError: If authentication fails
        """
        # Check if auth is enabled
        if not is_auth_enabled():
            return "anonymous"

        if not self._settings.flight.require_auth:
            return "anonymous"

        if not token:
            raise flight.FlightUnauthenticatedError("No credentials provided")

        token_str = token.decode("utf-8") if isinstance(token, bytes) else token

        # Try to validate the token
        user_id = self._validate_credentials(token_str)
        if user_id:
            return user_id

        raise flight.FlightUnauthenticatedError("Invalid credentials")

    def _validate_credentials(self, token: str) -> Optional[str]:
        """Introspect a credential and return the principal id, or None.

        Args:
            token: JWT (optionally ``Bearer``-prefixed), ``sk_live_`` or ``pk_live_`` key

        Returns:
            The principal's Catalyst id if the credential is active, None otherwise
        """
        credential = token[7:] if token.startswith("Bearer ") else token
        if not credential:
            return None
        try:
            result = introspect_credential_sync(credential)
        except Exception as e:  # fail closed
            logger.error("Flight credential introspection failed: %s", type(e).__name__)
            return None
        return result.get("sub") if result.get("active") else None


class NoAuthHandler(flight.ServerAuthHandler):
    """No-op authentication handler for when auth is disabled."""

    def authenticate(self, outgoing, incoming):
        """Accept all connections."""
        return b"anonymous"

    def is_valid(self, token: bytes) -> str:
        """All tokens are valid."""
        return "anonymous"
