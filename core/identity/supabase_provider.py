"""Supabase GoTrue identity provider (CAT-196).

Two layers live here:

* ``SupabaseClient``: the low-level GoTrue client, moved verbatim from
  ``core/supabase_client.py`` (which now re-exports it). Callers outside the
  auth surface (users, terminal, compute WS, flight auth, iceberg OAuth) still
  use it through that shim.
* ``SupabaseIdentityProvider``: the ``IdentityProvider`` implementation that
  the auth middleware and auth routes use. It speaks only the neutral types in
  ``core.identity.types``.
"""

import logging
from typing import Any, Mapping, Optional, Union
from uuid import UUID

import httpx
import jwt
from jwt import PyJWTError

from config.settings import get_auth_config
from core.identity.provider import IdentityProvider
from core.identity.types import (
    ExternalIdentity,
    IdentityProviderUnavailableError,
    OperationResult,
    ProviderHealth,
    SessionResult,
    TokenStatus,
    TokenValidation,
)
from core.identity.webhooks import verify_hmac_signature

logger = logging.getLogger(__name__)

_GOTRUE_AUDIENCE = "authenticated"
_JWT_ALGORITHMS = ["HS256"]
_SESSION_TIMEOUT_SECONDS = 30.0
_UNAVAILABLE_MESSAGE = "identity service unavailable"


def _decode_gotrue_jwt(token: str, secret: str) -> dict[str, Any]:
    """Verify a GoTrue HS256 JWT. Raises ``PyJWTError`` on any failure.

    GoTrue may omit ``aud``, so a token with NO ``aud`` key falls back to signature +
    expiry verification only. A token whose ``aud`` is present but is not
    "authenticated" is rejected (CAT-202).
    """
    if not secret:
        raise jwt.InvalidKeyError("JWT secret is not configured")
    try:
        return jwt.decode(token, secret, algorithms=_JWT_ALGORITHMS, audience=_GOTRUE_AUDIENCE)
    except jwt.MissingRequiredClaimError as exc:
        if getattr(exc, "claim", None) != "aud":
            raise
        # PyJWT also raises this for a present-but-empty aud ("", [], null):
        # only a truly ABSENT key may fall back (L1). The second decode still
        # verifies signature and expiry.
        if "aud" in jwt.decode(token, options={"verify_signature": False}):
            raise jwt.InvalidAudienceError("Invalid audience") from exc
        return jwt.decode(
            token, secret, algorithms=_JWT_ALGORITHMS, options={"verify_aud": False}
        )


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
            return _decode_gotrue_jwt(token, self.jwt_secret)
        except PyJWTError as e:
            logger.warning(f"JWT validation failed: {e}")
            return None
        except Exception as e:
            logger.error(f"Unexpected error validating token: {e}")
            return None

    def validate_token_sync(self, token: str) -> Optional[dict[str, Any]]:
        """Synchronous version of validate_token."""
        try:
            return _decode_gotrue_jwt(token, self.jwt_secret)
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

    async def find_user_by_email(self, email: str) -> Optional[dict[str, Any]]:
        """Look up a Supabase user by email via the admin API.

        GoTrue's list endpoint supports a direct ``email`` filter in modern
        versions; older builds require iterating the list. We try the fast
        path first and fall back to paginated scan.
        """
        normalized = email.strip().lower()
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(
                    f"{self.url}/admin/users",
                    headers={
                        "Authorization": f"Bearer {self.service_key}",
                        "apikey": self.service_key,
                    },
                    params={"email": normalized},
                    timeout=10.0,
                )
                if resp.status_code == 200:
                    users = resp.json().get("users") or []
                    for u in users:
                        if (u.get("email") or "").lower() == normalized:
                            return u
                # Pagination fallback for GoTrue builds that ignore ?email=
                page = 1
                while page <= 10:
                    resp = await client.get(
                        f"{self.url}/admin/users",
                        headers={
                            "Authorization": f"Bearer {self.service_key}",
                            "apikey": self.service_key,
                        },
                        params={"page": page, "per_page": 200},
                        timeout=10.0,
                    )
                    if resp.status_code != 200:
                        return None
                    payload = resp.json()
                    users = payload.get("users") or []
                    for u in users:
                        if (u.get("email") or "").lower() == normalized:
                            return u
                    if len(users) < 200:
                        return None
                    page += 1
                return None
        except httpx.RequestError as e:
            logger.error(f"Request error finding user by email: {e}")
            return None

    async def update_user_password(
        self, user_id: UUID, new_password: str
    ) -> tuple[bool, Optional[str]]:
        """Set a user's password via the GoTrue admin API.

        Args:
            user_id: Supabase user ID
            new_password: New plaintext password. GoTrue enforces its own
                min-length policy.

        Returns:
            (success, error_message). On success, error_message is None.
        """
        try:
            async with httpx.AsyncClient() as client:
                response = await client.put(
                    f"{self.url}/admin/users/{user_id}",
                    headers={
                        "Authorization": f"Bearer {self.service_key}",
                        "apikey": self.service_key,
                        "Content-Type": "application/json",
                    },
                    json={"password": new_password},
                    timeout=10.0,
                )
                if response.status_code == 200:
                    return True, None
                logger.warning(
                    f"Failed to update password for {user_id}: "
                    f"{response.status_code} - {response.text}"
                )
                try:
                    detail = response.json().get("msg") or response.json().get("error_description")
                except Exception:
                    detail = None
                return False, detail or f"HTTP {response.status_code}"
        except httpx.RequestError as e:
            # Never echo the transport error to callers: it can carry internal
            # hostnames/addresses and ends up in HTTP error details.
            logger.error(f"Request error updating password: {e}")
            return False, _UNAVAILABLE_MESSAGE

    async def verify_password(self, email: str, password: str) -> bool:
        """Verify an email/password pair by attempting a GoTrue login.

        Used for self-service password change — the caller still has to know
        their current password before they can replace it.
        """
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{self.url}/token?grant_type=password",
                    headers={
                        "apikey": self.anon_key,
                        "Content-Type": "application/json",
                    },
                    json={"email": email, "password": password},
                    timeout=10.0,
                )
                return response.status_code == 200
        except httpx.RequestError as e:
            logger.error(f"Request error verifying password: {e}")
            return False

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


