"""In-process tests for the MCP test server (httpx ASGITransport, no network).

Run from the repo root:
    .venv/bin/python -m pytest tests/e2e/mcp-test-server -q -c /dev/null \
        -o asyncio_mode=auto -p no:cacheprovider
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import secrets
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import httpx2
import pytest

sys.path.insert(0, str(Path(__file__).parent))

from mcp.client.session import ClientSession  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402
from mcp.server.auth.middleware.auth_context import auth_context_var  # noqa: E402
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser  # noqa: E402
from mcp.server.auth.provider import AccessToken  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from starlette.applications import Starlette  # noqa: E402

import gates  # noqa: E402
import tools  # noqa: E402
from oauth_provider import ACCESS_TOKEN_TTL_SECONDS, redirect_uri_allowed  # noqa: E402
from server import Settings, create_app  # noqa: E402

PUBLIC_URL = "https://mcp-test.atom.splittingatom.io"
API_KEY = "test-api-key"
ADMIN_KEY = "test-admin-key"
REDIRECT_URI = "https://foundry.atom.splittingatom.io/oauth/callback"
MCP_HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
TOOLS_CALL_WRITE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {"name": "write_note", "arguments": {"title": "t", "body": "b"}},
}


# -- fixtures --------------------------------------------------------------------


@pytest.fixture
async def app() -> AsyncIterator[Starlette]:
    """App with its lifespan (the SDK session managers) held open in ONE task.

    pytest-asyncio finalises async fixtures in a different task than it sets
    them up in, and anyio refuses to exit a task group across tasks, so the
    lifespan runs in a dedicated task that is told when to stop.
    """
    tools.reset_tool_descriptions([])
    application = create_app(Settings(public_url=PUBLIC_URL, api_key=API_KEY, admin_key=ADMIN_KEY))
    started, stop = asyncio.Event(), asyncio.Event()

    async def hold_lifespan() -> None:
        async with application.router.lifespan_context(application):
            started.set()
            await stop.wait()

    runner = asyncio.create_task(hold_lifespan())
    await started.wait()
    try:
        yield application
    finally:
        stop.set()
        await runner
        tools.reset_tool_descriptions([])


@pytest.fixture
async def http(app: Starlette) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=PUBLIC_URL) as client:
        yield client


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


async def register(http: httpx.AsyncClient, scope: str | None = None) -> dict:
    body = {"redirect_uris": [REDIRECT_URI], "client_name": "catalyst-e2e"}
    if scope is not None:
        body["scope"] = scope
    response = await http.post("/register", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def obtain_tokens(http: httpx.AsyncClient, client: dict, scope: str | None) -> dict:
    """DCR'd client -> authorize (consent page) -> approve -> code -> token."""
    verifier, challenge = pkce_pair()
    params = {
        "client_id": client["client_id"],
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "state-123",
        "resource": f"{PUBLIC_URL}/mcp",
    }
    if scope:
        params["scope"] = scope
    page = await http.get("/authorize", params=params)
    assert page.status_code == 200, page.text
    assert '<button type="submit" id="approve"' in page.text
    txn = re.search(r'name="txn" value="([^"]+)"', page.text).group(1)

    approved = await http.post("/authorize", data={"txn": txn, "action": "approve"})
    assert approved.status_code == 302
    location = approved.headers["location"]
    assert location.startswith(REDIRECT_URI + "?")
    query = parse_qs(urlparse(location).query)
    assert query["state"] == ["state-123"]
    assert query["iss"] == [PUBLIC_URL]

    token = await http.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": query["code"][0],
            "redirect_uri": REDIRECT_URI,
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "code_verifier": verifier,
            "resource": f"{PUBLIC_URL}/mcp",
        },
    )
    assert token.status_code == 200, token.text
    return token.json()


def mcp_client(app: Starlette, headers: dict[str, str]) -> httpx2.AsyncClient:
    """The MCP SDK client speaks the vendored httpx2, so it needs its own ASGI transport."""
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=PUBLIC_URL, headers=headers)


async def list_tools(app: Starlette, path: str, headers: dict[str, str]) -> list:
    async with mcp_client(app, headers) as client:
        async with streamable_http_client(f"{PUBLIC_URL}{path}", http_client=client) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                return (await session.list_tools()).tools


async def call_tool(app: Starlette, path: str, headers: dict[str, str], name: str, arguments: dict):
    async with mcp_client(app, headers) as client:
        async with streamable_http_client(f"{PUBLIC_URL}{path}", http_client=client) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                return await session.call_tool(name, arguments)


