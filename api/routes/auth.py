"""Authentication routes for Catalyst AI Datalake."""

import logging
import time
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr

from api.middleware.auth import get_current_user, get_optional_user
from config.settings import get_settings, is_auth_enabled, get_app_db_uri
from core.identity import (
    IdentityProviderUnavailableError,
    SessionResult,
    get_identity_provider,
)
from core.client_ip import get_client_ip as resolve_request_ip
from models.auth import AuthStatus, ChangePasswordRequest, CurrentUser, PermissionMatrix

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Login rate limiting and account lockout
# ---------------------------------------------------------------------------

# Progressive lockout thresholds: (consecutive_failures, lockout_seconds)
_LOCKOUT_THRESHOLDS = [
    (5, 60),       # 5 failures  → 1 min
    (10, 300),     # 10 failures → 5 min
    (20, 3600),    # 20 failures → 1 hr
]


def _get_client_ip(request: Request) -> str:
    """Client IP; X-Forwarded-For only honoured from trusted proxies (CAT-204)."""
    return resolve_request_ip(request)


def _lockout_duration(failures: int) -> int:
    """Return lockout duration in seconds for a given failure count, or 0."""
    duration = 0
    for threshold, secs in _LOCKOUT_THRESHOLDS:
        if failures >= threshold:
            duration = secs
    return duration


class InMemoryLockoutTracker:
    """Track consecutive login failures per email in-memory."""

    _MAX_ENTRIES = 10_000
    _CLEANUP_INTERVAL = 100

    def __init__(self) -> None:
        # {email_lower: (failure_count, locked_until_timestamp)}
        self._state: dict[str, tuple[int, float]] = {}
        self._op_count = 0

    def _maybe_cleanup(self) -> None:
        """Evict expired/stale entries to bound memory."""
        self._op_count += 1
        if self._op_count < self._CLEANUP_INTERVAL:
            return
        self._op_count = 0
        now = time.time()
        # Remove entries whose lock expired more than 1hr ago and have no lock
        expired = [
            k for k, (failures, locked_until) in self._state.items()
            if locked_until > 0 and locked_until < now - 3600
        ]
        for k in expired:
            del self._state[k]
        # If still over limit, evict oldest unlocked entries
        if len(self._state) > self._MAX_ENTRIES:
            unlocked = [
                k for k, (_, locked_until) in self._state.items()
                if locked_until <= 0 or locked_until < now
            ]
            for k in unlocked[:len(self._state) - self._MAX_ENTRIES]:
                del self._state[k]

    def check_lockout(self, email: str) -> Optional[int]:
        """Return Retry-After seconds if locked, else None."""
        key = email.lower()
        entry = self._state.get(key)
        if entry is None:
            return None
        failures, locked_until = entry
        if locked_until > 0:
            remaining = int(locked_until - time.time())
            if remaining > 0:
                return remaining
            # Lock expired — keep failure count but clear lock timestamp
            self._state[key] = (failures, 0)
        return None

    def record_failure(self, email: str) -> None:
        """Increment failure counter and apply lockout if threshold hit."""
        key = email.lower()
        entry = self._state.get(key)
        failures = (entry[0] if entry else 0) + 1
        duration = _lockout_duration(failures)
        locked_until = time.time() + duration if duration > 0 else 0
        self._state[key] = (failures, locked_until)
        self._maybe_cleanup()

    def reset(self, email: str) -> None:
        """Clear failure counter on successful login."""
        key = email.lower()
        self._state.pop(key, None)


