"""The Go MCP servers against the Python API, over real sockets (CAT-359).

Each side is tested on its own against a stub of the other; this file is the
check that the two agree. It builds the real ``catalyst-mcp`` and
``foundry-mcp`` binaries, serves the API of test_oauth_exchange_pg.py (real
AuthMiddleware, real /oauth/token and /auth/introspect, real repositories on
Postgres) with uvicorn, and sends MCP requests through the binaries.

Runs only when ``AUTH_TEST_DATABASE_URL`` is set and a Go toolchain is on the
PATH. CI sets ``MCP_WIRE_TEST_REQUIRED=1`` so that a missing toolchain fails
instead of skipping.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn
from fastapi import Request

from tests.integration.oauth_support import DB
from tests.integration.test_oauth_exchange_pg import (  # noqa: F401  (fixtures)
    CATALYST, CATALYST_KEY, FOUNDRY, FOUNDRY_KEY, OTHER_KEY, PERSONAL_KEY,
    accounts, clock, connect, database, http, person, repo, sql, switches,
)

GO = shutil.which("go")
REQUIRED = os.environ.get("MCP_WIRE_TEST_REQUIRED") == "1"
pytestmark = [
    pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set"),
    pytest.mark.skipif(not GO and not REQUIRED, reason="no Go toolchain on PATH"),
]

MCP_DIR = Path(__file__).resolve().parents[2] / "mcp"
ISSUER = "https://api.example.test"
RUNTIME = "3f2b8c1e-5d4a-4e8b-9c7a-1b2c3d4e5f60"
DISCOVERY = "/.well-known/oauth-protected-resource/mcp"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait(url: str, what: str, proc: subprocess.Popen | None = None) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise AssertionError(f"{what} exited with {proc.returncode}")
        try:
            if httpx.get(url, timeout=1).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.05)
    raise AssertionError(f"{what} did not come up")


@pytest.fixture(scope="module")
def binaries(tmp_path_factory):
    assert GO, "MCP_WIRE_TEST_REQUIRED=1 but there is no Go toolchain on PATH"
    out = tmp_path_factory.mktemp("mcp-bin")
    subprocess.run([GO, "build", "-o", str(out) + os.sep, "./cmd/catalyst-mcp", "./cmd/foundry-mcp"],
                   cwd=MCP_DIR, check=True, capture_output=True, text=True)
    return out


@pytest.fixture
def api(http):
    """The exchange tests' API on a real port, plus the routes the tools call.

    ``seen`` records, for every tool call that reached the API, who the
    middleware said the caller was and which credential arrived.
    """
    seen: list[dict] = []

    def record(request: Request) -> dict:
        user = request.state.user
        header = request.headers.get("authorization", "")
        seen.append({"method": request.method, "path": request.url.path, "sub": str(user.id),
                     "via": getattr(request.state, "authenticated_via", None),
                     "read_only": getattr(request.state, "oauth_read_only", None),
                     "bearer": header.removeprefix("Bearer "), "api_key": request.headers.get("x-api-key")})
        return {"streams": [], "event_id": "1-0", "id": RUNTIME, "type": "development", "status": "stopped",
                "project_ref": "acme/site"}

    app = http.app
    for method, path in (("GET", "/event-hub/streams"), ("POST", "/event-hub/publish"),
                         ("GET", f"/foundry/workspaces/acme/runtimes/{RUNTIME}"), ("POST", f"/runtimes/{RUNTIME}/start")):
        app.add_api_route(path, record, methods=[method])
    app.add_api_route("/health", lambda: {"status": "healthy"}, methods=["GET"])
    app.add_api_route("/healthz", lambda: {"status": "ok"}, methods=["GET"])

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    _wait(base + "/.well-known/oauth-authorization-server", "the API")
    yield {"url": base, "seen": seen}
    server.should_exit = True
    thread.join(timeout=10)


class Server:
    def __init__(self, url: str, proc: subprocess.Popen, log: Path):
        self.url, self.proc, self._log = url, proc, log

    def logs(self) -> str:
        return self._log.read_text()

    def call(self, token: str | None, tool: str, arguments: dict | None = None, *, key: str | None = None):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "Mcp-Protocol-Version": "2025-11-25"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if key:
            headers["X-API-Key"] = key
        return httpx.post(self.url + "/mcp", headers=headers, timeout=15, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments or {}}})


@pytest.fixture
def start(binaries, api, tmp_path):
    procs: list[subprocess.Popen] = []

    def run(binary: str, resource: str, service_key: str, health: str) -> Server:
        port = _free_port()
        env = {"PATH": os.environ.get("PATH", ""), "MCP_HOST": "127.0.0.1", "MCP_PORT": str(port),
               "MCP_PROXY_BASE_URL": api["url"], "MCP_INTROSPECT_URL": api["url"] + "/auth/introspect",
               "MCP_OAUTH_RESOURCE": resource, "MCP_OAUTH_ISSUER": ISSUER, "MCP_OAUTH_SERVICE_KEY": service_key}
        log = tmp_path / f"{binary}-{port}.log"
        proc = subprocess.Popen([str(binaries / binary)], env=env, stdout=log.open("w"), stderr=subprocess.STDOUT)
        procs.append(proc)
        url = f"http://127.0.0.1:{port}"
        _wait(url + health, binary, proc)
        return Server(url, proc, log)

    yield run
    for proc in procs:
        proc.terminate()
    for proc in procs:
        proc.wait(timeout=10)


@pytest.fixture
def catalyst(start):
    return start("catalyst-mcp", CATALYST, CATALYST_KEY, "/healthz")


@pytest.fixture
def foundry(start):
    return start("foundry-mcp", FOUNDRY, FOUNDRY_KEY, "/healthz")


PUBLISH = ("publish_message", {"topic": "t", "data": {"k": "v"}})
START = ("start_runtime", {"workspace_ref": "acme", "runtime_id": RUNTIME})


def test_discovery_leads_a_client_from_the_mcp_server_to_the_authorization_server(catalyst, api):
    challenged = catalyst.call(None, "list_streams")
    assert challenged.status_code == 401
    assert challenged.headers["www-authenticate"] == (
        f'Bearer realm="catalyst", scope="read", resource_metadata="{ISSUER}{DISCOVERY}"')
    document = httpx.get(catalyst.url + DISCOVERY).json()
    assert document["resource"] == CATALYST
    assert document["scopes_supported"] == ["read", "write"]
    # The one authorization server the MCP server names is, to the byte, the
    # issuer the API publishes about itself; a client refuses anything else.
    metadata = httpx.get(api["url"] + "/.well-known/oauth-authorization-server").json()
    assert document["authorization_servers"] == [metadata["issuer"]]
    assert set(document["scopes_supported"]) <= set(metadata["scopes_supported"])


def test_a_read_connection_reads_and_the_api_never_sees_the_sign_in_token(catalyst, api, connect):
    app = connect(scope=("read",))
    assert catalyst.call(app["access"], "list_streams").status_code == 200
    (seen,) = api["seen"]
    assert (seen["method"], seen["path"]) == ("GET", "/event-hub/streams")
    assert seen["sub"] == app["user_id"] and seen["via"] == "mcp_internal" and seen["read_only"] is True
    assert seen["bearer"].startswith("cmcp_it_") and seen["bearer"] != app["access"] and seen["api_key"] is None


def test_a_read_connection_cannot_call_a_tool_that_changes_data(catalyst, api, connect):
    app = connect(scope=("read",))
    refused = catalyst.call(app["access"], *PUBLISH)
    assert refused.status_code == 403
    challenge = refused.headers["www-authenticate"]
    assert 'error="insufficient_scope"' in challenge and 'scope="write"' in challenge
    assert f'resource_metadata="{ISSUER}{DISCOVERY}"' in challenge
    assert api["seen"] == []


def test_a_write_connection_changes_data_as_the_person(catalyst, api, connect):
    app = connect(scope=("read", "write"))
    assert catalyst.call(app["access"], *PUBLISH).status_code == 200
    (seen,) = api["seen"]
    assert (seen["method"], seen["path"]) == ("POST", "/event-hub/publish")
    assert seen["sub"] == app["user_id"] and seen["via"] == "mcp_internal" and seen["read_only"] is False
    assert seen["bearer"].startswith("cmcp_it_")


def test_each_server_accepts_only_tokens_issued_for_it(catalyst, foundry, api, connect):
    for_catalyst = connect(resource=CATALYST)
    for_foundry = connect(resource=FOUNDRY)
    assert catalyst.call(for_foundry["access"], "list_streams").status_code == 401
    assert foundry.call(for_catalyst["access"], *START).status_code == 401
    assert api["seen"] == []
    # Foundry's tools call compute, which mounts the same middleware.
    assert foundry.call(for_foundry["access"], *START).status_code == 200
    assert api["seen"] and all(s["via"] == "mcp_internal" and s["sub"] == for_foundry["user_id"]
                               and s["bearer"].startswith("cmcp_it_") for s in api["seen"])
    assert {s["path"] for s in api["seen"]} >= {f"/runtimes/{RUNTIME}/start"}


def test_other_members_of_the_token_family_are_refused_at_the_gate(catalyst, api, connect):
    app = connect()
    assert catalyst.call(app["access"], "list_streams").status_code == 200
    internal_token = api["seen"][0]["bearer"]
    api["seen"].clear()
    for presented in (app["refresh"], internal_token, app["code"]):
        assert catalyst.call(presented, "list_streams").status_code == 401
    assert api["seen"] == []


def test_keys_work_as_before_with_sign_in_on(catalyst, api):
    assert catalyst.call(None, *PUBLISH, key=PERSONAL_KEY).status_code == 200
    (seen,) = api["seen"]
    assert seen["api_key"] == PERSONAL_KEY and seen["bearer"] == "" and seen["via"] == "api_key"


def test_a_server_with_the_wrong_service_key_serves_nobody(start, api, connect):
    impostor = start("catalyst-mcp", CATALYST, OTHER_KEY, "/healthz")
    app = connect()
    assert impostor.call(app["access"], "list_streams").status_code == 503
    assert api["seen"] == []
    assert "token exchange refused this server" in impostor.logs()


def test_a_revoked_connection_stops_within_thirty_seconds(catalyst, api, connect, repo):
    app = connect()
    assert catalyst.call(app["access"], "list_streams").status_code == 200
    repo.revoke_grant(app["grant"].id, reason="user_revoked")
    deadline = time.monotonic() + 30
    while catalyst.call(app["access"], "list_streams").status_code != 401:
        assert time.monotonic() < deadline, "still served 30 s after revocation"
        time.sleep(1)


# -- every way a connection ends, seen from the MCP server (CAT-360) ------------------------------

@pytest.fixture
def control(repo, sql, monkeypatch):
    """The console's side: the real connection and administration routes, with
    a test header standing in for a console session."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import oauth, oauth_admin
    from api.routes import oauth_common as common
    from core.permissions import ANONYMOUS_USER

    monkeypatch.setattr(common, "get_repo", lambda: repo)
    monkeypatch.setattr("api.middleware.permissions.is_auth_enabled", lambda: True)
    app = FastAPI()

    @app.middleware("http")
    async def console_session(request: Request, call_next):
        # The routes insist on a bearer header, as a console session is; who it
        # names comes from the test headers.
        user_id, admin = request.headers.get("X-Test-User"), request.headers.get("X-Test-Admin") == "1"
        request.state.user = ANONYMOUS_USER.model_copy(update={
            "id": UUID(user_id), "supabase_id": uuid4(), "is_super_admin": admin}) if user_id else None
        return await call_next(request)

    app.include_router(oauth.router)
    app.include_router(oauth_admin.router)
    with TestClient(app) as client:
        yield client


