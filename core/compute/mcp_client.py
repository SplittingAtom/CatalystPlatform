"""Control-plane MCP client for third-party servers (spec fc2ee8af D7).

Used once per connect / re-check: talk Streamable HTTP to the server with the
user's credential, read ``tools/list``, and turn it into the record the consent
screen and the pod's ``mcp.json`` are built from:

* :func:`probe` → a sorted, canonical snapshot ``[{name, description,
  inputSchema, annotations}]`` and its SHA-256 pin (:func:`tools_hash`).
* :func:`default_exposed` → only ``readOnlyHint`` tools are exposed until the
  user chooses otherwise (unannotated = destructive + open-world, as in the pod
  policy).
* :func:`diff` / :func:`exposure_for` → a tool whose name, description or
  schema changed upstream (or appeared) is ``hidden`` until re-consent.
* 401 / 403 are surfaced as typed errors carrying the ``WWW-Authenticate`` hints
  (RFC 9728 ``resource_metadata``, ``scope``) the OAuth flow needs.

Credentials only ever travel in the request headers of this one call; nothing
here logs or returns them.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

import httpx

DEFAULT_TIMEOUT_S = 20.0
_WWW_AUTH_RE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*"([^"]*)"')


class McpProbeError(Exception):
    """The server could not be probed (transport, protocol or server error)."""

    def __init__(self, message: str, *, status: Optional[int] = None, www_authenticate: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.www_authenticate = www_authenticate
        self.hints = parse_www_authenticate(www_authenticate)


class McpAuthRequired(McpProbeError):
    """401: the server wants OAuth (or a different credential)."""

    @property
    def resource_metadata_url(self) -> Optional[str]:
        return self.hints.get("resource_metadata")

    @property
    def scope(self) -> Optional[str]:
        return self.hints.get("scope")


class McpInsufficientScope(McpProbeError):
    """403 insufficient_scope: the token lacks ``scope``."""

    @property
    def scope(self) -> Optional[str]:
        return self.hints.get("scope")


@dataclass(frozen=True)
class ProbeResult:
    snapshot: list[dict[str, Any]]
    tools_hash: str
    server_name: str = ""
    server_version: str = ""


@dataclass(frozen=True)
class ToolDiff:
    changed: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.changed or self.added or self.removed)


def parse_www_authenticate(header: str) -> dict[str, str]:
    return {k: v for k, v in _WWW_AUTH_RE.findall(header or "")}


def _annotations_dict(annotations: Any) -> Optional[dict[str, Any]]:
    if annotations is None:
        return None
    if hasattr(annotations, "model_dump"):
        raw = annotations.model_dump(by_alias=True, exclude_none=True)
    elif isinstance(annotations, Mapping):
        raw = dict(annotations)
    else:
        return None
    # mcp 2.x uses snake_case field names with camelCase aliases; normalize to the wire form.
    alias = {"read_only_hint": "readOnlyHint", "destructive_hint": "destructiveHint", "idempotent_hint": "idempotentHint",
             "open_world_hint": "openWorldHint"}
    return {alias.get(k, k): v for k, v in raw.items()}


def tool_entry(tool: Any) -> dict[str, Any]:
    """Canonical snapshot entry for one tool (SDK model or wire dict)."""
    if hasattr(tool, "model_dump"):
        name, description = tool.name, tool.description
        schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}
        annotations = _annotations_dict(getattr(tool, "annotations", None))
    else:
        name, description = tool.get("name"), tool.get("description")
        schema = tool.get("inputSchema") or tool.get("input_schema") or {}
        annotations = _annotations_dict(tool.get("annotations"))
    return {"name": str(name), "description": description or "", "inputSchema": schema, "annotations": annotations}


def canonical_snapshot(tools: Any) -> list[dict[str, Any]]:
    return sorted((tool_entry(t) for t in tools), key=lambda t: t["name"])


def tools_hash(snapshot: Any) -> str:
    canon = canonical_snapshot(snapshot)
    return hashlib.sha256(json.dumps(canon, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def risk_of(annotations: Optional[Mapping[str, Any]]) -> dict[str, bool]:
    """Same rating the pod's catalyst-policy.ts applies: missing hints = destructive + open-world."""
    if not annotations:
        return {"readOnly": False, "destructive": True, "openWorld": True, "hintsPresent": False}
    return {"readOnly": annotations.get("readOnlyHint") is True,
            "destructive": bool(annotations.get("destructiveHint", True)),
            "openWorld": bool(annotations.get("openWorldHint", True)),
            "hintsPresent": True}


