"""Round 3 (perceived readiness latency):

1. The list endpoint (what the UI grid polls every 5s) must opportunistically
   reconcile rows in transitional states — otherwise a runtime that is ready
   in ~20s shows `provisioning` for up to 60s (the reconciler tick).
2. The READY transition must publish a `compute.runtime.ready` event so SSE
   consumers can push readiness instantly.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from core.compute.config import get_compute_settings
from core.compute.provisioner import WorkspaceProvisioner
from models.compute import Workspace, WorkspaceStatus
from services.compute import runtimes as runtimes_module


def _workspace(status, slug):
    now = datetime.now(timezone.utc)
    return Workspace(
        id=uuid4(), slug=slug, name=slug, description=None,
        status=status, status_message=None,
        runtime_id=uuid4(), package_id=None, template_id=None,
        cpus=1.0, memory_mb=1024, storage_gb=5,
        namespace=f"catalyst-ws-{slug}", ingress_host=None, ssh_nodeport=None,
        locked=False, owner_id=uuid4(),
        created_at=now - timedelta(seconds=30), updated_at=now, ready_at=None,
        last_started_at=None, last_stopped_at=None, terminated_at=None,
    )


async def test_list_refreshes_only_transitioning_rows(monkeypatch):
    provisioning = _workspace(WorkspaceStatus.PROVISIONING, "trans-1")
    ready = _workspace(WorkspaceStatus.READY, "ready-1")
    stopped = _workspace(WorkspaceStatus.STOPPED, "stopped-1")

    class _Repo:
        def list_workspaces_for_user(self, *a, **kw):
            return [provisioning, ready, stopped]

    refreshed_ids = []

    class _Provisioner:
        async def refresh_workspace_runtime_status(self, ws_id):
            refreshed_ids.append(ws_id)
            return provisioning.model_copy(
                update={"status": WorkspaceStatus.READY}
            )

    monkeypatch.setattr(runtimes_module, "get_repository", lambda: _Repo())
    monkeypatch.setattr(
        runtimes_module.ws_routes, "get_provisioner", lambda: _Provisioner()
    )

    user = SimpleNamespace(id=provisioning.owner_id, is_super_admin=False)
    result = await runtimes_module._list_runtimes(False, user)

    assert refreshed_ids == [provisioning.id], (
        "only transitional rows should be refreshed on list"
    )
    by_slug = {r["slug"]: r for r in result}
    assert by_slug["trans-1"]["status"] == WorkspaceStatus.READY, (
        "the list response must reflect the refreshed status"
    )


async def test_list_refresh_failure_does_not_break_listing(monkeypatch):
    provisioning = _workspace(WorkspaceStatus.PROVISIONING, "trans-2")

    class _Repo:
        def list_workspaces_for_user(self, *a, **kw):
            return [provisioning]

    class _Provisioner:
        async def refresh_workspace_runtime_status(self, ws_id):
            raise RuntimeError("k8s down")

    monkeypatch.setattr(runtimes_module, "get_repository", lambda: _Repo())
    monkeypatch.setattr(
        runtimes_module.ws_routes, "get_provisioner", lambda: _Provisioner()
    )
    user = SimpleNamespace(id=provisioning.owner_id, is_super_admin=False)
    result = await runtimes_module._list_runtimes(False, user)
    assert result[0]["slug"] == "trans-2"
    assert result[0]["status"] == WorkspaceStatus.PROVISIONING


async def test_ready_transition_publishes_ready_event(monkeypatch):
    ws = _workspace(WorkspaceStatus.PROVISIONING, "evt-1")

    class _Repo:
        def __init__(self):
            self._ws = ws

        def get_workspace(self, _id):
            return self._ws

        def update_workspace_status(self, _id, status, **kw):
            self._ws = self._ws.model_copy(update={"status": status})

        def set_provision_phase(self, _id, phase):
            pass

    class _K8s:
        async def read_workspace_deployment(self, namespace, slug):
            return SimpleNamespace(status=SimpleNamespace(ready_replicas=1))

        async def read_ssh_nodeport(self, namespace, slug):
            return None

    published = []

    def _fake_publish(verb, slug, ws_id, **kw):
        published.append((verb, slug))

    import core.event_publishers
    monkeypatch.setattr(
        core.event_publishers, "publish_runtime_event", _fake_publish
    )

    repo = _Repo()
    prov = WorkspaceProvisioner(
        repository=repo, k8s=_K8s(), settings=get_compute_settings(),
    )
    refreshed = await prov.refresh_workspace_runtime_status(ws.id)
    assert refreshed.status == WorkspaceStatus.READY
    assert ("ready", "evt-1") in published
