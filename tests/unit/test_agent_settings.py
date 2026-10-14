"""Agent settings (cd20ee52): resolver with provenance, per-level routes, platform defaults."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from core.compute import agent_settings as st
from models.agents import AgentSettings, ApprovalMode
from services.compute import agent_settings_routes as routes


def test_platform_defaults_from_env_and_validation():
    d = st.PlatformDefaults.from_env({})
    assert d.default_model == "catalyst/code" and d.approval_mode == ApprovalMode.ASK_ON_WRITE
    d2 = st.PlatformDefaults.from_env({"AGENTS_DEFAULT_MODEL": "catalyst/fast", "AGENTS_DEFAULT_APPROVAL_MODE": "ask-all"})
    assert d2.default_model == "catalyst/fast" and d2.approval_mode == ApprovalMode.ASK_ALL
    with pytest.raises(st.SettingsError):
        st.PlatformDefaults.from_env({"AGENTS_DEFAULT_APPROVAL_MODE": "bypass"})


def test_resolve_effective_finest_wins_per_field():
    platform = st.PlatformDefaults.from_env({}).as_settings()
    workspace = AgentSettings(default_model="catalyst/reasoning", approval_mode=ApprovalMode.ASK_ALL)
    user_global = AgentSettings(default_model="catalyst/fast", ui_prefs={"theme": "dark"})
    user_ws = AgentSettings(approval_mode=ApprovalMode.AUTO)
    eff = st.resolve_effective(platform, workspace, user_global, user_ws)
    assert (eff["default_model"].value, eff["default_model"].source) == ("catalyst/fast", "user_global")
    assert (eff["approval_mode"].value, eff["approval_mode"].source) == (ApprovalMode.AUTO, "user_workspace")
    assert (eff["ui_prefs"].value, eff["ui_prefs"].source) == ({"theme": "dark"}, "user_global")
    assert (eff["enabled_skills"].value, eff["enabled_skills"].source) == ([], "platform")
    assert eff["default_agent_id"].source == "platform" and eff["default_agent_id"].value is None
    # a user-workspace value shadows user-global AND workspace defaults for that field
    eff2 = st.resolve_effective(platform, workspace, user_global, AgentSettings(default_model="catalyst/code"))
    assert (eff2["default_model"].value, eff2["default_model"].source) == ("catalyst/code", "user_workspace")
    view = st.effective_view(eff)
    assert view["approval_mode"] == {"value": "auto", "source": "user_workspace"}
    assert st.effective_as_settings(eff).default_model == "catalyst/fast"


class _Record:
    def __init__(self):
        self.ws, self.user, self.defs = {}, {}, {}

    def get_workspace_defaults(self, ref): return self.ws.get(ref)
    def upsert_workspace_defaults(self, ref, s, *, set_by): self.ws[ref] = s; return s
    def get_user_settings(self, uid, ref): return self.user.get((uid, ref))
    def upsert_user_settings(self, uid, ref, s): self.user[(uid, ref)] = s; return s
    def get_definition(self, scope, did): return self.defs.get(did)
    def list_connections(self, scope): return list(getattr(self, 'conns', []))


@pytest.fixture
def harness(monkeypatch):
    record = _Record()
    monkeypatch.setattr(routes, "_record", lambda: record)

    async def aliases(bearer): return ["catalyst/code", "catalyst/fast"]
    monkeypatch.setattr(routes, "_catalog", lambda: SimpleNamespace(aliases=aliases))
    admins = {"acme": {"alice@example.com"}}

    async def is_admin(ws, user): return getattr(user, "is_super_admin", False) or user.email in admins.get(ws, set())
    monkeypatch.setattr(routes, "_is_workspace_admin", is_admin)
    members = {"acme": {"alice@example.com", "bob@example.com"}}

    async def require_member(ws, user):
        from fastapi import HTTPException
        if user.email not in members.get(ws, set()):
            raise HTTPException(status_code=403, detail="not a member of this Workspace")
    monkeypatch.setattr(routes, "_require_member", require_member)
    monkeypatch.setattr(routes, "_platform", st.PlatformDefaults.from_env({}))
    app = FastAPI(); app.include_router(routes.router)
    alice = SimpleNamespace(id=uuid4(), email="alice@example.com", is_super_admin=False)
    bob = SimpleNamespace(id=uuid4(), email="bob@example.com", is_super_admin=False)
    app.dependency_overrides[get_current_user] = lambda: alice
    app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    return SimpleNamespace(client=TestClient(app), record=record, app=app, alice=alice, bob=bob)


def test_effective_shows_provenance_for_every_field(harness):
    c = harness.client
    eff = c.get("/agents/settings/effective", params={"workspace_ref": "acme"}).json()
    assert set(eff["fields"]) == set(st.FIELDS) and all(f["source"] == "platform" for f in eff["fields"].values())
    assert eff["fields"]["default_model"] == {"value": "catalyst/code", "source": "platform"}
    assert eff["precedence"] == ["user_workspace", "user_global", "workspace", "platform"]


def test_workspace_default_overridden_by_user_workspace_which_shadows_user_global(harness):
    c = harness.client
    # admin sets the workspace default
    r = c.put("/agents/settings/workspace/acme", json={"default_model": "catalyst/fast", "approval_mode": "ask-all"})
    assert r.status_code == 200 and r.json()["level"] == "workspace"
    eff = c.get("/agents/settings/effective", params={"workspace_ref": "acme"}).json()["fields"]
    assert eff["default_model"] == {"value": "catalyst/fast", "source": "workspace"}
    # user-global
    assert c.put("/agents/settings/user", json={"default_model": "catalyst/code"}).json()["level"] == "user_global"
    eff = c.get("/agents/settings/effective", params={"workspace_ref": "acme"}).json()["fields"]
    assert eff["default_model"] == {"value": "catalyst/code", "source": "user_global"}
    # user-workspace shadows both
    assert c.put("/agents/settings/user", params={"workspace_ref": "acme"}, json={"default_model": "catalyst/fast"}).json()["level"] == "user_workspace"
    eff = c.get("/agents/settings/effective", params={"workspace_ref": "acme"}).json()["fields"]
    assert eff["default_model"] == {"value": "catalyst/fast", "source": "user_workspace"}
    assert eff["approval_mode"] == {"value": "ask-all", "source": "workspace"}  # untouched field falls through
    # clearing the user-workspace value (explicit null) reveals user-global again
    assert c.put("/agents/settings/user", params={"workspace_ref": "acme"}, json={"default_model": None}).status_code == 200
    eff = c.get("/agents/settings/effective", params={"workspace_ref": "acme"}).json()["fields"]
    assert eff["default_model"]["source"] == "user_global"
    # other workspace: not a member → no read
    assert c.get("/agents/settings/effective", params={"workspace_ref": "beta"}).status_code == 403
    assert c.get("/agents/settings/workspace/beta").status_code == 403
    assert c.put("/agents/settings/user", params={"workspace_ref": "beta"}, json={"default_model": "catalyst/fast"}).status_code == 403


def test_workspace_defaults_need_admin_and_values_are_validated(harness):
    c = harness.client
    harness.app.dependency_overrides[get_current_user] = lambda: harness.bob
    assert c.put("/agents/settings/workspace/acme", json={"default_model": "catalyst/fast"}).status_code == 403
    assert c.get("/agents/settings/workspace/acme").status_code == 200  # readable
    harness.app.dependency_overrides[get_current_user] = lambda: harness.alice
    r = c.put("/agents/settings/user", json={"default_model": "catalyst/nope"})
    assert r.status_code == 422 and "catalyst/code, catalyst/fast" in r.json()["detail"]
    assert c.put("/agents/settings/user", json={"approval_mode": "bypass"}).status_code == 422
    assert c.put("/agents/settings/user", json={"bogus": 1}).status_code == 422
    assert c.put("/agents/settings/user", params={"workspace_ref": "acme"}, json={"default_agent_id": str(uuid4())}).status_code == 422
    assert c.get("/agents/settings/effective", params={"workspace_ref": "Bad Ref!"}).status_code == 422
    assert c.put("/agents/settings/user", json={"ui_prefs": {"blob": "x" * 20000}}).status_code == 422
    assert c.put("/agents/settings/user", json={"default_agent_id": str(uuid4())}).status_code == 422  # needs workspace_ref


def test_enabled_connections_must_be_the_callers_in_that_workspace(harness):
    from types import SimpleNamespace as NS
    c = harness.client
    mine, other = uuid4(), uuid4()
    harness.record.conns = [NS(id=mine)]
    assert c.put("/agents/settings/user", json={"enabled_connections": [str(mine)]}).status_code == 422  # needs workspace_ref
    assert c.put("/agents/settings/user?workspace_ref=acme", json={"enabled_connections": [str(other)]}).status_code == 422
    r = c.put("/agents/settings/user?workspace_ref=acme", json={"enabled_connections": [str(mine)]})
    assert r.status_code == 200 and r.json()["settings"]["enabled_connections"] == [str(mine)]
    assert c.put("/agents/settings/user?workspace_ref=acme", json={"enabled_connections": []}).status_code == 200


def test_disabled_skills_is_a_settings_field_with_platform_default_empty():
    from core.compute import agent_settings as st
    from models.agents import AgentSettings
    eff = st.resolve_effective(st.PlatformDefaults.from_env({}).as_settings(), None, None, AgentSettings(disabled_skills=[]))
    assert "disabled_skills" in st.FIELDS and eff["disabled_skills"].source == "user_workspace"
    eff = st.resolve_effective(st.PlatformDefaults.from_env({}).as_settings(), None, None, None)
    assert (eff["disabled_skills"].value, eff["disabled_skills"].source) == ([], "platform")
