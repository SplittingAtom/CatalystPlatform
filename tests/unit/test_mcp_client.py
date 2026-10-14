"""D7 MCP probe client: tools/list snapshot + SHA-256 pin, readOnlyHint-only default exposure,
changed/added tools hidden until re-consent, 401/403 surfaced with their WWW-Authenticate hints.
Runs against an in-process mcp 2.x server over httpx's ASGI transport — no network."""

from __future__ import annotations

import httpx
import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from core.compute import mcp_client as mc

RO = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
WR = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)


def _server() -> MCPServer:
    srv = MCPServer("t")

    @srv.tool(annotations=RO, description="Echo text back (read-only)")
    def echo_read(text: str) -> str:
        return text

    @srv.tool(annotations=WR, description="Store a note (write)")
    def write_note(title: str, body: str) -> str:
        return "ok"

    @srv.tool(description="No annotations at all")
    def mystery(x: str) -> str:
        return x

    return srv


def _asgi_client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://mcp.test")


@pytest.fixture
def mcp_app():
    srv = _server()
    return srv.streamable_http_app(streamable_http_path="/mcp", stateless_http=True,
                                   transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))


async def test_probe_lists_tools_with_annotations_and_pins_a_stable_hash(mcp_app):
    # the streamable-HTTP session manager only runs inside the app lifespan (no server here)
    async with mcp_app.router.lifespan_context(mcp_app), _asgi_client(mcp_app) as client:
        a = await mc.probe("https://mcp.test/mcp", headers={"X-API-Key": "k"}, http_client=client, validate=False)
        b = await mc.probe("https://mcp.test/mcp", headers={"X-API-Key": "k"}, http_client=client, validate=False)
    names = [t["name"] for t in a.snapshot]
    assert names == ["echo_read", "mystery", "write_note"]  # sorted by name
    assert a.tools_hash == b.tools_hash and len(a.tools_hash) == 64
    echo = next(t for t in a.snapshot if t["name"] == "echo_read")
    assert echo["annotations"]["readOnlyHint"] is True and echo["description"] == "Echo text back (read-only)"
    assert next(t for t in a.snapshot if t["name"] == "mystery")["annotations"] is None


def test_hash_changes_when_a_description_changes_and_default_exposure_is_read_only_only():
    snap = [{"name": "echo_read", "description": "d", "inputSchema": {}, "annotations": {"readOnlyHint": True}},
            {"name": "write_note", "description": "w", "inputSchema": {}, "annotations": {"readOnlyHint": False}},
            {"name": "mystery", "description": "m", "inputSchema": {}, "annotations": None}]
    h1 = mc.tools_hash(snap)
    changed = [{**t, "description": "d2"} if t["name"] == "echo_read" else t for t in snap]
    assert mc.tools_hash(changed) != h1
    assert mc.tools_hash(list(reversed(snap))) == h1  # order-insensitive
    assert mc.default_exposed(snap) == ["echo_read"]  # unannotated = risky, not exposed


def test_diff_and_exposure_hide_changed_and_added_tools_until_reconsent():
    consented = [{"name": "a", "description": "A", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}},
                 {"name": "b", "description": "B", "inputSchema": {}, "annotations": {"readOnlyHint": True}},
                 {"name": "gone", "description": "G", "inputSchema": {}, "annotations": None}]
    live = [{"name": "a", "description": "A changed", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}},
            {"name": "b", "description": "B", "inputSchema": {}, "annotations": {"readOnlyHint": True}},
            {"name": "new", "description": "N", "inputSchema": {}, "annotations": {"readOnlyHint": True}}]
    d = mc.diff(consented, live)
    assert (d.changed, d.added, d.removed) == (["a"], ["new"], ["gone"])
    exposure = mc.exposure_for(exposed=["a", "b", "gone"], consented=consented, live=live)
    assert exposure == {"a": "hidden", "b": "direct", "new": "hidden"}
    # nothing consented yet → everything hidden
    assert mc.exposure_for(exposed=[], consented=None, live=live) == {"a": "hidden", "b": "hidden", "new": "hidden"}


def test_risk_mirrors_the_pod_policy_rating():
    assert mc.risk_of({"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}) == \
        {"readOnly": True, "destructive": False, "openWorld": False, "hintsPresent": True}
    assert mc.risk_of(None) == {"readOnly": False, "destructive": True, "openWorld": True, "hintsPresent": False}


def _auth_app(status: int, www: str):
    async def handler(request):
        return JSONResponse({"error": "nope"}, status_code=status, headers={"WWW-Authenticate": www})
    return Starlette(routes=[Route("/mcp", handler, methods=["POST", "GET"])])


async def test_401_surfaces_resource_metadata_and_scope_hints():
    app = _auth_app(401, 'Bearer resource_metadata="https://mcp.test/.well-known/oauth-protected-resource/mcp", scope="read"')
    async with _asgi_client(app) as client:
        with pytest.raises(mc.McpAuthRequired) as ei:
            await mc.probe("https://mcp.test/mcp", headers={}, http_client=client, validate=False)
    assert ei.value.status == 401
    assert ei.value.resource_metadata_url == "https://mcp.test/.well-known/oauth-protected-resource/mcp"
    assert ei.value.scope == "read"


async def test_403_insufficient_scope_surfaces_the_missing_scope():
    app = _auth_app(403, 'Bearer error="insufficient_scope", scope="write"')
    async with _asgi_client(app) as client:
        with pytest.raises(mc.McpInsufficientScope) as ei:
            await mc.probe("https://mcp.test/mcp", headers={"Authorization": "Bearer t"}, http_client=client, validate=False)
    assert ei.value.scope == "write"


async def test_other_failures_are_probe_errors_not_crashes():
    app = _auth_app(500, "")
    async with _asgi_client(app) as client:
        with pytest.raises(mc.McpProbeError):
            await mc.probe("https://mcp.test/mcp", headers={}, http_client=client, validate=False)


def test_parse_www_authenticate_fields():
    assert mc.parse_www_authenticate('Bearer realm="x", resource_metadata="https://a/b", scope="read write"') == \
        {"realm": "x", "resource_metadata": "https://a/b", "scope": "read write"}
    assert mc.parse_www_authenticate("") == {}


async def test_probe_revalidates_the_url_against_the_ssrf_filter():
    with pytest.raises(mc.McpProbeError, match="rejected"):
        await mc.probe("https://10.0.0.5/mcp", headers={})
    with pytest.raises(mc.McpProbeError, match="rejected"):
        await mc.probe("http://mcp.example.com/mcp", headers={})
