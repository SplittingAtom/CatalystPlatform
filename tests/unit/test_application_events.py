"""compute.application.deployed | failed | unhealthy (CAT-396 ac-3)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

import core.event_publishers
from core.compute.config import get_compute_settings
from core.compute.provisioner import WorkspaceProvisioner
from models.compute import RuntimeType, Workspace, WorkspaceStatus
from services.compute import app_deploys
from services.compute.runtimes import deploy_runtime, rollback_runtime
from tests.unit.app_deploy_fakes import OWNER_ID, RUNTIME_ID, Ctx, FakePod, FakeRepo, user


@pytest.fixture()
def published(monkeypatch):
    sent = []

    def fake(verb, runtime, *, user_id="system", user_email="system", data=None):
        sent.append(SimpleNamespace(verb=verb, runtime=runtime, user_id=user_id,
                                    data=data or {}))

    monkeypatch.setattr(core.event_publishers, "publish_application_event", fake)
    return sent


async def _settle():
    from tests.unit.app_deploy_fakes import settle
    await settle()


# ── deploys and rollbacks ───────────────────────────────────────────────────

async def test_finished_deploy_publishes_deployed(published):
    with Ctx(FakeRepo()):
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await _settle()
    assert [e.verb for e in published] == ["deployed"]
    event = published[0]
    assert event.runtime.id == RUNTIME_ID and event.user_id == str(OWNER_ID)
    assert event.data["kind"] == "deploy" and event.data["ref"] == "main"
    assert event.data["commit_sha"] == "def5678" and event.data["deploy_id"]


async def test_failed_install_publishes_failed_without_the_log(published):
    pod = FakePod(install="INSTALL_FAIL\nsecret-looking pip output")
    with Ctx(FakeRepo(), pod):
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await _settle()
    assert [e.verb for e in published] == ["failed"]
    data = published[0].data
    assert data["step"] == "install" and "dependency install failed" in data["reason"]
    assert "log_tail" not in data and "secret-looking" not in str(data)
    assert "commit_sha" not in data          # nothing was checked out


async def test_rollback_is_reported_as_a_rollback(published):
    history = [{"sha": "def5678", "ref": "main", "at": "t1", "note": ""},
               {"sha": "abc1234", "ref": "main", "at": "t0", "note": ""}]
    with Ctx(FakeRepo(history)):
        await rollback_runtime(RUNTIME_ID, {}, user())
        await _settle()
    assert [(e.verb, e.data["kind"]) for e in published] == [("deployed", "rollback")]


async def test_cancelled_deploy_publishes_failed(published):
    pod = FakePod()
    pod.gate = asyncio.Event()
    with Ctx(FakeRepo(), pod):
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await asyncio.sleep(0)
        for task in list(app_deploys._TASKS):
            task.cancel()
        await _settle()
    assert [(e.verb, e.data["step"]) for e in published] == [("failed", "fetch")]


async def test_a_publish_error_never_fails_the_deploy(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("hub down")

    monkeypatch.setattr(core.event_publishers, "publish_application_event", boom)
    with Ctx(FakeRepo()) as ctx:
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await _settle()
    assert ctx.repo.only_row()["status"] == "succeeded"


# ── status changes seen by the provisioner ──────────────────────────────────

def _row(status, type_=RuntimeType.APPLICATION, age_seconds=30):
    now = datetime.now(timezone.utc)
    return Workspace(
        id=uuid4(), slug="shop", name="shop", description=None, type=type_,
        status=status, status_message=None,
        runtime_id=uuid4(), package_id=None, template_id=None,
        cpus=1.0, memory_mb=1024, storage_gb=5,
        namespace="catalyst-ws-shop", ingress_host=None, ssh_nodeport=None,
        locked=False, owner_id=uuid4(), workspace_ref="acme",
        created_at=now - timedelta(seconds=age_seconds), updated_at=now, ready_at=None,
        last_started_at=None, last_stopped_at=None, terminated_at=None,
    )


class _Repo:
    def __init__(self, ws):
        self._ws = ws

    def get_workspace(self, _id):
        return self._ws

    def update_workspace_status(self, _id, status, **kw):
        self._ws = self._ws.model_copy(update={"status": status})

    def set_provision_phase(self, _id, phase):
        pass


class _K8s:
    def __init__(self, ready):
        self._ready = ready

    async def read_workspace_deployment(self, namespace, slug):
        return SimpleNamespace(status=SimpleNamespace(ready_replicas=self._ready))

    async def read_ssh_nodeport(self, namespace, slug):
        return None


async def _refresh(ws, *, ready, crash=None, monkeypatch):
    monkeypatch.setattr(core.event_publishers, "publish_runtime_event", lambda *a, **k: None)
    prov = WorkspaceProvisioner(repository=_Repo(ws), k8s=_K8s(ready),
                                settings=get_compute_settings())

    async def detect(namespace, slug):
        return crash

    async def no_keys(workspace):
        return None

    monkeypatch.setattr(prov, "_detect_pod_crash", detect)
    monkeypatch.setattr(prov, "sync_ssh_authorized_keys", no_keys)
    return await prov.refresh_workspace_runtime_status(ws.id)


async def test_first_start_reaching_ready_is_deployed(published, monkeypatch):
    ws = _row(WorkspaceStatus.PROVISIONING)
    await _refresh(ws, ready=1, monkeypatch=monkeypatch)
    assert [(e.verb, e.data) for e in published] == [("deployed", {"kind": "provision"})]
    assert published[0].runtime.workspace_ref == "acme"


async def test_the_start_after_a_transfer_or_a_stop_is_not_a_new_application(
        published, monkeypatch):
    """A start ends in ``provisioning`` too; it was ready before."""
    ws = _row(WorkspaceStatus.PROVISIONING).model_copy(
        update={"ready_at": datetime.now(timezone.utc)})
    await _refresh(ws, ready=1, monkeypatch=monkeypatch)
    assert published == []
    await _refresh(ws, ready=0, crash="CrashLoopBackOff", monkeypatch=monkeypatch)
    assert [(e.verb, e.data["kind"]) for e in published] == [("failed", "start")]


async def test_resume_and_recovery_are_not_a_deploy(published, monkeypatch):
    for status in (WorkspaceStatus.STARTING, WorkspaceStatus.ERROR):
        await _refresh(_row(status), ready=1, monkeypatch=monkeypatch)
    assert published == []


async def test_serving_application_that_crashes_is_unhealthy(published, monkeypatch):
    await _refresh(_row(WorkspaceStatus.READY), ready=0, crash="OOMKilled after 4 restarts",
                   monkeypatch=monkeypatch)
    assert [e.verb for e in published] == ["unhealthy"]
    assert "OOMKilled" in published[0].data["reason"]


async def test_application_that_never_starts_is_failed(published, monkeypatch):
    await _refresh(_row(WorkspaceStatus.PROVISIONING), ready=0, crash="CrashLoopBackOff",
                   monkeypatch=monkeypatch)
    assert [(e.verb, e.data["kind"], e.data["step"]) for e in published] == [
        ("failed", "provision", "start")]


async def test_other_runtime_types_publish_no_application_event(published, monkeypatch):
    await _refresh(_row(WorkspaceStatus.READY, RuntimeType.DEVELOPMENT), ready=0,
                   crash="OOMKilled", monkeypatch=monkeypatch)
    await _refresh(_row(WorkspaceStatus.PROVISIONING, RuntimeType.DEVELOPMENT), ready=1,
                   monkeypatch=monkeypatch)
    assert published == []
