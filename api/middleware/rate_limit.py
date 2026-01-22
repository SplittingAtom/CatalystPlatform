"""Rate limiting middleware for Catalyst Data Platform."""

import logging
import time
from collections import defaultdict
from typing import Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

logger = logging.getLogger(__name__)


class SlidingWindowRateLimiter:
    """
    In-memory sliding window rate limiter.

    Tracks request counts in sliding time windows for rate limiting.
    """

    def __init__(
        self,
        requests_per_minute: int = 60,
        requests_per_hour: int = 1000,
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


# Global rate limiter instance
_rate_limiter: Optional[SlidingWindowRateLimiter] = None


def get_rate_limiter(
    requests_per_minute: int = 60,
    requests_per_hour: int = 1000,
) -> SlidingWindowRateLimiter:
    """Get or create the global rate limiter instance."""
    global _rate_limiter
    if _rate_limiter is None:
        _rate_limiter = SlidingWindowRateLimiter(
            requests_per_minute=requests_per_minute,
            requests_per_hour=requests_per_hour,
        )
    return _rate_limiter


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Rate limiting middleware using sliding window algorithm.

    Limits requests per user (when authenticated) or per IP (when anonymous).
    """

    def __init__(
        self,
        app,
        requests_per_minute: int = 60,
        requests_per_hour: int = 1000,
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
        }

    def _get_rate_limit_key(self, request: Request) -> str:
        """Get the rate limiting key for a request."""
        # Try to get user from request state (set by auth middleware)
        user = getattr(request.state, "user", None)
        if user and hasattr(user, "id"):
            return f"user:{user.id}"

        # Fall back to IP address
        client_ip = request.client.host if request.client else "unknown"

        # Check for X-Forwarded-For header (behind proxy)
        forwarded_for = request.headers.get("X-Forwarded-For")
        if forwarded_for:
            # Take the first IP (client IP)
            client_ip = forwarded_for.split(",")[0].strip()

        return f"ip:{client_ip}"

    async def dispatch(self, request: Request, call_next) -> Response:
        """Process the request with rate limiting."""
        # Skip if disabled
        if not self.enabled:
            return await call_next(request)

        # Skip excluded endpoints
        if request.url.path in self.excluded_endpoints:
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