def _as(user_id: str, admin: bool = False) -> dict:
    return {"X-Test-User": user_id, "X-Test-Admin": "1" if admin else "0", "Authorization": "Bearer console-session"}


def _disconnect(app, env):
    response = env["control"].delete(f"/oauth/connections/{app['grant'].id}", headers=_as(app["user_id"]))
    assert response.status_code == 200, response.text


def _admin_revokes(app, env):
    response = env["control"].delete(f"/oauth/admin/connections/{app['grant'].id}",
                                     headers=_as(env["admin"], admin=True))
    assert response.status_code == 200, response.text


def _admin_blocks_the_client(app, env):
    response = env["control"].post(f"/oauth/admin/clients/{app['client'].id}/block",
                                   headers=_as(env["admin"], admin=True))
    assert response.status_code == 200 and response.json()["blocked"] is True, response.text


def _deactivate(app, env):
    from core.auth_repository import AuthRepository
    from models.auth import UserUpdate

    cur = env["sql"]
    cur.execute("CREATE SCHEMA IF NOT EXISTS auth")
    cur.execute("CREATE TABLE IF NOT EXISTS auth.sessions (id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
                "user_id UUID NOT NULL)")   # GoTrue's own two tables, which deactivation clears
    cur.execute("CREATE TABLE IF NOT EXISTS auth.refresh_tokens (id BIGSERIAL PRIMARY KEY, user_id VARCHAR(255))")
    AuthRepository(env["database"], use_pool=False).update_user(
        UUID(app["user_id"]), UserUpdate(is_active=False), actor_id=UUID(env["admin"]))
    # Reactivated straight away: what keeps the person out must be the ended
    # connection, not the inactive account.
    cur.execute("UPDATE public.users SET is_active = TRUE WHERE id = %s", (app["user_id"],))


