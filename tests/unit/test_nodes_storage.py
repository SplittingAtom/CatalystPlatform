"""Tests for GET /infrastructure/nodes/storage (per-node drive inventory)."""

import os

os.environ.setdefault("FEATURE_AUTH_ENABLED", "false")

from uuid import UUID  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from api.main import app  # noqa: E402
from api.middleware.permissions import require_super_admin  # noqa: E402
from models.auth import CurrentUser, PermissionMatrix  # noqa: E402


def _super_admin_user() -> CurrentUser:
    return CurrentUser(
        id=UUID("11111111-1111-1111-1111-111111111111"),
        supabase_id=None,
        email="admin@test.local",
        display_name="Admin",
        role=None,
        groups=[],
        is_super_admin=True,
        effective_permissions=PermissionMatrix(),
        is_service_account=False,
    )


@pytest.fixture
def client(monkeypatch):
    import api.routes.infrastructure_k8s as k8s_route

    monkeypatch.setattr(k8s_route, "get_infrastructure_mode", lambda: "k8s")
    app.dependency_overrides[require_super_admin] = _super_admin_user
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(require_super_admin, None)


def _series(instance, device, mountpoint, fstype, value):
    return {
        "metric": {"instance": instance, "device": device,
                   "mountpoint": mountpoint, "fstype": fstype},
        "value": float(value),
    }


GIB = 2 ** 30


def _patch_prometheus(monkeypatch, size_series, avail_series):
    import core.compute.prometheus as prom

    async def fake_instant(query, *, url=None):
        if "node_filesystem_size_bytes" in query:
            return size_series
        if "node_filesystem_avail_bytes" in query:
            return avail_series
        return []

    monkeypatch.setattr(prom, "fetch_instant", fake_instant)


def test_nodes_storage_joins_size_and_avail(client, monkeypatch):
    _patch_prometheus(
        monkeypatch,
        size_series=[
            _series("node-a", "/dev/sda1", "/var/lib/longhorn", "ext4", 400 * GIB),
            _series("node-a", "/dev/root", "/", "ext4", 100 * GIB),
            _series("node-b", "/dev/root", "/", "ext4", 100 * GIB),
        ],
        avail_series=[
            _series("node-a", "/dev/root", "/", "ext4", 25 * GIB),
            _series("node-a", "/dev/sda1", "/var/lib/longhorn", "ext4", 300 * GIB),
            # node-b avail intentionally missing -> treated as 0 free.
        ],
    )
    resp = client.get("/infrastructure/nodes/storage")
    assert resp.status_code == 200
    data = resp.json()
    assert data["available"] is True
    assert set(data["nodes"]) == {"node-a", "node-b"}

    a = data["nodes"]["node-a"]
    # Root mountpoint sorts first.
    assert [d["mountpoint"] for d in a] == ["/", "/var/lib/longhorn"]
    root = a[0]
    assert root["size_bytes"] == 100 * GIB
    assert root["avail_bytes"] == 25 * GIB
    assert root["used_bytes"] == 75 * GIB
    assert root["used_percent"] == 75.0

    b = data["nodes"]["node-b"][0]
    assert b["avail_bytes"] == 0
    assert b["used_percent"] == 100.0


def test_nodes_storage_unavailable_when_prometheus_down(client, monkeypatch):
    _patch_prometheus(monkeypatch, size_series=[], avail_series=[])
    resp = client.get("/infrastructure/nodes/storage")
    assert resp.status_code == 200
    assert resp.json() == {"available": False, "nodes": {}}


def test_nodes_storage_404_outside_k8s_mode(client, monkeypatch):
    import api.routes.infrastructure_k8s as k8s_route

    monkeypatch.setattr(k8s_route, "get_infrastructure_mode", lambda: "docker")
    assert client.get("/infrastructure/nodes/storage").status_code == 404
