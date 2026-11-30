"""Forward /query/* from the api to the DuckDB query workers (CAT-260).

When the ``duckdb_query_workers_enabled`` feature flag is on and
``DUCKDB_QUERY_URL`` is set, requests under ``/query`` are proxied to the
``duckdb-query`` Service instead of running DuckDB inside the api process.
Every caller is covered — the UI through the ingress and in-cluster callers such
as catalyst-mcp that talk to ``api:8000`` directly.

Security: the caller's own ``Authorization`` / ``X-API-Key`` headers travel with
the request and the worker re-validates them with the same AuthMiddleware, GBAC,
Shield and rate limiter; this middleware never asserts identity on the caller's
behalf. It sits outside the api's AuthMiddleware so credentials are validated
once (by the worker), and inside CORS so browsers still get CORS headers.

Turning the flag off routes queries back to the in-process path on the next
flag refresh (``FLAG_TTL_SECONDS``) — rollback without a deploy.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Awaitable, Callable, Optional

import httpx

logger = logging.getLogger(__name__)

FLAG_KEY = "duckdb_query_workers_enabled"
FLAG_TTL_SECONDS = 5.0
UPSTREAM_TIMEOUT_SECONDS = float(os.getenv("DUCKDB_QUERY_TIMEOUT", "130"))

# RFC 9110 hop-by-hop headers plus ones the proxy recomputes.
_HOP_BY_HOP = {
    b"connection", b"keep-alive", b"proxy-authenticate", b"proxy-authorization",
    b"te", b"trailer", b"transfer-encoding", b"upgrade", b"host", b"content-length",
}


def is_query_path(path: str) -> bool:
    return path == "/query" or path.startswith("/query/")


class _FlagCache:
    """Feature flag lookup cached for a few seconds (flags are DB-backed)."""

    def __init__(self, reader: Callable[[str], bool], ttl: float = FLAG_TTL_SECONDS, key: str = FLAG_KEY):
        self._reader = reader
        self._key = key
        self._ttl = ttl
        self._value = False
        self._checked = 0.0

    def enabled(self) -> bool:
        now = time.monotonic()
        if now - self._checked >= self._ttl:
            try:
                self._value = bool(self._reader(self._key))
            except Exception as exc:  # noqa: BLE001 — keep the last known value
                logger.warning("Cannot read flag %s (%s); keeping %s", self._key, exc, self._value)
            self._checked = now
        return self._value


def _default_flag_reader(key: str) -> bool:
    from config.settings import is_feature_enabled

    return is_feature_enabled(key)


def _forward_headers(scope: dict) -> list[tuple[bytes, bytes]]:
    headers = [(k, v) for k, v in scope.get("headers", []) if k.lower() not in _HOP_BY_HOP]
    client = scope.get("client")
    if client:
        prior = next((v for k, v in headers if k == b"x-forwarded-for"), None)
        forwarded = (prior + b", " if prior else b"") + client[0].encode()
        headers = [(k, v) for k, v in headers if k != b"x-forwarded-for"]
        headers.append((b"x-forwarded-for", forwarded))
    return headers


class QueryOffloadMiddleware:
    """Pure ASGI middleware: proxies /query/* to the worker when enabled."""

    def __init__(
        self,
        app,
        upstream: Optional[str] = None,
        flag_reader: Callable[[str], bool] = _default_flag_reader,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        self.app = app
        self.upstream = (upstream if upstream is not None else os.getenv("DUCKDB_QUERY_URL", "")).rstrip("/")
        self._flag = _FlagCache(flag_reader)
        self._transport = transport
        self._client: Optional[httpx.AsyncClient] = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.upstream,
                timeout=httpx.Timeout(UPSTREAM_TIMEOUT_SECONDS, connect=5.0),
                # No keep-alive: the duckdb-query ClusterIP Service balances per
                # TCP connection, so a pooled connection pins every query to one
                # worker (seen live). A fresh in-cluster connection costs ~1 ms.
                limits=httpx.Limits(max_keepalive_connections=0),
                transport=self._transport,
            )
        return self._client

    def _should_offload(self, scope: dict) -> bool:
        return (
            scope.get("type") == "http"
            and bool(self.upstream)
            and is_query_path(scope.get("path", ""))
            and self._flag.enabled()
        )

    async def __call__(self, scope, receive, send) -> None:
        if not self._should_offload(scope):
            await self.app(scope, receive, send)
            return
        await self._proxy(scope, receive, send)

    async def _read_body(self, receive: Callable[[], Awaitable[dict]]) -> bytes:
        chunks = []
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                break
            chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                break
        return b"".join(chunks)

    async def _proxy(self, scope, receive, send) -> None:
        body = await self._read_body(receive)
        path = scope["path"] + (("?" + scope["query_string"].decode()) if scope.get("query_string") else "")
        request = self._http().build_request(
            scope["method"], path, headers=_forward_headers(scope), content=body
        )
        try:
            response = await self._http().send(request, stream=True)
        except httpx.HTTPError as exc:
            logger.error("Query worker unreachable for %s %s: %s", scope["method"], scope["path"], exc)
            await _send_json(send, 503, b'{"detail":"Query service is temporarily unavailable. Please retry."}')
            return
        try:
            headers = [
                (k, v) for k, v in response.headers.raw if k.lower() not in _HOP_BY_HOP
            ]
            await send({"type": "http.response.start", "status": response.status_code, "headers": headers})
            async for chunk in response.aiter_raw():  # pass bytes through (keeps gzip)
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b"", "more_body": False})
        finally:
            await response.aclose()


async def _send_json(send, status: int, body: bytes) -> None:
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
    })
    await send({"type": "http.response.body", "body": body, "more_body": False})