def _change_password(app, env):
    import asyncio

    from fastapi import Request

    import api.routes.auth as auth_routes
    from core.identity import reset_identity_provider, set_identity_provider
    from core.oauth import hooks
    from models.auth import ChangePasswordRequest, CurrentUser, PermissionMatrix
    from tests.unit.identity_fakes import FakeIdentityProvider

    provider = FakeIdentityProvider()
    account = provider.add_account("ada@example.test", "old-password-123")
    user = CurrentUser(id=UUID(app["user_id"]), supabase_id=UUID(account.external_id), email=account.email,
                       is_super_admin=False, effective_permissions=PermissionMatrix({}))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(auth_routes, "get_app_db_uri", lambda: None)   # skips the SSO-only lookup and the API keys
        patch.setattr(hooks, "_repository", lambda repository=None: env["repo"])
        set_identity_provider(provider)
        try:
            assert asyncio.run(auth_routes.change_own_password(ChangePasswordRequest(
                current_password="old-password-123", new_password="new-password-4567"),
                Request({"type": "http", "headers": []}), user)) == {"success": True, "keys_revoked": 0}
        finally:
            reset_identity_provider()


@pytest.mark.parametrize("end", [_disconnect, _admin_revokes, _admin_blocks_the_client, _deactivate,
                                 _change_password], ids=lambda f: f.__name__.strip("_"))
