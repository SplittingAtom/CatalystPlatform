"""Rate limiting middleware for Catalyst AI Datalake.

Supports both in-memory and distributed (Valkey-backed) rate limiting.
When Valkey is available and enabled, rate limits are shared across all
workers. Falls back to in-memory rate limiting when Valkey is unavailable.
"""

import logging
import time
from collections import defaultdict
from typing import Optional, Protocol

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from core.client_ip import get_client_ip as resolve_request_ip

logger = logging.getLogger(__name__)


class RateLimiterProtocol(Protocol):
    """Protocol for rate limiter implementations."""

    def is_allowed(self, key: str) -> tuple[bool, Optional[int]]:
        """Check if request is allowed."""
        ...

    def get_remaining(self, key: str) -> tuple[int, int]:
        """Get remaining requests."""
        ...


class SlidingWindowRateLimiter:
    """
    In-memory sliding window rate limiter.

    Tracks request counts in sliding time windows for rate limiting.
    """

    def __init__(
        self,
        requests_per_minute: int = 300,
        requests_per_hour: int = 3000,
    ):
        """
        Initialize the rate limiter.

        Args:
            requests_per_minute: Max requests per minute per key
            requests_per_hour: Max requests per hour per key
        """
        self.requests_per_minute = requests_per_minute
        self.requests_per_hour = requests_per_hour

        # Store timestamps of requests per key
        # {key: [timestamp1, timestamp2, ...]}
        self._minute_windows: dict[str, list[float]] = defaultdict(list)
        self._hour_windows: dict[str, list[float]] = defaultdict(list)

        # Cleanup interval (every 1000 requests)
        self._request_count = 0
        self._cleanup_interval = 1000

    def _cleanup_old_entries(self, window: dict[str, list[float]], max_age: float) -> None:
        """Remove entries older than max_age from the window."""
        now = time.time()
        cutoff = now - max_age

        keys_to_remove = []
        for key, timestamps in window.items():
            # Filter out old timestamps
            window[key] = [ts for ts in timestamps if ts > cutoff]
            if not window[key]:
                keys_to_remove.append(key)

        # Remove empty keys
        for key in keys_to_remove:
            del window[key]

    def _maybe_cleanup(self) -> None:
        """Periodically cleanup old entries to prevent memory growth."""
        self._request_count += 1
        if self._request_count >= self._cleanup_interval:
            self._request_count = 0
            self._cleanup_old_entries(self._minute_windows, 60)
            self._cleanup_old_entries(self._hour_windows, 3600)

    def is_allowed(self, key: str) -> tuple[bool, Optional[int]]:
        """
        Check if a request is allowed for the given key.

        Args:
            key: Identifier for rate limiting (e.g., user_id or IP)

        Returns:
            Tuple of (is_allowed, retry_after_seconds)
            - is_allowed: True if request is allowed
            - retry_after_seconds: Seconds to wait before retry (if not allowed)
        """
        now = time.time()
        minute_cutoff = now - 60
        hour_cutoff = now - 3600

        # Clean old entries from this key's windows
        minute_timestamps = [
            ts for ts in self._minute_windows[key] if ts > minute_cutoff
        ]
        hour_timestamps = [ts for ts in self._hour_windows[key] if ts > hour_cutoff]

        # Check minute limit
        if len(minute_timestamps) >= self.requests_per_minute:
            oldest_in_window = min(minute_timestamps)
            retry_after = int(oldest_in_window + 60 - now) + 1
            return False, max(1, retry_after)

        # Check hour limit
        if len(hour_timestamps) >= self.requests_per_hour:
            oldest_in_window = min(hour_timestamps)
            retry_after = int(oldest_in_window + 3600 - now) + 1
            return False, max(1, retry_after)

        # Request allowed - record it
        minute_timestamps.append(now)
        hour_timestamps.append(now)
        self._minute_windows[key] = minute_timestamps
        self._hour_windows[key] = hour_timestamps

        self._maybe_cleanup()

        return True, None

    def get_remaining(self, key: str) -> tuple[int, int]:
        """
        Get remaining requests for the given key.

        Args:
            key: Identifier for rate limiting

        Returns:
            Tuple of (remaining_per_minute, remaining_per_hour)
        """
        now = time.time()
        minute_cutoff = now - 60
        hour_cutoff = now - 3600

        minute_count = len(
            [ts for ts in self._minute_windows[key] if ts > minute_cutoff]
        )
        hour_count = len([ts for ts in self._hour_windows[key] if ts > hour_cutoff])

        return (
            max(0, self.requests_per_minute - minute_count),
            max(0, self.requests_per_hour - hour_count),
        )


