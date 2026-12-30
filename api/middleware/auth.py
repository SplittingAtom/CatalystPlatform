"""Authentication middleware for FastAPI."""

import asyncio
import hashlib
import logging
import re
import os
import time
from typing import Any, Optional
from uuid import UUID

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from config.settings import is_auth_enabled, is_dev_super_admin_bypass, get_app_db_uri
from core.api_keys import APP_KEY_PREFIX, PERSONAL_KEY_PREFIX, SERVICE_KEY_PREFIX
from core.identity import (
    IdentityProviderError,
    TokenValidation,
    get_identity_provider,
    validate_token_with,
)
from core.permissions import ANONYMOUS_USER
from core.ttl_cache import KeyedTTLCache
from models.auth import AccessLevel, CurrentUser, PermissionMatrix

logger = logging.getLogger(__name__)

# Mirrors api.routes.iceberg_oauth (kept literal here to avoid importing a
# router module into the middleware; a test pins them equal).
ICEBERG_TOKEN_USE = "iceberg_rest"
ICEBERG_TOKEN_ISSUER = "catalyst-iceberg-oauth"

# Deprecated compatibility alias (CAT-196). This module talks to the identity
# provider only through core.identity. The old name is kept, bound to the
# provider-neutral factory, because existing tests and the services/models test
# fixtures patch ``api.middleware.auth.get_supabase_client`` to swap the
# token validator. Resolve the provider through this name at call time so
# those patches keep working; new code should patch or override
# core.identity.set_identity_provider() instead.
get_supabase_client = get_identity_provider


def _verify_identity_token(token: str) -> TokenValidation:
    """Validate a bearer JWT with the configured identity provider.

    Never raises: an unavailable or misconfigured provider means the token is
    not authenticated (fail closed).
    """
    try:
        provider = get_supabase_client()
    except IdentityProviderError as e:  # e.g. unknown IDENTITY_PROVIDER
        logger.error("Identity provider unavailable, rejecting token: %s", e)
        return TokenValidation.invalid()
    except Exception as e:
        logger.error("Identity provider unavailable, rejecting token: %s", type(e).__name__)
        return TokenValidation.invalid()
    return validate_token_with(provider, token)

async def _email_is_verified(identity: TokenValidation, subject: str) -> bool:
    """Whether the provider vouches that the token's email belongs to the user.

    A verified-email claim in the (signature-checked) token is trusted. Absent
    that, ask the provider's admin API, which is authoritative (GoTrue access
    tokens do not carry email_confirmed_at). The provider's email must match
    the token's. Any failure means "not verified" (fail closed).
    """
    if identity.email_verified:
        return True
    if not identity.email:
        return False
    try:
        record = await get_supabase_client().get_user(subject)
    except Exception as e:
        logger.warning("Email verification lookup failed: %s", type(e).__name__)
        return False
    if record is None or record.email_verified is not True or not record.email:
        return False
    return record.email.strip().lower() == identity.email.strip().lower()


# Mapping of URL path prefixes to module names
ENDPOINT_MODULE_MAP: dict[str, str] = {
    "/namespaces": "catalog",
    "/tables": "catalog",
    "/data": "catalog",
    "/catalog": "catalog",
    "/ingestion": "ingestion",
    "/ingest": "ingestion",
    "/upload": "ingestion",
    "/query-history": "query_history",
    "/query": "query",
    "/logs": "logs",
    "/scheduler": "scheduler",
    "/jobs": "scheduler",
    "/gists": "gists",
    "/reactors": "reactors",
    "/config": "configurations",
    "/data-policies": "shield",
    "/endpoint-security": "configurations",
    "/users": "user_management",
    "/roles": "user_management",
    "/groups": "user_management",
    "/service-accounts": "user_management",
    "/event-hub": "event_hub",
    "/features": "features",
    "/api/v1/features": "features",
    "/api-keys": "user_management",
    "/workspaces": "workspaces",
    "/compute": "compute",
    "/models": "models",
}


def _auth_enabled_ttl() -> float:
    from config.settings import get_auth_config

    return get_auth_config().resolved_cache_ttl


# Process-global cache for the auth-enabled feature flag. is_auth_enabled() runs a
# DB query (get_flag) on EVERY request in dispatch — a per-request DB-pool hit that
# contributes to C0-F4 saturation. FAIL-SAFE by design: only the ENABLED=True result
# is cached, so ENABLING auth always takes effect immediately (never served a stale
# "disabled"), while DISABLING auth is delayed by at most the TTL — the safe
# direction (auth stays enforced longer). One key, short TTL.
_auth_enabled_cache: KeyedTTLCache = KeyedTTLCache(_auth_enabled_ttl(), max_entries=1)


def cached_is_auth_enabled() -> bool:
    """is_auth_enabled() memoized when enabled (fail-safe: disabled is never cached)."""
    if _auth_enabled_cache.get("enabled") is True:
        return True
    enabled = is_auth_enabled()
    if enabled:
        _auth_enabled_cache.set("enabled", True)
    return enabled


