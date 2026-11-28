"""GET /logs requires the logs module (reader) and a whitelisted source (CAT-280)."""

from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import health
from models.auth import CurrentUser, PermissionMatrix


def _user(*, super_admin=False, perms=None) -> CurrentUser:
    return CurrentUser(
        id=uuid4(), supabase_id=None, email="u@example.com", display_name="U",
        role=None, groups=[], is_super_admin=super_admin,
        effective_permissions=PermissionMatrix(perms or {}),
        is_service_account=False,
    )


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(health.router)
    return TestClient(app)


def _call(client, user, **params):
    async def fake_fetch(source, lines):
        return {"lines": ["x"], "count": 1, "source": source}

    with patch("api.middleware.permissions.is_auth_enabled", return_value=True), \
         patch("api.middleware.permissions.get_current_user", return_value=user), \
         patch.object(health, "_in_cluster", return_value=True), \
         patch.object(health, "_fetch_k8s_logs", fake_fetch):
        return client.get("/logs", params=params)


def test_user_without_logs_module_is_denied(client):
    assert _call(client, _user(), source="api").status_code == 403


def test_logs_reader_allowed(client):
    user = _user(perms={"logs": "reader"})
    assert _call(client, user, source="api").status_code == 200


def test_super_admin_allowed(client):
    assert _call(client, _user(super_admin=True), source="api").status_code == 200


def test_unknown_source_rejected(client):
    user = _user(super_admin=True)
    assert _call(client, user, source="supabase-db").status_code == 400
    assert _call(client, user, source="../etc/passwd").status_code == 400
