"""Only a Runtime somebody deleted is purged with its volume (CAT-416).

ac-1  one in error that nobody deleted is never purged, whatever its age
ac-2  a deleted one still is, also when its deletion failed half-way
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from core.compute import reconciler
from core.compute.config import get_compute_settings
from core.compute.provisioner import WorkspaceProvisioner
from models.compute import Workspace, WorkspaceStatus
from services.compute import native

OLD = datetime.now(timezone.utc) - timedelta(days=30)
UP = SimpleNamespace(status=SimpleNamespace(ready_replicas=1))
DOWN = SimpleNamespace(status=SimpleNamespace(ready_replicas=0))


def runtime(status: str, *, deleted_at=None, locked=False) -> Workspace:
    return Workspace(
        id=uuid4(), slug="abc", name="acme-site--web", description=None, status=status,
        status_message=None, runtime_id=uuid4(), package_id=None, template_id=None, cpus=1.0,
        memory_mb=1024, storage_gb=5, namespace="catalyst-ws-abc", ingress_host=None,
        ssh_nodeport=None, locked=locked, owner_id=uuid4(), created_at=OLD, updated_at=OLD,
        ready_at=None, last_started_at=None, last_stopped_at=None, terminated_at=deleted_at,
        type="application")


class Repo(MagicMock):
    """One row, with the timestamps ComputeRepository keeps."""

    def hold(self, ws):
        self.row, self.purged = ws, False
        self.get_reaper_config.return_value = {"orphan_retention_hours": 48}
        self.get_workspace.side_effect = lambda _id: self.row
        self.list_workspaces_for_user.side_effect = lambda *a, include_terminated=False, **k: (
            [] if self.purged or (self.row.status == "terminated" and not include_terminated)
            else [self.row])
        self.update_workspace_status.side_effect = self._update
        self.delete_workspace_row.side_effect = lambda _id: setattr(self, "purged", True)
        self.renew_lake_keys.return_value = 0
        return self

    def _update(self, _id, status, status_message=None, terminated_at_now=False,
                clear_terminated_at=False, **_):
        now = datetime.now(timezone.utc)
        change = {"status": status, "status_message": status_message, "updated_at": now}
        if terminated_at_now or clear_terminated_at:
            change["terminated_at"] = now if terminated_at_now else None
        self.row = self.row.model_copy(update=change)

    def age(self):
        """Three days pass."""
        then = datetime.now(timezone.utc) - timedelta(days=3)
        self.row = self.row.model_copy(update={
            "updated_at": then, "terminated_at": self.row.terminated_at and then})


def cluster(deployment=DOWN):
    k8s = AsyncMock()
    k8s.read_workspace_deployment.return_value = deployment
    k8s.read_workspace_pod.return_value = None
    k8s.cluster_metrics.return_value = {}
    return k8s


def sweep(repo, k8s) -> bool:
    asyncio.run(reconciler.reconcile_once(repo, k8s, orphan_cleanup=False))
    return repo.purged


def provisioner(repo, k8s) -> WorkspaceProvisioner:
    p = WorkspaceProvisioner(repository=repo, k8s=k8s, settings=get_compute_settings())
    p._lake_repo = MagicMock()
    p._purge_favorites = MagicMock()
    return p


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(reconciler, "refresh_tls_copies", AsyncMock(return_value=(0, 0)))


# ── ac-1 ─────────────────────────────────────────────────────────────────────

def test_a_failing_runtime_nobody_deleted_is_never_purged():
    k8s = cluster()
    assert sweep(Repo().hold(runtime("error")), k8s) is False
    k8s.delete_namespace.assert_not_awaited()


@pytest.mark.parametrize("status, deleted_at, locked, purged", [
    ("terminated", OLD, False, True),
    ("terminated", OLD, True, False),
    ("error", OLD, False, True),
    ("error", OLD, True, False),
    ("terminating", OLD, False, True),
    ("terminating", datetime.now(timezone.utc), False, False),
    ("error", datetime.now(timezone.utc), False, False),
])
def test_what_is_purged_after_the_retention_time(status, deleted_at, locked, purged):
    assert sweep(Repo().hold(runtime(status, deleted_at=deleted_at, locked=locked)),
                 cluster()) is purged


# ── ac-2: a deletion that fails half-way ─────────────────────────────────────

@pytest.mark.parametrize("left", [DOWN, None], ids=["workload-left", "workload-gone"])
def test_a_deletion_that_failed_is_purged_after_the_retention_time(left):
    repo, k8s = Repo().hold(runtime("ready")), cluster(left)
    k8s.delete_workspace_workload.side_effect = ConnectionError("api server away")
    with pytest.raises(ConnectionError):
        asyncio.run(provisioner(repo, k8s).delete_workspace(repo.row.id, uuid4()))
    assert repo.row.status == "error" and repo.row.terminated_at is not None
    assert sweep(repo, k8s) is False        # the retention time counts from the request
    repo.age()
    assert sweep(repo, k8s) is True


def test_a_deletion_cut_off_by_a_restart_of_compute_is_finished():
    repo, k8s = Repo().hold(runtime("ready")), cluster(None)
    k8s.delete_workspace_workload.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(provisioner(repo, k8s).delete_workspace(repo.row.id, uuid4()))
    assert repo.row.status == "terminating"
    k8s.delete_workspace_workload.side_effect = None
    assert sweep(repo, k8s) is False
    assert repo.row.status == "terminated"  # not "stopped", which is never purged
    repo.age()
    assert sweep(repo, k8s) is True


def test_a_runtime_that_serves_again_after_a_failed_deletion_is_not_deleted():
    repo, k8s = Repo().hold(runtime("error", deleted_at=datetime.now(timezone.utc))), cluster(UP)
    sweep(repo, k8s)
    assert repo.row.status == "ready" and repo.row.terminated_at is None
    repo.row = repo.row.model_copy(update={"status": WorkspaceStatus.ERROR})  # crashes later
    k8s.read_workspace_deployment.return_value = DOWN
    repo.age()
    assert sweep(repo, k8s) is False


def test_stopping_after_a_failed_deletion_keeps_the_volume():
    repo, k8s = Repo().hold(runtime("error", deleted_at=OLD)), cluster()
    k8s.delete_workspace_workload.side_effect = ConnectionError("api server away")
    with pytest.raises(ConnectionError):
        asyncio.run(provisioner(repo, k8s).stop_workspace(repo.row.id, uuid4()))
    repo.age()
    assert repo.row.status == "error" and sweep(repo, k8s) is False


# ── The Storage page ─────────────────────────────────────────────────────────

def test_the_storage_page_offers_and_purges_only_deleted_runtimes(monkeypatch):
    failing, half, gone = (runtime("error"), runtime("error", deleted_at=OLD),
                           runtime("terminated", deleted_at=OLD))
    repo, k8s = MagicMock(), AsyncMock()
    repo.list_workspaces_for_user.return_value = [failing, half, gone]
    repo.get_reaper_config.return_value = {"orphan_retention_hours": 48}
    monkeypatch.setattr(native, "get_repository", lambda: repo)
    monkeypatch.setattr("core.compute.k8s_client.get_k8s_client", lambda: k8s)
    admin = SimpleNamespace(id=uuid4(), is_super_admin=True)

    listed = asyncio.run(native.list_volumes(admin, None))
    assert [(v["orphaned"], v["reap_at"] is not None) for v in listed] == [
        (False, False), (True, True), (True, True)]
    assert asyncio.run(native.volumes_summary(admin, None))["orphaned_count"] == 2
    assert asyncio.run(native.purge_orphaned_volumes(admin, None))["purged"] == 2
    assert [c.args[0] for c in repo.delete_workspace_row.call_args_list] == [half.id, gone.id]