async def cached_is_auth_enabled_async() -> bool:
    """Async variant for the request dispatch hot path (CAT-117).

    On a cache HIT (the steady state once auth is enabled) this returns instantly
    with no I/O. On a MISS it must run ``is_auth_enabled()`` — a synchronous DB
    query — which would otherwise block the asyncio event loop inside the async
    middleware. Dispatch it into a thread so the loop stays free. Fail-safe is
    unchanged: only the ENABLED=True result is cached.
    """
    if _auth_enabled_cache.get("enabled") is True:
        return True
    loop = asyncio.get_running_loop()
    enabled = await loop.run_in_executor(None, is_auth_enabled)
    if enabled:
        _auth_enabled_cache.set("enabled", True)
    return enabled


def reset_auth_enabled_cache() -> None:
    """Clear the auth-enabled flag cache (used by tests and on explicit flag toggles)."""
    _auth_enabled_cache.clear()


def note_auth_enabled_changed(new_enabled: bool) -> None:
    """Invalidate the flag cache when the ``auth_enabled`` flag is written (CAT-117).

    Direction-aware to preserve the fail-safe contract:
    - **Enabling** clears the cache so the next request re-reads ``True`` and auth
      takes effect immediately (in practice enabling is already immediate — only
      ``True`` is ever cached, so a disabled flag leaves the cache empty — but this
      makes the guarantee explicit and robust to future caching changes).
    - **Disabling** is intentionally NOT invalidated: the cached ``True`` lingers
      up to the TTL so auth keeps enforcing (the safe direction), consistent with
      the never-disable-auth policy.
    """
    if new_enabled:
        _auth_enabled_cache.clear()


def get_module_for_endpoint(path: str) -> Optional[str]:
    """Get the module name for a given endpoint path.

    Args:
        path: The URL path

    Returns:
        Module name or None if not mapped
    """
    # Check exact prefix matches
    for prefix, module in ENDPOINT_MODULE_MAP.items():
        if path.startswith(prefix):
            return module
    return None


# The caller of a module whose policy is no_auth.
PUBLIC_USER_ID = UUID("00000000-0000-0000-0000-000000000001")


def create_module_anonymous_user(module: str) -> CurrentUser:
    """Create an anonymous user with read-only access to a specific module.

    This is used when a module allows public access (no_auth).
    The user gets READER access to the module but no other permissions.

    Args:
        module: The module to grant access to

    Returns:
        CurrentUser with limited permissions
    """
    # Reader access to the requested module only; every other module
    # resolves to NONE (PermissionMatrix defaults absent keys to NONE).
    return CurrentUser(
        id=PUBLIC_USER_ID,
        supabase_id=None,
        email="public@catalyst.local",
        display_name="Public User",
        role=None,
        groups=[],
        is_super_admin=False,
        effective_permissions=PermissionMatrix({module: AccessLevel.READER}),
        is_service_account=False,
    )


def cors_error_response(status_code: int, detail: str, request: Request) -> JSONResponse:
    """Create a JSONResponse with CORS headers for error responses.

    Only reflects the request origin if it's in the allowed origins list.
    This prevents arbitrary origin reflection (CWE-942).
    """
    from config.settings import get_settings as _get_settings

    response = JSONResponse(
        status_code=status_code,
        content={"detail": detail},
    )

    settings = _get_settings()
    allowed_origins = settings.cors.origins_list
    request_origin = request.headers.get("origin")

    if allowed_origins == ["*"]:
        # Wildcard configured - reflect * (no credentials)
        response.headers["Access-Control-Allow-Origin"] = "*"
    elif request_origin and request_origin in allowed_origins:
        # Origin is in the allowed list - reflect it
        response.headers["Access-Control-Allow-Origin"] = request_origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
    # else: no CORS headers set - browser will block the response

    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS, PATCH"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-API-Key, X-Session-ID"
    return response

# Endpoints that don't require authentication
PUBLIC_ENDPOINTS = {
    "/health",
    "/health/simple",
    "/healthz",  # catalyst-compute / k8s probes
    "/docs",
    "/openapi.json",
    "/redoc",
    "/auth/status",
    "/auth/login",
    "/auth/refresh",
    "/auth/webhook/password-changed",  # identity-provider webhook for password changes
    # MinIO bucket notifications (CAT-167): the handler checks the shared secret.
    "/ingest/events/s3",
    # Token introspection (CAT-197) authenticates its caller itself: an
    # inactive credential must get 200 {"active": false}, not a 401.
    "/auth/introspect",
    # Entra SSO sign-in (CAT-299): the browser has no Catalyst session yet.
    "/auth/sso/providers",
    "/auth/sso/exchange",
    "/auth/sso/link-intent",
    "/metrics",
    "/terminal/status",
    "/terminal/ws",
    "/infrastructure/status",  # Status check is public (no auth required)
    "/mcp",  # MCP mount root (see PUBLIC_PREFIXES note)
    # Catalyst Agents D7: the OAuth client-metadata document (CIMD) third-party authorization
    # servers fetch to learn our client_id; static, secret-free, must work without a session.
    "/agents/mcp/client-metadata.json",
    # Iceberg REST: config discovery is the endpoint clients hit before
    # they authenticate (decision Q5), and the OAuth token endpoint must
    # be reachable to obtain credentials at all.
    "/v1/config",
    "/v1/oauth/tokens",
    # MCP sign-in (CAT-355): the authorization server's own endpoints are what a
    # client or browser reaches BEFORE it has a credential. /oauth/consent/* and
    # /oauth/admin/* are not here: they need a signed-in person.
    "/.well-known/oauth-authorization-server",
    "/oauth/authorize",
    "/oauth/token",
    "/oauth/revoke",
    "/oauth/register",
}

