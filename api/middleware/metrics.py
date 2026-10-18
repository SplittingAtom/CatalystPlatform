"""Prometheus metrics middleware for FastAPI."""

import time
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from core.metrics import HTTP_REQUEST_TOTAL, HTTP_REQUEST_DURATION


class PrometheusMiddleware(BaseHTTPMiddleware):
    """Middleware to collect HTTP request metrics."""

    async def dispatch(self, request: Request, call_next) -> Response:
        # Skip metrics endpoint to avoid recursion
        if request.url.path == "/metrics":
            return await call_next(request)

        method = request.method
        # Normalize endpoint path (replace IDs with placeholder)
        path = self._normalize_path(request.url.path)

        start_time = time.perf_counter()
        response = await call_next(request)
        duration = time.perf_counter() - start_time

        status = str(response.status_code)

        HTTP_REQUEST_TOTAL.labels(
            method=method,
            endpoint=path,
            status=status
        ).inc()

        HTTP_REQUEST_DURATION.labels(
            method=method,
            endpoint=path
        ).observe(duration)

        return response

    def _normalize_path(self, path: str) -> str:
        """Normalize path by replacing variable segments."""
        return normalize_path(path)


def normalize_path(path: str) -> str:
    """Replace UUID and numeric path segments with {id} (bounded labels/logs)."""
    normalized = []
    for part in path.split('/'):
        # Replace UUID-like or numeric IDs
        if part and (len(part) == 36 and '-' in part or part.isdigit()):
            normalized.append('{id}')
        else:
            normalized.append(part)
    return '/'.join(normalized)
