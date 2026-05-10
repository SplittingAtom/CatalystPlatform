"""Tests for the infrastructure_mode feature flag and routing.

Covers:
- GET /infrastructure/status reports the current mode
- Docker endpoints 404 when mode != 'docker'
- K8s endpoints 404 when mode != 'k8s'
- K8s endpoints return real shapes (with k8s_inventory mocked) when mode == 'k8s'
"""

import os

# Disable auth before importing the app so route-level checks are reachable.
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
def client_with_admin():
    """TestClient that bypasses super_admin auth."""
    app.dependency_overrides[require_super_admin] = _super_admin_user
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(require_super_admin, None)


@pytest.fixture(autouse=True)
def _stub_probes(monkeypatch):
    """Avoid touching the real Docker daemon or k8s API in tests."""
    import api.routes.infrastructure_k8s as k8s_route

    async def fake_k8s_probe():
        return False, None

    monkeypatch.setattr(k8s_route, "_probe_k8s", fake_k8s_probe)
    monkeypatch.setattr(k8s_route, "_probe_docker", lambda: (False, None))


def _set_mode(monkeypatch, mode: str) -> None:
    """Pin the active mode across both route modules."""
    import api.routes.infrastructure as docker_route
    import api.routes.infrastructure_k8s as k8s_route

    monkeypatch.setattr(docker_route, "get_infrastructure_mode", lambda: mode)
    monkeypatch.setattr(k8s_route, "get_infrastructure_mode", lambda: mode)


# ---------------------------------------------------------------------------
# /infrastructure/status
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["disabled", "docker", "k8s"])
def test_status_reports_current_mode(monkeypatch, mode):
    _set_mode(monkeypatch, mode)
    client = TestClient(app)
    resp = client.get("/infrastructure/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["mode"] == mode
    assert body["enabled"] == (mode != "disabled")


# ---------------------------------------------------------------------------
# Docker endpoints gated on mode == 'docker'
# ---------------------------------------------------------------------------


def test_docker_stacks_404_when_mode_is_k8s(monkeypatch, client_with_admin):
    _set_mode(monkeypatch, "k8s")
    resp = client_with_admin.get("/infrastructure/stacks")
    assert resp.status_code == 404
    assert "docker mode" in resp.json()["detail"]


def test_docker_stacks_404_when_mode_is_disabled(monkeypatch, client_with_admin):
    _set_mode(monkeypatch, "disabled")
    resp = client_with_admin.get("/infrastructure/stacks")
    assert resp.status_code == 404


def test_docker_stacks_passes_gate_when_mode_is_docker(monkeypatch, client_with_admin):
    """In docker mode the gate passes; underlying DockerService is mocked out."""
    _set_mode(monkeypatch, "docker")
    import api.routes.infrastructure as docker_route

    monkeypatch.setattr(docker_route.DockerService, "list_stacks", lambda: [])
    resp = client_with_admin.get("/infrastructure/stacks")
    assert resp.status_code == 200
    assert resp.json() == {"stacks": [], "count": 0}


# ---------------------------------------------------------------------------
# K8s endpoints gated on mode == 'k8s'
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/infrastructure/namespaces",
        "/infrastructure/nodes",
        "/infrastructure/pods",
        "/infrastructure/deployments",
        "/infrastructure/pods/catalyst/api-abc",
        "/infrastructure/pods/catalyst/api-abc/logs",
    ],
)
def test_k8s_endpoints_404_when_mode_is_docker(monkeypatch, client_with_admin, path):
    _set_mode(monkeypatch, "docker")
    resp = client_with_admin.get(path)
    assert resp.status_code == 404
    assert "k8s mode" in resp.json()["detail"]


def _patch_inventory(monkeypatch, **fakes):
    """Replace selected k8s_inventory functions with stand-ins."""
    from api.services import k8s_inventory

    for name, value in fakes.items():
        monkeypatch.setattr(k8s_inventory, name, value)


def test_k8s_namespaces(monkeypatch, client_with_admin):
    _set_mode(monkeypatch, "k8s")

    async def fake():
        return [{"name": "catalyst", "status": "Active", "age_seconds": 100, "labels": {}}]

    _patch_inventory(monkeypatch, list_namespaces=fake)
    resp = client_with_admin.get("/infrastructure/namespaces")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 1
    assert body["namespaces"][0]["name"] == "catalyst"


def test_k8s_nodes(monkeypatch, client_with_admin):
    _set_mode(monkeypatch, "k8s")

    async def fake():
        return [{
            "name": "compute1", "status": "Ready", "roles": ["control-plane"],
            "age_seconds": 1000, "internal_ip": "10.0.0.1",
            "kubelet_version": "v1.34.6+k3s1", "os_image": "Ubuntu 24.04",
            "kernel_version": "6.8.0", "container_runtime": "containerd://2.2.2",
            "capacity_cpu": "8", "capacity_memory": "16Gi",
            "allocatable_cpu": "7800m", "allocatable_memory": "15Gi",
        }]

    _patch_inventory(monkeypatch, list_nodes=fake)
    resp = client_with_admin.get("/infrastructure/nodes")
    assert resp.status_code == 200
    body = resp.json()
    assert body["nodes"][0]["roles"] == ["control-plane"]
    assert body["nodes"][0]["kubelet_version"] == "v1.34.6+k3s1"


