"""CAT-197: POST /auth/introspect on the real application (api.main:app).

Auth is ENABLED here: the endpoint must be reachable through the real
middleware stack (public path, so an inactive token gets 200, not a 401), and
an active credential must resolve with registry-backed scope.
"""

import os
from datetime import datetime
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

import api.middleware.auth as authmod
from api.middleware.rate_limit import SlidingWindowRateLimiter
from core.identity import reset_identity_provider, set_identity_provider
from models.auth import AccessLevel, PermissionMatrix, User
from tests.unit.identity_fakes import FakeIdentityProvider

_TS = datetime(2026, 1, 1)


class _Repo:
    def __init__(self):
        self.users = {}

    def get_user_by_supabase_id(self, external_id):
        return self.users.get(external_id)

    def sync_external_identity(self, external_id, email, display_name=None):
        return None

    def update_last_login(self, user_id):
        pass

    def validate_api_key(self, key):
        return None


@pytest.fixture
def app_env(monkeypatch):
    import api.routes.auth_introspect as introspect_routes

    os.environ.setdefault("CATALOG_DB_PATH", ":memory:")
    provider = FakeIdentityProvider()
    set_identity_provider(provider)
    repo = _Repo()
    monkeypatch.setattr(authmod.AuthMiddleware, "_get_auth_repository", lambda self: repo)
    monkeypatch.setattr(introspect_routes, "_introspect_rate_limiter",
                        SlidingWindowRateLimiter(requests_per_minute=1000, requests_per_hour=10000))
    monkeypatch.setattr(introspect_routes, "_introspect_failure_limiter",
                        SlidingWindowRateLimiter(requests_per_minute=1000, requests_per_hour=10000))
    with patch("api.middleware.auth.is_auth_enabled", return_value=True), \
         patch("api.middleware.auth.is_dev_super_admin_bypass", return_value=False):
        from api.main import app
        yield TestClient(app), provider, repo
    reset_identity_provider()


def test_route_is_registered_and_public(app_env):
    client, _, _ = app_env
    r = client.post("/auth/introspect", json={"token": "garbage"})
    assert r.status_code == 200
    assert r.json() == {"active": False}


def test_missing_credential_is_400(app_env):
    client, _, _ = app_env
    assert client.post("/auth/introspect").status_code == 400


def test_active_jwt_through_the_real_stack(app_env):
    client, provider, repo = app_env
    account = provider.add_account("ada@x.test", "pw-123456789012")
    user = User(
        email=account.email, display_name="Ada", id=uuid4(),
        supabase_id=UUID(account.external_id), role_id=None, role=None, is_active=True,
        is_super_admin=False, last_login_at=None, groups=[],
        effective_permissions=PermissionMatrix({"query": AccessLevel.READER}),
        created_at=_TS, updated_at=_TS,
    )
    repo.users[UUID(account.external_id)] = user

    body = client.post(
        "/auth/introspect", headers={"Authorization": f"Bearer {provider.token_for(account)}"}
    ).json()

    assert body["active"] is True
    assert body["sub"] == str(user.id)
    assert body["scope"] == "query:read"
    assert isinstance(authmod.get_credential_resolver(), authmod.AuthMiddleware)


def test_openapi_documents_the_endpoint(app_env):
    client, _, _ = app_env
    assert "/auth/introspect" in client.get("/openapi.json").json()["paths"]
