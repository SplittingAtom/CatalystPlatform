"""Supabase authentication client for Catalyst Data Platform."""

import logging
from typing import Any, Optional
from uuid import UUID

import httpx
import jwt
from jwt import PyJWTError

from config.settings import get_auth_config

logger = logging.getLogger(__name__)


class SupabaseClient:
    """Client for Supabase GoTrue authentication API."""

    def __init__(
        self,
        url: Optional[str] = None,
        anon_key: Optional[str] = None,
        service_key: Optional[str] = None,
        jwt_secret: Optional[str] = None,
    ):
        """
        Initialize the Supabase client.

        Args:
            url: Supabase GoTrue URL (e.g., http://192.168.1.18:9999)
            anon_key: Supabase anon key for public operations
            service_key: Supabase service key for admin operations
            jwt_secret: JWT secret for token validation
        """
        config = get_auth_config()
        self.url = url or config.supabase_url
        self.anon_key = anon_key or config.supabase_anon_key
        self.service_key = service_key or config.supabase_service_key
        self.jwt_secret = jwt_secret or config.supabase_jwt_secret

        # Ensure URL doesn't have trailing slash
        self.url = self.url.rstrip("/")

    async def validate_token(self, token: str) -> Optional[dict[str, Any]]:
        """
        Validate a JWT token and return the decoded payload.

        Args:
            token: JWT access token

        Returns:
            Decoded token payload with user info, or None if invalid
        """
        try:
            # First try with audience validation (standard Supabase)
            try:
                payload = jwt.decode(
                    token,
                    self.jwt_secret,
                    algorithms=["HS256"],
                    audience="authenticated",
                )
                return payload
            except (jwt.InvalidAudienceError, jwt.MissingRequiredClaimError):
                # GoTrue might not include 'aud' claim, try without audience validation
                payload = jwt.decode(
                    token,
                    self.jwt_secret,
                    algorithms=["HS256"],
                    options={"verify_aud": False},
                )
                return payload
        except PyJWTError as e:
            logger.warning(f"JWT validation failed: {e}")
            return None
        except Exception as e:
            logger.error(f"Unexpected error validating token: {e}")
            return None

    def validate_token_sync(self, token: str) -> Optional[dict[str, Any]]:
        """Synchronous version of validate_token."""
        try:
            # First try with audience validation (standard Supabase)
            try:
                payload = jwt.decode(
                    token,
                    self.jwt_secret,
                    algorithms=["HS256"],
                    audience="authenticated",
                )
                return payload
            except (jwt.InvalidAudienceError, jwt.MissingRequiredClaimError):
                # GoTrue might not include 'aud' claim, try without audience validation
                payload = jwt.decode(
                    token,
                    self.jwt_secret,
                    algorithms=["HS256"],
                    options={"verify_aud": False},
                )
                return payload
        except PyJWTError as e:
            logger.warning(f"JWT validation failed: {e}")
            return None
        except Exception as e:
            logger.error(f"Unexpected error validating token: {e}")
            return None

    async def get_user(self, token: str) -> Optional[dict[str, Any]]:
        """
        Get user info from Supabase using the access token.

        Args:
            token: JWT access token

        Returns:
            User info from Supabase, or None if request fails
        """
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.url}/user",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "apikey": self.anon_key,
                    },
                    timeout=10.0,
                )

                if response.status_code == 200:
                    return response.json()
                else:
                    logger.warning(f"Failed to get user: {response.status_code}")
                    return None
        except httpx.RequestError as e:
            logger.error(f"Request error getting user: {e}")
            return None

    async def get_user_by_id(self, user_id: UUID) -> Optional[dict[str, Any]]:
        """
        Get user info by ID using the service key (admin operation).

        Args:
            user_id: Supabase user ID

        Returns:
            User info from Supabase, or None if request fails
        """
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.url}/admin/users/{user_id}",
                    headers={
                        "Authorization": f"Bearer {self.service_key}",
                        "apikey": self.service_key,
                    },
                    timeout=10.0,
                )

                if response.status_code == 200:
                    return response.json()
                else:
                    logger.warning(f"Failed to get user by ID: {response.status_code}")
                    return None
        except httpx.RequestError as e:
            logger.error(f"Request error getting user by ID: {e}")
            return None

    async def create_user(
        self,
        email: str,
        password: str,
        user_metadata: Optional[dict[str, Any]] = None,
    ) -> Optional[dict[str, Any]]:
        """
        Create a new user using the service key (admin operation).

        Args:
            email: User email
            password: User password
            user_metadata: Optional metadata to attach to user

        Returns:
            Created user info, or None if request fails
        """
        try:
            async with httpx.AsyncClient() as client:
                body = {
                    "email": email,
                    "password": password,
                    "email_confirm": True,
                }
                if user_metadata:
                    body["user_metadata"] = user_metadata

                response = await client.post(
                    f"{self.url}/admin/users",
                    headers={
                        "Authorization": f"Bearer {self.service_key}",
                        "apikey": self.service_key,
                        "Content-Type": "application/json",
                    },
                    json=body,
                    timeout=10.0,
                )

                if response.status_code in (200, 201):
                    return response.json()
                else:
                    logger.warning(f"Failed to create user: {response.status_code} - {response.text}")
                    return None
        except httpx.RequestError as e:
            logger.error(f"Request error creating user: {e}")
            return None

    async def delete_user(self, user_id: UUID) -> bool:
        """
        Delete a user using the service key (admin operation).

        Args:
            user_id: Supabase user ID

        Returns:
            True if deleted, False otherwise
        """
        try:
            async with httpx.AsyncClient() as client:
                response = await client.delete(
                    f"{self.url}/admin/users/{user_id}",
                    headers={
                        "Authorization": f"Bearer {self.service_key}",
                        "apikey": self.service_key,
                    },
                    timeout=10.0,
                )

                return response.status_code == 200
        except httpx.RequestError as e:
            logger.error(f"Request error deleting user: {e}")
            return False

    async def health_check(self) -> bool:
        """
        Check if Supabase GoTrue is healthy.

        Returns:
            True if healthy, False otherwise
        """
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.url}/health",
                    timeout=5.0,
                )
                return response.status_code == 200
        except httpx.RequestError:
            return False

    def health_check_sync(self) -> bool:
        """Synchronous version of health_check."""
        try:
            with httpx.Client() as client:
                response = client.get(
                    f"{self.url}/health",
                    timeout=5.0,
                )
                return response.status_code == 200
        except httpx.RequestError:
            return False


# Global client instance
_supabase_client: Optional[SupabaseClient] = None


def get_supabase_client() -> SupabaseClient:
    """Get or create the global Supabase client."""
    global _supabase_client

    if _supabase_client is None:
        _supabase_client = SupabaseClient()

    return _supabase_client


def extract_user_id_from_token(token: str) -> Optional[UUID]:
    """
    Extract the user ID from a JWT token without full validation.

    Useful for quick lookups when the token has already been validated.

    Args:
        token: JWT access token

    Returns:
        User ID as UUID, or None if extraction fails
    """
    try:
        # Decode without verification to extract claims
        payload = jwt.decode(token, options={"verify_signature": False})
        sub = payload.get("sub")
        if sub:
            return UUID(sub)
        return None
    except Exception:
        return None
