"""CAT-196: prove the IdentityProvider seam with a fake provider.

A FakeIdentityProvider (no Supabase, no GoTrue, no httpx) is installed via the
factory override, then the real AuthMiddleware and the real /auth routes are
driven through it.
"""

import hashlib
import hmac
from datetime import datetime
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import api.middleware.auth as authmod
import api.routes.auth as auth_routes
from core.identity import reset_identity_provider, set_identity_provider
from models.auth import ChangePasswordRequest, CurrentUser, PermissionMatrix, User
from tests.unit.identity_fakes import FakeIdentityProvider

_TS = datetime(2026, 1, 1)


@pytest.fixture
def fake():
    provider = FakeIdentityProvider()
    set_identity_provider(provider)
    yield provider
    reset_identity_provider()


def _db_user(external_id: str, email: str, active: bool = True) -> User:
    return User(
        email=email, display_name="Fake", id=uuid4(), supabase_id=UUID(external_id),
        role_id=None, role=None, is_active=active, is_super_admin=False,
        last_login_at=None, groups=[], effective_permissions=PermissionMatrix({}),
        created_at=_TS, updated_at=_TS,
    )


class FakeRepo:
    def __init__(self, users=None):
        self.users = dict(users or {})
        self.synced = []

    def get_user_by_supabase_id(self, external_id):
        return self.users.get(external_id)

    def sync_external_identity(self, external_id, email, display_name=None, email_verified=False):
        self.synced.append((external_id, email, display_name))
        user = _db_user(str(external_id), email)
        self.users[external_id] = user
        return user

    def update_last_login(self, user_id):
        pass


# --------------------------------------------------------------------------
# Middleware through the fake
# --------------------------------------------------------------------------

