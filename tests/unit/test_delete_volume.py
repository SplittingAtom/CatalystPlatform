"""Storage-page volume deletion (`DELETE /volumes/{namespace}`).

Regression coverage for the fix where deleting an orphaned volume must also
hard-delete the `compute_workspaces` tombstone row — not just the namespace —
so the volume actually disappears from the Storage page instead of lingering
as an un-clearable orphaned record. Also pins the owner/admin + attached-volume
guards. Minimal app with dependency overrides; no DB / k8s.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.compute import native


class FakeRepo:
    def __init__(self, workspaces):
        self._workspaces = workspaces
        self.deleted_rows = []

    def list_workspaces_for_user(self, user_id, is_super_admin=False,
                                 include_terminated=False):
        return self._workspaces

    def delete_workspace_row(self, workspace_id):
        self.deleted_rows.append(workspace_id)


class FakeK8s:
    def __init__(self):
        self.deleted_namespaces = []

    async def delete_namespace(self, namespace):
        self.deleted_namespaces.append(namespace)


def _ws(*, status="terminated", owner_id=None, namespace="catalyst-ws-abc123",
        terminated_at=None):
    return SimpleNamespace(
        id=uuid4(), namespace=namespace, status=status, terminated_at=terminated_at,
        owner_id=owner_id or uuid4(),
    )


def _user(*, is_super_admin=False, user_id=None):
    return SimpleNamespace(id=user_id or uuid4(),
                           email="u@example.com",
                           is_super_admin=is_super_admin)


def _client(user, repo, k8s, monkeypatch):
    monkeypatch.setattr(native, "get_repository", lambda: repo)
    monkeypatch.setattr("core.compute.k8s_client.get_k8s_client", lambda: k8s)
    app = FastAPI()
    app.include_router(native.router)
    app.dependency_overrides[native.get_current_user] = lambda: user
    app.dependency_overrides[native.require_workspaces_enabled] = lambda: None
    return TestClient(app)


def test_delete_purges_row_and_namespace(monkeypatch):
    """Happy path: admin deletes a terminated volume -> 204, namespace torn
    down AND the tombstone row hard-deleted."""
    ws = _ws(status="terminated")
    repo, k8s = FakeRepo([ws]), FakeK8s()
    client = _client(_user(is_super_admin=True), repo, k8s, monkeypatch)

    r = client.delete(f"/volumes/{ws.namespace}")

    assert r.status_code == 204
    assert k8s.deleted_namespaces == [ws.namespace]
    assert repo.deleted_rows == [ws.id]  # the fix: row is purged, not just ns


def test_delete_owner_allowed(monkeypatch):
    owner = uuid4()
    ws = _ws(status="error", owner_id=owner, terminated_at=datetime.now(timezone.utc))
    repo, k8s = FakeRepo([ws]), FakeK8s()
    client = _client(_user(user_id=owner), repo, k8s, monkeypatch)

    r = client.delete(f"/volumes/{ws.namespace}")

    assert r.status_code == 204
    assert repo.deleted_rows == [ws.id]


def test_delete_unknown_namespace_404(monkeypatch):
    repo, k8s = FakeRepo([]), FakeK8s()
    client = _client(_user(is_super_admin=True), repo, k8s, monkeypatch)

    r = client.delete("/volumes/catalyst-ws-missing")

    assert r.status_code == 404
    assert repo.deleted_rows == []
    assert k8s.deleted_namespaces == []


def test_delete_not_owner_403(monkeypatch):
    ws = _ws(status="terminated")  # owned by someone else
    repo, k8s = FakeRepo([ws]), FakeK8s()
    client = _client(_user(is_super_admin=False), repo, k8s, monkeypatch)

    r = client.delete(f"/volumes/{ws.namespace}")

    assert r.status_code == 403
    assert repo.deleted_rows == []  # nothing purged when forbidden


@pytest.mark.parametrize("status", ["ready", "error"])
def test_delete_live_volume_409_not_purged(monkeypatch, status):
    """The volume of a Runtime nobody deleted must never be purged, also when
    the Runtime is failing (CAT-416)."""
    ws = _ws(status=status)
    repo, k8s = FakeRepo([ws]), FakeK8s()
    client = _client(_user(is_super_admin=True), repo, k8s, monkeypatch)

    r = client.delete(f"/volumes/{ws.namespace}")

    assert r.status_code == 409
    assert repo.deleted_rows == []
    assert k8s.deleted_namespaces == []