class ValkeyLockoutTracker:
    """Distributed lockout tracker using Valkey with in-memory fallback."""

    _FAILURES_PREFIX = "login_lockout:failures:"
    _LOCK_PREFIX = "login_lockout:lock:"

    def __init__(self) -> None:
        self._fallback = InMemoryLockoutTracker()

    def _get_client(self):
        from core.valkey_client import get_valkey_client
        client = get_valkey_client()
        return client if client.is_available() else None

    def check_lockout(self, email: str) -> Optional[int]:
        """Return Retry-After seconds if locked, else None."""
        client = self._get_client()
        if client is None:
            return self._fallback.check_lockout(email)
        try:
            lock_key = f"{self._LOCK_PREFIX}{email.lower()}"
            ttl = client.client.ttl(lock_key)
            if ttl and ttl > 0:
                return ttl
            return None
        except Exception:
            return self._fallback.check_lockout(email)

    # Lua script for atomic failure recording with lockout
    _RECORD_FAILURE_SCRIPT = """
    local failures_key = KEYS[1]
    local lock_key = KEYS[2]
    local failures_ttl = tonumber(ARGV[1])

    local count = redis.call('INCR', failures_key)
    redis.call('EXPIRE', failures_key, failures_ttl)

    -- Check lockout thresholds: 5->60s, 10->300s, 20->3600s
    local lock_duration = 0
    if count >= 20 then
        lock_duration = 3600
    elseif count >= 10 then
        lock_duration = 300
    elseif count >= 5 then
        lock_duration = 60
    end

    if lock_duration > 0 then
        redis.call('SET', lock_key, '1', 'EX', lock_duration)
    end

    return {count, lock_duration}
    """

    def record_failure(self, email: str) -> None:
        """Increment failure counter and apply lockout if threshold hit."""
        client = self._get_client()
        if client is None:
            return self._fallback.record_failure(email)
        try:
            key_lower = email.lower()
            failures_key = f"{self._FAILURES_PREFIX}{key_lower}"
            lock_key = f"{self._LOCK_PREFIX}{key_lower}"
            client.client.eval(
                self._RECORD_FAILURE_SCRIPT,
                2,  # numkeys
                failures_key,
                lock_key,
                3600,  # failures_ttl
            )
        except Exception:
            self._fallback.record_failure(email)

    def reset(self, email: str) -> None:
        """Clear failure counter on successful login."""
        client = self._get_client()
        if client is None:
            return self._fallback.reset(email)
        try:
            key_lower = email.lower()
            client.delete(
                f"{self._FAILURES_PREFIX}{key_lower}",
                f"{self._LOCK_PREFIX}{key_lower}",
            )
        except Exception:
            self._fallback.reset(email)


# Lazy-initialised singletons
_login_rate_limiter = None
_lockout_tracker = None


def _get_login_rate_limiter():
    """Lazy-init a rate limiter with 5/min, 60/hr limits for login."""
    global _login_rate_limiter
    if _login_rate_limiter is not None:
        return _login_rate_limiter

    from api.middleware.rate_limit import SlidingWindowRateLimiter
    try:
        from config.settings import get_valkey_config
        from api.middleware.rate_limit import ValkeyRateLimiter
        valkey_config = get_valkey_config()
        if valkey_config.enabled and valkey_config.rate_limit_enabled:
            from core.valkey_client import get_valkey_client
            client = get_valkey_client()
            if client.is_available():
                _login_rate_limiter = ValkeyRateLimiter(
                    requests_per_minute=5, requests_per_hour=60,
                )
            else:
                _login_rate_limiter = SlidingWindowRateLimiter(
                    requests_per_minute=5, requests_per_hour=60,
                )
        else:
            _login_rate_limiter = SlidingWindowRateLimiter(
                requests_per_minute=5, requests_per_hour=60,
            )
    except Exception:
        _login_rate_limiter = SlidingWindowRateLimiter(
            requests_per_minute=5, requests_per_hour=60,
        )
    return _login_rate_limiter


def _get_lockout_tracker():
    """Lazy-init the lockout tracker (Valkey or in-memory)."""
    global _lockout_tracker
    if _lockout_tracker is not None:
        return _lockout_tracker

    try:
        from config.settings import get_valkey_config
        valkey_config = get_valkey_config()
        if valkey_config.enabled:
            _lockout_tracker = ValkeyLockoutTracker()
        else:
            _lockout_tracker = InMemoryLockoutTracker()
    except Exception:
        _lockout_tracker = InMemoryLockoutTracker()
    return _lockout_tracker


def _check_login_rate_limit(email: str, ip: str) -> None:
    """Enforce per-email and per-IP rate limits on login. Raises 429."""
    limiter = _get_login_rate_limiter()

    # Per-email limit
    allowed, retry_after = limiter.is_allowed(f"login:email:{email.lower()}")
    if not allowed:
        logger.warning("Login rate limit hit for email=%s", email)
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts for this account. Please wait.",
            headers={"Retry-After": str(retry_after or 60)},
        )

    # Per-IP limit
    allowed, retry_after = limiter.is_allowed(f"login:ip:{ip}")
    if not allowed:
        logger.warning("Login rate limit hit for ip=%s", ip)
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts from this IP. Please wait.",
            headers={"Retry-After": str(retry_after or 60)},
        )