@pytest.fixture
def app_client(monkeypatch):
    repo = FakeRepo()
    monkeypatch.setattr(authmod, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(authmod, "is_dev_super_admin_bypass", lambda: False)
    monkeypatch.setattr(authmod.AuthMiddleware, "_get_auth_repository", lambda self: repo)

    async def no_mode(self, module):
        return None

    monkeypatch.setattr(authmod.AuthMiddleware, "_get_module_auth_mode", no_mode)

    app = FastAPI()
    app.add_middleware(authmod.AuthMiddleware)

    @app.get("/catalog/whoami")
    def whoami(request: Request):
        user = request.state.user
        return {"email": user.email, "supabase_id": str(user.supabase_id)}

    return TestClient(app), repo


class TestMiddlewareSeam:
    def test_valid_fake_token_authenticates_and_syncs(self, fake, app_client):
        client, repo = app_client
        account = fake.add_account("seam@x.io", "pw", display_name="Seam")
        resp = client.get("/catalog/whoami",
                          headers={"Authorization": f"Bearer {fake.token_for(account)}"})
        assert resp.status_code == 200
        assert resp.json() == {"email": "seam@x.io", "supabase_id": account.external_id}
        assert repo.synced == [(UUID(account.external_id), "seam@x.io", "Seam")]
        assert ("validate_token", fake.token_for(account)) in fake.calls

    def test_invalid_fake_token_is_401(self, fake, app_client):
        client, _ = app_client
        resp = client.get("/catalog/whoami", headers={"Authorization": "Bearer nope"})
        assert resp.status_code == 401

    def test_expired_fake_token_is_401(self, fake, app_client):
        client, _ = app_client
        account = fake.add_account("e@x.io", "pw")
        fake.expired_tokens = frozenset({fake.token_for(account)})
        resp = client.get("/catalog/whoami",
                          headers={"Authorization": f"Bearer {fake.token_for(account)}"})
        assert resp.status_code == 401

    def test_non_uuid_subject_is_rejected(self, fake, app_client):
        client, repo = app_client
        account = fake.add_account("n@x.io", "pw", external_id="not-a-uuid")
        resp = client.get("/catalog/whoami",
                          headers={"Authorization": f"Bearer {fake.token_for(account)}"})
        assert resp.status_code == 401 and repo.synced == []

    def test_provider_error_fails_closed(self, fake, app_client, monkeypatch):
        client, _ = app_client

        def boom(token):
            raise RuntimeError("idp down")

        monkeypatch.setattr(fake, "validate_token", boom)
        resp = client.get("/catalog/whoami", headers={"Authorization": "Bearer x"})
        assert resp.status_code == 401

    def test_factory_misconfiguration_fails_closed(self, app_client, monkeypatch):
        client, _ = app_client
        from core.identity import UnknownIdentityProviderError

        def broken():
            raise UnknownIdentityProviderError("bad")

        monkeypatch.setattr(authmod, "get_supabase_client", broken)
        resp = client.get("/catalog/whoami", headers={"Authorization": "Bearer x"})
        assert resp.status_code == 401

    def test_validate_jwt_token_uses_provider(self, fake):
        account = fake.add_account("v@x.io", "pw")
        payload = authmod.validate_jwt_token(fake.token_for(account))
        assert payload["sub"] == account.external_id
        with pytest.raises(ValueError):
            authmod.validate_jwt_token("bad")

    def test_sync_returning_none_is_rejected_and_not_cached(self, fake, monkeypatch):
        import asyncio

        account = fake.add_account("none@x.io", "pw")
        repo = MagicMock()
        repo.get_user_by_supabase_id.return_value = None
        repo.sync_external_identity.return_value = None
        mw = authmod.AuthMiddleware(app=MagicMock())
        monkeypatch.setattr(mw, "_get_auth_repository", lambda: repo)
        token = fake.token_for(account)
        assert asyncio.run(mw._validate_jwt(token, MagicMock())) is None
        assert asyncio.run(mw._validate_jwt(token, MagicMock())) is None
        assert repo.get_user_by_supabase_id.call_count == 2
        repo.sync_from_supabase.assert_not_called()


# --------------------------------------------------------------------------
# Routes through the fake
# --------------------------------------------------------------------------

def _request(headers=None):
    req = MagicMock()
    req.headers = headers or {}
    req.client.host = "127.0.0.1"
    return req


@pytest.fixture
def routes_env(monkeypatch):
    from api.middleware.rate_limit import SlidingWindowRateLimiter

    tracker = auth_routes.InMemoryLockoutTracker()
    monkeypatch.setattr(auth_routes, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(auth_routes, "get_app_db_uri", lambda: None)
    monkeypatch.setattr(auth_routes, "_lockout_tracker", tracker)
    monkeypatch.setattr(auth_routes, "_login_rate_limiter",
                        SlidingWindowRateLimiter(requests_per_minute=50, requests_per_hour=500))
    return tracker


class TestRoutesSeam:
    async def test_login_success(self, fake, routes_env):
        fake.add_account("login@x.io", "correct-horse")
        with patch("core.event_publishers.publish_auth_event"):
            resp = await auth_routes.login(
                auth_routes.LoginRequest(email="login@x.io", password="correct-horse"), _request())
        assert resp.status_code == 200
        assert b"fake-token:" in resp.body
        assert ("password_login", "login@x.io") in fake.calls

    async def test_login_failure_records_lockout(self, fake, routes_env):
        fake.add_account("login@x.io", "correct-horse")
        for _ in range(5):
            resp = await auth_routes.login(
                auth_routes.LoginRequest(email="login@x.io", password="wrong"), _request())
            assert resp.status_code == 400
        assert routes_env.check_lockout("login@x.io") is not None

    async def test_login_provider_unavailable_is_503(self, fake, routes_env, monkeypatch):
        from fastapi import HTTPException

        from core.identity import IdentityProviderUnavailableError

        async def down(email, password):
            raise IdentityProviderUnavailableError("down")

        monkeypatch.setattr(fake, "password_login", down)
        with pytest.raises(HTTPException) as exc:
            await auth_routes.login(
                auth_routes.LoginRequest(email="a@x.io", password="pw"), _request())
        assert exc.value.status_code == 503

    async def test_refresh_and_user_proxy(self, fake, routes_env):
        resp = await auth_routes.refresh_token(auth_routes.RefreshRequest(refresh_token="r"))
        assert resp.status_code == 200
        account = fake.add_account("u@x.io", "pw")
        resp = await auth_routes.get_user_from_token(
            _request({"Authorization": f"Bearer {fake.token_for(account)}"}))
        assert resp.status_code == 200 and b"u@x.io" in resp.body

    async def test_change_password_goes_through_provider(self, fake, routes_env):
        account = fake.add_account("cp@x.io", "old-password-123")
        user = CurrentUser(id=uuid4(), supabase_id=UUID(account.external_id), email="cp@x.io",
                           display_name="cp", role=None, groups=[], is_super_admin=False,
                           effective_permissions=PermissionMatrix({}), is_service_account=False)
        payload = ChangePasswordRequest(current_password="old-password-123",
                                        new_password="new-password-4567")
        assert (await auth_routes.change_own_password(payload, _request({}), user)) == {
            "success": True, "keys_revoked": 0}
        assert fake.accounts[account.external_id].password == "new-password-4567"

    async def test_change_password_wrong_current_is_401(self, fake, routes_env):
        from fastapi import HTTPException

        account = fake.add_account("cp@x.io", "old-password-123")
        user = CurrentUser(id=uuid4(), supabase_id=UUID(account.external_id), email="cp@x.io",
                           display_name="cp", role=None, groups=[], is_super_admin=False,
                           effective_permissions=PermissionMatrix({}), is_service_account=False)
        payload = ChangePasswordRequest(current_password="wrong-password-12",
                                        new_password="new-password-4567")
        with pytest.raises(HTTPException) as exc:
            await auth_routes.change_own_password(payload, _request({}), user)
        assert exc.value.status_code == 401

    async def test_health_and_status_use_provider(self, fake, routes_env):
        assert await auth_routes.check_identity_provider_health() == {
            "healthy": True, "url": "https://idp.fake.test"}
        status = await auth_routes.get_auth_status()
        assert status.enabled is True and status.supabase_url == "https://idp.fake.test"

    def test_webhook_signature_delegates_to_provider(self, fake, routes_env, monkeypatch):
        settings = MagicMock()
        settings.auth.webhook_secret = "route-secret"
        monkeypatch.setattr(auth_routes, "get_settings", lambda: settings)
        body = b"{}"
        good = hmac.new(b"route-secret", body, hashlib.sha256).hexdigest()
        assert auth_routes._verify_webhook_signature(_request({"X-Webhook-Signature": good}), body)
        assert ("verify_webhook", None) in fake.calls
        assert not auth_routes._verify_webhook_signature(
            _request({"X-Webhook-Signature": "0" * 64}), body)
