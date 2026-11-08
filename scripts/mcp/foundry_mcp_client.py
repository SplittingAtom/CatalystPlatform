"""Minimal Streamable-HTTP MCP client for the Foundry MCP end-to-end scripts.

Stdlib only (runs inside the api pod with ``python3 -``): login against the
Catalyst API, open an MCP session, list tools and call them.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, replace
from typing import Any

PROTOCOL = "2025-11-25"
DEFAULT_MCP_URL = "http://foundry-mcp.catalyst.svc.cluster.local:8820/mcp"


class MCPError(Exception):
    """Transport or protocol failure (not a tool-level isError result)."""


@dataclass(frozen=True)
class Config:
    url: str
    auth: dict
    timeout: float
    session_id: str | None = None
    client_name: str = "foundry-e2e"


@dataclass(frozen=True)
class Outcome:
    is_error: bool
    text: str
    structured: Any


def http(method: str, url: str, headers: dict, body: dict | None, timeout: float,
         context=None) -> tuple[int, dict, str]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8", "replace")


def login(api_url: str, email: str, password: str, timeout: float) -> str:
    status, _, text = http("POST", f"{api_url.rstrip('/')}/auth/login",
                           {"Content-Type": "application/json"}, {"email": email, "password": password}, timeout)
    try:
        return json.loads(text)["access_token"]
    except (json.JSONDecodeError, KeyError, TypeError):
        raise MCPError(f"login failed ({status}): {text[:300]!r}") from None


def parse_sse(text: str) -> list:
    msgs = []
    for block in text.split("\n\n"):
        data = "\n".join(line[5:].lstrip() for line in block.splitlines() if line.startswith("data:"))
        if data:
            try:
                msgs.append(json.loads(data))
            except json.JSONDecodeError:
                pass
    return msgs


def rpc(cfg: Config, method: str, params: dict, notify: bool = False):
    req_id = uuid.uuid4().hex[:12]
    body = {"jsonrpc": "2.0", "method": method, "params": params, **({} if notify else {"id": req_id})}
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "MCP-Protocol-Version": PROTOCOL, **cfg.auth}
    if cfg.session_id:
        headers["Mcp-Session-Id"] = cfg.session_id
    status, hdrs, text = http("POST", cfg.url, headers, body, cfg.timeout)
    if notify:
        return None, hdrs
    if status >= 400 and not text.strip():
        raise MCPError(f"{method}: HTTP {status}")
    try:
        msgs = [json.loads(text)] if text.lstrip().startswith("{") else parse_sse(text)
    except json.JSONDecodeError:
        raise MCPError(f"{method}: unparseable response ({status}): {text[:300]!r}") from None
    for m in msgs:
        if m.get("id") == req_id:
            return m, hdrs
    raise MCPError(f"{method}: no response for request ({status}): {text[:300]!r}")


def open_session(cfg: Config) -> Config:
    init = {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": cfg.client_name, "version": "1"}}
    msg, hdrs = rpc(cfg, "initialize", init)
    if "error" in msg:
        raise MCPError(f"initialize failed: {json.dumps(msg['error'])[:300]}")
    sess = replace(cfg, session_id=hdrs.get("mcp-session-id") or hdrs.get("Mcp-Session-Id"))
    rpc(sess, "notifications/initialized", {}, notify=True)
    return sess


def list_tool_names(cfg: Config) -> list[str]:
    msg, _ = rpc(cfg, "tools/list", {})
    if "error" in msg:
        raise MCPError(f"tools/list failed: {json.dumps(msg['error'])[:300]}")
    return sorted(t["name"] for t in msg["result"].get("tools", []))


def call(cfg: Config, name: str, args: dict) -> Outcome:
    msg, _ = rpc(cfg, "tools/call", {"name": name, "arguments": args})
    if "error" in msg:
        return Outcome(True, json.dumps(msg["error"]), None)
    res = msg.get("result", {})
    texts = [b.get("text", "") for b in res.get("content", []) if isinstance(b, dict) and b.get("type") == "text"]
    return Outcome(bool(res.get("isError")), "\n".join(texts), res.get("structuredContent"))