def _check_lockout(email: str) -> None:
    """Raise 429 if account is locked out due to repeated failures."""
    tracker = _get_lockout_tracker()
    retry_after = tracker.check_lockout(email)
    if retry_after is not None and retry_after > 0:
        logger.warning("Login lockout active for email=%s, retry_after=%d", email, retry_after)
        raise HTTPException(
            status_code=429,
            detail="Account temporarily locked due to repeated failed attempts.",
            headers={"Retry-After": str(retry_after)},
        )


def _log_login_audit(
    success: bool,
    email: str,
    request: Request,
    user_id: Optional[str] = None,
    reason: Optional[str] = None,
) -> None:
    """Fire-and-forget audit logging for login attempts."""
    try:
        conn_string = get_app_db_uri()
        if not conn_string:
            return
        from core.auth_repository import AuthRepository
        auth_repo = AuthRepository(conn_string)
        ip_address = _get_client_ip(request)
        user_agent = request.headers.get("User-Agent")
        if success and user_id:
            auth_repo.log_login_success(
                user_id=UUID(user_id),
                ip_address=ip_address,
                user_agent=user_agent,
                email=email,
            )
        elif not success:
            auth_repo.log_login_failure(
                email=email,
                ip_address=ip_address,
                user_agent=user_agent,
                reason=reason,
            )
    except Exception as e:
        logger.warning("Failed to log login audit event: %s", e)

router = APIRouter(prefix="/auth", tags=["Authentication"])


async def _consume_sso_link(http_request: Request, confirmed: bool, subject: Optional[str]) -> bool:
    """After a successful password login: consume the browser's link cookie and,
    when the user ticked the confirmation AND signed in as the link's target
    user, write the identity link (local proof). Otherwise the intent is
    discarded. Never fails the password login."""
    import asyncio

    from api.routes import sso_common
    from core.sso.config import LINK_TOKEN_TTL_SECONDS
    from core.sso.linking import LINK_TOKEN_KIND, link_by_local_proof

    try:
        config = sso_common.get_config()
        token = sso_common.read_bound_cookie(http_request, sso_common.LINK_COOKIE, config)
        if not token:
            return False
        payload = sso_common.get_one_time_store(config).take(LINK_TOKEN_KIND, token, LINK_TOKEN_TTL_SECONDS)
        if not payload or not confirmed or not subject or not config.enabled:
            return False
        repo = sso_common.get_repo()
        user = await asyncio.to_thread(repo.get_sso_user_by_external_id, subject)
        return await asyncio.to_thread(link_by_local_proof, repo, payload, user)
    except Exception as e:  # a link failure never fails the password login
        logger.warning("SSO link on password login failed: %s", type(e).__name__)
        return False


_SSO_SESSION_EXPIRED = {
    "error": "sso_session_expired",
    "error_description": "Your single sign-on session has ended. Please sign in again.",
    "detail": {"code": "sso_session_expired",
               "message": "Your single sign-on session has ended. Please sign in again."},
}


async def _sso_refresh_refusal(result: SessionResult) -> Optional[dict]:
    """The 401 body when the refreshed session is an SSO session past its cap,
    of a disabled provider, or under the kill switch (its GoTrue session is
    deleted). None otherwise. Fails closed: if the check cannot run, the
    refresh is refused with 503 (retryable) rather than letting a possibly
    capped or kill-switched SSO session refresh."""
    import asyncio

    from api.routes import sso_common
    from core.sso.sessions import enforce_refresh

    access_token = result.body.get("access_token")
    if not isinstance(access_token, str):
        return None
    try:
        validation = get_identity_provider().validate_token(access_token)
        session_id = validation.claims.get("session_id") if validation.active else None
        if not session_id:
            return None
        reason = await asyncio.to_thread(
            enforce_refresh, sso_common.get_repo(), str(session_id), sso_common.get_config())
    except Exception as e:
        logger.error("SSO refresh check failed: %s", type(e).__name__)
        raise HTTPException(
            status_code=503,
            detail={"code": "sso_check_unavailable",
                    "message": "Could not verify the session right now. Please retry."},
            headers={"Retry-After": "5"},
        ) from e
    return dict(_SSO_SESSION_EXPIRED) if reason else None