# Prefixes for public share links
PUBLIC_SHARE_PREFIXES: list[str] = []

# Prefixes that are public
PUBLIC_PREFIXES = [
    # Entra SSO start/callback (CAT-299); /auth/sso/admin/* and /auth/sso/me/* stay authenticated.
    "/auth/sso/start/",
    "/auth/sso/callback/",
    "/docs/",
    "/openapi",
    # The MCP mount handles the protocol handshake; it is not an
    # authenticated Catalyst route. Every MCP tool call is proxied back
    # through the REST API with the caller's forwarded credentials, so
    # authorization happens there (and the mount itself 404s unless the
    # mcp_enabled feature flag is on).
    "/mcp/",
    # Models adapter virtual-keys API (services/models). Not user-authed:
    # it is an internal service-to-service surface guarded by an internal
    # token inside the router (MODELS_INTERNAL_TOKEN), consumed by compute
    # across the instance lifecycle including reaper teardown (no user
    # context). The main API mounts no /keys routes, so this is inert there.
    "/keys",
    # Models adapter internal callback surface (LiteLLM -> adapter). Same
    # internal-token guard; the main API mounts no /internal routes.
    "/internal/litellm",
    # Serving control-plane internal surface (services/serving): router
    # config snapshots and MLServer artifact pulls. Guarded by
    # SERVING_INTERNAL_TOKEN inside the router; inert on the main API.
    "/internal/serving",
]


def is_public_endpoint(path: str) -> bool:
    """Check if an endpoint is public (no auth required)."""
    if path in PUBLIC_ENDPOINTS:
        return True
    for prefix in PUBLIC_PREFIXES:
        if path.startswith(prefix):
            return True
    # Check share link prefixes (public access for shared dashboards/charts)
    for prefix in PUBLIC_SHARE_PREFIXES:
        if path.startswith(prefix):
            return True
    # Per-workspace WebSocket endpoints (terminal, etc.) do their own
    # first-message JWT auth and can't receive an Authorization header on
    # the upgrade handshake from a browser — let them through the HTTP
    # middleware. Pattern: /workspaces/<id>/ws/<anything>
    if path.startswith("/workspaces/") and "/ws/" in path:
        return True
    # Volume Inspector terminal WS (WS 3477a6f7 P2): same first-message JWT
    # auth. Pattern: /volumes/<namespace>/inspect/ws/terminal
    if path.startswith("/volumes/") and "/inspect/ws/" in path:
        return True
    return False


# -- MCP sign-in internal tokens (CAT-358) ------------------------------------
# An MCP server never forwards the sign-in token it received. It exchanges it
# for an internal token (about five minutes, same person and scope) and calls
# Catalyst with that. This middleware is shared by the API and compute, so
# both accept it here; Flight accepts it through introspection.
MCP_TOKEN_FAMILY_PREFIX = "cmcp_"
MCP_INTERNAL_PREFIX = "cmcp_it_"
MCP_READ_METHODS = frozenset({"GET", "HEAD"})
# Reads that are sent by POST. The route must refuse anything but a read when
# ``request.state.oauth_read_only`` is set; /query/sql does.
MCP_READ_ONLY_POST_PATHS = frozenset({"/query/sql"})
# A connection is bounded by its consent: scope, lifetime, revocation. These
# endpoints mint or change credentials that would outlive it, or belong to the
# person's own account, so no internal token may use them, whatever its scope.
MCP_INTERNAL_FORBIDDEN_PREFIXES = (
    "/auth/", "/oauth/", "/api-keys", "/user-api-keys", "/service-accounts", "/me/ssh-keys",
    "/users", "/roles", "/groups",
)


# An application key (CAT-384) works on these requests and no others. Each route
# listed must honour ``request.state.app_tables``; /query/sql does.
APP_KEY_ALLOWED = frozenset({("POST", "/query/sql")})
# What AutoML Studio's key may do, below its own project's /models. Importing a
# version from another runtime or repo, deleting and changing the auth mode are
# left out on purpose.
_DEPLOY_KEY_ALLOWED = re.compile(
    r"POST |POST /[a-z0-9-]+/(versions|deployment|deployment/promote|deployment/keys)|GET /[a-z0-9-]+/deployment")


def _app_key_allows(principal, method: str, path: str) -> bool:
    """Whether an application key (AppKeyPrincipal) may make this request."""
    if principal.tables and (method, path) in APP_KEY_ALLOWED:
        return True
    if not principal.deploy_project:
        return False
    owner, _, repo = principal.deploy_project.partition("/")
    base = f"/workspaces/{owner}/projects/{repo}/models"
    return path.startswith(base) and bool(_DEPLOY_KEY_ALLOWED.fullmatch(f"{method} {path[len(base):]}"))


