"""Headless parity (8ab9f985, D12): a published definition runs under the Workspace service account on one
shared headless pod, with a headless+auto policy; denials are reported, recorded and emitted, never approved."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from core.compute import agent_headless as hl
from core.compute import env_crypto
from models.agents import AgentDefinition, AgentServiceAccount, DefinitionScope, ToolRule
from models.compute import RuntimeType, WorkspaceStatus
from services.compute import agent_headless as routes

NOW = datetime.now(timezone.utc)
KEY = b"k" * 32


def test_names_are_deterministic_and_bounded():
    assert hl.service_account_name("Foundry-Demo") == "foundry-agent-foundry-demo"
    assert hl.principal_tag("foundry-agent-x") == "sa:foundry-agent-x"
    assert hl.headless_pod_name("acme").startswith("agent--acme--sa-foundry-agent-acme--")
    with pytest.raises(ValueError):
        hl.service_account_name("bad space")
    assert hl.run_status([]) == "completed" and hl.run_status(["write"]) == "completed_denied" and len(hl.RUN_COMPLETED_DENIED) <= 16
    assert hl.denial_summary(["write", "bash", "write"]) == "denied (auto mode, not allow-listed): bash, write" and hl.denial_summary([]) is None


def test_find_shared_runtime_matches_by_name_across_owners_but_only_the_bound_row():
    name, sa = hl.headless_pod_name("acme"), uuid4()
    live = SimpleNamespace(name=name, type=RuntimeType.AGENT, status=WorkspaceStatus.STOPPED, owner_id=uuid4(), workspace_ref="acme", headless_service_account_id=sa)
    gone = SimpleNamespace(name=name, type=RuntimeType.AGENT, status=WorkspaceStatus.TERMINATED, owner_id=uuid4(), workspace_ref="acme", headless_service_account_id=sa)
    other = SimpleNamespace(name="agent--acme--u", type=RuntimeType.AGENT, status=WorkspaceStatus.READY, owner_id=uuid4(), workspace_ref="acme", headless_service_account_id=None)
    # a same-named row nobody bound to the SA (a squatter from the public API) or bound to another Workspace is ignored
    squat = SimpleNamespace(name=name, type=RuntimeType.AGENT, status=WorkspaceStatus.READY, owner_id=uuid4(), workspace_ref="acme", headless_service_account_id=None)
    foreign = SimpleNamespace(name=name, type=RuntimeType.AGENT, status=WorkspaceStatus.READY, owner_id=uuid4(), workspace_ref="other", headless_service_account_id=sa)
    calls = []
    repo = SimpleNamespace(list_workspaces_for_user=lambda uid, **kw: calls.append(kw) or [gone, other, squat, foreign, live])
    assert hl.find_shared_agent_runtime(repo, "acme", sa) is live and calls[0]["is_super_admin"] is True
    assert hl.find_shared_agent_runtime(SimpleNamespace(list_workspaces_for_user=lambda uid, **kw: [squat, foreign]), "acme", sa) is None
    assert hl.is_headless_pod_name(name) and hl.is_headless_pod_name(name.upper())
    assert not hl.is_headless_pod_name("agent--acme--u") and not hl.is_headless_pod_name("foundry-agent-acme") and not hl.is_headless_pod_name(None)


def _definition(scope: DefinitionScope, ws="acme", deprecated=False):
    return AgentDefinition(id=uuid4(), scope=scope, owner_ref=ws if scope == DefinitionScope.WORKSPACE else "gallery",
                           workspace_ref=ws if scope == DefinitionScope.WORKSPACE else None, user_id=None, service_account_id=None,
                           slug="lake-analyst", version=2, frontmatter={"name": "Lake Analyst", "model": "catalyst/fast", "skills": ["lake-recipes"],
                                                                        "mcp_servers": ["notes"], "tools": {"deny": ["bash"]}},
                           system_prompt="You analyse the lake.", source="db", created_by=None, created_at=NOW,
                           deprecated_at=NOW if deprecated else None)


class _Record:
    def __init__(self):
        self.defs, self.sas, self.rules = {}, {}, []
    def get_published_definition(self, did):
        d = self.defs.get(did); return d if d and d.scope.value in ("gallery", "workspace") and d.deprecated_at is None else None
    def get_agent_service_account(self, ws): return self.sas.get(ws)
    def get_agent_service_account_by_id(self, sid): return next((r for r in self.sas.values() if r.service_account_id == sid), None)
    def create_agent_service_account(self, *, workspace_ref, service_account_id, api_key_enc, created_by):
        row = AgentServiceAccount(workspace_ref=workspace_ref, service_account_id=service_account_id, api_key_enc=api_key_enc, created_by=created_by, created_at=NOW)
        self.sas[workspace_ref] = row; return row
    def list_rules(self, scope): return list(self.rules)
    def stored_default_model(self, user_id, workspace_ref): return None


VIEWER_ROLE = uuid4()


class _Auth:
    def __init__(self): self.created, self.deleted = [], []
    def get_all_roles(self): return [SimpleNamespace(id=uuid4(), name="Data Engineer"), SimpleNamespace(id=VIEWER_ROLE, name="Viewer")]
    def create_service_account(self, account, created_by=None):
        self.created.append((account.name, created_by))
        self.roles = getattr(self, "roles", []) + [account.role_id]
        return SimpleNamespace(id=uuid4(), name=account.name, api_key="sk_live_headless_secret")
    def delete_service_account(self, account_id, actor_id=None):
        self.deleted.append(account_id); return True


class _Compute:
    def __init__(self, ws): self.ws, self.runs, self.listed = ws, {}, []
    def get_runtime_by_slug(self, slug): return SimpleNamespace(id=uuid4(), slug=slug)
    def list_workspaces_for_user(self, uid, **kw): return [self.ws] if self.ws else []
    def create_agent_run(self, ws_id, slug, caller, kind="invoke", status="running"):
        rid = uuid4(); self.runs[rid] = {"caller": caller, "kind": kind, "status": status}; return rid
    def finish_agent_run(self, run_id, status, **f): self.runs[run_id] = {**self.runs[run_id], "status": status, **f}


@pytest.fixture
def harness(monkeypatch):
    ws = SimpleNamespace(id=uuid4(), slug="hl1", namespace="catalyst-ws-hl1", type=RuntimeType.AGENT, status=WorkspaceStatus.STOPPED,
                         owner_id=uuid4(), name=hl.headless_pod_name("acme"), workspace_ref="acme", headless_service_account_id=None)
    record, auth, compute = _Record(), _Auth(), _Compute(ws)
    monkeypatch.setattr(routes, "_record", lambda: record)
    monkeypatch.setattr(routes, "_auth_repo", lambda: auth)
    monkeypatch.setattr(routes, "_compute_repo", lambda: compute)
    monkeypatch.setattr(routes, "_wrapping_key", lambda: KEY)
    async def member(workspace_ref, user):
        if workspace_ref != "acme": raise HTTPException(status_code=403, detail="not a member of this Workspace")
    monkeypatch.setattr(routes, "_require_member", member)
    created_pods = []
    async def create_pod(payload, user_, service_account_id):
        # the in-process create binds the pod row to the SA (the public model has no such field)
        assert "headless_service_account_id" not in type(payload).model_fields
        created_pods.append((payload.name, service_account_id))
        ws.headless_service_account_id = service_account_id
        return ws
    monkeypatch.setattr(routes, "_create_pod", create_pod)
    woke, invoked, events = [], [], []
    async def wake(w, owner): woke.append(w.id); return SimpleNamespace(**{**vars(w), "status": WorkspaceStatus.READY})
    async def pod_invoke(w, body):
        invoked.append(body)
        deny = ["write"] if "write" in body["input"] else []
        return {"output": "HEADLESS-OK", "tokens_in": 5, "tokens_out": 2, "denials": deny, "status": "completed_denied" if deny else "completed"}
    monkeypatch.setattr(routes, "_wake", wake)
    monkeypatch.setattr(routes, "_pod_invoke", pod_invoke)
    monkeypatch.setattr(routes, "_emit_tool_denied", lambda w, data: events.append(("agent.tool.denied", data)))
    monkeypatch.setattr(routes, "_emit_run", lambda ev, w, rid, data: events.append((ev, data)))
    monkeypatch.setattr(routes, "_upload_transcript", lambda rid, payload: f"foundry-transcripts/{rid}.json")
    monkeypatch.setenv("AGENTS_APPROVAL_TTL_SECONDS", "60")
    app = FastAPI(); app.include_router(routes.router)
    user = SimpleNamespace(id=uuid4(), email="alice@example.com", is_super_admin=False)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    return SimpleNamespace(client=TestClient(app), record=record, auth=auth, compute=compute, ws=ws, user=user, woke=woke, invoked=invoked, events=events,
                           created_pods=created_pods)


def test_invoke_runs_a_published_definition_under_the_workspace_service_account(harness):
    d = _definition(DefinitionScope.WORKSPACE); harness.record.defs[d.id] = d
    r = harness.client.post(f"/agents/definitions/{d.id}/invoke", json={"workspace_ref": "acme", "input": "Say HEADLESS-OK"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "completed" and body["output"] == "HEADLESS-OK" and body["denials"] == []
    assert body["principal"] == {"kind": "service_account", "service_account_id": body["principal"]["service_account_id"], "name": "foundry-agent-acme"}
    # the SA was created once, its key sealed (decryptable only with the wrapping key) and never returned
    assert harness.auth.created == [("foundry-agent-acme", harness.user.id)] and harness.auth.roles == [VIEWER_ROLE]
    # the pod was created in process, bound to the SA; a second invoke finds it (no second create)
    assert harness.created_pods == [(hl.headless_pod_name("acme"), harness.ws.headless_service_account_id)]
    row = harness.record.sas["acme"]
    assert row.api_key_enc.startswith("gcm1:") and env_crypto.decrypt(row.api_key_enc, KEY) == "sk_live_headless_secret" and "sk_live" not in r.text
    # the pod got the definition as a headless + auto spec
    spec = harness.invoked[0]["agent"]
    assert spec["system_prompt"] == "You analyse the lake." and spec["model"] == "catalyst/fast" and spec["approval"] == "auto"
    assert spec["policy"]["headless"] is True and spec["policy"]["mode"] == "auto" and spec["skills"] == ["lake-recipes"] and spec["mcp"] == ["notes"]
    assert spec["policy"]["ttl_ms"] == 60_000 and spec["policy"]["ask_floor"] is True
    assert harness.woke == [harness.ws.id]
    # the run row is the service account's
    run = next(iter(harness.compute.runs.values()))
    assert run["caller"] == UUID(body["principal"]["service_account_id"]) and run["status"] == "completed" and run["transcript_key"].startswith("foundry-transcripts/")
    assert [e for e, _ in harness.events] == ["agent.run.started", "agent.run.completed"]
    assert harness.events[0][1]["principal"] == "service_account"
    # second call reuses the SA (no new account) and the shared pod
    harness.client.post(f"/agents/definitions/{d.id}/invoke", json={"workspace_ref": "acme", "input": "again"})
    assert len(harness.auth.created) == 1


def test_denied_writes_are_reported_recorded_and_emitted(harness):
    d = _definition(DefinitionScope.GALLERY); harness.record.defs[d.id] = d
    r = harness.client.post(f"/agents/definitions/{d.id}/invoke", json={"workspace_ref": "acme", "input": "use the write tool"})
    assert r.status_code == 200 and r.json()["status"] == "completed_denied" and r.json()["denials"] == ["write"]
    run = next(iter(harness.compute.runs.values()))
    assert run["status"] == "completed_denied" and run["error"] == "denied (auto mode, not allow-listed): write"
    denied = [d_ for e, d_ in harness.events if e == "agent.tool.denied"]
    assert denied == [{"run_id": str(next(iter(harness.compute.runs))), "tool": "write", "principal": "service_account",
                       "service_account_id": str(harness.record.sas["acme"].service_account_id), "definition_id": str(d.id),
                       "reason": "headless auto mode: not allow-listed"}]
    assert harness.events[-1][1]["denials"] == 1 and harness.events[-1][1]["status"] == "completed_denied"


def test_only_published_definitions_in_this_workspace_can_run_headlessly(harness):
    personal = _definition(DefinitionScope.PERSONAL); harness.record.defs[personal.id] = personal
    assert harness.client.post(f"/agents/definitions/{personal.id}/invoke", json={"workspace_ref": "acme", "input": "x"}).status_code == 404
    other = _definition(DefinitionScope.WORKSPACE, ws="other"); harness.record.defs[other.id] = other
    assert harness.client.post(f"/agents/definitions/{other.id}/invoke", json={"workspace_ref": "acme", "input": "x"}).status_code == 404
    gone = _definition(DefinitionScope.WORKSPACE, deprecated=True); harness.record.defs[gone.id] = gone
    assert harness.client.post(f"/agents/definitions/{gone.id}/invoke", json={"workspace_ref": "acme", "input": "x"}).status_code == 404
    assert harness.client.post(f"/agents/definitions/{uuid4()}/invoke", json={"workspace_ref": "nope", "input": "x"}).status_code == 403


def test_provisioner_uses_the_sealed_service_account_key_for_headless_pods(monkeypatch):
    import dataclasses
    from core.compute.config import get_compute_settings
    from core.compute.provisioner import WorkspaceProvisioner
    settings = dataclasses.replace(get_compute_settings(), api_internal_url="http://api:8000", env_wrapping_key=KEY.decode())
    prov = WorkspaceProvisioner(repository=object(), k8s=object(), settings=settings)
    sa_id = uuid4()
    row = AgentServiceAccount(workspace_ref="acme", service_account_id=sa_id, api_key_enc=env_crypto.encrypt("sk_live_abc", KEY), created_by=None, created_at=NOW)
    monkeypatch.setattr(routes, "get_agents_repository", lambda: SimpleNamespace(get_agent_service_account_by_id=lambda sid: row if sid == sa_id else None))
    assert prov._headless_lake_key(sa_id, "hl1", "acme") == "sk_live_abc"
    assert prov._headless_lake_key(uuid4(), "hl1", "acme") == ""  # unknown → no credential, never a crash
    assert prov._headless_lake_key(sa_id, "hl1", "other") == ""  # another Workspace's SA → refused
    assert prov._headless_lake_key(sa_id, "hl1", None) == ""
    env = prov._lake_env(prov._headless_lake_key(sa_id, "hl1", "acme"))
    assert env["CATALYST_API_KEY"] == "sk_live_abc"


def test_a_second_invoke_reuses_the_bound_headless_pod(harness):
    d = _definition(DefinitionScope.WORKSPACE); harness.record.defs[d.id] = d
    for _ in range(2):
        assert harness.client.post(f"/agents/definitions/{d.id}/invoke", json={"workspace_ref": "acme", "input": "again"}).status_code == 200
    assert len(harness.created_pods) == 1 and len(harness.auth.created) == 1 and harness.woke == [harness.ws.id, harness.ws.id]


def test_policy_orders_rules_platform_then_workspace_then_user():
    def rule(scope, effect, glob, minute):
        return ToolRule(id=uuid4(), scope=scope, scope_ref=None, workspace_ref=None, user_id=None, service_account_id=None,
                        effect=effect, tool_glob=glob, arg_pattern=None, created_by=None, created_at=NOW.replace(minute=minute))
    policy = hl.build_policy([rule("user", "allow", "u", 1), rule("workspace", "ask", "w2", 3), rule("workspace", "ask", "w1", 2),
                              rule("platform", "deny", "p", 4)], ttl_seconds=60)
    assert [r["tool_glob"] for r in policy["rules"]] == ["p", "w1", "w2", "u"]
    assert policy["rules"][0] == {"scope": "platform", "effect": "deny", "tool_glob": "p", "arg_pattern": None}
    assert (policy["v"], policy["mode"], policy["headless"], policy["ttl_ms"]) == (1, "auto", True, 60_000)


@pytest.mark.parametrize("stored,env,expected", [
    ("catalyst/reasoning", "catalyst/fast", "catalyst/reasoning"), (None, "catalyst/fast", "catalyst/fast"), (None, "", "catalyst/code")])
def test_a_definition_without_a_model_gets_the_saved_or_deployed_default(harness, monkeypatch, stored, env, expected):
    monkeypatch.setenv("AGENTS_DEFAULT_MODEL", env)
    harness.record.stored_default_model = lambda user_id, workspace_ref: stored
    d = _definition(DefinitionScope.WORKSPACE).model_copy(update={"frontmatter": {"name": "x"}}); harness.record.defs[d.id] = d
    assert harness.client.post(f"/agents/definitions/{d.id}/invoke", json={"workspace_ref": "acme", "input": "x"}).status_code == 200
    assert harness.invoked[0]["agent"]["model"] == expected