async def _refuse_sso_only(user_id: UUID) -> None:
    """403 sso_only_account for Entra-created users (C6). Fails closed."""
    import asyncio

    from api.routes import sso_common

    if not get_app_db_uri():
        return  # no application database: no SSO-provisioned users can exist
    try:
        managed = await asyncio.to_thread(sso_common.get_repo().is_idp_managed, str(user_id))
    except Exception as e:
        logger.error("SSO-only check failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail="Authentication service unavailable")
    if managed:
        raise HTTPException(status_code=403, detail={
            "code": "sso_only_account",
            "message": "This account signs in with single sign-on and has no Catalyst password."})

_PROVIDER_UNAVAILABLE_DETAIL = "Authentication service unavailable"


def _provider_unavailable(exc: Exception) -> HTTPException:
    logger.error("Identity provider unavailable: %s", type(exc).__name__)
    return HTTPException(status_code=503, detail=_PROVIDER_UNAVAILABLE_DETAIL)


def _session_response(result: SessionResult) -> JSONResponse:
    """Pass the provider's session reply through unchanged (the UI's contract)."""
    return JSONResponse(status_code=result.status_code, content=dict(result.body))


class SyncUserRequest(BaseModel):
    """Request to sync a user from the identity provider."""

    email: EmailStr
    display_name: Optional[str] = None


class SyncUserResponse(BaseModel):
    """Response from user sync."""

    id: UUID
    email: str
    display_name: Optional[str]
    is_new_user: bool
    is_super_admin: bool


class LoginRequest(BaseModel):
    """Login request with email and password.

    ``sso_link_confirm`` (CAT-301): the user confirmed linking the Microsoft
    account named by ``GET /auth/sso/link-intent``. The link token itself is
    read only from the browser-bound ``catalyst-sso-link`` cookie (send the
    login with credentials); a token in the body is ignored.
    """

    email: EmailStr
    password: str
    sso_link_confirm: bool = False


class RefreshRequest(BaseModel):
    """Refresh token request."""

    refresh_token: str


@router.get("/status", response_model=AuthStatus)
async def get_auth_status():
    """
    Check authentication status.

    Returns whether auth is enabled and, if so, the identity provider's
    public URL (wire field ``supabase_url``, kept for client compatibility).
    This endpoint is always public.
    """
    if not is_auth_enabled():
        return AuthStatus(enabled=False)

    return AuthStatus(
        enabled=True,
        supabase_url=get_identity_provider().public_url,
    )


@router.post("/login")
async def login(request: LoginRequest, http_request: Request):
    """
    Proxy a password login to the identity provider.

    This endpoint authenticates server-side, avoiding CORS issues when the
    provider is accessed directly from the browser.

    Rate-limited to 5 attempts/min per email and per IP.
    Progressive lockout after repeated failures (1min / 5min / 1hr).
    """
    if not is_auth_enabled():
        raise HTTPException(status_code=400, detail="Authentication is not enabled")

    email = request.email
    ip = _get_client_ip(http_request)

    # Check lockout before rate limit (locked accounts get fast rejection)
    _check_lockout(email)
    _check_login_rate_limit(email, ip)
    if request.sso_link_confirm:
        from api.routes.sso_common import LINK_PER_MINUTE, check_rate_limit
        check_rate_limit(http_request, "link", LINK_PER_MINUTE)

    tracker = _get_lockout_tracker()

    try:
        result = await get_identity_provider().password_login(email, request.password)
    except IdentityProviderUnavailableError as e:
        raise _provider_unavailable(e)

    if result.status_code == 200:
        # Success: reset lockout and log
        tracker.reset(email)
        user_id = result.subject or "unknown"
        _log_login_audit(
            success=True,
            email=email,
            request=http_request,
            user_id=str(user_id),
        )
        # user.login is published by core.auth_events from the LOGIN_SUCCESS audit write.
        linked = await _consume_sso_link(http_request, request.sso_link_confirm, result.subject)
        response = JSONResponse(status_code=result.status_code,
                                content={**dict(result.body), "sso_linked": linked})
        if any(name.endswith("catalyst-sso-link") for name in http_request.cookies):
            from api.routes.sso_common import LINK_COOKIE, clear_bound_cookie
            clear_bound_cookie(response, LINK_COOKIE)
        return response
    else:
        # Failure: record and log
        tracker.record_failure(email)
        _log_login_audit(
            success=False,
            email=email,
            request=http_request,
            reason=result.error or "invalid_credentials",
        )

    return _session_response(result)


@router.post("/refresh")
async def refresh_token(request: RefreshRequest):
    """
    Proxy a refresh-token exchange to the identity provider.

    This endpoint refreshes an access token using a refresh token.
    """
    if not is_auth_enabled():
        raise HTTPException(status_code=400, detail="Authentication is not enabled")

    try:
        result = await get_identity_provider().refresh_session(request.refresh_token)
    except IdentityProviderUnavailableError as e:
        raise _provider_unavailable(e)
    if result.ok:
        refusal = await _sso_refresh_refusal(result)
        if refusal is not None:
            return JSONResponse(status_code=401, content=refusal)
    return _session_response(result)


@router.get("/user")
async def get_user_from_token(request: Request):
    """
    Get user info for an access token from the identity provider.

    The provider validates the token and returns its view of the user.
    """
    if not is_auth_enabled():
        raise HTTPException(status_code=400, detail="Authentication is not enabled")

    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid authorization header")

    token = auth_header.replace("Bearer ", "")

    try:
        result = await get_identity_provider().get_session_user(token)
    except IdentityProviderUnavailableError as e:
        raise _provider_unavailable(e)
    return _session_response(result)


@router.get("/me", response_model=CurrentUser)
async def get_current_user_info(
    request: Request,
    user: CurrentUser = Depends(get_current_user),
):
    """
    Get current authenticated user with permissions.

    Returns the full user object including:
    - User info (id, email, display name)
    - Role with permissions
    - Groups with permissions
    - Effective permission matrix
    """
    return user


@router.get("/permissions", response_model=PermissionMatrix)
async def get_my_permissions(
    user: CurrentUser = Depends(get_current_user),
):
    """
    Get current user's effective permissions.

    Returns a matrix of module -> access level.
    """
    return user.effective_permissions


@router.post("/sync", response_model=SyncUserResponse)
async def sync_user(
    request: Request,
    user: CurrentUser = Depends(get_current_user),
):
    """
    Sync current user from the identity provider to the application database.

    This is called after login to ensure the user exists
    in the application database with proper role/permissions.

    The first user to sync becomes a super admin.
    """
    if not is_auth_enabled():
        raise HTTPException(
            status_code=400,
            detail="Authentication is not enabled",
        )

    # The middleware already synced the user, just return their info
    from core.auth_repository import AuthRepository

    conn_string = get_app_db_uri()
    if not conn_string:
        raise HTTPException(
            status_code=500,
            detail="Application database not configured",
        )
    auth_repo = AuthRepository(conn_string)

    # Get fresh user data
    db_user = auth_repo.get_user(user.id)
    if not db_user:
        raise HTTPException(status_code=404, detail="User not found")

    return SyncUserResponse(
        id=db_user.id,
        email=db_user.email,
        display_name=db_user.display_name,
        is_new_user=False,  # Already synced by middleware
        is_super_admin=db_user.is_super_admin,
    )


@router.get("/supabase/health")  # path kept for compatibility (docs/configuration.md)
async def check_identity_provider_health():
    """
    Check if the identity provider is healthy.

    Returns connection status to the identity provider.
    """
    if not is_auth_enabled():
        return {"healthy": False, "reason": "Auth not enabled"}

    health = await get_identity_provider().health_check()

    response: dict = {"healthy": health.healthy, "url": health.endpoint}
    # L5: expose autoconfirm/signup posture (CAT-203 linking trusts email_confirmed_at).
    from core.identity.posture import posture_detail

    try:
        detail = await posture_detail(get_identity_provider())
    except Exception:  # health must not fail because the posture probe did
        detail = None
    if detail is not None:
        response["posture"] = detail
    return response


@router.post("/logout")
async def logout(
    request: Request,
    user: Optional[CurrentUser] = Depends(get_optional_user),
):
    """
    Log out the current user.

    Note: Actual token invalidation happens on the client side
    by clearing the provider session. This endpoint is for
    audit logging purposes.
    """
    if user and user.id != UUID("00000000-0000-0000-0000-000000000000"):
        # Log the logout event
        conn_string = get_app_db_uri()
        if conn_string:
            try:
                from core.auth_repository import AuthRepository
                from models.auth import AuditEventType

                auth_repo = AuthRepository(conn_string)

                ip_address = request.client.host if request.client else None
                user_agent = request.headers.get("User-Agent")

                with auth_repo._get_cursor() as cursor:
                    auth_repo._log_audit(
                        cursor,
                        AuditEventType.LOGOUT,
                        user_id=user.id,
                        ip_address=ip_address,
                        user_agent=user_agent,
                    )
            except Exception as e:
                logger.warning(f"Failed to log logout event: {e}")

    return {"success": True}


@router.post("/change-password")
async def change_own_password(
    payload: ChangePasswordRequest,
    request: Request,
    user: CurrentUser = Depends(get_current_user),
):
    """Change the caller's own password.

    Requires the current password to be submitted alongside the new one —
    the provider's admin API doesn't re-verify, so we do it here by
    checking the supplied current password before delegating the update.

    Revokes the caller's API keys (application keys excepted) and ends their
    connected applications.
    """
    if not user.supabase_id:
        raise HTTPException(
            status_code=400,
            detail=(
                "Your account is not linked to the identity provider; "
                "password cannot be changed here."
            ),
        )
    await _refuse_sso_only(user.id)
    if payload.current_password == payload.new_password:
        raise HTTPException(
            status_code=400,
            detail="New password must differ from current password.",
        )

    provider = get_identity_provider()
    verified = await provider.verify_password(user.email, payload.current_password)
    if not verified:
        raise HTTPException(status_code=401, detail="Current password is incorrect.")

    result = await provider.set_password(str(user.supabase_id), payload.new_password)
    if not result.ok:
        raise HTTPException(
            status_code=502, detail=f"Identity provider rejected password: {result.error}"
        )
    keys_revoked = await end_access_after_password_change(user.id, actor_id=user.id, request=request)

    return {"success": True, "keys_revoked": keys_revoked}


async def end_access_after_password_change(user_id, *, actor_id=None, request: Optional[Request] = None) -> int:
    """Revoke the person's API keys (CAT-364) and end their MCP connections (MCP
    sign-in spec 4.5) after a password change or reset; returns how many keys.

    The password is already changed when this runs, so a failure is reported
    instead of being swallowed, and one failing does not skip the other."""
    import asyncio

    from core.oauth.hooks import end_connections_after_password_change

    def revoke_keys() -> int:
        conn_string = get_app_db_uri()
        if not conn_string:
            return 0   # no application database: no key can exist
        from core.user_api_keys_repository import UserApiKeysRepository

        return UserApiKeysRepository(conn_string).revoke_all_user_keys(
            user_id=user_id, reason="password_change",
            ip_address=request.client.host if request and request.client else None,
            user_agent=request.headers.get("User-Agent") if request else None,
            changed_by=actor_id if actor_id and actor_id != user_id else None)

    keys_revoked, failed = 0, []
    try:
        keys_revoked = await asyncio.to_thread(revoke_keys)
    except Exception as exc:
        logger.error("password changed, but API keys could not be revoked: %s", type(exc).__name__)
        failed.append(("keys_not_revoked", "API keys could not be revoked. Revoke them under Settings, API keys."))
    try:
        await asyncio.to_thread(end_connections_after_password_change, user_id, actor_id=actor_id)
    except Exception as exc:
        logger.error("password changed, but MCP connections could not be ended: %s", type(exc).__name__)
        failed.append(("connections_not_ended", "Connected applications could not be disconnected. "
                                                "Disconnect them under Settings, Connected applications."))
    if failed:
        raise HTTPException(status_code=500, detail={
            "code": failed[0][0],
            "message": "The password was changed, but: " + " ".join(message for _, message in failed)})
    return keys_revoked


class PasswordChangedWebhookRequest(BaseModel):
    """Request body for the identity provider's password-change webhook."""

    user_id: UUID  # identity-provider (external) user ID
    email: Optional[str] = None
    event_type: str = "password_change"


def _verify_webhook_signature(request: Request, body: bytes) -> bool:
    """
    Verify the identity provider's webhook signature.

    The signature should be in X-Webhook-Signature header as HMAC-SHA256;
    the timing-safe check is the provider's ``verify_webhook``.
    """
    settings = get_settings()
    webhook_secret = settings.auth.webhook_secret

    if not webhook_secret:
        # No secret configured - reject when auth is enabled (production)
        if is_auth_enabled():
            logger.warning(
                "Webhook signature verification failed: AUTH_WEBHOOK_SECRET not configured "
                "but auth is enabled. Set AUTH_WEBHOOK_SECRET for webhook security."
            )
            return False
        # Auth disabled (dev mode) - allow unsigned requests
        return True

    return get_identity_provider().verify_webhook(request.headers, body, secret=webhook_secret)


@router.post("/webhook/password-changed")
async def password_changed_webhook(request: Request):
    """
    Webhook endpoint called by the identity provider on password change.

    This endpoint revokes all personal API keys for the user
    whose password was changed, as a security measure.

    Configure the identity provider to call this webhook on password change events:
    ```
    POST /auth/webhook/password-changed
    Headers:
        X-Webhook-Signature: <hmac-sha256-of-body>
    Body:
    {
        "user_id": "external-user-uuid",
        "email": "user@example.com",
        "event_type": "password_change"
    }
    ```

    **Security**: Set AUTH_WEBHOOK_SECRET environment variable to enable
    signature verification. Without it, the webhook is open (suitable for dev only).
    """
    if not is_auth_enabled():
        raise HTTPException(
            status_code=400,
            detail="Authentication is not enabled",
        )

    # Read and verify the request body
    body = await request.body()

    if not _verify_webhook_signature(request, body):
        logger.warning("Password change webhook: Invalid or missing signature")
        raise HTTPException(
            status_code=401,
            detail="Invalid webhook signature",
        )

    # Parse the payload
    import json
    try:
        payload_dict = json.loads(body)
        payload = PasswordChangedWebhookRequest(**payload_dict)
    except (json.JSONDecodeError, ValueError) as e:
        logger.warning(f"Password change webhook: Invalid payload: {e}")
        raise HTTPException(
            status_code=400,
            detail="Invalid request payload",
        )

    conn_string = get_app_db_uri()
    if not conn_string:
        raise HTTPException(
            status_code=500,
            detail="Application database not configured",
        )

    try:
        from core.auth_repository import AuthRepository
        from core.user_api_keys_repository import UserApiKeysRepository

        auth_repo = AuthRepository(conn_string)
        user_keys_repo = UserApiKeysRepository(conn_string)

        # Look up user by external (identity-provider) ID
        user = auth_repo.get_user_by_supabase_id(payload.user_id)
        if not user:
            logger.warning(
                f"Password change webhook: User not found for external ID {payload.user_id}"
            )
            # Return success anyway - user might not be synced yet
            return {"success": True, "keys_revoked": 0}

        # Revoke all personal API keys
        ip_address = request.client.host if request.client else None
        user_agent = request.headers.get("User-Agent")

        keys_revoked = user_keys_repo.revoke_all_user_keys(
            user_id=user.id,
            reason="password_change",
            ip_address=ip_address,
            user_agent=user_agent,
        )

        logger.info(
            f"Password change webhook: Revoked {keys_revoked} API keys for user {user.email}"
        )
        # The person's MCP connections end with the old password too. A
        # failure here answers 500 (below), so the provider tries again.
        from core.oauth.hooks import end_connections_after_password_change

        connections_ended = end_connections_after_password_change(user.id)

        return {"success": True, "keys_revoked": keys_revoked, "connections_ended": connections_ended}

    except Exception as e:
        logger.error(f"Password change webhook error: {e}")
        raise HTTPException(
            status_code=500,
            detail="Failed to process password change webhook",
        )