def _credential_with_prefix(request: Request, prefix: str) -> Optional[str]:
    """The bearer token or X-API-Key value that starts with ``prefix``."""
    header = request.headers.get("Authorization", "")
    bearer = header[7:] if header.startswith("Bearer ") else ""
    for value in (bearer, request.headers.get("X-API-Key", "")):
        if value.startswith(prefix):
            return value
    return None


def _mcp_sign_in_bearer(request: Request) -> Optional[str]:
    """The bearer value when it belongs to the MCP sign-in token family."""
    return _credential_with_prefix(request, MCP_TOKEN_FAMILY_PREFIX)


def _resolve_mcp_internal(value: str):
    from api.services.oauth_principal import resolve_internal

    return resolve_internal(value)


def _mcp_scope_error(request: Request, error: str, description: str, scope: Optional[str] = None) -> JSONResponse:
    """403 in the OAuth bearer shape (RFC 6750 section 3.1), so the MCP server
    can pass the reason and the scope needed on to the client."""
    challenge = f'Bearer error="{error}", error_description="{description}"'
    if scope:
        challenge += f', scope="{scope}"'
    response = cors_error_response(403, description, request)
    response.headers["WWW-Authenticate"] = challenge
    response.headers["X-Catalyst-Error"] = error
    return response


# The service directory (CAT-367) promises its callers a 5xx for a fault. A
# service key that could not be CHECKED is one: still refused, but with 503, so
# a database outage does not read as "your key was revoked".
FAULT_REPORTING_PREFIX = "/auth/directory/"


def _note_service_key_fault(request: Optional[Request]) -> None:
    if request is not None:  # None: resolve_credential, which has no response to shape
        request.state.service_key_fault = True


def extract_token(request: Request) -> Optional[str]:
    """
    Extract JWT token from request.

    Checks:
    1. Authorization header (Bearer token)
    2. Cookie (sb-access-token)
    3. Query parameter (token) - used by EventSource/SSE

    Args:
        request: Starlette request object

    Returns:
        JWT token string or None
    """
    # Try Authorization header first
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header[7:]

    # Try cookie
    token = request.cookies.get("sb-access-token")
    if token:
        return token

    # Try query parameter (used by EventSource/SSE which cannot send headers)
    token = request.query_params.get("token")
    if token:
        return token

    return None


def extract_api_key(request: Request) -> Optional[str]:
    """
    Extract API key from request headers.

    Checks:
    1. X-API-Key header
    2. Authorization: Bearer <key> when the token carries an API key prefix
       (pk_live_/sk_live_) — for MCP clients that can only send a bearer
       token. JWTs never carry these prefixes, so they fall through to
       extract_token.

    Args:
        request: Starlette request object

    Returns:
        API key string or None
    """
    api_key = request.headers.get("X-API-Key")
    if api_key:
        return api_key

    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header[7:]
        if token.startswith((PERSONAL_KEY_PREFIX, SERVICE_KEY_PREFIX)):
            return token
    return None


# The process's credential resolver (CAT-197). Token introspection resolves
# credentials through the live AuthMiddleware instance so it shares that
# instance's resolution caches and their invalidation, instead of adding a
# third cache with different semantics. Set by AuthMiddleware.__init__.
_credential_resolver: Optional["AuthMiddleware"] = None


def get_credential_resolver() -> "AuthMiddleware":
    """The AuthMiddleware that resolves credentials in this process.

    Falls back to a detached instance (same resolution logic, its own caches)
    when no app has installed the middleware, e.g. a bare test app.
    """
    global _credential_resolver
    if _credential_resolver is None:
        _credential_resolver = AuthMiddleware(app=None)
    return _credential_resolver