# -- metadata + unauthenticated behaviour -------------------------------------------


async def test_healthz(http: httpx.AsyncClient) -> None:
    response = await http.get("/healthz")
    assert response.status_code == 200 and response.json() == {"ok": True}


async def test_authorization_server_metadata(http: httpx.AsyncClient) -> None:
    doc = (await http.get("/.well-known/oauth-authorization-server")).json()
    assert doc["issuer"].rstrip("/") == PUBLIC_URL
    assert doc["authorization_endpoint"] == f"{PUBLIC_URL}/authorize"
    assert doc["token_endpoint"] == f"{PUBLIC_URL}/token"
    assert doc["registration_endpoint"] == f"{PUBLIC_URL}/register"
    assert doc["revocation_endpoint"] == f"{PUBLIC_URL}/revoke"
    assert doc["scopes_supported"] == ["read", "write"]
    assert doc["code_challenge_methods_supported"] == ["S256"]
    assert set(doc["grant_types_supported"]) == {"authorization_code", "refresh_token"}


@pytest.mark.parametrize("path", ["/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"])
async def test_protected_resource_metadata(http: httpx.AsyncClient, path: str) -> None:
    response = await http.get(path)
    assert response.status_code == 200
    doc = response.json()
    assert doc["resource"] == f"{PUBLIC_URL}/mcp"
    assert doc["authorization_servers"] == [PUBLIC_URL]
    assert doc["scopes_supported"] == ["read", "write"]


async def test_mcp_without_token_is_401_with_resource_metadata(http: httpx.AsyncClient) -> None:
    response = await http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=MCP_HEADERS)
    assert response.status_code == 401
    www = response.headers["www-authenticate"]
    assert www.startswith("Bearer ")
    assert f'resource_metadata="{PUBLIC_URL}/.well-known/oauth-protected-resource/mcp"' in www


async def test_mcp_with_garbage_token_is_401(http: httpx.AsyncClient) -> None:
    response = await http.post(
        "/mcp", json=TOOLS_CALL_WRITE, headers={**MCP_HEADERS, "authorization": "Bearer nope"}
    )
    assert response.status_code == 401


async def test_wrong_host_header_is_rejected(http: httpx.AsyncClient) -> None:
    response = await http.post("/mcp-key", json=TOOLS_CALL_WRITE, headers={**MCP_HEADERS, "x-api-key": API_KEY, "host": "evil.example"})
    assert response.status_code == 421


# -- dynamic client registration -------------------------------------------------------


async def test_dcr_rejects_foreign_redirect_uri(http: httpx.AsyncClient) -> None:
    response = await http.post("/register", json={"redirect_uris": ["https://evil.example/cb"], "client_name": "x"})
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_redirect_uri"


def test_redirect_uri_policy() -> None:
    assert redirect_uri_allowed("https://foundry.atom.splittingatom.io/cb")
    assert redirect_uri_allowed("http://localhost:3000/cb")
    assert redirect_uri_allowed("http://127.0.0.1:8080/cb")
    assert not redirect_uri_allowed("http://foundry.atom.splittingatom.io/cb")
    assert not redirect_uri_allowed("https://localhost/cb")
    assert not redirect_uri_allowed("ftp://localhost/cb")


async def test_dcr_rejects_unknown_scope(http: httpx.AsyncClient) -> None:
    response = await http.post("/register", json={"redirect_uris": [REDIRECT_URI], "scope": "read admin"})
    assert response.status_code == 400


# -- full OAuth dance ---------------------------------------------------------------------


async def test_oauth_dance_and_tools_list(app: Starlette, http: httpx.AsyncClient) -> None:
    client = await register(http, scope="read write")
    tokens = await obtain_tokens(http, client, scope="read write")
    assert tokens["token_type"] == "Bearer"
    assert tokens["expires_in"] == ACCESS_TOKEN_TTL_SECONDS
    assert tokens["scope"] == "read write"
    assert tokens["refresh_token"]

    listed = await list_tools(app, "/mcp", {"Authorization": f"Bearer {tokens['access_token']}"})
    by_name = {t.name: t for t in listed}
    assert set(by_name) == {"echo_read", "write_note", "list_notes"}
    assert by_name["echo_read"].description == "Echo text back (read-only)"
    assert by_name["echo_read"].annotations.read_only_hint is True
    assert by_name["echo_read"].annotations.destructive_hint is False
    assert by_name["echo_read"].annotations.open_world_hint is False
    assert by_name["write_note"].description == "Store a note (write)"
    assert by_name["write_note"].annotations.read_only_hint is False
    assert by_name["write_note"].annotations.destructive_hint is True
    assert by_name["list_notes"].annotations.read_only_hint is True


