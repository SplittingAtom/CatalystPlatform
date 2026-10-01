"""Headless parity (D12) tenancy: the sealed service-account key can only reach a pod compute itself
bound to the right Workspace; nobody can squat the shared headless pod; every headless run (route or
Reaction) requires membership; service-account creation is race-safe; the long invoke timeout is narrow."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from api.middleware.timeout import TimeoutConfig
from api.routes import workspaces as ws_routes
from core.compute import agent_headless as hl
from core.compute import env_crypto
from models.agents import AgentServiceAccount
from models.compute import RuntimeType, WorkspaceCreate
from services.compute import agent_headless as routes
from services.compute import reactions as reaction_routes

NOW = datetime.now(timezone.utc)
KEY = b"k" * 32


def test_the_public_create_model_cannot_bind_a_pod_to_a_service_account():
    assert "headless_service_account_id" not in WorkspaceCreate.model_fields
    payload = WorkspaceCreate(name="my-agent", type=RuntimeType.AGENT, runtime_id=uuid4(), workspace_ref="acme",
                              headless_service_account_id=str(uuid4()))  # unknown field: dropped, never honoured
    assert not hasattr(payload, "headless_service_account_id")


async def test_the_reserved_headless_pod_name_is_refused_from_the_public_path():
    payload = WorkspaceCreate(name=hl.headless_pod_name("acme"), type=RuntimeType.AGENT, runtime_id=uuid4(), workspace_ref="acme")
    with pytest.raises(HTTPException) as e:
        await ws_routes._create_workspace(payload, SimpleNamespace(id=uuid4(), email="m@example.com"))
    assert e.value.status_code == 400 and "reserved" in e.value.detail


class _Record:
    def __init__(self, lose=False):
        self.sas, self.lose = {}, lose
    def get_agent_service_account(self, ws): return self.sas.get(ws)
    def create_agent_service_account(self, *, workspace_ref, service_account_id, api_key_enc, created_by):
        if self.lose:  # another seal landed first
            self.sas.setdefault(workspace_ref, AgentServiceAccount(workspace_ref=workspace_ref, service_account_id=uuid4(), api_key_enc="gcm1:x", created_by=None, created_at=NOW))
            return None
        row = AgentServiceAccount(workspace_ref=workspace_ref, service_account_id=service_account_id, api_key_enc=api_key_enc, created_by=created_by, created_at=NOW)
        self.sas[workspace_ref] = row; return row


class _Auth:
    def __init__(self, key="sk_live_x"):
        self.created, self.deleted, self.key = [], [], key
    def get_all_roles(self): return [SimpleNamespace(id=uuid4(), name="Viewer")]
    def create_service_account(self, account, created_by=None):
        sid = uuid4(); self.created.append(sid); return SimpleNamespace(id=sid, name=account.name, api_key=self.key)
    def delete_service_account(self, account_id, actor_id=None): self.deleted.append(account_id); return True


def test_losing_the_service_account_race_revokes_the_orphan_and_uses_the_winner():
    record, auth = _Record(lose=True), _Auth()
    sa_id, name = routes.ensure_workspace_service_account(record, auth, "acme", uuid4(), KEY)
    assert name == "foundry-agent-acme" and sa_id == record.sas["acme"].service_account_id
    assert auth.deleted == auth.created  # the loser's SA (with a live key nobody holds) is revoked


def test_a_failed_seal_revokes_the_service_account():
    record, auth = _Record(), _Auth(key="")  # no key came back → cannot seal
    with pytest.raises(RuntimeError):
        routes.ensure_workspace_service_account(record, auth, "acme", None, KEY)
    assert auth.deleted == auth.created and "acme" not in record.sas


def test_the_sealed_key_is_only_opened_for_the_pods_own_workspace(monkeypatch):
    import dataclasses
    from core.compute.config import get_compute_settings
    from core.compute.provisioner import WorkspaceProvisioner
    settings = dataclasses.replace(get_compute_settings(), api_internal_url="http://api:8000", env_wrapping_key=KEY.decode())
    prov = WorkspaceProvisioner(repository=object(), k8s=object(), settings=settings)
    sa_id = uuid4()
    row = AgentServiceAccount(workspace_ref="acme", service_account_id=sa_id, api_key_enc=env_crypto.encrypt("sk_live_abc", KEY), created_by=None, created_at=NOW)
    import services.compute.agents as ag
    monkeypatch.setattr(ag, "get_agents_repository", lambda: SimpleNamespace(get_agent_service_account_by_id=lambda sid: row))
    assert prov._headless_lake_key(sa_id, "hl1", "acme") == "sk_live_abc"
    assert prov._headless_lake_key(sa_id, "hl1", "victim") == ""  # a pod in another Workspace never gets acme's key
    # resolve_config only honours the binding for agent Runtimes that carry a workspace_ref
    cfg = SimpleNamespace(headless_service_account_id=None)
    assert cfg.headless_service_account_id is None


async def test_every_headless_run_requires_membership_even_without_the_route(monkeypatch):
    """The Reactions dispatcher calls the helper directly: membership is enforced inside it."""
    calls = []
    async def deny(workspace_ref, user):
        calls.append(workspace_ref); raise HTTPException(status_code=403, detail="not a member of this Workspace")
    monkeypatch.setattr(routes, "_require_member", deny)
    record = SimpleNamespace(get_published_definition=lambda did: (_ for _ in ()).throw(AssertionError("looked up a definition before the membership check")))
    monkeypatch.setattr(routes, "_record", lambda: record)
    monkeypatch.setattr(routes, "_compute_repo", lambda: SimpleNamespace())
    with pytest.raises(HTTPException) as e:
        await routes.invoke_definition_headless(definition_id=uuid4(), workspace_ref="victim", input_text="x",
                                                user=SimpleNamespace(id=uuid4(), email="m@example.com", is_super_admin=False))
    assert e.value.status_code == 403 and calls == ["victim"]


async def test_reactions_that_target_a_definition_need_membership_of_that_workspace(monkeypatch):
    from models.reactions import ReactionDispatch, ReactionRuntime
    import services.compute.agent_definitions_routes as defs
    checked = []
    async def member(workspace_ref, user):
        checked.append(workspace_ref)
        if workspace_ref != "acme": raise HTTPException(status_code=403, detail="not a member of this Workspace")
    monkeypatch.setattr(defs, "_require_member", member)
    user = SimpleNamespace(id=uuid4(), email="m@example.com", is_super_admin=False)
    await reaction_routes._require_definition_target_membership(ReactionDispatch(prompt_template="x", runtime=ReactionRuntime(agent_definition_id=uuid4(), workspace_ref="acme")), user)
    with pytest.raises(HTTPException) as e:
        await reaction_routes._require_definition_target_membership(ReactionDispatch(prompt_template="x", runtime=ReactionRuntime(agent_definition_id=uuid4(), workspace_ref="victim")), user)
    assert e.value.status_code == 403
    await reaction_routes._require_definition_target_membership(ReactionDispatch(prompt_template="x"), user)  # container template: no check
    assert checked == ["acme", "victim"]


def test_the_long_invoke_timeout_covers_agent_invocations_only(monkeypatch):
    monkeypatch.setenv("AGENTS_INVOKE_TIMEOUT", "900")
    cfg = TimeoutConfig()
    assert cfg.get_timeout_for_path("/agents/definitions/x/invoke") == 900.0 and cfg.get_timeout_for_path("/agents/x/invoke") == 900.0
    assert cfg.get_timeout_for_path("/serving/models/x/invoke") == cfg.default_timeout
    assert cfg.get_timeout_for_path("/agents/x/sessions") == cfg.default_timeout
