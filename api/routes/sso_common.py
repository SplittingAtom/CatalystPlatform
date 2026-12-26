"""Shared plumbing for the SSO routes: dependencies, errors, rate limits.

The getters are module functions so tests can monkeypatch them.
"""

from __future__ import annotations

import logging
from typing import Any, NoReturn, Optional

from fastapi import HTTPException, Request

from config.settings import get_app_db_uri
from core.client_ip import get_client_ip
from core.sso.bridge import GoTrueBridge
from core.sso.config import SsoConfig, get_sso_config
from core.sso.discovery import DiscoveryCache, get_discovery_cache
from core.sso.errors import SsoConfigError
from core.sso.one_time import KeyValue, OneTimeStore, default_key_value
from core.sso.sealing import sealer_from_key

logger = logging.getLogger(__name__)

# Per-IP limits (spec §5): start/callback/exchange 20/min, link use 5/min.
FLOW_PER_MINUTE = 20
LINK_PER_MINUTE = 5

_limiters: dict[int, tuple[str, Any]] = {}

# Browser-bound cookies on the API host (spec §5-§6; review M1/M2). The
# ``__Host-`` names need https; plain names are used for http (local dev).
STATE_COOKIE = "catalyst-sso"
EXCHANGE_COOKIE = "catalyst-sso-x"
LINK_COOKIE = "catalyst-sso-link"
EXCHANGE_COOKIE_TTL_SECONDS = 120


def cookie_name(base: str, config: SsoConfig) -> str:
    return f"__Host-{base}" if config.secure else base


def set_bound_cookie(response: Any, base: str, value: str, max_age: int, config: SsoConfig) -> None:
    response.set_cookie(cookie_name(base, config), value, max_age=max_age, path="/",
                        secure=config.secure, httponly=True, samesite="lax")


def clear_bound_cookie(response: Any, base: str) -> None:
    response.delete_cookie(f"__Host-{base}", path="/", secure=True, httponly=True, samesite="lax")
    response.delete_cookie(base, path="/", httponly=True, samesite="lax")


def read_bound_cookie(request: Request, base: str, config: SsoConfig) -> str:
    return request.cookies.get(cookie_name(base, config)) or ""


def get_config() -> SsoConfig:
    return get_sso_config()


def get_repo() -> Any:
    from core.sso.repository import SsoRepository

    uri = get_app_db_uri()
    if not uri:
        raise HTTPException(status_code=500, detail="Application database not configured")
    return SsoRepository(uri)


def get_bridge() -> GoTrueBridge:
    return GoTrueBridge.from_settings()


def get_cache() -> DiscoveryCache:
    return get_discovery_cache()


def get_key_value() -> KeyValue:
    return default_key_value()


def get_one_time_store(config: SsoConfig) -> OneTimeStore:
    """Raises ``SsoConfigError`` (no key) or ``SsoFlowError`` (no Valkey)."""
    return OneTimeStore(sealer_from_key(config.encryption_key), get_key_value())


def raise_config_error(exc: SsoConfigError) -> NoReturn:
    raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message})


def http_error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _limiter(per_minute: int) -> Any:
    """Valkey limiter when available (cached); the in-memory fallback is kept
    per rate but Valkey is retried on every call, so an outage at first use
    doesn't latch per-replica limits forever (review L5)."""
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
        logger.warning("SSO rate limiter falls back to in-memory: %s", type(exc).__name__)
    if cached is None:
        from api.middleware.rate_limit import SlidingWindowRateLimiter

        cached = ("memory", SlidingWindowRateLimiter(requests_per_minute=per_minute,
                                                     requests_per_hour=per_minute * 30))
        _limiters[per_minute] = cached
    return cached[1]


def check_rate_limit(request: Request, bucket: str, per_minute: int = FLOW_PER_MINUTE) -> None:
    allowed, retry_after = _limiter(per_minute).is_allowed(f"sso:{bucket}:ip:{get_client_ip(request)}")
    if not allowed:
        raise HTTPException(status_code=429, detail={"code": "rate_limited",
                                                     "message": "Too many sign-in attempts. Please wait."},
                            headers={"Retry-After": str(retry_after or 60)})


def client_meta(request: Optional[Request]) -> dict[str, Optional[str]]:
    if request is None:
        return {"ip_address": None, "user_agent": None}
    return {"ip_address": get_client_ip(request), "user_agent": request.headers.get("User-Agent")}
