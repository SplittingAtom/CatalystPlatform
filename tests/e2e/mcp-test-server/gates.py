"""ASGI wrappers that sit in front of the MCP transport apps.

* ``ApiKeyGate`` — static key check for the ``/mcp-key`` mount.
* ``ToolScopeGate`` — per-tool scope check for the ``/mcp`` mount. The SDK only
  supports a single global ``required_scopes`` list, so this gate peeks at the
  JSON-RPC body: a ``tools/call`` for a tool that needs a scope the bearer
  token lacks is answered with HTTP 403 + ``WWW-Authenticate`` before the SDK
  sees it. Everything else is replayed to the wrapped app untouched.
"""

from __future__ import annotations

import hmac
import json
from collections.abc import Mapping
from typing import Any, Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from oauth_provider import InMemoryOAuthProvider

MAX_INSPECTED_BODY_BYTES: Final = 4 * 1024 * 1024


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return value.decode("latin-1")
    return None


def bearer_token(scope: Scope) -> str | None:
    auth = _header(scope, b"authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


async def send_json(send: Send, status: int, body: dict[str, Any], extra_headers: Mapping[str, str] | None = None) -> None:
    payload = json.dumps(body).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
    for key, value in (extra_headers or {}).items():
        headers.append((key.lower().encode(), value.encode()))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


class ApiKeyGate:
    """Require ``X-API-Key: <key>`` or ``Authorization: Bearer <key>``."""

    def __init__(self, app: ASGIApp, api_key: str) -> None:
        self.app = app
        self._api_key = api_key

    def _presented_key(self, scope: Scope) -> str | None:
        return _header(scope, b"x-api-key") or bearer_token(scope)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        presented = self._presented_key(scope)
        if presented is None or not hmac.compare_digest(presented.encode(), self._api_key.encode()):
            await send_json(
                send,
                401,
                {"error": "unauthorized", "error_description": "missing or invalid API key"},
                {"WWW-Authenticate": 'Bearer error="invalid_token"'},
            )
            return
        await self.app(scope, receive, send)


async def _read_body(receive: Receive) -> bytes:
    chunks: list[bytes] = []
    while True:
        message = await receive()
        chunks.append(message.get("body", b""))
        if not message.get("more_body", False):
            return b"".join(chunks)


def required_scope_for(body: bytes, tool_scopes: Mapping[str, str]) -> str | None:
    """Scope a JSON-RPC ``tools/call`` body needs, or None when nothing applies."""
    if not body or len(body) > MAX_INSPECTED_BODY_BYTES:
        return None
    try:
        message = json.loads(body)
    except ValueError:
        return None
    if not isinstance(message, dict) or message.get("method") != "tools/call":
        return None
    params = message.get("params")
    if not isinstance(params, dict):
        return None
    name = params.get("name")
    return tool_scopes.get(name) if isinstance(name, str) else None


class ToolScopeGate:
    """HTTP 403 for a ``tools/call`` whose tool needs a scope the token lacks."""

    def __init__(
        self,
        app: ASGIApp,
        provider: InMemoryOAuthProvider,
        tool_scopes: Mapping[str, str],
        resource_metadata_url: str,
    ) -> None:
        self.app = app
        self.provider = provider
        self.tool_scopes = dict(tool_scopes)
        self.resource_metadata_url = resource_metadata_url

    async def _token_lacks(self, scope: Scope, required: str) -> bool:
        token = bearer_token(scope)
        if token is None:
            return False  # let the SDK answer 401
        access = await self.provider.load_access_token(token)
        if access is None:
            return False  # invalid/expired: the SDK answers 401
        return required not in access.scopes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        body = await _read_body(receive)
        required = required_scope_for(body, self.tool_scopes)
        if required is not None and await self._token_lacks(scope, required):
            await send_json(
                send,
                403,
                {"error": "insufficient_scope", "error_description": f"Required scope: {required}"},
                {
                    "WWW-Authenticate": (
                        f'Bearer error="insufficient_scope", scope="{required}", '
                        f'resource_metadata="{self.resource_metadata_url}"'
                    )
                },
            )
            return
        await self.app(scope, _replay(body, receive), send)


def _replay(body: bytes, receive: Receive) -> Receive:
    """A receive callable that hands back the buffered body once, then defers."""
    delivered = False

    async def replay() -> Message:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay
