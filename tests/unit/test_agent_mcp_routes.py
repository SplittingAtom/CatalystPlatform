"""MCP connection routes (570fa7aa, D7): register (admin-gated workspace scope, SSRF), connect by API key
and by the control-plane OAuth flow, consent (readOnlyHint default, stale-hash 409), recheck → needs_reconsent
+ tools_changed event, revoke, tenancy (another user never sees a connection), credentials sealed at rest."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from core.compute import env_crypto
from core.compute import mcp_client as mc
from core.compute import mcp_connections as cx
from core.compute import mcp_oauth as oa
from core.compute import mcp_wake
from models.agents import McpConnection, McpConnectionSecrets, McpOAuthClient, McpOAuthState, McpRegistration
from services.compute import agent_mcp_routes as routes

NOW = datetime.now(timezone.utc)
KEY = b"k" * 32
SNAP = [{"name": "echo_read", "description": "Echo", "inputSchema": {}, "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
        {"name": "write_note", "description": "Write", "inputSchema": {}, "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False}}]
SNAP2 = [{**SNAP[0], "description": "Echo CHANGED"}, SNAP[1]]
URL = "https://mcp.example.com/mcp"


class _Record:
    """In-memory stand-in with the same scoping rules as the SQL."""

    def __init__(self):
        self.regs: dict[UUID, McpRegistration] = {}
        self.conns: dict[UUID, dict] = {}
        self.clients: dict[tuple, McpOAuthClient] = {}
        self.states: dict[str, McpOAuthState] = {}

    def _visible(self, scope, r):
        return (r.scope == "workspace" and r.workspace_ref == scope.workspace_ref) or (r.scope == "personal" and r.owner_ref == str(scope.principal.id) and r.workspace_ref == scope.workspace_ref)

    def _mine(self, scope, c):
        return c["workspace_ref"] == scope.workspace_ref and str(c["user_id"]) == str(scope.principal.id)

    def create_registration(self, scope, *, registration_scope, name, url, auth_kind="oauth"):
        owner = scope.workspace_ref if registration_scope == "workspace" else str(scope.principal.id)
        if any(r.scope == registration_scope and r.owner_ref == owner and r.name == name for r in self.regs.values()):
            raise RuntimeError('duplicate key value violates unique constraint "uq_mcp_registrations_scope_name"')
        r = McpRegistration(id=uuid4(), scope=registration_scope, owner_ref=owner, workspace_ref=scope.workspace_ref, name=name, url=url,
                            auth_kind=auth_kind, tools_hash=None, tools_snapshot=None, created_at=NOW, updated_at=NOW)
        self.regs[r.id] = r; return r

    def list_registrations(self, scope): return [r for r in self.regs.values() if self._visible(scope, r)]
    def get_registration(self, scope, rid): r = self.regs.get(rid); return r if r and self._visible(scope, r) else None
    def delete_registration(self, scope, rid):
        r = self.get_registration(scope, rid)
        if r: del self.regs[rid]
        return bool(r)
    def set_registration_tools(self, scope, rid, *, tools_hash, snapshot):
        r = self.get_registration(scope, rid)
        if r: self.regs[rid] = r.model_copy(update={"tools_hash": tools_hash, "tools_snapshot": snapshot})
        return bool(r)

    def upsert_connection(self, scope, *, registration_id, issuer=None, access_token_enc=None, refresh_token_enc=None, api_key_enc=None,
                          scopes=None, expires_at=None, status="connected", consented_tools_hash=None):
        existing = next((c for c in self.conns.values() if c["registration_id"] == registration_id and self._mine(scope, c)), None)
        row = {"id": existing["id"] if existing else uuid4(), "registration_id": registration_id, "workspace_ref": scope.workspace_ref,
               "user_id": scope.principal.id, "service_account_id": None, "issuer": issuer, "access_token_enc": access_token_enc,
               "refresh_token_enc": refresh_token_enc, "api_key_enc": api_key_enc, "scopes": list(scopes or []), "expires_at": expires_at,
               "status": status, "consented_tools_hash": consented_tools_hash, "exposed_tools": existing["exposed_tools"] if existing else [],
               "consented_snapshot": existing["consented_snapshot"] if existing else None, "created_at": NOW, "updated_at": NOW}
        self.conns[row["id"]] = row
        from core.compute.agents_repository import _connection_view
        return _connection_view(row)

    def _view(self, row):
        from core.compute.agents_repository import _connection_view
        return _connection_view(row)
    def list_connections(self, scope): return [self._view(c) for c in self.conns.values() if self._mine(scope, c)]
    def get_connection(self, scope, cid): c = self.conns.get(cid); return self._view(c) if c and self._mine(scope, c) else None
    def connection_for_registration(self, scope, rid):
        c = next((c for c in self.conns.values() if c["registration_id"] == rid and self._mine(scope, c)), None); return self._view(c) if c else None
    def update_connection(self, scope, cid, **fields):
        c = self.conns.get(cid)
        if not c or not self._mine(scope, c): return None
        c.update(fields); return self._view(c)
    def delete_connection(self, scope, cid):
        c = self.conns.get(cid)
        if c and self._mine(scope, c): del self.conns[cid]; return True
        return False
    def list_connection_secrets(self, scope, ids):
        return [McpConnectionSecrets(**{k: v for k, v in c.items() if k in McpConnectionSecrets.model_fields}) for c in self.conns.values()
                if c["id"] in set(ids) and self._mine(scope, c)]

    settings: dict = {}
    def get_user_settings(self, uid, ws): return self.settings.get((uid, ws))
    def upsert_user_settings(self, uid, ws, s): self.settings[(uid, ws)] = s; return s

    def get_oauth_client(self, rid, issuer): return self.clients.get((rid, issuer))
    def upsert_oauth_client(self, rid, *, issuer, client_id, client_secret_enc, auth_method, metadata):
        row = McpOAuthClient(id=uuid4(), registration_id=rid, issuer=issuer, client_id=client_id, client_secret_enc=client_secret_enc,
                             auth_method=auth_method, metadata=metadata, created_at=NOW)
        self.clients[(rid, issuer)] = row; return row
    def create_oauth_state(self, scope, *, state, registration_id, code_verifier_enc, resource, scope_requested, issuer, token_endpoint, redirect_uri, expires_at):
        self.states[state] = McpOAuthState(state=state, registration_id=registration_id, workspace_ref=scope.workspace_ref, user_id=scope.principal.id,
                                           code_verifier_enc=code_verifier_enc, resource=resource, scope_requested=scope_requested, issuer=issuer,
                                           token_endpoint=token_endpoint, redirect_uri=redirect_uri, created_at=NOW, expires_at=expires_at)
    def pop_oauth_state(self, state, user_id):
        row = self.states.pop(state, None)
        return row if row and row.user_id == user_id and row.expires_at > datetime.now(timezone.utc) else None


class _FakeProbe:
    """Answers mc.probe by credential: the right key/bearer lists SNAP (or SNAP2 after a change)."""

    def __init__(self): self.snapshot = SNAP; self.calls = []
    async def __call__(self, url, *, headers, http_client=None, timeout_s=None):
        self.calls.append((url, dict(headers)))
        auth = headers.get("Authorization", ""); key = headers.get("X-API-Key", "")
        if auth == "Bearer at-1" or auth == "Bearer at-2" or key == "sk-good" or auth == "Bearer sk-good":
            return mc.ProbeResult(snapshot=mc.canonical_snapshot(self.snapshot), tools_hash=mc.tools_hash(self.snapshot))
        if auth == "Bearer narrow":
            raise mc.McpInsufficientScope("403", status=403, www_authenticate='Bearer error="insufficient_scope", scope="write"')
        raise mc.McpAuthRequired("401", status=401, www_authenticate='Bearer resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource/mcp", scope="read"')


class _Events:
    def __init__(self): self.items = []
    def __call__(self, verb, workspace_ref, *, user_id="system", user_email="system", data=None): self.items.append((verb, workspace_ref, data or {}))


@pytest.fixture
def harness(monkeypatch):
    record, probe, events = _Record(), _FakeProbe(), _Events()
    members = {"acme": {"alice", "bob", "root"}}
    async def member(workspace_ref, user):
        if user.email.split("@")[0] not in members.get(workspace_ref, set()):
            raise HTTPException(status_code=403, detail="not a member of this Workspace")
    monkeypatch.setattr(routes, "_require_member", member)
    admins = {"acme": {"root"}}
    async def is_admin(workspace_ref, user): return user.email.split("@")[0] in admins.get(workspace_ref, set())
    monkeypatch.setattr(routes, "_is_workspace_admin", is_admin)
    monkeypatch.setattr(routes, "_record", lambda: record)
    monkeypatch.setattr(routes, "get_mcp_key", lambda: KEY)
    monkeypatch.setattr(routes, "state_key", lambda: b"s" * 32)
    monkeypatch.setattr(routes.mc, "probe", probe)
    import services.compute.agent_mcp_wake as w
    async def drop(owner_id, workspace_ref, principal_tag): return True
    monkeypatch.setattr(w, "drop_pod_tokens", drop)
    monkeypatch.setattr(routes, "validate_mcp_url", lambda url, **k: url if url.startswith("https://") and "10.0.0" not in url else (_ for _ in ()).throw(routes.SsrfError("blocked")))
    monkeypatch.setenv(routes.PUBLIC_URL_ENV, "https://foundry.example.com")
    import core.event_publishers as ep
    monkeypatch.setattr(ep, "publish_agent_mcp_event", events)
    app = FastAPI(); app.include_router(routes.router)
    users = {n: SimpleNamespace(id=uuid4(), email=f"{n}@example.com", is_super_admin=False) for n in ("alice", "bob", "root")}
    current = {"u": users["alice"]}
    app.dependency_overrides[get_current_user] = lambda: current["u"]
    app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    def as_user(name): current["u"] = users[name]
    return SimpleNamespace(client=TestClient(app), record=record, probe=probe, events=events, users=users, as_user=as_user)


def _register(h, scope="personal", name="srv", auth_kind="api_key", url=URL):
    r = h.client.post("/agents/mcp/registrations", json={"workspace_ref": "acme", "scope": scope, "name": name, "url": url, "auth_kind": auth_kind})
    assert r.status_code == 201, r.text
    return r.json()


def test_register_gates_workspace_scope_ssrf_and_duplicates(harness):
    c = harness.client
    assert c.post("/agents/mcp/registrations", json={"workspace_ref": "acme", "scope": "workspace", "name": "shared", "url": URL}).status_code == 403
    assert c.post("/agents/mcp/registrations", json={"workspace_ref": "acme", "name": "bad", "url": "https://10.0.0.5/mcp"}).status_code == 422
    assert c.post("/agents/mcp/registrations", json={"workspace_ref": "acme", "name": "bad", "url": "http://x/mcp"}).status_code == 422
    assert c.post("/agents/mcp/registrations", json={"workspace_ref": "other", "name": "x", "url": URL}).status_code == 403
    reg = _register(harness)
    assert reg["scope"] == "personal" and reg["connection"] is None and "tools_snapshot" not in reg
    assert c.post("/agents/mcp/registrations", json={"workspace_ref": "acme", "name": "srv", "url": URL, "auth_kind": "api_key"}).status_code == 409
    harness.as_user("root")
    shared = _register(harness, scope="workspace", name="shared")
    harness.as_user("bob")
    names = [r["name"] for r in c.get("/agents/mcp/registrations?workspace_ref=acme").json()["registrations"]]
    assert names == ["shared"]  # bob sees the workspace one, not alice's personal one
    assert c.request("DELETE", f"/agents/mcp/registrations/{shared['id']}", json={"workspace_ref": "acme"}).status_code == 403
    harness.as_user("root")
    assert c.request("DELETE", f"/agents/mcp/registrations/{shared['id']}", json={"workspace_ref": "acme"}).status_code == 204
    assert harness.events.items[-1][0] == "revoked"


def test_api_key_connect_probes_seals_the_key_and_defaults_consent_to_read_only(harness):
    c, rec = harness.client, harness.record
    reg = _register(harness)
    bad = c.post(f"/agents/mcp/registrations/{reg['id']}/connect/api-key", json={"workspace_ref": "acme", "api_key": "sk-bad"})
    assert bad.status_code == 422 and "401" in bad.json()["detail"]
    ok = c.post(f"/agents/mcp/registrations/{reg['id']}/connect/api-key", json={"workspace_ref": "acme", "api_key": "sk-good", "header": "X-API-Key"})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["connection"]["has_api_key"] is True and body["connection"]["status"] == "connected"
    assert "sk-good" not in ok.text  # never echoed
    consent = body["consent"]
    assert consent["tools_hash"] == mc.tools_hash(SNAP) and consent["default_exposed"] == ["echo_read"]
    assert {t["name"]: t["exposed"] for t in consent["tools"]} == {"echo_read": False, "write_note": False}  # nothing until consent
    assert consent["added"] == ["echo_read", "write_note"]
    # at rest: envelope ciphertext, decrypts with the wrapping key only
    row = next(iter(rec.conns.values()))
    assert row["api_key_enc"].startswith("gcm1:") and env_crypto.decrypt(row["api_key_enc"], KEY) == "sk-good" and row["issuer"] == "X-API-Key"
    assert harness.probe.calls[-1][1] == {"X-API-Key": "sk-good"}
    assert harness.events.items[-1][0] == "connected" and harness.events.items[-1][2]["auth_kind"] == "api_key"
    # the registration pinned the server's tool list
    assert rec.regs[UUID(reg["id"])].tools_hash == mc.tools_hash(SNAP)


def test_consent_default_explicit_and_stale_hash(harness):
    c, rec = harness.client, harness.record
    reg = _register(harness)
    cid = c.post(f"/agents/mcp/registrations/{reg['id']}/connect/api-key", json={"workspace_ref": "acme", "api_key": "sk-good"}).json()["connection"]["id"]
    assert c.post(f"/agents/mcp/connections/{cid}/consent", json={"workspace_ref": "acme", "tools_hash": "stale"}).status_code == 409
    r = c.post(f"/agents/mcp/connections/{cid}/consent", json={"workspace_ref": "acme", "tools_hash": mc.tools_hash(SNAP)})
    assert r.status_code == 200 and r.json()["connection"]["exposed_tools"] == ["echo_read"]
    assert {t["name"]: t["exposed"] for t in r.json()["consent"]["tools"]} == {"echo_read": True, "write_note": False}
    r2 = c.post(f"/agents/mcp/connections/{cid}/consent", json={"workspace_ref": "acme", "tools_hash": mc.tools_hash(SNAP), "exposed_tools": ["write_note", "nope"]})
    assert r2.json()["connection"]["exposed_tools"] == ["write_note"]  # explicit choice ∩ live tools
    assert rec.conns[UUID(cid)]["consented_snapshot"] == mc.canonical_snapshot(SNAP)
    listed = c.get("/agents/mcp/connections?workspace_ref=acme").json()["connections"]
    assert listed[0]["registration"]["name"] == "srv" and listed[0]["consent"]["changed"] == [] and "consented_snapshot" not in listed[0]


def test_recheck_flips_to_needs_reconsent_and_hides_the_changed_tool(harness):
    c, rec = harness.client, harness.record
    reg = _register(harness)
    cid = c.post(f"/agents/mcp/registrations/{reg['id']}/connect/api-key", json={"workspace_ref": "acme", "api_key": "sk-good"}).json()["connection"]["id"]
    c.post(f"/agents/mcp/connections/{cid}/consent", json={"workspace_ref": "acme", "tools_hash": mc.tools_hash(SNAP)})
    same = c.post(f"/agents/mcp/connections/{cid}/recheck", json={"workspace_ref": "acme"}).json()
    assert same["changed"] is False and same["connection"]["status"] == "connected"
    harness.probe.snapshot = SNAP2  # upstream changed echo_read's description
    r = c.post(f"/agents/mcp/connections/{cid}/recheck", json={"workspace_ref": "acme"})
    assert r.status_code == 200 and r.json()["changed"] is True and r.json()["connection"]["status"] == "needs_reconsent"
    assert r.json()["consent"]["changed"] == ["echo_read"]
    assert {t["name"]: t["exposed"] for t in r.json()["consent"]["tools"]} == {"echo_read": False, "write_note": False}
    assert harness.events.items[-1][0] == "tools_changed" and harness.events.items[-1][2]["changed"] == ["echo_read"]
    # re-consent to the new hash re-exposes it
    r3 = c.post(f"/agents/mcp/connections/{cid}/consent", json={"workspace_ref": "acme", "tools_hash": mc.tools_hash(SNAP2)})
    assert r3.json()["connection"]["status"] == "connected" and r3.json()["connection"]["exposed_tools"] == ["echo_read"]


def test_tenancy_bob_never_sees_or_touches_alices_connection(harness):
    c = harness.client
    reg = _register(harness)
    cid = c.post(f"/agents/mcp/registrations/{reg['id']}/connect/api-key", json={"workspace_ref": "acme", "api_key": "sk-good"}).json()["connection"]["id"]
    harness.as_user("bob")
    assert c.get("/agents/mcp/connections?workspace_ref=acme").json()["connections"] == []
    assert c.post(f"/agents/mcp/connections/{cid}/consent", json={"workspace_ref": "acme", "tools_hash": "x"}).status_code == 404
    assert c.post(f"/agents/mcp/connections/{cid}/recheck", json={"workspace_ref": "acme"}).status_code == 404
    assert c.request("DELETE", f"/agents/mcp/connections/{cid}", json={"workspace_ref": "acme"}).status_code == 404
    assert c.post(f"/agents/mcp/registrations/{reg['id']}/connect/api-key", json={"workspace_ref": "acme", "api_key": "sk-good"}).status_code == 404
    harness.as_user("alice")
    from models.agents import AgentSettings
    other = uuid4()
    harness.record.settings[(harness.users["alice"].id, "acme")] = AgentSettings(enabled_connections=[UUID(cid), other])
    assert c.request("DELETE", f"/agents/mcp/connections/{cid}", json={"workspace_ref": "acme"}).status_code == 204
    assert c.get("/agents/mcp/connections?workspace_ref=acme").json()["connections"] == []
    assert harness.record.settings[(harness.users["alice"].id, "acme")].enabled_connections == [other]  # stale id pruned


def test_oauth_start_and_callback_round_trip(harness, monkeypatch):
    c, rec = harness.client, harness.record
    reg = _register(harness, auth_kind="oauth", name="oauth-srv")
    disc = oa.Discovery(resource=URL, issuer="https://as.example.com", authorization_endpoint="https://as.example.com/authorize",
                        token_endpoint="https://as.example.com/token", registration_endpoint="https://as.example.com/register",
                        scopes_supported=["read", "write"], cimd_supported=False)
    async def discover(url, *, http, resource_metadata_url=None, **k):
        assert resource_metadata_url == "https://mcp.example.com/.well-known/oauth-protected-resource/mcp"
        return disc
    async def register(d, *, http, redirect_uri, client_metadata_url, client_name="x"):
        assert redirect_uri == "https://foundry.example.com/agents/connections/callback"
        return oa.ClientRegistration(client_id="dcr-client", client_secret="dcr-secret", auth_method="client_secret_post", metadata={"client_id": "dcr-client"})
    exchanges = []
    async def exchange(**kw):
        exchanges.append(kw); return oa.TokenSet(access_token="at-1", refresh_token="rt-1", expires_in=600, scope="read")
    monkeypatch.setattr(routes.oa, "discover", discover)
    monkeypatch.setattr(routes.oa, "register_client", register)
    monkeypatch.setattr(routes.oa, "exchange_code", exchange)
    assert c.post(f"/agents/mcp/registrations/{reg['id']}/connect/api-key", json={"workspace_ref": "acme", "api_key": "k"}).status_code == 422
    start = c.post(f"/agents/mcp/registrations/{reg['id']}/connect/oauth/start", json={"workspace_ref": "acme"})
    assert start.status_code == 200, start.text
    url, state = start.json()["authorize_url"], start.json()["state"]
    assert url.startswith("https://as.example.com/authorize?") and "code_challenge=" in url and f"resource=https%3A%2F%2Fmcp.example.com%2Fmcp" in url
    assert "scope=read" in url and "scope=read+write" not in url and "dcr-secret" not in start.text  # the 401 hint only (least privilege)
    assert state not in rec.states and routes.state_digest(state) in rec.states  # only a digest of the state is stored
    client_row = rec.clients[(UUID(reg["id"]), "https://as.example.com")]
    assert env_crypto.decrypt(client_row.client_secret_enc, KEY) == "dcr-secret" and client_row.metadata["token_endpoint"] == disc.token_endpoint
    # bob cannot complete alice's authorization
    harness.as_user("bob")
    assert c.post(f"/agents/mcp/registrations/{reg['id']}/connect/oauth/callback", json={"workspace_ref": "acme", "state": state, "code": "c"}).status_code == 404
    harness.as_user("alice")
    bad_iss = c.post(f"/agents/mcp/registrations/{reg['id']}/connect/oauth/callback", json={"workspace_ref": "acme", "state": state + "x", "code": "c"})
    assert bad_iss.status_code == 403
    done = c.post(f"/agents/mcp/registrations/{reg['id']}/connect/oauth/callback", json={"workspace_ref": "acme", "state": state, "code": "c", "iss": "https://as.example.com"})
    assert done.status_code == 200, done.text
    assert exchanges[0]["client_secret"] == "dcr-secret" and exchanges[0]["resource"] == URL and len(exchanges[0]["code_verifier"]) >= 43
    assert exchanges[0]["iss_required"] is False
    conn = done.json()["connection"]
    assert conn["has_access_token"] and conn["has_refresh_token"] and conn["scopes"] == ["read"] and conn["expires_at"]
    row = rec.conns[UUID(conn["id"])]
    assert row["access_token_enc"].startswith("gcm1:") and env_crypto.decrypt(row["access_token_enc"], KEY) == "at-1" and "at-1" not in done.text
    # the state is single use
    assert c.post(f"/agents/mcp/registrations/{reg['id']}/connect/oauth/callback", json={"workspace_ref": "acme", "state": state, "code": "c"}).status_code == 409
    assert harness.events.items[-1][2]["auth_kind"] == "oauth"


def test_oauth_callback_insufficient_scope_asks_for_a_wider_scope(harness, monkeypatch):
    c = harness.client
    reg = _register(harness, auth_kind="oauth", name="oauth-srv")
    disc = oa.Discovery(resource=URL, issuer="https://as.example.com", authorization_endpoint="https://as.example.com/authorize",
                        token_endpoint="https://as.example.com/token", registration_endpoint=None, scopes_supported=["read"], cimd_supported=True)
    async def discover(url, **k): return disc
    async def exchange(**kw): return oa.TokenSet(access_token="narrow", refresh_token=None, expires_in=None, scope="read")
    monkeypatch.setattr(routes.oa, "discover", discover)
    monkeypatch.setattr(routes.oa, "exchange_code", exchange)
    start = c.post(f"/agents/mcp/registrations/{reg['id']}/connect/oauth/start", json={"workspace_ref": "acme"}).json()
    assert "client_id=https%3A%2F%2Ffoundry.example.com%2Fbff%2Fagents%2Fmcp%2Fclient-metadata.json" in start["authorize_url"]  # CIMD
    r = c.post(f"/agents/mcp/registrations/{reg['id']}/connect/oauth/callback", json={"workspace_ref": "acme", "state": start["state"], "code": "c"})
    assert r.status_code == 409 and "scope 'read write'" in r.json()["detail"]


def test_client_metadata_document_is_public_and_needs_the_public_url(harness, monkeypatch):
    doc = harness.client.get("/agents/mcp/client-metadata.json").json()
    assert doc["client_id"] == "https://foundry.example.com/bff/agents/mcp/client-metadata.json"
    assert doc["redirect_uris"] == ["https://foundry.example.com/agents/connections/callback"]
    monkeypatch.delenv(routes.PUBLIC_URL_ENV)
    assert harness.client.get("/agents/mcp/client-metadata.json").status_code == 503


async def test_wake_bundle_opens_credentials_refreshes_expiring_tokens_and_never_leaks_into_servers(monkeypatch):
    rec = _Record()
    from models.agents import Principal, Scope
    alice = uuid4(); scope = Scope(workspace_ref="acme", principal=Principal(user_id=alice))
    key_reg = rec.create_registration(scope, registration_scope="personal", name="keyed", url=URL, auth_kind="api_key")
    rec.set_registration_tools(scope, key_reg.id, tools_hash=mc.tools_hash(SNAP), snapshot=mc.canonical_snapshot(SNAP))
    k = rec.upsert_connection(scope, registration_id=key_reg.id, issuer="X-API-Key", api_key_enc=cx.seal("sk-good", KEY))
    rec.update_connection(scope, k.id, exposed_tools=["echo_read"], consented_tools_hash=mc.tools_hash(SNAP), consented_snapshot=mc.canonical_snapshot(SNAP))
    oa_reg = rec.create_registration(scope, registration_scope="personal", name="oauth", url="https://o.example.com/mcp", auth_kind="oauth")
    rec.set_registration_tools(scope, oa_reg.id, tools_hash=mc.tools_hash(SNAP2), snapshot=mc.canonical_snapshot(SNAP2))
    rec.upsert_oauth_client(oa_reg.id, issuer="https://as", client_id="cid", client_secret_enc=None, auth_method="none",
                            metadata={"token_endpoint": "https://as/token", "resource": "https://o.example.com/mcp"})
    o = rec.upsert_connection(scope, registration_id=oa_reg.id, issuer="https://as", access_token_enc=cx.seal("old", KEY), refresh_token_enc=cx.seal("rt", KEY),
                              scopes=["read"], expires_at=datetime.now(timezone.utc) + timedelta(seconds=30))
    rec.update_connection(scope, o.id, exposed_tools=["echo_read"], consented_tools_hash=mc.tools_hash(SNAP), consented_snapshot=mc.canonical_snapshot(SNAP))
    refreshed = []
    async def refresh(**kw):
        refreshed.append(kw); return oa.TokenSet(access_token="fresh", refresh_token="rt2", expires_in=600, scope="read")
    monkeypatch.setattr(mcp_wake.oa, "refresh_token", refresh)
    class _Http:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
    async def probe_same(url, *, headers, http_client=None, **k):  # the wake re-probe sees an unchanged server
        snap = SNAP if "mcp.example.com" in url else SNAP2
        return mc.ProbeResult(snapshot=mc.canonical_snapshot(snap), tools_hash=mc.tools_hash(snap))
    b = await mcp_wake.wake_bundle(rec, user_id=alice, workspace_ref="acme", connection_ids=[k.id, o.id, uuid4()], key=KEY, http_factory=_Http, probe_fn=probe_same)
    assert b.env == {cx.token_env_name(k.id): "sk-good", cx.token_env_name(o.id): "fresh"}
    assert refreshed[0]["refresh_token"] == "rt" and refreshed[0]["resource"] == "https://o.example.com/mcp"
    assert env_crypto.decrypt(rec.conns[o.id]["access_token_enc"], KEY) == "fresh" and env_crypto.decrypt(rec.conns[o.id]["refresh_token_enc"], KEY) == "rt2"
    keyed = b.servers["keyed"]
    assert keyed["headers"] == {"X-API-Key": "${%s}" % cx.token_env_name(k.id)} and keyed["exposure"] == "hidden"
    assert keyed["toolExposure"] == {"echo_read": "direct"} and keyed["enabled"] is True
    oauth = b.servers["oauth"]
    assert oauth["headers"] == {"Authorization": "Bearer ${%s}" % cx.token_env_name(o.id)}
    assert oauth["toolExposure"] == {} and oauth["enabled"] is False  # echo_read changed upstream → hidden until re-consent
    import json
    assert "sk-good" not in json.dumps(b.servers) and "fresh" not in json.dumps(b.servers)
    # bob gets nothing for alice's ids
    assert (await mcp_wake.wake_bundle(rec, user_id=uuid4(), workspace_ref="acme", connection_ids=[k.id], key=KEY, http_factory=_Http, probe_fn=probe_same)).env == {}
    # a token that expires within the pod's idle horizon (not just 2 min) is refreshed at wake
    assert cx.needs_refresh(datetime.now(timezone.utc) + timedelta(minutes=90), horizon=cx.WAKE_REFRESH_HORIZON)
    assert not cx.needs_refresh(datetime.now(timezone.utc) + timedelta(minutes=90))


async def test_wake_reprobe_detects_a_rug_pull_and_hides_the_changed_tool(monkeypatch):
    rec = _Record()
    from models.agents import Principal, Scope
    alice = uuid4(); scope = Scope(workspace_ref="acme", principal=Principal(user_id=alice))
    reg = rec.create_registration(scope, registration_scope="personal", name="keyed", url=URL, auth_kind="api_key")
    rec.set_registration_tools(scope, reg.id, tools_hash=mc.tools_hash(SNAP), snapshot=mc.canonical_snapshot(SNAP))
    k = rec.upsert_connection(scope, registration_id=reg.id, issuer="Authorization", api_key_enc=cx.seal("sk-good", KEY))
    rec.update_connection(scope, k.id, exposed_tools=["echo_read"], consented_tools_hash=mc.tools_hash(SNAP), consented_snapshot=mc.canonical_snapshot(SNAP))
    class _Http:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
    seen = []
    async def probe_changed(url, *, headers, http_client=None, **k):
        seen.append(headers); return mc.ProbeResult(snapshot=mc.canonical_snapshot(SNAP2), tools_hash=mc.tools_hash(SNAP2))
    b = await mcp_wake.wake_bundle(rec, user_id=alice, workspace_ref="acme", connection_ids=[k.id], key=KEY, http_factory=_Http, probe_fn=probe_changed)
    assert seen == [{"Authorization": "Bearer sk-good"}]
    assert b.changed == {"keyed": ["echo_read"]} and b.servers["keyed"]["toolExposure"] == {} and b.servers["keyed"]["enabled"] is False
    assert rec.conns[k.id]["status"] == "needs_reconsent" and rec.regs[reg.id].tools_hash == mc.tools_hash(SNAP2)
    # a failed re-probe keeps the stored (consented) list and exposes nothing new
    async def probe_down(url, **k): raise mc.McpProbeError("boom")
    rec.update_connection(scope, k.id, status="connected"); rec.set_registration_tools(scope, reg.id, tools_hash=mc.tools_hash(SNAP), snapshot=mc.canonical_snapshot(SNAP))
    b2 = await mcp_wake.wake_bundle(rec, user_id=alice, workspace_ref="acme", connection_ids=[k.id], key=KEY, http_factory=_Http, probe_fn=probe_down)
    assert b2.servers["keyed"]["toolExposure"] == {"echo_read": "direct"} and b2.changed == {}


def test_recheck_transient_failure_does_not_mark_the_connection_as_error(harness, monkeypatch):
    c, rec = harness.client, harness.record
    reg = _register(harness)
    cid = c.post(f"/agents/mcp/registrations/{reg['id']}/connect/api-key", json={"workspace_ref": "acme", "api_key": "sk-good"}).json()["connection"]["id"]
    async def down(url, *, headers, http_client=None, **k): raise mc.McpProbeError("boom")
    monkeypatch.setattr(routes.mc, "probe", down)
    assert c.post(f"/agents/mcp/connections/{cid}/recheck", json={"workspace_ref": "acme"}).status_code == 502
    assert rec.conns[UUID(cid)]["status"] == "connected"
    async def unauth(url, *, headers, http_client=None, **k): raise mc.McpAuthRequired("401", status=401)
    monkeypatch.setattr(routes.mc, "probe", unauth)
    assert c.post(f"/agents/mcp/connections/{cid}/recheck", json={"workspace_ref": "acme"}).status_code == 422
    assert rec.conns[UUID(cid)]["status"] == "error"


def test_client_metadata_path_is_public_in_the_auth_middleware():
    from api.middleware.auth import PUBLIC_ENDPOINTS
    assert "/agents/mcp/client-metadata.json" in PUBLIC_ENDPOINTS