# ===========================================================================
# IdentityProvider implementation
# ===========================================================================


def _as_uuid(value: Union[str, UUID, None]) -> Optional[UUID]:
    """Parse a GoTrue user id. Rejects anything that is not a UUID, which also
    stops path injection into ``/admin/users/{id}`` URLs."""
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _metadata_display_name(record: Mapping[str, Any]) -> Optional[str]:
    metadata = record.get("user_metadata")
    if not isinstance(metadata, Mapping):
        return None
    name = metadata.get("display_name") or metadata.get("name")
    return name if isinstance(name, str) and name else None


def _optional_str(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and value else None


def _claims_assert_verified_email(claims: Mapping[str, Any]) -> bool:
    """True when the token itself asserts a verified email.

    Only top-level claims count. ``user_metadata`` is deliberately ignored: a
    GoTrue user can write their own user_metadata (it ends up in their JWT), so
    a ``user_metadata.email_verified`` claim is attacker-controlled.
    """
    if claims.get("email_verified") is True:
        return True
    return bool(_optional_str(claims.get("email_confirmed_at")))


def validation_from_gotrue_claims(claims: Any) -> TokenValidation:
    """Map verified GoTrue JWT claims onto the neutral ``TokenValidation``.

    A verified token without a subject identifies nobody, so it is invalid.
    """
    if not isinstance(claims, Mapping) or not claims:
        return TokenValidation.invalid()
    subject = claims.get("sub")
    if subject is None or subject == "":
        return TokenValidation.invalid()
    exp = claims.get("exp")
    return TokenValidation(
        status=TokenStatus.ACTIVE,
        subject=str(subject),
        email=_optional_str(claims.get("email")),
        display_name=_metadata_display_name(claims),
        expires_at=int(exp) if isinstance(exp, (int, float)) and not isinstance(exp, bool) else None,
        email_verified=_claims_assert_verified_email(claims),
        claims=claims,
    )


def _identity_from_record(record: Any) -> Optional[ExternalIdentity]:
    if not isinstance(record, Mapping) or not record.get("id"):
        return None
    return ExternalIdentity(
        external_id=str(record["id"]),
        email=_optional_str(record.get("email")),
        display_name=_metadata_display_name(record),
        # Admin API records carry the authoritative confirmation timestamp.
        email_verified=bool(
            _optional_str(record.get("email_confirmed_at"))
            or _optional_str(record.get("confirmed_at"))
        ),
    )


def _session_subject(path: str, body: Mapping[str, Any]) -> Optional[str]:
    if path == "/user":
        candidate = body.get("id")
    else:
        user = body.get("user")
        candidate = user.get("id") if isinstance(user, Mapping) else None
    return str(candidate) if candidate else None


class SupabaseIdentityProvider(IdentityProvider):
    """``IdentityProvider`` backed by Supabase GoTrue."""

    name = "supabase"

    def __init__(
        self,
        client: Optional[SupabaseClient] = None,
        webhook_secret: Optional[str] = None,
    ):
        self._client = client or get_supabase_client()
        self._webhook_secret = (
            webhook_secret if webhook_secret is not None else get_auth_config().webhook_secret
        )

    @property
    def public_url(self) -> Optional[str]:
        return self._client.url or None

    # -- token validation ----------------------------------------------------
    def validate_token(self, token: str) -> TokenValidation:
        if not isinstance(token, str) or not token:
            return TokenValidation.invalid()
        try:
            claims = _decode_gotrue_jwt(token, self._client.jwt_secret)
        except jwt.ExpiredSignatureError:
            return TokenValidation.expired()
        except PyJWTError as e:
            logger.debug("JWT rejected: %s", type(e).__name__)
            return TokenValidation.invalid()
        except Exception as e:  # fail closed on anything unexpected
            logger.error("Unexpected error validating JWT: %s", type(e).__name__)
            return TokenValidation.invalid()
        return validation_from_gotrue_claims(claims)

    # -- admin user lifecycle -------------------------------------------------
    async def get_user(self, external_id: str) -> Optional[ExternalIdentity]:
        user_id = _as_uuid(external_id)
        if user_id is None:
            return None
        try:
            return _identity_from_record(await self._client.get_user_by_id(user_id))
        except Exception as e:
            logger.error("GoTrue get_user failed: %s", type(e).__name__)
            return None

    async def create_user(
        self, email: str, password: str, display_name: Optional[str] = None
    ) -> Optional[ExternalIdentity]:
        metadata = {"display_name": display_name} if display_name else None
        try:
            record = await self._client.create_user(email, password, user_metadata=metadata)
        except Exception as e:
            logger.error("GoTrue create_user failed: %s", type(e).__name__)
            return None
        return _identity_from_record(record)

    async def set_password(self, external_id: str, new_password: str) -> OperationResult:
        user_id = _as_uuid(external_id)
        if user_id is None:
            return OperationResult(ok=False, error="invalid user id")
        try:
            ok, error = await self._client.update_user_password(user_id, new_password)
        except Exception as e:
            logger.error("GoTrue set_password failed: %s", type(e).__name__)
            return OperationResult(ok=False, error=_UNAVAILABLE_MESSAGE)
        return OperationResult(ok=bool(ok), error=None if ok else error)

    async def delete_user(self, external_id: str) -> bool:
        user_id = _as_uuid(external_id)
        if user_id is None:
            return False
        try:
            return bool(await self._client.delete_user(user_id))
        except Exception as e:
            logger.error("GoTrue delete_user failed: %s", type(e).__name__)
            return False

    # -- webhooks -------------------------------------------------------------
    def verify_webhook(
        self, headers: Mapping[str, str], body: bytes, *, secret: Optional[str] = None
    ) -> bool:
        effective = secret if secret is not None else self._webhook_secret
        try:
            return verify_hmac_signature(effective, headers, body)
        except Exception:
            return False

    # -- session flows --------------------------------------------------------
    async def _session_call(
        self,
        path: str,
        *,
        json_body: Optional[dict[str, Any]] = None,
        bearer: Optional[str] = None,
    ) -> SessionResult:
        headers = {"Content-Type": "application/json", "apikey": self._client.anon_key}
        if bearer is not None:
            headers["Authorization"] = f"Bearer {bearer}"
        url = f"{self._client.url}{path}"
        try:
            async with httpx.AsyncClient(timeout=_SESSION_TIMEOUT_SECONDS) as client:
                if json_body is None:
                    response = await client.get(url, headers=headers)
                else:
                    response = await client.post(url, json=json_body, headers=headers)
        except httpx.RequestError as e:
            logger.error("GoTrue unreachable: %s", type(e).__name__)
            raise IdentityProviderUnavailableError(_UNAVAILABLE_MESSAGE) from None
        try:
            body = response.json()
        except ValueError:
            logger.error("GoTrue returned a non-JSON reply (HTTP %s)", response.status_code)
            raise IdentityProviderUnavailableError(_UNAVAILABLE_MESSAGE) from None
        if not isinstance(body, Mapping):
            raise IdentityProviderUnavailableError(_UNAVAILABLE_MESSAGE)
        status = response.status_code
        ok = 200 <= status < 300
        error = body.get("error_description") if not ok else None
        return SessionResult(
            status_code=status,
            body=body,
            subject=_session_subject(path.split("?", 1)[0], body) if ok else None,
            error=error if isinstance(error, str) else None,
        )

    async def password_login(self, email: str, password: str) -> SessionResult:
        return await self._session_call(
            "/token?grant_type=password", json_body={"email": email, "password": password}
        )

    async def refresh_session(self, refresh_token: str) -> SessionResult:
        return await self._session_call(
            "/token?grant_type=refresh_token", json_body={"refresh_token": refresh_token}
        )

    async def get_session_user(self, access_token: str) -> SessionResult:
        return await self._session_call("/user", bearer=access_token)

    async def verify_password(self, email: str, password: str) -> bool:
        try:
            return bool(await self._client.verify_password(email, password))
        except Exception as e:
            logger.error("GoTrue verify_password failed: %s", type(e).__name__)
            return False

    async def health_check(self) -> ProviderHealth:
        try:
            healthy = bool(await self._client.health_check())
        except Exception:
            healthy = False
        return ProviderHealth(healthy=healthy, endpoint=self.public_url)

    # -- signup posture (L5) ---------------------------------------------------
    async def signup_posture(self) -> dict[str, Any]:
        """Read GoTrue's public ``/settings`` and flag settings that weaken CAT-203.

        Account linking trusts ``email_confirmed_at``; GoTrue sets that
        automatically under autoconfirm, and open signup lets anyone create an
        account for an arbitrary email. An unreadable answer is reported as
        unknown (never as safe).
        """
        autoconfirm: Optional[bool] = None
        signup_disabled: Optional[bool] = None
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(
                    f"{self._client.url}/settings", headers={"apikey": self._client.anon_key}
                )
            body = response.json() if response.status_code == 200 else None
            if isinstance(body, Mapping):
                raw_auto, raw_dis = body.get("mailer_autoconfirm"), body.get("disable_signup")
                autoconfirm = raw_auto if isinstance(raw_auto, bool) else None
                signup_disabled = raw_dis if isinstance(raw_dis, bool) else None
        except (httpx.RequestError, ValueError):
            pass
        warnings: list[str] = []
        if autoconfirm is None or signup_disabled is None:
            warnings.append("GoTrue signup settings could not be read; posture unknown")
        if autoconfirm is True:
            warnings.append(
                "GoTrue autoconfirm is ON: email_confirmed_at is set without verification, "
                "and CAT-203 account linking trusts it"
            )
        if signup_disabled is False:
            warnings.append("GoTrue signup is OPEN: anyone can register an arbitrary email")
        return {"autoconfirm": autoconfirm, "signup_disabled": signup_disabled, "warnings": warnings}
