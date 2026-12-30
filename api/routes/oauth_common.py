"""Shared plumbing for the MCP sign-in routes: dependencies, rate limits, callers.

The getters are module functions so tests can monkeypatch them.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any, Optional

from fastapi import HTTPException, Request

from config.settings import get_app_db_uri
from core.client_ip import get_client_ip
from core.oauth.pending import PendingStore
from core.oauth.server import AuthorizationServer, Caller
from core.oauth.settings import Deployment, get_settings, load_deployment, log_deployment_warnings
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

# Per-IP limits, requests per minute. A whole Kaiju install shares one address
# at the token endpoint, so that one is the widest.
LIMITS = {"metadata": 120, "authorize": 30, "consent": 60, "token": 300, "revoke": 60, "register": 5,
          "admin": 60}
_limiters: dict[int, tuple[str, Any]] = {}


@lru_cache(maxsize=1)
def get_deployment() -> Deployment:
    deployment = load_deployment()
    log_deployment_warnings(deployment)
    return deployment


def get_repo() -> Any:
    from core.oauth.repository import OAuthRepository

    uri = get_app_db_uri()
    if not uri:
        raise HTTPException(status_code=503, detail="Application database not configured")
    return OAuthRepository(uri)


def get_pending_store() -> PendingStore:
    from core.sso.one_time import default_key_value

    return PendingStore(default_key_value())


def get_server() -> AuthorizationServer:
    return AuthorizationServer(repository=get_repo(), settings=get_settings, deployment=get_deployment(),
                               pending=get_pending_store)


def _limiter(per_minute: int) -> Any:
    """Valkey limiter when available (shared across replicas); else in-memory,
    retrying Valkey on every call so an outage does not latch."""
    cached = _limiters.get(per_minute)
    if cached is not None and cached[0] == "valkey":
        return cached[1]
    try:
        from config.settings import get_valkey_config
        from core.valkey_client import get_valkey_client

        cfg = get_valkey_config()
        if cfg.enabled and cfg.rate_limit_enabled and get_valkey_client().is_available():
            from api.middleware.rate_limit import ValkeyRateLimiter

            limiter = ValkeyRateLimiter(requests_per_minute=per_minute, requests_per_hour=per_minute * 30)
            _limiters[per_minute] = ("valkey", limiter)
            return limiter
    except Exception as exc:
        logger.warning("OAuth rate limiter falls back to in-memory: %s", type(exc).__name__)
    if cached is None:
        from api.middleware.rate_limit import SlidingWindowRateLimiter

        cached = ("memory", SlidingWindowRateLimiter(requests_per_minute=per_minute,
                                                     requests_per_hour=per_minute * 30))
        _limiters[per_minute] = cached
    return cached[1]


def rate_limited(request: Request, bucket: str) -> Optional[int]:
    """None when allowed; otherwise the seconds to wait."""
    allowed, retry_after = _limiter(LIMITS[bucket]).is_allowed(f"oauth:{bucket}:ip:{get_client_ip(request)}")
    return None if allowed else int(retry_after or 60)


def caller_of(request: Request) -> Caller:
    return Caller(ip_address=get_client_ip(request), user_agent=request.headers.get("User-Agent"))


def require_session_user(request: Request) -> CurrentUser:
    """A person signed in to the console, proven by a session token in the
    Authorization header. Not an API key, not a service account, not a cookie:
    consent is given by a person, and a header cannot be sent cross-site."""
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail={"code": "not_authenticated", "message": "Sign in first."})
    header = request.headers.get("Authorization", "")
    by_key = getattr(request.state, "authenticated_via", None) is not None or request.headers.get("X-API-Key")
    if by_key or not header.lower().startswith("bearer ") or user.is_service_account or user.supabase_id is None:
        raise HTTPException(status_code=403, detail={
            "code": "session_required",
            "message": "This needs a person signed in to the console, not a key."})
    return user


async def calling_service_account(request: Request) -> Optional[str]:
    """The id of the service account whose key this request carries, else None.

    /oauth/token is a public path, so the middleware has not looked at the
    request's credential; the token exchange is the one grant that has a caller
    to authenticate (the MCP server, with its ``sk_live_`` key).
    """
    from api.middleware.auth import extract_api_key, get_credential_resolver
    from core.api_keys import SERVICE_KEY_PREFIX

    key = extract_api_key(request)
    if not key or not key.startswith(SERVICE_KEY_PREFIX):
        return None
    try:
        account = await get_credential_resolver().resolve_credential(key)
    except Exception as exc:
        logger.error("Token-exchange caller resolution failed closed: %s", type(exc).__name__)
        return None
    if account is None or not account.is_service_account:
        return None
    return str(account.id)


# -- connected applications (CAT-360) -------------------------------------------

def connection_view(view: Any, resources: dict[str, Any], *, with_person: bool = False) -> dict[str, Any]:
    """One connected application, as the Settings and administration lists show
    it. Ids, names and times: nothing that authenticates."""
    from urllib.parse import urlsplit

    from core.oauth.models import KIND_METADATA_DOCUMENT, RESOURCE_MCP

    grant = view.grant
    known = grant.resource in resources
    verified = view.client_kind == KIND_METADATA_DOCUMENT

    def when(value: Any) -> Optional[str]:
        return value.isoformat() if value else None

    out: dict[str, Any] = {
        "id": grant.id,
        "client": {"id": grant.oauth_client_id, "name": view.client_name, "kind": view.client_kind,
                   "client_id": view.client_id,
                   "verified_host": urlsplit(view.client_id).hostname if verified else None,
                   "blocked": view.client_blocked},
        "resource": {"address": grant.resource, "name": resources[grant.resource].display_name if known else grant.resource,
                     "kind": resources[grant.resource].kind if known else RESOURCE_MCP},
        "scope": list(grant.scope),
        "connected_at": when(grant.consented_at),
        "last_used_at": when(grant.last_used_at),
        "expires_at": when(grant.expires_at),
    }
    if with_person:
        out["user"] = {"id": grant.user_id, "email": view.user_email}
    return out


def list_connections(*, user_id: Optional[str]) -> list[dict[str, Any]]:
    repo = get_repo()
    resources = {r.resource: r for r in repo.list_resources()}
    return [connection_view(v, resources, with_person=user_id is None) for v in repo.list_grants(user_id=user_id)]


def uuid_or_none(value: str) -> Optional[str]:
    """A path id as a canonical UUID, or None. Taken as text and checked here
    because the framework's own answer to a malformed id repeats what was sent,
    and a confused client may send a token where an id belongs."""
    from uuid import UUID

    try:
        return str(UUID(value))
    except (ValueError, AttributeError, TypeError):
        return None
