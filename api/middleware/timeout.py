"""Request timeout middleware for Catalyst AI Datalake.

This middleware enforces request timeouts to prevent slow requests from
blocking worker threads indefinitely. Different endpoints can have
different timeout configurations based on their expected execution time.
"""

import asyncio
import logging
import os
from typing import Callable, Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

logger = logging.getLogger(__name__)


class TimeoutConfig:
    """Configuration for request timeouts."""

    def __init__(self):
        # Default timeout for most requests (seconds)
        self.default_timeout = float(os.getenv("REQUEST_TIMEOUT", "30.0"))

        # Timeout for SQL query execution
        self.query_timeout = float(os.getenv("QUERY_TIMEOUT", "120.0"))

        # Timeout for data ingestion operations
        self.ingestion_timeout = float(os.getenv("INGESTION_TIMEOUT", "300.0"))

        # Timeout for scheduler job endpoints
        self.function_timeout = float(os.getenv("FUNCTION_TIMEOUT", "60.0"))

        # Timeout for storage scan/adopt operations that paginate large buckets
        self.storage_scan_timeout = float(os.getenv("STORAGE_SCAN_TIMEOUT", "1200.0"))

        # Path suffixes (endpoint last segments) that need extended timeouts.
        # Streaming endpoints are exempt — they return a StreamingResponse
        # almost immediately and stream the body afterwards.
        # Catalyst Agents one-shot invocations (/agents/{id}/invoke, /agents/definitions/{id}/invoke):
        # a cold pod wake (tens of seconds) plus a whole model turn — bounded by the run wall clock.
        self.agent_invoke_timeout = float(os.getenv("AGENTS_INVOKE_TIMEOUT", "1800.0"))
        self.agent_invoke_prefix = "/agents/"
        self.suffix_timeouts: dict[str, float] = {
            "/scan-iceberg": self.storage_scan_timeout,
            "/adopt-iceberg": self.storage_scan_timeout,
        }
        # Path suffixes that should never be wrapped in wait_for (streaming
        # responses or long-lived connections).
        self.suffix_exempt: set[str] = {
            "/scan-iceberg/stream",
        }

        # Endpoints that should never timeout (streaming, websockets, etc.)
        self.exempt_paths: set[str] = {
            "/health",
            "/metrics",
            "/docs",
            "/openapi.json",
            "/redoc",
        }

        # Path prefix to timeout mapping
        self.path_timeouts: dict[str, float] = {
            "/query/sql": self.query_timeout,
            "/query": self.query_timeout,
            "/ingest": self.ingestion_timeout,
            "/scheduler/jobs": self.function_timeout,
        }

    def get_timeout_for_path(self, path: str) -> Optional[float]:
        """Get the timeout for a specific path.

        Args:
            path: The request path.

        Returns:
            Timeout in seconds, or None if the path is exempt.
        """
        # Check exempt paths
        if path in self.exempt_paths:
            return None

        # Streaming endpoints identified by a URL suffix are also exempt
        for suffix in self.suffix_exempt:
            if path.endswith(suffix):
                return None

        # Catalyst Agents one-shot invocations only (never any other .../invoke route)
        if path.startswith(self.agent_invoke_prefix) and path.endswith("/invoke"):
            return self.agent_invoke_timeout

        # Check path suffix timeouts (for specific operations embedded in
        # resource URLs like /storage/buckets/{id}/scan-iceberg)
        for suffix, timeout in self.suffix_timeouts.items():
            if path.endswith(suffix):
                return timeout

        # Check path prefix timeouts
        for prefix, timeout in self.path_timeouts.items():
            if path.startswith(prefix):
                return timeout

        return self.default_timeout


def _timeout_detail(path: str, timeout: float) -> str:
    if path.startswith("/query"):
        from api.query_errors import TIMEOUT_MESSAGE

        return TIMEOUT_MESSAGE.format(seconds=timeout)
    return f"Request timed out after {timeout} seconds"


class TimeoutMiddleware(BaseHTTPMiddleware):
    """Middleware that enforces request timeouts.

    This middleware wraps request handling in an asyncio timeout.
    If the request takes longer than the configured timeout, it
    returns a 504 Gateway Timeout response.

    Note: This only works reliably with async route handlers.
    Sync route handlers run in a thread pool and cannot be easily
    cancelled - they will continue running but the client will
    receive the timeout response.
    """

    def __init__(self, app, config: Optional[TimeoutConfig] = None):
        """Initialize the middleware.

        Args:
            app: The ASGI application.
            config: Timeout configuration. If None, uses defaults.
        """
        super().__init__(app)
        self.config = config or TimeoutConfig()
        self._enabled = os.getenv("REQUEST_TIMEOUT_ENABLED", "true").lower() == "true"

    async def dispatch(
        self, request: Request, call_next: Callable
    ) -> Response:
        """Process the request with timeout enforcement.

        Args:
            request: The incoming request.
            call_next: The next middleware/handler in the chain.

        Returns:
            The response, or a 504 if timeout occurred.
        """
        if not self._enabled:
            return await call_next(request)

        timeout = self.config.get_timeout_for_path(request.url.path)

        # No timeout for exempt paths
        if timeout is None:
            return await call_next(request)

        try:
            response = await asyncio.wait_for(
                call_next(request),
                timeout=timeout
            )
            return response
        except asyncio.TimeoutError:
            logger.warning(
                f"Request timeout after {timeout}s: "
                f"{request.method} {request.url.path}"
            )
            return JSONResponse(
                status_code=504,
                content={
                    "detail": _timeout_detail(request.url.path, timeout),
                    "error_code": "TIMEOUT",  # query error envelope (CAT-97)
                    "error": "gateway_timeout",
                    "path": request.url.path,
                    "timeout_seconds": timeout,
                },
            )
        except Exception as e:
            # Let other exceptions propagate normally
            raise


def get_timeout_config() -> TimeoutConfig:
    """Get the timeout configuration singleton.

    Returns:
        TimeoutConfig instance.
    """
    return TimeoutConfig()