async def test_default_scope_is_read(http: httpx.AsyncClient) -> None:
    client = await register(http)  # no scope at DCR -> default_scopes
    assert client["scope"] == "read"
    tokens = await obtain_tokens(http, client, scope=None)  # no scope at /authorize -> provider default
    assert tokens["scope"] == "read"


async def test_authorization_code_is_single_use(http: httpx.AsyncClient) -> None:
    client = await register(http)
    provider = http._transport.app.state.provider  # noqa: SLF001
    await obtain_tokens(http, client, scope=None)
    assert provider.auth_codes == {}


async def test_refresh_token_rotates(http: httpx.AsyncClient) -> None:
    client = await register(http, scope="read write")
    tokens = await obtain_tokens(http, client, scope="read write")
    form = {
        "grant_type": "refresh_token",
        "refresh_token": tokens["refresh_token"],
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
    }
    refreshed = await http.post("/token", data=form)
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["access_token"] != tokens["access_token"]
    assert refreshed.json()["refresh_token"] != tokens["refresh_token"]
    replay = await http.post("/token", data=form)
    assert replay.status_code == 400 and replay.json()["error"] == "invalid_grant"


async def test_wrong_pkce_verifier_rejected(http: httpx.AsyncClient) -> None:
    client = await register(http)
    _, challenge = pkce_pair()
    page = await http.get(
        "/authorize",
        params={
            "client_id": client["client_id"],
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "code_challenge": challenge,
            "state": "s",
        },
    )
    txn = re.search(r'name="txn" value="([^"]+)"', page.text).group(1)
    location = (await http.post("/authorize", data={"txn": txn, "action": "approve"})).headers["location"]
    code = parse_qs(urlparse(location).query)["code"][0]
    response = await http.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "code_verifier": "not-the-verifier",
        },
    )
    assert response.status_code == 400 and response.json()["error"] == "invalid_grant"


async def test_deny_redirects_with_access_denied(http: httpx.AsyncClient) -> None:
    client = await register(http)
    _, challenge = pkce_pair()
    page = await http.get(
        "/authorize",
        params={"client_id": client["client_id"], "response_type": "code", "code_challenge": challenge, "state": "d"},
    )
    txn = re.search(r'name="txn" value="([^"]+)"', page.text).group(1)
    denied = await http.post("/authorize", data={"txn": txn, "action": "deny"})
    assert denied.status_code == 302
    query = parse_qs(urlparse(denied.headers["location"]).query)
    assert query["error"] == ["access_denied"] and query["state"] == ["d"]


async def test_authorize_validation_errors_pass_through(http: httpx.AsyncClient) -> None:
    unknown_client = await http.get("/authorize", params={"client_id": "nope", "response_type": "code", "code_challenge": "x"})
    assert unknown_client.status_code == 400 and unknown_client.json()["error"] == "invalid_request"
    stale = await http.post("/authorize", data={"txn": "missing", "action": "approve"})
    assert stale.status_code == 400
    consent = await http.get("/authorize/consent", params={"txn": "missing"})
    assert consent.status_code == 404


async def test_consent_page_direct_get(http: httpx.AsyncClient) -> None:
    client = await register(http)
    _, challenge = pkce_pair()
    await http.get("/authorize", params={"client_id": client["client_id"], "response_type": "code", "code_challenge": challenge})
    provider = http._transport.app.state.provider  # noqa: SLF001
    txn = next(iter(provider.pending))
    page = await http.get("/authorize/consent", params={"txn": txn})
    assert page.status_code == 200 and 'id="approve"' in page.text


async def test_expired_access_token_is_rejected(http: httpx.AsyncClient) -> None:
    client = await register(http)
    tokens = await obtain_tokens(http, client, scope=None)
    provider = http._transport.app.state.provider  # noqa: SLF001
    stored = provider.access_tokens[tokens["access_token"]]
    provider.access_tokens[tokens["access_token"]] = stored.model_copy(update={"expires_at": int(time.time()) - 1})
    response = await http.post(
        "/mcp", json=TOOLS_CALL_WRITE, headers={**MCP_HEADERS, "authorization": f"Bearer {tokens['access_token']}"}
    )
    assert response.status_code == 401
    assert await provider.load_access_token(tokens["access_token"]) is None


