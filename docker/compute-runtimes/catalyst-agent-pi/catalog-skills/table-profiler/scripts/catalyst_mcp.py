"""Minimal client for the Catalyst MCP server, for skill scripts (stdlib only).

Connects to CATALYST_MCP_URL and authenticates every request with the agent's own
CATALYST_API_KEY (sent as X-API-Key), so the platform applies the same permissions
and data policies as it does to the agent's MCP tool calls. The key is never
printed or put in an error message.

Only read-only tools can be called. A script runs outside the agent's approval
prompt, so it must not be able to reach a tool that writes (query_sql and the
rest); those are refused here before any request is sent.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import urllib.error
import urllib.request
from typing import Any, Optional

READ_ONLY_TOOLS = frozenset({
    "list_namespaces",
    "list_tables",
    "describe_table",
    "query_sql_readonly",
})
PROTOCOL_VERSION = "2025-06-18"
# The server gives a lake query up to 120 s; wait a little longer than that.
DEFAULT_TIMEOUT_S = 130.0
TIMEOUT_STATUS = frozenset({408, 504})
# How a tool failure reads when the proxied request ran out of time.
TIMEOUT_TEXT = re.compile(r"timed out|readtimeout|timeouterror|timeoutexception", re.IGNORECASE)


class McpError(RuntimeError):
    """A tool call failed: the message is safe to show the user."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class McpTimeout(McpError):
    """The query ran out of time. It may still be running on the server."""


class McpAuthError(McpError):
    """The MCP endpoint itself refused the API key: nothing else will work either."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: it would resend the API key to another URL."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def parse_sse(body: str, request_id: int) -> Optional[dict[str, Any]]:
    """Pick the JSON-RPC message answering ``request_id`` out of an SSE body."""
    data_lines: list[str] = []
    # Split on newlines only: str.splitlines() also breaks on U+2028 and friends,
    # which JSON may carry unescaped inside a value.
    for line in body.replace("\r\n", "\n").split("\n") + [""]:
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif not line.strip() and data_lines:
            try:
                message = json.loads("\n".join(data_lines))
            except ValueError as e:
                raise McpError("MCP server sent a malformed event") from e
            data_lines = []
            if isinstance(message, dict) and message.get("id") == request_id:
                return message
    return None


def tool_body(result: dict[str, Any]) -> dict[str, Any]:
    """A ``tools/call`` result → the tool's JSON body, raising on any error."""
    if result.get("isError"):
        text = " ".join(c.get("text", "") for c in result.get("content", []))[:500]
        error = McpTimeout if TIMEOUT_TEXT.search(text) else McpError
        raise error(text or "tool call failed")
    body = result.get("structuredContent")
    if body is None:
        texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
        try:
            body = json.loads(texts[0]) if texts else {}
        except ValueError as e:
            raise McpError("tool returned a non-JSON result") from e
    if isinstance(body, dict) and body.get("error") is True:
        status = body.get("status_code")
        detail = str(body.get("detail") or "")[:500]
        error = McpTimeout if status in TIMEOUT_STATUS else McpError
        raise error(f"HTTP {status}: {detail}", status)
    return body if isinstance(body, dict) else {"result": body}


class CatalystMcp:
    """Calls read-only Catalyst MCP tools over streamable HTTP."""

    def __init__(self, url: Optional[str] = None, api_key: Optional[str] = None,
                 timeout: float = DEFAULT_TIMEOUT_S):
        url = (url or os.environ.get("CATALYST_MCP_URL", "")).strip()
        api_key = (api_key or os.environ.get("CATALYST_API_KEY", "")).strip()
        if not url or not api_key:
            raise McpError("CATALYST_MCP_URL and CATALYST_API_KEY must be set")
        # The server is mounted at /mcp/; without the slash it answers with a redirect.
        self._url = url.rstrip("/") + "/"
        self._key = api_key
        self._timeout = timeout
        self._session: Optional[str] = None
        self._initialized = False
        self._next_id = 0

    def _post(self, payload: dict[str, Any]) -> Optional[dict[str, Any]]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "X-API-Key": self._key,
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        }
        if self._session:
            headers["Mcp-Session-Id"] = self._session
        req = urllib.request.Request(self._url, data=json.dumps(payload).encode(),
                                     headers=headers, method="POST")
        try:
            with _OPENER.open(req, timeout=self._timeout) as resp:
                self._session = resp.headers.get("Mcp-Session-Id") or self._session
                body = resp.read().decode("utf-8", "replace")
                kind = resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise McpAuthError(f"MCP server rejected the API key (HTTP {e.code})", e.code) from None
            if 300 <= e.code < 400:
                raise McpError(f"MCP server redirected (HTTP {e.code}); check CATALYST_MCP_URL", e.code) from None
            error = McpTimeout if e.code in TIMEOUT_STATUS else McpError
            raise error(f"MCP server returned HTTP {e.code}", e.code) from None
        except TimeoutError:
            raise McpTimeout(f"no answer from the MCP server within {self._timeout:.0f} s") from None
        except urllib.error.URLError as e:
            if isinstance(e.reason, TimeoutError):
                raise McpTimeout(f"no answer from the MCP server within {self._timeout:.0f} s") from None
            raise McpError(f"cannot reach the MCP server: {e.reason}") from None
        except (OSError, http.client.HTTPException) as e:
            # e.g. the connection dropped mid-answer because the api pod restarted
            raise McpError(f"connection to the MCP server failed: {type(e).__name__}") from None

        if "id" not in payload or not body.strip():
            return None
        if "text/event-stream" in kind:
            message = parse_sse(body, payload["id"])
        else:
            try:
                message = json.loads(body)
            except ValueError as e:
                raise McpError("MCP server sent a non-JSON answer") from e
        if not isinstance(message, dict):
            raise McpError("MCP server sent no answer to the request")
        if "error" in message:
            err = message["error"] or {}
            raise McpError(f"MCP error {err.get('code')}: {str(err.get('message'))[:300]}")
        return message.get("result") or {}

    def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._next_id += 1
        return self._post({"jsonrpc": "2.0", "id": self._next_id, "method": method,
                           "params": params}) or {}

    def _initialize(self) -> None:
        self._rpc("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "table-profiler-skill", "version": "1.0"},
        })
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._initialized = True

    def call(self, tool: str, **arguments: Any) -> dict[str, Any]:
        """Call one read-only tool and return its JSON body."""
        if tool not in READ_ONLY_TOOLS:
            raise McpError(f"{tool} is not a read-only tool; skill scripts cannot call it")
        if not self._initialized:
            self._initialize()
        return tool_body(self._rpc("tools/call", {"name": tool, "arguments": arguments}))

    def sql(self, query: str) -> dict[str, list[Any]]:
        """Run one read-only SELECT; returns the columnar ``data`` mapping."""
        return self.call("query_sql_readonly", sql=query).get("data") or {}
