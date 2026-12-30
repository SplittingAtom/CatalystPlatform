"""The agent Runtime type and Reactions are gone; the other types still work (CAT-401).

The lifecycle test creates each type through the API's create path, then stops
and starts it through the provisioner. The Kubernetes client and the database
are fakes; the code between them is the real one.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from api.routes import workspaces as ws_routes
from core.compute.config import get_compute_settings
from core.compute.provisioner import WorkspaceProvisioner
from core.compute.repository import _WORKSPACE_COLUMNS, _WORKSPACE_JOINS, _parse_supported_types
from models.compute import (
    ComputeRuntimeSourceType, ComputeRuntimeStatus, Runtime, RuntimeType, Workspace, WorkspaceCreate, WorkspaceStatus,
)

USER = SimpleNamespace(id=uuid4(), email="a@example.com", is_super_admin=True)
REPO = {"project_clone_url": "https://git.example.com/acme/demo.git", "project_clone_token": "t"}
ARTIFACT = {"model_artifact_url": "http://serving:8000/artifact", "model_pull_token": "t",
            "model_version_label": "v1"}
EXTRA = {
    "development": {},
    "application": {**REPO, "subdomain": "demo", "app_command": "python app.py"},
    "model": {**REPO, **ARTIFACT},
}
CONTAINERS = {"development": "jupyterlab", "application": "python-app", "model": "catalyst-mlserver"}


class _Repo(MagicMock):
    """Holds one Runtime row; every other call is recorded and ignored."""

    def __init__(self, container=None, **kw):
        super().__init__(**kw)
        if container is None:  # a child mock
            return
        self.row = None
        self.get_runtime = lambda _id: container
        self.get_workspace = lambda _id: self.row
        self.get_workspace_by_slug = lambda _slug: None
        self.get_workspace_project_ref = lambda _id: "acme/demo"
        self.claim_workspace_start = lambda _id, owner: owner == self.row.owner_id
        self.create_workspace = self._create
        self.update_workspace_status = self._status

    def _create(self, *, runtime_type, access_token_enc, **fields):
        self.row = SimpleNamespace(
            id=uuid4(), type=RuntimeType(runtime_type), status=WorkspaceStatus.PENDING, locked=False,
            project_ref="acme/demo", workspace_ref=None, lake_key_id=None, model_key_id=None,
            serving_token_id=None, ssh_nodeport=None, **fields)
        return self.row

    def _status(self, _id, status, **_):
        self.row.status = status


def _platform(monkeypatch, kind):
    now = datetime.now(timezone.utc)
    container = Runtime(
        id=uuid4(), slug=CONTAINERS[kind], name=kind, description=None, image=f"registry/{kind}:1", app_port=8080,
        supported_types=[RuntimeType(kind)], source_type=ComputeRuntimeSourceType.BUILTIN, source_image=None,
        status=ComputeRuntimeStatus.READY, owner_id=None, created_at=now, updated_at=now)
    repo, k8s = _Repo(container), AsyncMock()
    prov = WorkspaceProvisioner(repository=repo, k8s=k8s, settings=get_compute_settings())
    monkeypatch.setattr(prov, "_mint_lake_credential", lambda *a, **kw: ("", None))
    monkeypatch.setattr(prov, "_model_artifact", AsyncMock(return_value=ARTIFACT))
    monkeypatch.setattr(prov, "_lake_tables_on_start", AsyncMock(return_value=None))
    monkeypatch.setattr(prov, "_mint_model_key", AsyncMock(return_value=("", None)))
    monkeypatch.setattr(prov, "_mint_serving_token", AsyncMock(return_value=("", None)))
    monkeypatch.setattr(prov, "_apply_env_injection", AsyncMock(return_value=([], ["envvars"], [])))
    monkeypatch.setattr(prov, "_git_rekey_container", AsyncMock(return_value=None))
    monkeypatch.setattr(prov, "_read_access_token_enc", lambda _id: "")
    monkeypatch.setattr(ws_routes, "get_repository", lambda: repo)
    monkeypatch.setattr(ws_routes, "get_provisioner", lambda: prov)
    monkeypatch.setattr(ws_routes, "_require_scope_membership", AsyncMock())
    monkeypatch.setattr(ws_routes, "_hydrate_workspace_effective", lambda _user, ws: ws)
    return repo, k8s, prov


@pytest.mark.parametrize("kind", sorted(CONTAINERS))
async def test_a_runtime_is_created_stopped_and_started(monkeypatch, kind):
    repo, k8s, prov = _platform(monkeypatch, kind)
    created = await ws_routes.create_workspace(
        WorkspaceCreate(name="demo", type=RuntimeType(kind), runtime_id=uuid4(), **EXTRA[kind]), USER, None)

    assert created.type == RuntimeType(kind)
    spec = k8s.create_workspace_workload.await_args.kwargs["spec"]
    assert spec.env_from_secrets == ["envvars"]  # no per-pod MCP token Secret
    assert repo.row.status == WorkspaceStatus.PROVISIONING

    await prov.stop_workspace(created.id, USER.id)
    k8s.delete_workspace_workload.assert_awaited_once_with(created.namespace, created.slug)
    k8s.delete_secret.assert_not_awaited()
    assert repo.row.status == WorkspaceStatus.STOPPED

    await prov.start_workspace(created.id, USER.id)
    assert k8s.create_workspace_workload.await_count == 2
    again = k8s.create_workspace_workload.await_args.kwargs["spec"]
    assert again.env_from_secrets == ["envvars"] and again.runtime_image == spec.runtime_image
    assert repo.row.status == WorkspaceStatus.PROVISIONING


def test_the_agent_type_is_refused_as_input():
    with pytest.raises(ValidationError):
        WorkspaceCreate(name="x", type="agent", runtime_id=uuid4())


def test_the_agent_fields_are_not_part_of_a_runtime():
    gone = {"agent_prompt", "agent_state", "agent_output", "reaction_id", "protocol_port", "idle_timeout_minutes",
            "token_quota_monthly", "headless_service_account_id"}
    assert not gone & (set(WorkspaceCreate.model_fields) | set(Workspace.model_fields))
    # Both stay: model Runtimes set the first, any Runtime may name its Workspace.
    assert {"always_on", "workspace_ref"} <= set(WorkspaceCreate.model_fields) & set(Workspace.model_fields)


@pytest.mark.parametrize("stored, shown", [
    ("{agent}", []),  # not "development", the fallback for an unknown value
    ("{development,agent}", ["development"]),
    (["agent", "application"], ["application"]),
    ("{}", ["development"]),
    (None, ["development"]),
])
def test_a_container_stored_with_the_agent_type(stored, shown):
    assert [t.value for t in _parse_supported_types(stored)] == shown


def test_every_read_of_a_runtime_leaves_out_agent_rows():
    """The rows stay until the second migration has run; RuntimeType cannot hold them."""
    assert "w.type::text <> 'agent'" in _WORKSPACE_JOINS
    assert "agent_" not in _WORKSPACE_COLUMNS


def test_project_scope_rule():
    assert ws_routes._missing_scope_detail("application", None)
    assert ws_routes._missing_scope_detail("model", None)
    assert ws_routes._missing_scope_detail("application", "https://git.example.com/x/y.git") is None
    assert ws_routes._missing_scope_detail("development", None) is None


def test_no_agent_or_reaction_route_is_left():
    from api.main import app as api
    from services.compute.main import app as compute
    # From the schema: newer FastAPI versions do not list included routes in app.routes.
    for app in (api, compute):
        gone = [p for p in app.openapi()["paths"]
                if p.startswith(("/agents", "/reactions")) or "by-reaction" in p or p.endswith("}/output")]
        assert gone == []
    # Not an agent route: the MCP tool get_runtime_metrics reads it.
    assert "/runtimes/{runtime_id}/usage" in compute.openapi()["paths"]