async def test_revoke_endpoint(http: httpx.AsyncClient) -> None:
    client = await register(http)
    tokens = await obtain_tokens(http, client, scope=None)
    response = await http.post(
        "/revoke",
        data={"token": tokens["access_token"], "client_id": client["client_id"], "client_secret": client["client_secret"]},
    )
    assert response.status_code == 200
    provider = http._transport.app.state.provider  # noqa: SLF001
    assert await provider.load_access_token(tokens["access_token"]) is None


# -- scopes ----------------------------------------------------------------------------


async def test_read_only_token_gets_403_insufficient_scope(http: httpx.AsyncClient) -> None:
    client = await register(http)
    tokens = await obtain_tokens(http, client, scope=None)
    headers = {**MCP_HEADERS, "authorization": f"Bearer {tokens['access_token']}"}
    response = await http.post("/mcp", json=TOOLS_CALL_WRITE, headers=headers)
    assert response.status_code == 403
    www = response.headers["www-authenticate"]
    assert www.startswith("Bearer ")
    assert 'error="insufficient_scope"' in www
    assert 'scope="write"' in www
    assert response.json()["error"] == "insufficient_scope"

    read_call = {**TOOLS_CALL_WRITE, "params": {"name": "echo_read", "arguments": {"text": "hi"}}}
    assert (await http.post("/mcp", json=read_call, headers=headers)).status_code == 200


async def test_write_token_can_write_and_list(app: Starlette, http: httpx.AsyncClient) -> None:
    client = await register(http, scope="read write")
    tokens = await obtain_tokens(http, client, scope="read write")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    result = await call_tool(app, "/mcp", headers, "write_note", {"title": "hello", "body": "world"})
    assert result.is_error is False
    assert "stored note #1" in result.content[0].text
    listed = await call_tool(app, "/mcp", headers, "list_notes", {})
    assert "hello: world" in listed.content[0].text
    echoed = await call_tool(app, "/mcp", headers, "echo_read", {"text": "ping"})
    assert echoed.content[0].text == "ping"
    state = await http.get("/admin/state", headers={"x-admin-key": ADMIN_KEY})
    assert state.json()["note_count"] == 1


async def test_in_tool_scope_fallback(app: Starlette) -> None:
    """If a call slips past the gate, the tool itself refuses with insufficient_scope."""
    oauth_server = app.state.servers[0]
    read_only = AccessToken(token="t", client_id="c", scopes=["read"])
    reset = auth_context_var.set(AuthenticatedUser(read_only))
    try:
        with pytest.raises(ToolError, match=r'insufficient_scope.*scope="write"'):
            await oauth_server.call_tool("write_note", {"title": "x", "body": "y"})
    finally:
        auth_context_var.reset(reset)

    with pytest.raises(ToolError, match="insufficient_scope"):  # no token in context at all
        await oauth_server.call_tool("write_note", {"title": "x", "body": "y"})

    key_server = app.state.servers[1]
    with pytest.raises(ToolError, match="title"):
        await key_server.call_tool("write_note", {"title": " ", "body": "y"})
    assert (await key_server.call_tool("list_notes", {})).content[0].text == "no notes"


def test_required_scope_for_ignores_non_tool_calls() -> None:
    scopes = {"write_note": "write"}
    assert gates.required_scope_for(b"", scopes) is None
    assert gates.required_scope_for(b"not json", scopes) is None
    assert gates.required_scope_for(b"[1,2]", scopes) is None
    assert gates.required_scope_for(b'{"method":"tools/list"}', scopes) is None
    assert gates.required_scope_for(b'{"method":"tools/call","params":"x"}', scopes) is None
    assert gates.required_scope_for(b'{"method":"tools/call","params":{"name":1}}', scopes) is None
    assert gates.required_scope_for(b'{"method":"tools/call","params":{"name":"write_note"}}', scopes) == "write"
    assert gates.required_scope_for(b"x" * (gates.MAX_INSPECTED_BODY_BYTES + 1), scopes) is None


# -- API-key mount ---------------------------------------------------------------------