def test_each_way_of_ending_a_connection_stops_it_within_thirty_seconds(
        catalyst, api, connect, repo, control, person, sql, database, end):
    app, bystander = connect(), connect()
    for _ in range(2):   # the second call is answered from the server's own short-lived caches
        assert catalyst.call(app["access"], "list_streams").status_code == 200
    assert catalyst.call(bystander["access"], "list_streams").status_code == 200

    end(app, {"control": control, "admin": person(super_admin=True), "repo": repo, "sql": sql,
              "database": database})
    started = time.monotonic()
    while (response := catalyst.call(app["access"], "list_streams")).status_code != 401:
        assert response.status_code == 200, response.text
        assert time.monotonic() - started < 30, "still served 30 s after the connection was ended"
        time.sleep(1)
    assert 'error="invalid_token"' in response.headers["www-authenticate"]
    assert catalyst.call(app["access"], *PUBLISH).status_code == 401
    # Other people's connections, and keys, are untouched.
    assert catalyst.call(bystander["access"], "list_streams").status_code == 200
    assert catalyst.call(None, *PUBLISH, key=PERSONAL_KEY).status_code == 200
    seen_after = len(api["seen"])
    assert catalyst.call(app["access"], "list_streams").status_code == 401
    assert len(api["seen"]) == seen_after              # nothing more reached the API


def test_the_off_switch_stops_sign_in_within_thirty_seconds_and_keys_keep_working(
        catalyst, api, connect, switches):
    from dataclasses import replace

    app = connect()
    assert catalyst.call(app["access"], "list_streams").status_code == 200
    switches["settings"] = replace(switches["settings"], enabled=False)
    assert httpx.get(api["url"] + "/.well-known/oauth-authorization-server").status_code == 404
    assert httpx.get(api["url"] + "/oauth/authorize", params={"client_id": "x"}).status_code == 404
    started = time.monotonic()
    while catalyst.call(app["access"], "list_streams").status_code != 401:
        assert time.monotonic() - started < 30, "still served 30 s after sign-in was switched off"
        time.sleep(1)
    assert catalyst.call(None, *PUBLISH, key=PERSONAL_KEY).status_code == 200
    assert catalyst.call(None, "list_streams", key=PERSONAL_KEY).status_code == 200
    # Switched back on, the same connection works again: nothing was thrown away.
    switches["settings"] = replace(switches["settings"], enabled=True)
    started = time.monotonic()
    while catalyst.call(app["access"], "list_streams").status_code != 200:
        assert time.monotonic() - started < 30
        time.sleep(1)


def test_no_credential_reaches_the_servers_logs(catalyst, foundry, api, connect):
    read, write, other = connect(scope=("read",)), connect(), connect(resource=FOUNDRY)
    catalyst.call(read["access"], "list_streams")
    catalyst.call(read["access"], *PUBLISH)
    catalyst.call(write["access"], *PUBLISH)
    catalyst.call(other["access"], "list_streams")
    catalyst.call(write["refresh"], "list_streams")
    catalyst.call(None, *PUBLISH, key=PERSONAL_KEY)
    foundry.call(other["access"], *START)
    logs = catalyst.logs() + foundry.logs()
    assert "sign-in enabled" in logs
    secrets = [read["access"], write["access"], other["access"], write["refresh"], PERSONAL_KEY, CATALYST_KEY,
               FOUNDRY_KEY, *(s["bearer"] for s in api["seen"] if s["bearer"])]
    assert len(secrets) > 7
    for secret in secrets:
        assert secret not in logs
    assert "cmcp_" not in logs
