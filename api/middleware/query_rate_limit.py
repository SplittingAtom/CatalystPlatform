"""Per-principal rate limiting for the query endpoints (CAT-263).

The query endpoints carry a tighter limit than the global middleware
(default 20/min, 200/hour per user). The defaults are configurable, and
individual principals (e.g. the benchmark account used for concurrency load
tests) can get an explicit override. Authentication is never bypassed: an
override only changes how many authenticated queries a principal may run.

Environment:
    QUERY_RATE_LIMIT_PER_MINUTE   default 20
    QUERY_RATE_LIMIT_PER_HOUR     default 200
    QUERY_RATE_LIMIT_OVERRIDES    "<user_id>=<per_min>/<per_hour>,..."  (optional;
                                  user_id = platform public.users.id, not the JWT sub)

Invalid values are logged and ignored, so a typo falls back to the stricter
default rather than loosening anything.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from typing import Callable, Mapping, Optional

from api.middleware.rate_limit import RateLimiterProtocol

logger = logging.getLogger(__name__)

DEFAULT_PER_MINUTE = 20
DEFAULT_PER_HOUR = 200
# Upper bound for any configured value: keeps a fat-fingered override finite.
MAX_LIMIT = 1_000_000


@dataclass(frozen=True)
class QueryRateLimits:
    per_minute: int
    per_hour: int


def _parse_positive(raw: Optional[str], default: int, name: str) -> int:
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        logger.error("Invalid %s=%r; using default %d", name, raw, default)
        return default
    if not 1 <= value <= MAX_LIMIT:
        logger.error("Out-of-range %s=%r; using default %d", name, raw, default)
        return default
    return value


def parse_overrides(raw: Optional[str]) -> dict[str, QueryRateLimits]:
    """Parse ``id=per_min/per_hour`` pairs; malformed entries are skipped."""
    overrides: dict[str, QueryRateLimits] = {}
    if not raw:
        return overrides
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        principal, sep, limits = entry.partition("=")
        per_min_raw, slash, per_hour_raw = limits.partition("/")
        principal = principal.strip()
        if not sep or not slash or not principal:
            logger.error("Ignoring malformed QUERY_RATE_LIMIT_OVERRIDES entry %r", entry)
            continue
        try:
            per_min, per_hour = int(per_min_raw), int(per_hour_raw)
        except ValueError:
            logger.error("Ignoring non-numeric QUERY_RATE_LIMIT_OVERRIDES entry %r", entry)
            continue
        if not (1 <= per_min <= MAX_LIMIT and 1 <= per_hour <= MAX_LIMIT):
            logger.error("Ignoring out-of-range QUERY_RATE_LIMIT_OVERRIDES entry %r", entry)
            continue
        overrides[principal] = QueryRateLimits(per_min, per_hour)
    return overrides


@dataclass(frozen=True)
class QueryRateConfig:
    default: QueryRateLimits
    overrides: Mapping[str, QueryRateLimits]

    def limits_for(self, principal_id: Optional[str]) -> QueryRateLimits:
        if principal_id is not None and principal_id in self.overrides:
            return self.overrides[principal_id]
        return self.default


def load_query_rate_config(env: Mapping[str, str] = os.environ) -> QueryRateConfig:
    default = QueryRateLimits(
        per_minute=_parse_positive(
            env.get("QUERY_RATE_LIMIT_PER_MINUTE"), DEFAULT_PER_MINUTE,
            "QUERY_RATE_LIMIT_PER_MINUTE"),
        per_hour=_parse_positive(
            env.get("QUERY_RATE_LIMIT_PER_HOUR"), DEFAULT_PER_HOUR,
            "QUERY_RATE_LIMIT_PER_HOUR"),
    )
    overrides = parse_overrides(env.get("QUERY_RATE_LIMIT_OVERRIDES"))
    if overrides:
        logger.info("Query rate-limit overrides configured for %d principal(s)", len(overrides))
    return QueryRateConfig(default=default, overrides=overrides)


def build_limiter(limits: QueryRateLimits) -> RateLimiterProtocol:
    """Valkey-backed (shared across workers/pods) when available, else in-memory."""
    from api.middleware.rate_limit import SlidingWindowRateLimiter, ValkeyRateLimiter

    try:
        from config.settings import get_valkey_config
        from core.valkey_client import get_valkey_client

        valkey_config = get_valkey_config()
        if valkey_config.enabled and valkey_config.rate_limit_enabled:
            if get_valkey_client().is_available():
                return ValkeyRateLimiter(
                    requests_per_minute=limits.per_minute,
                    requests_per_hour=limits.per_hour,
                )
            logger.warning("Valkey unavailable; query rate limit is per-process")
    except Exception as exc:  # noqa: BLE001 — degrade to local limiting, never open
        logger.warning("Valkey rate limiter setup failed (%s); using in-memory", exc)
    return SlidingWindowRateLimiter(
        requests_per_minute=limits.per_minute,
        requests_per_hour=limits.per_hour,
    )


class QueryRateLimiterRegistry:
    """One limiter per distinct limit pair, built lazily and shared."""

    def __init__(
        self,
        config: QueryRateConfig,
        factory: Callable[[QueryRateLimits], RateLimiterProtocol] = build_limiter,
    ) -> None:
        self._config = config
        self._factory = factory
        self._limiters: dict[QueryRateLimits, RateLimiterProtocol] = {}
        self._lock = threading.Lock()

    def limiter_for(self, principal_id: Optional[str]) -> RateLimiterProtocol:
        limits = self._config.limits_for(principal_id)
        with self._lock:
            limiter = self._limiters.get(limits)
            if limiter is None:
                limiter = self._factory(limits)
                self._limiters = {**self._limiters, limits: limiter}
            return limiter