class ValkeyRateLimiter:
    """
    Distributed sliding window rate limiter using Valkey.

    Uses sorted sets with timestamps for efficient sliding window tracking.
    Falls back to in-memory limiting if Valkey is unavailable.
    """

    KEY_PREFIX = "ratelimit:"

    # Lua script for atomic check-and-add operation
    RATE_LIMIT_SCRIPT = """
    local key = KEYS[1]
    local now = tonumber(ARGV[1])
    local window = tonumber(ARGV[2])
    local limit = tonumber(ARGV[3])

    -- Remove old entries outside the window
    redis.call('ZREMRANGEBYSCORE', key, 0, now - window)

    -- Count current entries
    local count = redis.call('ZCARD', key)

    if count < limit then
        -- Add new entry with current timestamp
        local member = now .. ':' .. math.random(1, 1000000)
        redis.call('ZADD', key, now, member)
        redis.call('EXPIRE', key, window + 10)
        return {1, limit - count - 1}  -- allowed=true, remaining
    else
        -- Get oldest entry for retry-after calculation
        local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
        local retry_after = 1
        if oldest and #oldest >= 2 then
            retry_after = math.ceil(window - (now - oldest[2]))
            if retry_after < 1 then retry_after = 1 end
        end
        return {0, retry_after}  -- allowed=false, retry_after
    end
    """

    def __init__(
        self,
        requests_per_minute: int = 300,
        requests_per_hour: int = 3000,
    ):
        """
        Initialize the distributed rate limiter.

        Args:
            requests_per_minute: Max requests per minute per key
            requests_per_hour: Max requests per hour per key
        """
        self.requests_per_minute = requests_per_minute
        self.requests_per_hour = requests_per_hour
        self._script = None
        self._fallback = SlidingWindowRateLimiter(
            requests_per_minute=requests_per_minute,
            requests_per_hour=requests_per_hour,
        )

    def _get_client(self):
        """Get the Valkey client."""
        from core.valkey_client import get_valkey_client
        return get_valkey_client()

    def _get_script(self):
        """Get or create the registered Lua script."""
        if self._script is None:
            client = self._get_client()
            if client.client:
                self._script = client.register_script(self.RATE_LIMIT_SCRIPT)
        return self._script

    def is_allowed(self, key: str) -> tuple[bool, Optional[int]]:
        """
        Check if a request is allowed for the given key.

        Uses Valkey for distributed rate limiting when available,
        falls back to in-memory when Valkey is unavailable.

        Args:
            key: Identifier for rate limiting (e.g., user_id or IP)

        Returns:
            Tuple of (is_allowed, retry_after_seconds)
        """
        client = self._get_client()
        if not client.is_available():
            return self._fallback.is_allowed(key)

        now = time.time()

        try:
            # Check minute limit
            minute_key = f"{self.KEY_PREFIX}minute:{key}"
            result = client.eval(
                self.RATE_LIMIT_SCRIPT,
                1,  # numkeys
                minute_key,
                now,
                60,  # window
                self.requests_per_minute
            )

            if result and not result[0]:
                return False, max(1, int(result[1]))

            # Check hour limit
            hour_key = f"{self.KEY_PREFIX}hour:{key}"
            result = client.eval(
                self.RATE_LIMIT_SCRIPT,
                1,  # numkeys
                hour_key,
                now,
                3600,  # window
                self.requests_per_hour
            )

            if result and not result[0]:
                return False, max(1, int(result[1]))

            return True, None

        except Exception as e:
            logger.warning(f"Valkey rate limit error, falling back to memory: {e}")
            return self._fallback.is_allowed(key)

    def get_remaining(self, key: str) -> tuple[int, int]:
        """
        Get remaining requests for the given key.

        Args:
            key: Identifier for rate limiting

        Returns:
            Tuple of (remaining_per_minute, remaining_per_hour)
        """
        client = self._get_client()
        if not client.is_available():
            return self._fallback.get_remaining(key)

        now = time.time()

        try:
            # Count minute entries
            minute_key = f"{self.KEY_PREFIX}minute:{key}"
            client.client.zremrangebyscore(minute_key, 0, now - 60)
            minute_count = client.zcard(minute_key)

            # Count hour entries
            hour_key = f"{self.KEY_PREFIX}hour:{key}"
            client.client.zremrangebyscore(hour_key, 0, now - 3600)
            hour_count = client.zcard(hour_key)

            return (
                max(0, self.requests_per_minute - minute_count),
                max(0, self.requests_per_hour - hour_count),
            )

        except Exception as e:
            logger.warning(f"Valkey get_remaining error, falling back to memory: {e}")
            return self._fallback.get_remaining(key)


def create_rate_limiter(requests_per_minute: int, requests_per_hour: int) -> RateLimiterProtocol:
    """A limiter with its own budget for one route: Valkey when available,
    in-memory otherwise."""
    try:
        from config.settings import get_valkey_config

        cfg = get_valkey_config()
        if cfg.enabled and cfg.rate_limit_enabled:
            from core.valkey_client import get_valkey_client

            if get_valkey_client().is_available():
                return ValkeyRateLimiter(requests_per_minute, requests_per_hour)
    except Exception as e:
        logger.warning("Route rate limiter falling back to memory: %s", type(e).__name__)
    return SlidingWindowRateLimiter(requests_per_minute, requests_per_hour)


# Global rate limiter instance (can be in-memory or Valkey-backed)
_rate_limiter: Optional[RateLimiterProtocol] = None


