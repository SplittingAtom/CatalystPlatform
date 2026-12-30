"""Application, development and model Runtimes do not depend on the agent code (CAT-388).

Each is created through the API's create path, stopped and started through the
provisioner, with every agent module blocked from import. The Kubernetes client
and the database are fakes; the code between them is the real one.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from api.routes import workspaces as ws_routes
from core.compute.config import get_compute_settings
from core.compute.provisioner import WorkspaceProvisioner
from models.compute import (
    ComputeRuntimeSourceType, ComputeRuntimeStatus, Runtime, RuntimeType, WorkspaceCreate, WorkspaceStatus,
)

ROOT = Path(__file__).resolve().parents[2]
AGENT_MODULES = [
    "core.compute.agent_freeze", "core.compute.agent_headless", "core.compute.agent_pods", "core.compute.agent_wake",
    "core.compute.agents_repository", "models.agents", "services.compute.agent_headless", "services.compute.agent_usage",
]
USER = SimpleNamespace(id=uuid4(), email="a@example.com", is_super_admin=True)
REPO = {"project_clone_url": "https://git.example.com/acme/demo.git", "project_clone_token": "t"}
EXTRA = {
    "development": {},
    "application": {**REPO, "subdomain": "demo", "app_command": "python app.py"},
    "model": {**REPO, "model_artifact_url": "http://serving:8000/artifact", "model_pull_token": "t"},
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
            project_ref="acme/demo", workspace_ref=None, headless_service_account_id=None, lake_key_id=None,
            model_key_id=None, serving_token_id=None, ssh_nodeport=None, **fields)
        return self.row

    def _status(self, _id, status, **_):
        self.row.status = status


@pytest.fixture
def no_agent_code(monkeypatch):
    for name in AGENT_MODULES:
        monkeypatch.setitem(sys.modules, name, None)  # `import name` raises ImportError


def _platform(monkeypatch, kind):
    now = datetime.now(timezone.utc)
    container = Runtime(
        id=uuid4(), slug=CONTAINERS[kind], name=kind, description=None, image=f"registry/{kind}:1", app_port=8080,
        supported_types=[RuntimeType(kind)], source_type=ComputeRuntimeSourceType.BUILTIN, source_image=None,
        status=ComputeRuntimeStatus.READY, owner_id=None, created_at=now, updated_at=now)
    repo, k8s = _Repo(container), AsyncMock()
    prov = WorkspaceProvisioner(repository=repo, k8s=k8s, settings=get_compute_settings())
    monkeypatch.setattr(prov, "_mint_lake_credential", lambda *a, **kw: ("", None))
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
async def test_a_runtime_is_created_stopped_and_started(no_agent_code, monkeypatch, kind):
    repo, k8s, prov = _platform(monkeypatch, kind)
    created = await ws_routes._create_workspace(
        WorkspaceCreate(name="demo", type=RuntimeType(kind), runtime_id=uuid4(), **EXTRA[kind]), USER)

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


async def test_the_block_is_real_an_agent_runtime_cannot_be_created_under_it(no_agent_code):
    with pytest.raises(ImportError):
        await ws_routes._create_workspace(WorkspaceCreate(name="x", type=RuntimeType.AGENT, runtime_id=uuid4()), USER)


def test_loading_the_create_path_loads_no_agent_code():
    code = (f"import sys\nfor m in {AGENT_MODULES!r}: sys.modules[m] = None\n"
            "import api.routes.workspaces, core.compute.provisioner, services.compute.runtimes, services.compute.native")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]


def test_the_only_agent_route_left_is_the_headless_run():
    from services.compute.main import app
    # From the schema: newer FastAPI versions do not list included routes in app.routes.
    found = {(m, path) for path, ops in app.openapi()["paths"].items() if path.startswith("/agents") for m in ops}
    assert found == {("post", "/agents/definitions/{definition_id}/invoke")}
