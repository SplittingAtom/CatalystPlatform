"""Tests for the infrastructure_mode feature flag and routing.

Covers:
- GET /infrastructure/status reports the current mode
- Docker endpoints 404 when mode != 'docker'
- K8s stub endpoints 404 when mode != 'k8s'
- K8s stubs return 501 when mode == 'k8s'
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
# K8s stub endpoints gated on mode == 'k8s'
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/infrastructure/nodes", "/infrastructure/pods", "/infrastructure/deployments"])
def test_k8s_stubs_404_when_mode_is_docker(monkeypatch, client_with_admin, path):
    _set_mode(monkeypatch, "docker")
    resp = client_with_admin.get(path)
    assert resp.status_code == 404
    assert "k8s mode" in resp.json()["detail"]


@pytest.mark.parametrize("path", ["/infrastructure/nodes", "/infrastructure/pods", "/infrastructure/deployments"])
def test_k8s_stubs_501_when_mode_is_k8s(monkeypatch, client_with_admin, path):
    _set_mode(monkeypatch, "k8s")
    resp = client_with_admin.get(path)
    assert resp.status_code == 501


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