def get_rate_limiter(
    requests_per_minute: int = 60,
    requests_per_hour: int = 1000,
    use_valkey: Optional[bool] = None,
) -> RateLimiterProtocol:
    """Get or create the global rate limiter instance.

    Args:
        requests_per_minute: Max requests per minute per key
        requests_per_hour: Max requests per hour per key
        use_valkey: Whether to use Valkey for distributed rate limiting.
            If None, uses VALKEY_RATE_LIMIT_ENABLED setting.

    Returns:
        A rate limiter instance (in-memory or Valkey-backed).
    """
    global _rate_limiter

    if _rate_limiter is None:
        # Determine whether to use Valkey
        if use_valkey is None:
            from config.settings import get_valkey_config
            valkey_config = get_valkey_config()
            use_valkey = valkey_config.enabled and valkey_config.rate_limit_enabled

        if use_valkey:
            # Check if Valkey is actually available
            from core.valkey_client import get_valkey_client
            client = get_valkey_client()
            if client.is_available():
                _rate_limiter = ValkeyRateLimiter(
                    requests_per_minute=requests_per_minute,
                    requests_per_hour=requests_per_hour,
                )
                logger.info("Using Valkey-backed distributed rate limiter")
            else:
                logger.warning(
                    "Valkey not available, using in-memory rate limiter "
                    "(limits are per-worker, not shared)"
                )
                _rate_limiter = SlidingWindowRateLimiter(
                    requests_per_minute=requests_per_minute,
                    requests_per_hour=requests_per_hour,
                )
        else:
            _rate_limiter = SlidingWindowRateLimiter(
                requests_per_minute=requests_per_minute,
                requests_per_hour=requests_per_hour,
            )
            logger.info("Using in-memory rate limiter")

    return _rate_limiter


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Rate limiting middleware using sliding window algorithm.

    Limits requests per user (when authenticated) or per IP (when anonymous).
    """

    def __init__(
        self,
        app,
        requests_per_minute: int = 300,
        requests_per_hour: int = 3000,
        enabled: bool = True,
    ):
        """
        Initialize the rate limit middleware.

        Args:
            app: FastAPI/Starlette application
            requests_per_minute: Max requests per minute
            requests_per_hour: Max requests per hour
            enabled: Whether rate limiting is enabled
        """
        super().__init__(app)
        self.enabled = enabled
        self.rate_limiter = get_rate_limiter(
            requests_per_minute=requests_per_minute,
            requests_per_hour=requests_per_hour,
        )

        # Endpoints excluded from rate limiting
        self.excluded_endpoints = {
            "/health",
            "/metrics",
            "/docs",
            "/openapi.json",
            "/redoc",
            # Auth endpoints - called frequently on every page load
            "/auth/status",
            "/auth/sync",
            "/auth/me",
        }

        # Endpoint prefixes excluded from rate limiting (high-frequency polling)
        self.excluded_prefixes = (
            "/infrastructure/status",
            "/infrastructure/stacks",
            "/infrastructure/containers",
            # Config/feature flags - called frequently for UI state
            "/config/v2/flags",
        )

    def _get_rate_limit_key(self, request: Request) -> str:
        """Get the rate limiting key for a request."""
        # Try to get user from request state (set by auth middleware)
        user = getattr(request.state, "user", None)
        if user and hasattr(user, "id"):
            return f"user:{user.id}"

        # Fall back to IP address
        # X-Forwarded-For is honoured only from trusted proxies (CAT-204).
        client_ip = resolve_request_ip(request)

        return f"ip:{client_ip}"

    async def dispatch(self, request: Request, call_next) -> Response:
        """Process the request with rate limiting."""
        # Skip if disabled
        if not self.enabled:
            return await call_next(request)

        # Skip excluded endpoints
        if request.url.path in self.excluded_endpoints:
            return await call_next(request)

        # Skip excluded prefixes for GET requests (high-frequency polling endpoints)
        # POST/PUT/DELETE requests to these paths are still rate limited
        if request.method == "GET" and request.url.path.startswith(self.excluded_prefixes):
            return await call_next(request)

        # Skip preflight requests
        if request.method == "OPTIONS":
            return await call_next(request)

        # Get rate limit key
        key = self._get_rate_limit_key(request)

        # Check rate limit
        is_allowed, retry_after = self.rate_limiter.is_allowed(key)

        if not is_allowed:
            logger.warning(f"Rate limit exceeded for {key}")
            return JSONResponse(
                status_code=429,
                content={
                    "detail": "Rate limit exceeded. Please slow down.",
                    "retry_after": retry_after,
                },
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Reset": str(int(time.time()) + retry_after),
                },
            )

        # Add rate limit headers to response
        response = await call_next(request)

        remaining_minute, remaining_hour = self.rate_limiter.get_remaining(key)
        response.headers["X-RateLimit-Limit-Minute"] = str(
            self.rate_limiter.requests_per_minute
        )
        response.headers["X-RateLimit-Limit-Hour"] = str(
            self.rate_limiter.requests_per_hour
        )
        response.headers["X-RateLimit-Remaining-Minute"] = str(remaining_minute)
        response.headers["X-RateLimit-Remaining-Hour"] = str(remaining_hour)

        return response
