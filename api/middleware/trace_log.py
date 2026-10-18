"""Log the W3C trace id of traced requests (CAT-226, MCP spec M15).

The Go MCP server continues each caller's trace (e.g. a Kobe run) as a
``traceparent`` header on the requests it makes here. This middleware writes
one INFO line per such request, ``trace_id=… method=… path=… status=…``, so a
trace id can be followed from the agent into the API logs. Requests without a
valid ``traceparent`` are not logged here, and no header value other than
the trace id is ever written.

Pure ASGI (not BaseHTTPMiddleware) so streaming responses are untouched.
"""

from __future__ import annotations

import logging
import re

from api.middleware.metrics import normalize_path

logger = logging.getLogger("catalyst.trace")

# W3C Trace Context: version-traceid-spanid-flags, lower-case hex.
_TRACEPARENT = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")
_ZERO_TRACE = "0" * 32
_ZERO_SPAN = "0" * 16


def trace_id_of(header: str | None) -> str | None:
    """Return the trace id of a valid traceparent, else None."""
    if not header:
        return None
    match = _TRACEPARENT.fullmatch(header.strip())
    if not match or match.group(1) == _ZERO_TRACE or match.group(2) == _ZERO_SPAN:
        return None
    return match.group(1)


class TraceLogMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        traceparent = None
        for name, value in scope.get("headers", []):
            if name == b"traceparent":
                traceparent = value.decode("latin-1")
                break
        trace_id = trace_id_of(traceparent)
        if trace_id is None:
            await self.app(scope, receive, send)
            return

        status = {"code": 500}

        async def send_with_status(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_with_status)
        finally:
            logger.info(
                "trace_id=%s method=%s path=%s status=%s",
                trace_id,
                scope.get("method", "?"),
                normalize_path(scope.get("path", "")),
                status["code"],
            )