def default_exposed(snapshot: Any) -> list[str]:
    """readOnlyHint-only default exposure (D7)."""
    return [t["name"] for t in canonical_snapshot(snapshot) if risk_of(t.get("annotations"))["readOnly"]]


def diff(consented: Any, live: Any) -> ToolDiff:
    before = {t["name"]: t for t in canonical_snapshot(consented or [])}
    after = {t["name"]: t for t in canonical_snapshot(live or [])}
    changed = [n for n in sorted(before) if n in after and before[n] != after[n]]
    added = [n for n in sorted(after) if n not in before]
    removed = [n for n in sorted(before) if n not in after]
    return ToolDiff(changed=changed, added=added, removed=removed)


def exposure_for(*, exposed: list[str], consented: Any, live: Any) -> dict[str, str]:
    """Per-tool Pi exposure for the live tool set: ``direct`` only for tools the user exposed
    that are unchanged since consent; everything else ``hidden`` until re-consent."""
    d = diff(consented, live)
    blocked = set(d.changed) | set(d.added)
    allowed = set(exposed or []) if consented else set()
    return {t["name"]: ("direct" if t["name"] in allowed and t["name"] not in blocked else "hidden")
            for t in canonical_snapshot(live or [])}


def _status_error(status: int, www: str) -> McpProbeError:
    if status == 401:
        return McpAuthRequired(f"server requires authentication ({status})", status=status, www_authenticate=www)
    if status == 403:
        return McpInsufficientScope(f"server refused the credential ({status})", status=status, www_authenticate=www)
    return McpProbeError(f"server answered HTTP {status}", status=status, www_authenticate=www)


async def _precheck(url: str, headers: Mapping[str, str], client: httpx.AsyncClient) -> None:
    """One plain POST (initialize) first: the MCP transport swallows HTTP status detail, and the
    WWW-Authenticate hints of a 401/403 are exactly what the OAuth flow needs."""
    body = {"jsonrpc": "2.0", "id": 0, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "catalyst-compute", "version": "1"}}}
    try:
        resp = await client.post(url, json=body, headers={**headers, "Accept": "application/json, text/event-stream"})
    except httpx.HTTPError as e:
        raise McpProbeError(f"cannot reach the server: {e.__class__.__name__}") from e
    if resp.status_code >= 400:
        raise _status_error(resp.status_code, resp.headers.get("WWW-Authenticate", ""))


async def probe(url: str, *, headers: Mapping[str, str], http_client: Optional[httpx.AsyncClient] = None,
                timeout_s: float = DEFAULT_TIMEOUT_S, validate: bool = True) -> ProbeResult:
    """Initialize + tools/list over Streamable HTTP with the given credential headers.
    The URL is re-validated against the SSRF filter on every call (a registration's DNS can change)."""
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    if validate:
        from core.compute.mcp_ssrf import SsrfError, validate_mcp_url
        try:
            validate_mcp_url(url)
        except SsrfError as e:
            raise McpProbeError(f"server URL rejected: {e}") from e
    owned = http_client is None
    client = http_client or httpx.AsyncClient(timeout=timeout_s, follow_redirects=False)
    try:
        await _precheck(url, headers, client)
        client.headers.update(headers)
        try:
            async with streamable_http_client(url, http_client=client, terminate_on_close=True) as streams:
                async with ClientSession(streams[0], streams[1], read_timeout_seconds=timeout_s) as session:
                    init = await session.initialize()
                    result = await session.list_tools()
        except McpProbeError:
            raise
        except Exception as e:  # transport / protocol failures of every flavour (class only: never reflect upstream text)
            raise McpProbeError(f"MCP handshake failed ({e.__class__.__name__})") from e
    finally:
        if owned:
            await client.aclose()
    snapshot = canonical_snapshot(result.tools)
    info = getattr(init, "server_info", None) or getattr(init, "serverInfo", None)
    return ProbeResult(snapshot=snapshot, tools_hash=tools_hash(snapshot),
                       server_name=str(getattr(info, "name", "") or ""), server_version=str(getattr(info, "version", "") or ""))