async def test_key_mount_rejects_missing_or_wrong_key(http: httpx.AsyncClient) -> None:
    missing = await http.post("/mcp-key", json=TOOLS_CALL_WRITE, headers=MCP_HEADERS)
    assert missing.status_code == 401 and missing.json()["error"] == "unauthorized"
    wrong = await http.post("/mcp-key", json=TOOLS_CALL_WRITE, headers={**MCP_HEADERS, "x-api-key": "wrong"})
    assert wrong.status_code == 401
    wrong_bearer = await http.post("/mcp-key", json=TOOLS_CALL_WRITE, headers={**MCP_HEADERS, "authorization": "Bearer wrong"})
    assert wrong_bearer.status_code == 401


async def test_key_mount_lists_tools_with_x_api_key(app: Starlette) -> None:
    listed = await list_tools(app, "/mcp-key", {"X-API-Key": API_KEY})
    assert {t.name for t in listed} == {"echo_read", "write_note", "list_notes"}
    assert {t.name: t.annotations.read_only_hint for t in listed}["write_note"] is False


async def test_key_mount_accepts_bearer_and_writes_without_scopes(app: Starlette) -> None:
    headers = {"Authorization": f"Bearer {API_KEY}"}
    result = await call_tool(app, "/mcp-key", headers, "write_note", {"title": "k", "body": "v"})
    assert result.is_error is False
    listed = await call_tool(app, "/mcp-key", headers, "list_notes", {})
    assert "k: v" in listed.content[0].text


# -- admin ---------------------------------------------------------------------------


async def test_admin_requires_key(http: httpx.AsyncClient) -> None:
    assert (await http.get("/admin/state")).status_code == 401
    assert (await http.post("/admin/reset", headers={"x-admin-key": "wrong"})).status_code == 401
    assert (await http.post("/admin/tools/echo_read/description", json={"description": "x"})).status_code == 401


async def test_admin_description_change_visible_in_fresh_tools_list(app: Starlette, http: httpx.AsyncClient) -> None:
    admin = {"x-admin-key": ADMIN_KEY}
    changed = await http.post("/admin/tools/echo_read/description", json={"description": "Echo v2"}, headers=admin)
    assert changed.status_code == 200 and changed.json()["description"] == "Echo v2"
    assert (await http.get("/admin/state", headers=admin)).json()["descriptions"]["echo_read"] == "Echo v2"

    client = await register(http)
    tokens = await obtain_tokens(http, client, scope=None)
    oauth_tools = await list_tools(app, "/mcp", {"Authorization": f"Bearer {tokens['access_token']}"})
    assert {t.name: t.description for t in oauth_tools}["echo_read"] == "Echo v2"
    key_tools = await list_tools(app, "/mcp-key", {"X-API-Key": API_KEY})
    assert {t.name: t.description for t in key_tools}["echo_read"] == "Echo v2"

    reset = await http.post("/admin/reset", headers=admin)
    assert reset.status_code == 200
    assert reset.json()["descriptions"]["echo_read"] == "Echo text back (read-only)"
    assert reset.json()["note_count"] == 0
    key_tools = await list_tools(app, "/mcp-key", {"X-API-Key": API_KEY})
    assert {t.name: t.description for t in key_tools}["echo_read"] == "Echo text back (read-only)"


async def test_admin_description_validation(http: httpx.AsyncClient) -> None:
    admin = {"x-admin-key": ADMIN_KEY}
    assert (await http.post("/admin/tools/nope/description", json={"description": "x"}, headers=admin)).status_code == 404
    assert (await http.post("/admin/tools/echo_read/description", json={"description": ""}, headers=admin)).status_code == 400
    assert (await http.post("/admin/tools/echo_read/description", json=["x"], headers=admin)).status_code == 400
    bad_json = await http.post("/admin/tools/echo_read/description", content=b"{", headers={**admin, "content-type": "application/json"})
    assert bad_json.status_code == 400


# -- settings ---------------------------------------------------------------------------


def test_settings_from_env() -> None:
    settings = Settings.from_env({"PUBLIC_URL": "https://x.example/", "API_KEY": "k", "ADMIN_KEY": "a", "PORT": "9000"})
    assert settings.public_url == "https://x.example"
    assert settings.port == 9000
    assert settings.resource_url == "https://x.example/mcp"
    assert settings.resource_metadata_url == "https://x.example/.well-known/oauth-protected-resource/mcp"
    with pytest.raises(RuntimeError, match="API_KEY, ADMIN_KEY"):
        Settings.from_env({"PUBLIC_URL": "https://x.example"})
