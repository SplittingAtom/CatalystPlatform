"""CAT-281: reactor routes are authorized; reactor-facing routes need the reactor token."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import reactors
from core.reactor_endpoint import ReactorEndpointError, validate_reactor_endpoint
from models.auth import AccessLevel, CurrentUser, PermissionMatrix

TOKEN = "reactor_secret-token"
REACTOR_UUID = uuid4()
BODY = {"reactor_id": "r1", "name": "R", "endpoint": "http://reactor.svc:9100"}


def _user(super_admin: bool) -> CurrentUser:
    return CurrentUser(
        id=uuid4(), supabase_id=None, email="u@example.com", display_name="U", role=None,
        groups=[], is_super_admin=super_admin, effective_permissions=PermissionMatrix({}),
        is_service_account=False,
    )


def _reactor_row():
    return SimpleNamespace(
        id=REACTOR_UUID, reactor_id="r1", name="R", endpoint="http://reactor.svc:9100",
        status="active", capabilities={}, version=None, last_heartbeat_at=None, current_jobs=0,
        memory_used_mb=None, cpu_percent=None, jobs_completed=0, jobs_failed=0,
        consecutive_failures=0, api_token=TOKEN, registered_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )


@pytest.fixture
def ctx():
    repo = MagicMock()
    repo.get_reactor.return_value = _reactor_row()
    repo.register_reactor.return_value = {
        "registered": True, "reactor_id": "r1", "heartbeat_interval_seconds": 30, "api_token": "new",
    }
    app = FastAPI()
    app.include_router(reactors.router)
    app.dependency_overrides[reactors.get_repository] = lambda: repo
    app.dependency_overrides[reactors.get_log_service] = lambda: MagicMock()
    return SimpleNamespace(app=app, repo=repo, client=TestClient(app))


def _as(user):
    return [
        patch("api.middleware.permissions.is_auth_enabled", return_value=True),
        patch("api.middleware.permissions.get_current_user", return_value=user),
        patch("api.routes.reactors.is_auth_enabled", return_value=True),
        patch("api.routes.reactors.get_current_user", return_value=user),
    ]


def _call(ctx, user, method, url, **kw):
    patches = _as(user)
    for p in patches:
        p.start()
    try:
        return getattr(ctx.client, method)(url, **kw)
    finally:
        for p in patches:
            p.stop()


class TestRegistration:
    def test_non_admin_cannot_register_new_reactor(self, ctx):
        ctx.repo.get_reactor.return_value = None
        r = _call(ctx, _user(False), "post", "/reactors/register", json=BODY)
        assert r.status_code == 403
        ctx.repo.register_reactor.assert_not_called()

    def test_admin_can_register(self, ctx):
        ctx.repo.get_reactor.return_value = None
        r = _call(ctx, _user(True), "post", "/reactors/register", json=BODY)
        assert r.status_code == 200

    def test_existing_reactor_not_overwritten_without_token(self, ctx):
        r = _call(ctx, _user(False), "post", "/reactors/register", json=BODY)
        assert r.status_code == 403
        ctx.repo.register_reactor.assert_not_called()

    def test_existing_reactor_wrong_token(self, ctx):
        r = _call(ctx, _user(False), "post", "/reactors/register", json=BODY,
                  headers={"X-Reactor-Token": "nope"})
        assert r.status_code == 403
        ctx.repo.register_reactor.assert_not_called()

    def test_existing_reactor_right_token(self, ctx):
        r = _call(ctx, _user(False), "post", "/reactors/register", json=BODY,
                  headers={"X-Reactor-Token": TOKEN})
        assert r.status_code == 200

    @pytest.mark.parametrize("endpoint", [
        "http://169.254.169.254/latest", "file:///etc/passwd", "http://127.0.0.1:9100",
        "ftp://x.example.com", "http://user:pw@x.example.com", "http://metadata.google.internal",
    ])
    def test_bad_endpoint_rejected(self, ctx, endpoint):
        r = _call(ctx, _user(True), "post", "/reactors/register", json={**BODY, "endpoint": endpoint})
        assert r.status_code == 400
        ctx.repo.register_reactor.assert_not_called()


class TestEndpointValidator:
    def test_accepts_cluster_and_private_hosts(self):
        for url in ("http://reactor.svc:9100", "https://r.example.com", "http://10.1.2.3:9100"):
            assert validate_reactor_endpoint(url) == url

    @pytest.mark.parametrize("url", ["http://[fd00:ec2::254]/", "http://0.0.0.0", "http:///x", "gopher://a"])
    def test_rejects(self, url):
        with pytest.raises(ReactorEndpointError):
            validate_reactor_endpoint(url)


class TestAdminRoutes:
    @pytest.mark.parametrize("method,url,kw", [
        ("post", "/reactors/workloads", {"json": {"job_type": "query", "input": {"type": "query"}, "output": {"type": "return"}}}),
        ("get", "/reactors/workloads", {}),
        ("post", "/reactors/workloads/w1/cancel", {}),
        ("post", "/reactors/maintenance/dispatch-pending", {}),
        ("put", "/reactors/r1", {"json": {"name": "x"}}),
        ("post", "/reactors/r1/drain", {}),
        ("delete", "/reactors/r1?permanent=true", {}),
    ])
    def test_non_admin_denied(self, ctx, method, url, kw):
        r = _call(ctx, _user(False), method, url, **kw)
        assert r.status_code == 403


class TestReactorFacing:
    def test_heartbeat_needs_token(self, ctx):
        r = _call(ctx, _user(False), "post", "/reactors/r1/heartbeat", json={})
        assert r.status_code == 401
        ctx.repo.reactor_heartbeat.assert_not_called()

    def test_heartbeat_wrong_token(self, ctx):
        r = _call(ctx, _user(True), "post", "/reactors/r1/heartbeat", json={},
                  headers={"X-Reactor-Token": "bad"})
        assert r.status_code == 401

    def test_heartbeat_with_token(self, ctx):
        ctx.repo.reactor_heartbeat.return_value = True
        r = _call(ctx, _user(False), "post", "/reactors/r1/heartbeat", json={},
                  headers={"X-Reactor-Token": TOKEN})
        assert r.status_code == 200

    def test_complete_callback_needs_token(self, ctx):
        body = {"workload_id": "w1", "reactor_id": "r1", "status": "success",
                "started_at": "2026-01-01T00:00:00Z", "completed_at": "2026-01-01T00:00:01Z",
                "duration_ms": 1}
        r = _call(ctx, _user(True), "post", "/reactors/callback/complete", json=body)
        assert r.status_code == 401
        ctx.repo.complete_workload.assert_not_called()

    def test_callback_from_other_reactor_than_assigned_denied(self, ctx):
        ctx.repo.get_workload.return_value = SimpleNamespace(id=uuid4(), reactor_id=uuid4())
        body = {"workload_id": "w1", "reactor_id": "r1", "status": "running", "progress_percent": 5}
        r = _call(ctx, _user(False), "post", "/reactors/callback/progress", json=body,
                  headers={"X-Reactor-Token": TOKEN})
        assert r.status_code == 403
        ctx.repo.update_workload_progress.assert_not_called()


def test_get_reactor_hides_token(ctx, monkeypatch):
    monkeypatch.setenv("ROUTE_PERMISSIONS", "enforce")
    assert _call(ctx, _user(False), "get", "/reactors/r1").status_code == 403
    grants = PermissionMatrix({"configurations": AccessLevel.READER})
    reader = _user(False).model_copy(update={"effective_permissions": grants})
    r = _call(ctx, reader, "get", "/reactors/r1")
    assert r.status_code == 200
    assert "api_token" not in r.json() or r.json()["api_token"] is None