class AuthMiddleware(BaseHTTPMiddleware):
    """
    Authentication middleware that validates JWT tokens and API keys.

    When auth is disabled (FEATURE_AUTH_ENABLED=false):
    - All requests get ANONYMOUS_USER with full access

    When auth is enabled:
    - Public endpoints pass through without auth
    - Module endpoints with 'no_auth' policy get anonymous read access
    - API key requests are validated against service accounts (sk_live_) or personal keys (pk_live_)
    - JWT requests are validated by the configured identity provider (core.identity)
    - Unauthenticated requests to protected endpoints get 401
    """

    def __init__(self, app):
        super().__init__(app)
        self._auth_repository = None
        self._user_api_keys_repository = None
        self._endpoint_security_repository = None
        # Module auth mode cache: {module: (timestamp, mode)}
        self._module_auth_cache: dict[str, tuple[float, Optional[str]]] = {}
        self._module_auth_cache_ttl: float = 60.0  # 60s TTL
        # Last login debounce: {user_id: last_update_time}
        self._last_login_tracker: dict[UUID, float] = {}
        self._last_login_debounce: float = 300.0  # 5 minutes
        # Resolved-user cache: {supabase_id: (cached_at, User)} (perf: skip the
        # ~5 sub-query get_user_by_supabase_id on every authenticated request;
        # the JWT itself is still validated per request, so only permission/group
        # changes lag by at most the TTL). Disable with AUTH_USER_CACHE_TTL=0.
        self._user_cache: dict[UUID, tuple[float, Any]] = {}
        self._user_cache_ttl: float = float(os.getenv("AUTH_USER_CACHE_TTL", "30"))

        # Positive auth-resolution cache (T3/C0-F4): resolved JWT users and
        # verified API keys, keyed by a hash of the secret. This removes the
        # per-request user-resolution DB queries (+ bcrypt) that saturate the DB
        # pool under load. Only successful resolutions are cached; the JWT
        # signature/expiry is still verified on every request before the cache is
        # consulted, so an expired/invalid token is never served from cache.
        from config.settings import get_auth_config

        auth_cfg = get_auth_config()
        # Test-controllable clock offset so TTL expiry can be exercised
        # deterministically without real sleeps.
        self._auth_clock_offset: float = 0.0
        clock = lambda: time.monotonic() + self._auth_clock_offset  # noqa: E731
        self._resolved_auth_cache: KeyedTTLCache[str, CurrentUser] = KeyedTTLCache(
            ttl_seconds=auth_cfg.resolved_cache_ttl,
            max_entries=auth_cfg.resolved_cache_max_entries,
            time_fn=clock,
        )

        global _credential_resolver
        _credential_resolver = self

    @property
    def _positive_cache_enabled(self) -> bool:
        """Whether ANY resolved principal may be served from cache.

        ``AUTH_USER_CACHE_TTL=0`` is the documented kill switch, and an
        operator reaches for it precisely when a deactivation or permission
        change has to take effect NOW. It has to cover the resolved-auth cache
        (T3/C0-F4) as well as the older per-supabase-id cache — otherwise the
        switch reads as off while resolutions keep coming from memory.

        Read through a property, not captured at construction, so tests and
        runtime reconfiguration both see the current value.
        """
        return self._user_cache_ttl > 0

    @staticmethod
    def _auth_cache_key(kind: str, secret: str) -> str:
        """Derive a cache key from a secret without holding the raw secret.

        Hashing keeps raw tokens/keys out of the long-lived cache dict and out of
        any accidental log/repr of it.
        """
        digest = hashlib.sha256(secret.encode("utf-8")).hexdigest()
        return f"{kind}:{digest}"

    def invalidate_auth_caches(self) -> None:
        """Drop all cached auth resolutions on THIS middleware instance.

        NOTE: this is a per-process primitive and is intentionally NOT the
        correctness mechanism for revocation. The auth cache lives per pod/worker
        (each has its own instance) and route handlers cannot reach this instance,
        so a key revoke / logout / permission change cannot be invalidated globally.
        The effective, guaranteed bound on staleness is the (short) TTL
        (``AUTH_RESOLVED_CACHE_TTL``). Kept for tests and future in-process use.
        """
        self._resolved_auth_cache.clear()

    async def resolve_credential(self, credential: str) -> Optional[CurrentUser]:
        """Resolve a JWT or API key to its principal, or None (CAT-197).

        Exactly the resolution an authenticated request gets, through the same
        caches: API keys by prefix, anything else as a JWT.
        """
        if credential.startswith((MCP_TOKEN_FAMILY_PREFIX, APP_KEY_PREFIX)):
            # Never a caller for third-party introspection, never a session. An
            # application key reported active would lose its table limit.
            return None
        if credential.startswith((PERSONAL_KEY_PREFIX, SERVICE_KEY_PREFIX)):
            return await self._validate_api_key(credential, None)
        return await self._validate_jwt(credential, None)

    def _auth_cache_advance_for_test(self, seconds: float) -> None:
        """Test-only: advance the auth cache clock to force TTL expiry."""
        self._auth_clock_offset += seconds

    def _get_auth_repository(self):
        """Lazy load auth repository to avoid import issues."""
        if self._auth_repository is None:
            from core.auth_repository import AuthRepository
            conn_string = get_app_db_uri()
            if conn_string:
                self._auth_repository = AuthRepository(conn_string)
        return self._auth_repository

    def _get_user_api_keys_repository(self):
        """Lazy load user API keys repository to avoid import issues."""
        if self._user_api_keys_repository is None:
            from core.user_api_keys_repository import UserApiKeysRepository
            conn_string = get_app_db_uri()
            if conn_string:
                self._user_api_keys_repository = UserApiKeysRepository(conn_string)
        return self._user_api_keys_repository

    def _get_endpoint_security_repository(self):
        """Lazy load endpoint security repository to avoid import issues."""
        if self._endpoint_security_repository is None:
            from core.endpoint_security_repository import EndpointSecurityRepository
            conn_string = get_app_db_uri()
            if conn_string:
                self._endpoint_security_repository = EndpointSecurityRepository(conn_string)
        return self._endpoint_security_repository

    async def _get_module_auth_mode(self, module: str) -> Optional[str]:
        """Get the authentication mode for a module (cached, non-blocking).

        Uses a 60-second in-memory cache and runs DB calls in a thread executor
        to avoid blocking the async event loop.

        Args:
            module: Module name

        Returns:
            'no_auth' or 'key_auth', or None if repository unavailable
        """
        # Check cache
        cached = self._module_auth_cache.get(module)
        if cached is not None:
            cached_at, mode = cached
            if time.time() - cached_at < self._module_auth_cache_ttl:
                return mode

        try:
            repo = self._get_endpoint_security_repository()
            if repo:
                loop = asyncio.get_event_loop()
                auth_mode = await loop.run_in_executor(
                    None, lambda: repo.get_auth_mode(module)
                )
                result = auth_mode.value
                self._module_auth_cache[module] = (time.time(), result)
                return result
        except Exception as e:
            logger.warning(f"Failed to get auth mode for module {module}: {e}")
        return None

    async def dispatch(self, request: Request, call_next) -> Response:
        # Always allow OPTIONS requests to pass through for CORS preflight
        if request.method == "OPTIONS":
            return await call_next(request)

        # Check if auth is enabled (cached; fail-safe — enabling is immediate).
        # Async variant so a cache MISS runs the DB read off the event loop.
        if not await cached_is_auth_enabled_async():
            # Auth disabled - grant full access
            request.state.user = ANONYMOUS_USER
            request.state.auth_enabled = False
            return await call_next(request)

        request.state.auth_enabled = True

        # Public endpoints don't require auth
        if is_public_endpoint(request.url.path):
            request.state.user = None
            return await call_next(request)

        # Dev mode: bypass token validation, treat everyone as super admin
        # Auth endpoints still work normally so login flow is preserved
        if is_dev_super_admin_bypass():
            # Still validate tokens on auth endpoints so login works
            if not request.url.path.startswith("/auth"):
                logger.debug("Dev super admin bypass: granting full access")
                request.state.user = ANONYMOUS_USER
                return await call_next(request)

        # Check if module allows anonymous access via endpoint security policy
        module = get_module_for_endpoint(request.url.path)
        if module:
            auth_mode = await self._get_module_auth_mode(module)
            if auth_mode == "no_auth":
                # Module allows public access - grant limited anonymous user
                request.state.user = create_module_anonymous_user(module)
                return await call_next(request)

        # MCP sign-in (CAT-358). A value from that token family is never a
        # session token or a key, so it is settled here: an internal token is
        # accepted under its own rules, everything else in the family (a
        # sign-in access token, a refresh token, a code) is refused. Header
        # only: these never travel in a cookie or a query string.
        sign_in_value = _mcp_sign_in_bearer(request)
        if sign_in_value is not None:
            return await self._dispatch_mcp_internal(sign_in_value, request, call_next)

        # An application key is never a session or a personal key: settled here.
        app_key = _credential_with_prefix(request, APP_KEY_PREFIX)
        if app_key is not None:
            return await self._dispatch_app_key(app_key, request, call_next)

        # Try API key authentication first
        api_key = extract_api_key(request)
        if api_key:
            user = await self._validate_api_key(api_key, request)
            if user:
                request.state.user = user
                # Routes with their own credential check (Iceberg REST) trust
                # this marker instead of re-validating the key as a JWT.
                request.state.authenticated_via = "api_key"
                return await call_next(request)
            else:
                if (getattr(request.state, "service_key_fault", False)
                        and request.url.path.startswith(FAULT_REPORTING_PREFIX)):
                    return cors_error_response(503, "Credential check unavailable", request)
                return cors_error_response(401, "Invalid API key", request)

        # Try JWT authentication
        token = extract_token(request)
        if token:
            user = await self._validate_jwt(token, request)
            if user:
                request.state.user = user
                return await call_next(request)
            else:
                return cors_error_response(401, "Invalid or expired token", request)

        # No authentication provided
        return cors_error_response(401, "Not authenticated", request)

    async def _dispatch_mcp_internal(self, value: str, request: Request, call_next) -> Response:
        """A request bearing an MCP sign-in value. See ``MCP_INTERNAL_*`` above."""
        if not value.startswith(MCP_INTERNAL_PREFIX):
            # A sign-in access token presented directly (D2), a refresh token, a code.
            return cors_error_response(401, "Invalid or expired token", request)
        path, method = request.url.path, request.method
        try:
            found = await asyncio.to_thread(_resolve_mcp_internal, value)
        except Exception as e:  # fail closed; never echo error text
            logger.error("Internal token resolution failed closed: %s", type(e).__name__)
            found = None
        if found is None:
            return cors_error_response(401, "Invalid or expired token", request)
        if path.startswith(MCP_INTERNAL_FORBIDDEN_PREFIXES):
            return _mcp_scope_error(request, "credential_management_not_allowed",
                                    "A connected application cannot manage accounts or credentials.")
        if found.read_only and method not in MCP_READ_METHODS and path not in MCP_READ_ONLY_POST_PATHS:
            return _mcp_scope_error(request, "insufficient_scope",
                                    "This connection is read-only. The change needs the write scope.",
                                    scope="write")
        request.state.user = found.user
        request.state.authenticated_via = "mcp_internal"
        request.state.oauth_read_only = found.read_only
        request.state.oauth_client_id = found.token.client_id
        return await call_next(request)

    async def _dispatch_app_key(self, value: str, request: Request, call_next) -> Response:
        """A request bearing a Foundry application's key (CAT-384): it may run SQL,
        which the route limits to its declared tables, or deploy AutoML models."""
        cache_key = self._auth_cache_key("appkey", value)
        found = self._resolved_auth_cache.get(cache_key) if self._positive_cache_enabled else None
        if found is None:
            try:
                repo = self._get_user_api_keys_repository()
                found = await asyncio.to_thread(repo.validate_app_key, value) if repo else None
            except Exception as e:  # fail closed; never echo error text
                logger.error("Application key check failed closed: %s", type(e).__name__)
                found = None
            if found is not None and self._positive_cache_enabled:
                self._resolved_auth_cache.set(cache_key, found)
        if found is None:
            return cors_error_response(401, "Invalid API key", request)
        if not _app_key_allows(found, request.method, request.url.path):
            return cors_error_response(
                403, "An application's key can only run SQL queries (POST /query/sql) on the tables "
                     "listed in its foundry.yaml, or deploy models if it belongs to AutoML Studio.", request)
        request.state.user = found.user
        request.state.authenticated_via = "app_key"
        request.state.app_tables = found.tables
        return await call_next(request)

    async def _validate_api_key(self, api_key: str, request: Request) -> Optional[CurrentUser]:
        """Validate API key and return user context (non-blocking).

        Supports both service account keys (sk_live_) and personal keys (pk_live_).
        DB calls are run in a thread executor to avoid blocking the event loop.
        """
        from core.api_keys import is_personal_key

        loop = asyncio.get_event_loop()

        # Serve a previously-verified key from cache (positive results only), so
        # bcrypt + the multi-query DB lookup are skipped on the hot path. A revoked
        # key stops working within the TTL — that (short) window is the only bound;
        # see invalidate_auth_caches() for why per-process invalidation is not relied on.
        cache_key = self._auth_cache_key("apikey", api_key)
        if self._positive_cache_enabled:
            cached = self._resolved_auth_cache.get(cache_key)
            if cached is not None:
                return cached

        # Check if this is a personal key (pk_live_)
        if is_personal_key(api_key):
            user_keys_repo = self._get_user_api_keys_repository()
            if not user_keys_repo:
                logger.warning("User API keys repository not available for personal key validation")
                return None

            try:
                user = await loop.run_in_executor(
                    None, lambda: user_keys_repo.validate_personal_key(api_key)
                )
            except Exception as e:
                logger.error(f"Error validating personal API key: {e}")
                return None
            if user is not None and self._positive_cache_enabled:  # never a failure
                self._resolved_auth_cache.set(cache_key, user)
            return user

        # Otherwise, validate as service account key (sk_live_)
        auth_repo = self._get_auth_repository()
        if not auth_repo:
            logger.warning("Auth repository not available for API key validation")
            _note_service_key_fault(request)
            return None

        try:
            user = await loop.run_in_executor(
                None, lambda: auth_repo.validate_api_key(api_key)
            )
        except Exception as e:
            logger.error(f"Error validating API key: {e}")
            _note_service_key_fault(request)
            return None
        if user is not None and self._positive_cache_enabled:  # never a failure
            self._resolved_auth_cache.set(cache_key, user)
        return user

    async def _resolve_iceberg_token(
        self, identity: TokenValidation, token: str
    ) -> Optional[CurrentUser]:
        """Resolve an Iceberg OAuth shim token to its service account (CAT-254).

        Only tokens from our own minter (issuer + token_use) qualify; anything
        else claiming token_use=iceberg_rest is rejected, not treated as a user.
        """
        if identity.claims.get("iss") != ICEBERG_TOKEN_ISSUER:
            logger.warning("iceberg_rest token with unexpected issuer rejected")
            return None
        try:
            account_id = UUID(identity.subject or "")
        except ValueError:
            logger.warning("iceberg_rest token with non-UUID subject rejected")
            return None

        key_prefix = identity.claims.get("kp")
        if not isinstance(key_prefix, str) or not key_prefix:
            # Bound to the minting key (L4); unbound tokens cannot be revoked by
            # key rotation, so they are refused (they live at most 1h).
            logger.warning("iceberg_rest token without key binding rejected")
            return None

        cache_key = self._auth_cache_key("jwt", token)
        if self._positive_cache_enabled:
            cached = self._resolved_auth_cache.get(cache_key)
            if cached is not None:
                return cached

        auth_repo = self._get_auth_repository()
        if not auth_repo:
            logger.warning("Auth repository not available for iceberg token validation")
            return None
        loop = asyncio.get_event_loop()
        try:
            user = await loop.run_in_executor(
                None, lambda: auth_repo.get_service_account_user(account_id, key_prefix=key_prefix)
            )
        except Exception as e:
            logger.error(f"Error resolving iceberg token service account: {e}")
            return None
        if user is not None and self._positive_cache_enabled:
            self._resolved_auth_cache.set(cache_key, user)
        return user

    async def _validate_jwt(self, token: str, request: Request) -> Optional[CurrentUser]:
        """Validate JWT token and return user context (non-blocking).

        DB calls are run in a thread executor to avoid blocking the event loop.
        update_last_login is debounced to once per 5 minutes per user.
        """
        loop = asyncio.get_event_loop()

        # Validate token (sync call, run in executor). This verifies the
        # signature and expiry and MUST run on every request — it is never cached,
        # so an expired/revoked token is always rejected here before the cache is
        # consulted.
        identity = await loop.run_in_executor(None, lambda: _verify_identity_token(token))
        if not identity.active:
            return None

        # Tokens minted by the Iceberg OAuth shim carry a service account id as
        # `sub`, not an identity-provider user id (CAT-254): resolve to the
        # account and never sync a users row.
        if identity.claims.get("token_use") == ICEBERG_TOKEN_USE:
            return await self._resolve_iceberg_token(identity, token)

        # The token's signature/expiry is now verified. Serve the resolved user
        # from cache (positive results only) to skip the per-request user-resolution
        # DB queries. Keyed by the token, so distinct tokens never collide.
        cache_key = self._auth_cache_key("jwt", token)
        if self._positive_cache_enabled:
            cached_user = self._resolved_auth_cache.get(cache_key)
            if cached_user is not None:
                return cached_user

        # Extract the external (identity-provider) user ID. It is stored in the
        # users.supabase_id column, whose name is kept for compatibility.
        sub = identity.subject
        if not sub:
            logger.warning("JWT missing 'sub' claim")
            return None

        try:
            supabase_id = UUID(sub)
        except ValueError:
            logger.warning(f"Invalid UUID in 'sub' claim: {sub}")
            return None

        # Resolved-user cache: on a hit within TTL, skip the DB user lookup
        # entirely (the JWT above is already validated). Big win under load /
        # SSE polling where the same user hammers many requests.
        if self._positive_cache_enabled:
            cached = self._user_cache.get(supabase_id)
            if cached is not None and (time.time() - cached[0]) < self._user_cache_ttl:
                return cached[1]  # cached CurrentUser (active at cache time)

        # Get user from our database
        auth_repo = self._get_auth_repository()
        if not auth_repo:
            logger.warning("Auth repository not available for JWT validation")
            return None

        try:
            user = await loop.run_in_executor(
                None, lambda: auth_repo.get_user_by_supabase_id(supabase_id)
            )
            if not user:
                # User exists in the identity provider but not in our DB - sync
                # them. Linking to an existing user by email needs a verified
                # email (CAT-203); only this first-login path pays for the check.
                email_verified = await _email_is_verified(identity, sub)
                user = await loop.run_in_executor(
                    None,
                    lambda: auth_repo.sync_external_identity(
                        external_id=supabase_id,
                        email=identity.email or "",
                        display_name=identity.display_name,
                        email_verified=email_verified,
                    ),
                )
                if user is None:
                    logger.warning("Identity sync returned no user; rejecting token")
                    return None

            if not user.is_active:
                logger.warning(f"User {user.id} is inactive")
                return None

            # Debounced update_last_login (once per 5 min per user)
            now = time.time()
            last_updated = self._last_login_tracker.get(user.id, 0)
            if now - last_updated > self._last_login_debounce:
                self._last_login_tracker[user.id] = now
                # Fire and forget in executor (non-blocking)
                loop.run_in_executor(
                    None, lambda: auth_repo.update_last_login(user.id)
                )

            # Build CurrentUser and cache the positive resolution in both the
            # token-keyed resolved-auth cache and the supabase_id-keyed user cache
            # (both are consulted on entry above).
            current_user = CurrentUser(
                id=user.id,
                supabase_id=user.supabase_id,
                email=user.email,
                display_name=user.display_name,
                role=user.role,
                groups=user.groups,
                is_super_admin=user.is_super_admin,
                effective_permissions=user.effective_permissions,
                is_service_account=False,
            )
            if self._positive_cache_enabled:
                self._user_cache[supabase_id] = (time.time(), current_user)
                self._resolved_auth_cache.set(cache_key, current_user)
            return current_user

        except Exception as e:
            logger.error(f"Error getting user from database: {e}")
            return None


def get_current_user(request: Request) -> CurrentUser:
    """
    Get the current authenticated user from request state.

    Use this as a FastAPI dependency:
        @app.get("/protected")
        def protected_endpoint(user: CurrentUser = Depends(get_current_user)):
            ...

    Raises:
        HTTPException: 401 if no user in request state
    """
    from fastapi import HTTPException

    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated",
        )
    return user


def get_optional_user(request: Request) -> Optional[CurrentUser]:
    """
    Get the current user if authenticated, None otherwise.

    Use for endpoints that work differently when authenticated.
    """
    return getattr(request.state, "user", None)


def validate_jwt_token(token: str) -> dict:
    """
    Validate a JWT token and return its payload.

    This is a standalone function for validating JWT tokens outside of the
    middleware context (e.g., for the Iceberg REST Catalog API).

    Args:
        token: JWT token string

    Returns:
        Decoded JWT payload as dictionary

    Raises:
        ValueError: If token is invalid or expired
    """
    identity = _verify_identity_token(token)
    if not identity.active:
        raise ValueError("Invalid or expired token")

    # Validate required claims
    if not identity.subject:
        raise ValueError("JWT missing 'sub' claim")

    return dict(identity.claims)
