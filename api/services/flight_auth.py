"""Arrow Flight authentication handler for Catalyst.

Validates JWT tokens and API keys for Flight requests, reusing
the existing authentication infrastructure.
"""

import logging
from typing import Optional

import pyarrow.flight as flight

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
        self._auth_repository = None
        self._user_api_keys_repository = None
        self._settings = get_settings()

    def _get_auth_repository(self):
        """Lazy load auth repository."""
        if self._auth_repository is None:
            try:
                from config.settings import get_app_db_uri
                from core.auth_repository import AuthRepository

                conn_string = get_app_db_uri()
                if conn_string:
                    self._auth_repository = AuthRepository(conn_string)
            except Exception as e:
                logger.warning(f"Failed to initialize auth repository: {e}")
        return self._auth_repository

    def _get_user_api_keys_repository(self):
        """Lazy load user API keys repository."""
        if self._user_api_keys_repository is None:
            try:
                from config.settings import get_app_db_uri
                from core.user_api_keys_repository import UserApiKeysRepository

                conn_string = get_app_db_uri()
                if conn_string:
                    self._user_api_keys_repository = UserApiKeysRepository(conn_string)
            except Exception as e:
                logger.warning(f"Failed to initialize user API keys repository: {e}")
        return self._user_api_keys_repository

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
        """Validate credentials and return user identifier.

        Args:
            token: Token string (JWT, API key, or raw credentials)

        Returns:
            User ID/email if valid, None otherwise
        """
        if not token:
            return None

        # Handle Bearer token format
        if token.startswith("Bearer "):
            return self._validate_jwt(token[7:])

        # Handle API key formats
        if token.startswith("sk_live_"):
            return self._validate_service_key(token)

        if token.startswith("pk_live_"):
            return self._validate_personal_key(token)

        # Try as raw JWT
        return self._validate_jwt(token)

    def _validate_jwt(self, token: str) -> Optional[str]:
        """Validate JWT token and return user ID."""
        try:
            from core.supabase_client import get_supabase_client

            supabase = get_supabase_client()
            payload = supabase.validate_token_sync(token)

            if payload:
                return payload.get("sub") or payload.get("email")

            return None
        except Exception as e:
            logger.debug(f"JWT validation failed: {e}")
            return None

    def _validate_service_key(self, api_key: str) -> Optional[str]:
        """Validate service account API key."""
        try:
            auth_repo = self._get_auth_repository()
            if not auth_repo:
                return None

            user = auth_repo.validate_api_key(api_key)
            if user:
                return str(user.id)

            return None
        except Exception as e:
            logger.debug(f"Service key validation failed: {e}")
            return None

    def _validate_personal_key(self, api_key: str) -> Optional[str]:
        """Validate personal API key."""
        try:
            user_keys_repo = self._get_user_api_keys_repository()
            if not user_keys_repo:
                return None

            user = user_keys_repo.validate_personal_key(api_key)
            if user:
                return str(user.id)

            return None
        except Exception as e:
            logger.debug(f"Personal key validation failed: {e}")
            return None


class NoAuthHandler(flight.ServerAuthHandler):
    """No-op authentication handler for when auth is disabled."""

    def authenticate(self, outgoing, incoming):
        """Accept all connections."""
        return b"anonymous"

    def is_valid(self, token: bytes) -> str:
        """All tokens are valid."""
        return "anonymous"
