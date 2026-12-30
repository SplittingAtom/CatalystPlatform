"""WS ba749f67 (Foundry MCP P4-B): PATCH /runtimes/{id}/settings.

Owners edit an application Runtime's run settings (command/port/health path)
and any editable Runtime's sizing after creation. Pinned: exact persisted
fields, live Runtimes re-roll through the provisioner (rolled=true), idle ones
only persist (rolled=false, no k8s), authz/type/state refusals write nothing,
and boundary validation is a 422.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from api.routes.workspaces import require_workspaces_enabled
from models.compute import RuntimeType, Workspace, WorkspaceStatus
from services.compute import runtime_settings, runtimes as runtimes_module


def _ws(owner, *, status=WorkspaceStatus.READY, rtype=RuntimeType.APPLICATION, locked=False):
    now = datetime.now(timezone.utc)
    return Workspace(
        id=uuid4(), slug="app1", name="app1", description=None, status=status, type=rtype,
        app_command="python app.py", app_port=8000, app_health_path="/",
        status_message=None, runtime_id=uuid4(), package_id=None, template_id=None,
        cpus=1.0, memory_mb=1024, storage_gb=5, namespace="catalyst-ws-app1",
        ingress_host="h.example", ssh_nodeport=None, locked=locked, owner_id=owner,
        owner_name="Owner", created_at=now, updated_at=now, ready_at=None,
        last_started_at=None, last_stopped_at=None, terminated_at=None,
    )


class FakeRepo:
    def __init__(self, ws, container_status="ready"):
        self.ws = ws
        self.updates = []
        self.container_status = container_status

    def get_runtime(self, _id):
        return SimpleNamespace(id=_id, status=SimpleNamespace(value=self.container_status))

    def get_workspace(self, _id):
        return self.ws

    def resolve_effective_access(self, _id, _user_id):
        return None

    def log_deployment_audit(self, **_kw):
        pass

    def update_workspace_settings(self, workspace_id, **fields):
        self.updates.append((workspace_id, fields))
        self.ws = self.ws.model_copy(update=fields)


class FakeProvisioner:
    def __init__(self):
        self.rerolled = []

    async def reapply_workspace_deployment(self, workspace_id, actor_id):
        self.rerolled.append(workspace_id)


def _user(*, super_admin=False):
    return SimpleNamespace(id=uuid4(), email="o@example.com", is_super_admin=super_admin)


@pytest.fixture
def make(monkeypatch):
    def build(ws_kwargs=None, *, caller=None):
        owner = _user()
        ws = _ws(owner.id, **(ws_kwargs or {}))
        repo, prov, events = FakeRepo(ws), FakeProvisioner(), []
        for mod in (ws_routes, runtimes_module):
            monkeypatch.setattr(mod, "get_repository", lambda: repo)
        monkeypatch.setattr(ws_routes, "get_provisioner", lambda: prov)
        monkeypatch.setattr(ws_routes, "get_compute_settings",
                            lambda: SimpleNamespace(ns_quota_cpu="16", ns_quota_memory="32Gi"))
        monkeypatch.setattr(ws_routes, "_require_module_edit", lambda _u: None)
        monkeypatch.setattr(ws_routes, "_hydrate_workspace_effective", lambda _u, w: w)
        monkeypatch.setattr(ws_routes, "publish_runtime_event",
                            lambda *a, **k: events.append((a, k)))
        app = FastAPI()
        app.include_router(runtime_settings.router)
        app.dependency_overrides[get_current_user] = lambda: caller or owner
        app.dependency_overrides[require_workspaces_enabled] = lambda: None
        return SimpleNamespace(client=TestClient(app), repo=repo, prov=prov,
                               ws=ws, events=events)
    return build


def _patch(h, body):
    return h.client.patch(f"/runtimes/{h.ws.id}/settings", json=body)


def test_owner_updates_live_app_rerolls(make):
    h = make()
    r = _patch(h, {"app_command": "  uvicorn main:app  ", "app_port": 9000})
    assert r.status_code == 200, r.text
    assert h.repo.updates == [(h.ws.id, {"app_command": "uvicorn main:app", "app_port": 9000})]
    assert h.prov.rerolled == [h.ws.id]
    body = r.json()
    assert body["rolled"] is True
    assert body["id"] == str(h.ws.id) and body["app_port"] == 9000
    assert body["app_command"] == "uvicorn main:app"
    assert h.events and h.events[0][0][0] == "updated"


def test_stopped_runtime_persists_without_reroll(make):
    h = make({"status": WorkspaceStatus.STOPPED})
    r = _patch(h, {"app_health_path": "/healthz", "memory_mb": 2048})
    assert r.status_code == 200, r.text
    assert h.repo.updates == [(h.ws.id, {"app_health_path": "/healthz", "memory_mb": 2048})]
    assert h.prov.rerolled == []
    assert r.json()["rolled"] is False


@pytest.mark.parametrize("rtype,status", [
    (RuntimeType.APPLICATION, 404), (RuntimeType.DEVELOPMENT, 403)])
def test_non_owner_is_refused_and_nothing_persisted(make, rtype, status):
    h = make({"rtype": rtype}, caller=_user())
    r = _patch(h, {"app_port": 9000})
    assert r.status_code == status
    assert h.repo.updates == [] and h.prov.rerolled == []


def test_super_admin_may_update(make):
    h = make(caller=_user(super_admin=True))
    assert _patch(h, {"cpus": 2}).status_code == 200


def test_development_runtime_run_settings_409(make):
    h = make({"rtype": RuntimeType.DEVELOPMENT})
    r = _patch(h, {"app_port": 9000})
    assert r.status_code == 409
    assert "Application Runtimes only" in r.json()["detail"]
    assert h.repo.updates == []


def test_development_runtime_sizing_ok(make):
    h = make({"rtype": RuntimeType.DEVELOPMENT})
    r = _patch(h, {"cpus": 2.5, "memory_mb": 4096})
    assert r.status_code == 200, r.text
    assert h.repo.updates == [(h.ws.id, {"cpus": 2.5, "memory_mb": 4096})]
    assert r.json()["rolled"] is True


@pytest.mark.parametrize("rtype", [RuntimeType.MODEL, RuntimeType.AGENT])
def test_model_and_agent_types_409(make, rtype):
    h = make({"rtype": rtype})
    r = _patch(h, {"cpus": 2})
    assert r.status_code == 409
    assert "cannot be changed for this Runtime type" in r.json()["detail"]
    assert h.repo.updates == []


def test_empty_body_422(make):
    h = make()
    assert _patch(h, {}).status_code == 422
    assert h.repo.updates == []


@pytest.mark.parametrize("body", [
    {"app_port": 0}, {"app_port": 65536}, {"cpus": 0}, {"cpus": 64.5},
    {"memory_mb": 127}, {"memory_mb": 262145}, {"app_command": "   "},
    {"app_command": "x" * 4001}, {"app_health_path": "healthz"},
    {"app_health_path": "/" + "a" * 512},
])
def test_out_of_range_422(make, body):
    h = make()
    assert _patch(h, body).status_code == 422
    assert h.repo.updates == []


def test_terminated_404(make):
    h = make({"status": WorkspaceStatus.TERMINATED})
    assert _patch(h, {"cpus": 2}).status_code == 404
    assert h.repo.updates == []


def test_locked_409(make):
    h = make({"locked": True})
    r = _patch(h, {"cpus": 2})
    assert r.status_code == 409
    assert h.repo.updates == [] and h.prov.rerolled == []


def test_transitional_status_409(make):
    h = make({"status": WorkspaceStatus.STARTING})
    assert _patch(h, {"cpus": 2}).status_code == 409
    assert h.repo.updates == []


class _Cursor:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params):
        self.log.append((sql, list(params)))


def _repo_with_log():
    from core.compute.repository import ComputeRepository
    repo = ComputeRepository.__new__(ComputeRepository)
    log = []
    repo._get_cursor = lambda: _Cursor(log)
    return repo, log


def test_repository_updates_only_given_columns_and_marks_panel():
    repo, log = _repo_with_log()
    wid = uuid4()
    repo.update_workspace_settings(wid, app_port=9000, cpus=2.0)
    (sql, params), = log
    assert "app_port = %s" in sql and "cpus = %s" in sql
    assert "config_source = %s" in sql and "updated_at = now()" in sql
    assert "memory_mb" not in sql and "app_command" not in sql
    assert params == [9000, 2.0, "panel", str(wid)]


def test_repository_sizing_only_keeps_config_source():
    repo, log = _repo_with_log()
    repo.update_workspace_settings(uuid4(), memory_mb=2048)
    (sql, _), = log
    assert "config_source" not in sql


def test_repository_noop_without_fields():
    repo, log = _repo_with_log()
    repo.update_workspace_settings(uuid4())
    assert log == []


def test_provisioning_and_paused_are_busy_409(make):
    for status in (WorkspaceStatus.PROVISIONING, WorkspaceStatus.PAUSED):
        h = make({"status": status})
        r = _patch(h, {"memory_mb": 2048})
        assert r.status_code == 409, r.text
        assert h.repo.updates == [] and h.prov.rerolled == []


def test_container_not_ready_refuses_before_persisting(make):
    """A re-roll would stop the app and then fail to start it (review HIGH 1)."""
    h = make()
    h.repo.container_status = "building"
    r = _patch(h, {"app_port": 9000})
    assert r.status_code == 409 and "Container" in r.json()["detail"]
    assert h.repo.updates == [] and h.prov.rerolled == []


def test_container_not_ready_is_fine_when_only_persisting(make):
    h = make({"status": WorkspaceStatus.STOPPED})
    h.repo.container_status = "building"
    assert _patch(h, {"app_port": 9000}).status_code == 200


@pytest.mark.parametrize("body", [{"cpus": 32}, {"memory_mb": 65536}])
def test_over_quota_sizing_422_before_persisting(make, body):
    h = make()
    r = _patch(h, body)
    assert r.status_code == 422 and "quota" in r.json()["detail"]
    assert h.repo.updates == [] and h.prov.rerolled == []


def test_reroll_failure_is_502_without_exception_text(make):
    h = make()

    async def boom(_w, _a):
        raise RuntimeError("k8s said: secret-ish detail")

    h.prov.reapply_workspace_deployment = boom
    r = _patch(h, {"app_port": 9000})
    assert r.status_code == 502 and "secret-ish" not in r.text