def test_k8s_deployments_filters_by_namespace(monkeypatch, client_with_admin):
    _set_mode(monkeypatch, "k8s")
    seen: dict = {}

    async def fake(namespace=None):
        seen["namespace"] = namespace
        return []

    _patch_inventory(monkeypatch, list_deployments=fake)
    resp = client_with_admin.get("/infrastructure/deployments?namespace=catalyst")
    assert resp.status_code == 200
    assert seen["namespace"] == "catalyst"


def test_k8s_pods_passes_filters(monkeypatch, client_with_admin):
    _set_mode(monkeypatch, "k8s")
    seen: dict = {}

    async def fake(namespace=None, status=None):
        seen["namespace"] = namespace
        seen["status"] = status
        return [{
            "name": "api-abc", "namespace": "catalyst",
            "phase": "Running", "status": "Running", "ready": "1/1",
            "restart_count": 0, "age_seconds": 60, "node": "compute1",
            "pod_ip": "10.42.0.10", "containers": 1,
        }]

    _patch_inventory(monkeypatch, list_pods=fake)
    resp = client_with_admin.get("/infrastructure/pods?namespace=catalyst&status=Running")
    assert resp.status_code == 200
    assert seen == {"namespace": "catalyst", "status": "Running"}
    assert resp.json()["pods"][0]["name"] == "api-abc"


def test_k8s_pod_details_404_when_missing(monkeypatch, client_with_admin):
    _set_mode(monkeypatch, "k8s")

    async def fake(namespace, name):
        return None

    _patch_inventory(monkeypatch, get_pod=fake)
    resp = client_with_admin.get("/infrastructure/pods/catalyst/missing-pod")
    assert resp.status_code == 404


def test_k8s_pod_details(monkeypatch, client_with_admin):
    _set_mode(monkeypatch, "k8s")

    async def fake(namespace, name):
        return {
            "name": name, "namespace": namespace,
            "phase": "Running", "status": "Running", "ready": "1/1",
            "restart_count": 2, "age_seconds": 100, "node": "compute1",
            "pod_ip": "10.42.0.10", "containers": 1,
            "container_statuses": [
                {"name": "api", "image": "img:1", "ready": True,
                 "restart_count": 2, "state": "running", "state_reason": None}
            ],
            "init_container_statuses": [],
            "conditions": [],
            "labels": {"app": "api"},
            "annotations": {},
            "node_selector": {},
            "qos_class": "Burstable",
            "start_time": "2026-05-10T00:00:00+00:00",
        }

    _patch_inventory(monkeypatch, get_pod=fake)
    resp = client_with_admin.get("/infrastructure/pods/catalyst/api-abc")
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "api-abc"
    assert body["container_statuses"][0]["ready"] is True


def test_k8s_pod_logs(monkeypatch, client_with_admin):
    _set_mode(monkeypatch, "k8s")

    async def fake(**kwargs):
        return "line1\nline2\nline3"

    _patch_inventory(monkeypatch, get_pod_logs=fake)
    resp = client_with_admin.get("/infrastructure/pods/catalyst/api-abc/logs?tail=50")
    assert resp.status_code == 200
    body = resp.json()
    assert body["lines"] == 3
    assert body["pod"] == "api-abc"


def test_k8s_pod_logs_404_when_missing(monkeypatch, client_with_admin):
    _set_mode(monkeypatch, "k8s")

    async def fake(**kwargs):
        return None

    _patch_inventory(monkeypatch, get_pod_logs=fake)
    resp = client_with_admin.get("/infrastructure/pods/catalyst/missing/logs")
    assert resp.status_code == 404


def test_k8s_invalid_namespace_name_400(monkeypatch, client_with_admin):
    _set_mode(monkeypatch, "k8s")
    resp = client_with_admin.get("/infrastructure/pods?namespace=../etc")
    assert resp.status_code == 400


def test_k8s_api_failure_returns_503(monkeypatch, client_with_admin):
    _set_mode(monkeypatch, "k8s")

    async def fake():
        raise RuntimeError("connection refused")

    _patch_inventory(monkeypatch, list_namespaces=fake)
    resp = client_with_admin.get("/infrastructure/namespaces")
    assert resp.status_code == 503


# ---------------------------------------------------------------------------
# is_feature_enabled('infrastructure_enabled') back-compat shim
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "mode,expected",
    [("disabled", False), ("docker", True), ("k8s", True)],
)
def test_legacy_feature_flag_shim(monkeypatch, mode, expected):
    from config import settings

    monkeypatch.setattr(settings, "get_infrastructure_mode", lambda strict=False: mode)
    assert settings.is_feature_enabled("infrastructure_enabled") is expected
