"""A password change, a password reset and the SSO kill switch end MCP
connections (CAT-360). The routes and start-up task are exercised with the
identity provider and repositories faked; the SQL itself runs on Postgres in
tests/integration/test_oauth_admin_pg.py.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

import api.routes.auth as auth_routes
import api.routes.users as user_routes
from core.identity import reset_identity_provider, set_identity_provider
from tests.unit.identity_fakes import FakeIdentityProvider
from core.oauth import hooks
from core.sso import bootstrap
from models.auth import ChangePasswordRequest, CurrentUser, PermissionMatrix, User

NOW = datetime.now(timezone.utc)
REQUEST = Request({"type": "http", "headers": [(b"user-agent", b"a-browser")], "client": ("192.0.2.7", 1)})


class Grants:
    """Stands in for the OAuth repository: records what was asked of it."""

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple] = []
        self.fail = fail

    def revoke_user_grants(self, user_id, *, reason, actor_id=None):
        if self.fail:
            raise RuntimeError("database went away")
        self.calls.append((user_id, reason, actor_id))
        return 2

    def revoke_sso_only_grants(self, *, reason):
        if self.fail:
            raise RuntimeError("database went away")
        self.calls.append(("sso_only", reason))
        return 3


@pytest.fixture
def grants(monkeypatch):
    fake = Grants()
    monkeypatch.setattr(hooks, "_repository", lambda repository=None: repository or fake)
    return fake


@pytest.fixture
def keys(monkeypatch):
    """Stands in for the API key repository, in both password routes."""
    fake = MagicMock()
    fake.revoke_all_user_keys.return_value = 3
    monkeypatch.setattr(auth_routes, "get_app_db_uri", lambda: "postgresql://unused")
    monkeypatch.setattr("core.user_api_keys_repository.UserApiKeysRepository", lambda uri: fake)
    return fake


@pytest.fixture
def provider():
    fake = FakeIdentityProvider()
    set_identity_provider(fake)
    yield fake
    reset_identity_provider()


def _person(account) -> CurrentUser:
    return CurrentUser(id=uuid4(), supabase_id=UUID(account.external_id), email=account.email, display_name="p",
                       role=None, groups=[], is_super_admin=False, effective_permissions=PermissionMatrix({}),
                       is_service_account=False)


@pytest.fixture
def own(monkeypatch, provider, keys):
    monkeypatch.setattr(auth_routes, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(auth_routes, "_refuse_sso_only", AsyncMock())
    account = provider.add_account("cp@example.test", "old-password-123")
    return provider, account, _person(account)


async def test_changing_your_own_password_revokes_your_keys_and_ends_your_connections(own, grants, keys):
    provider, account, user = own
    payload = ChangePasswordRequest(current_password="old-password-123",
                                                new_password="new-password-4567")
    assert await auth_routes.change_own_password(payload, REQUEST, user) == {
        "success": True, "keys_revoked": 3}
    assert grants.calls == [(str(user.id), "password_changed", str(user.id))]
    keys.revoke_all_user_keys.assert_called_once_with(
        user_id=user.id, reason="password_change", ip_address="192.0.2.7", user_agent="a-browser", changed_by=None)


@pytest.mark.parametrize("current,new,status", [("wrong-password-1", "new-password-4567", 401),
                                                ("old-password-123", "old-password-123", 400)])
async def test_a_password_change_that_did_not_happen_ends_nothing(own, grants, keys, current, new, status):
    provider, account, user = own
    with pytest.raises(HTTPException) as refused:
        await auth_routes.change_own_password(
            ChangePasswordRequest(current_password=current, new_password=new), REQUEST, user)
    assert refused.value.status_code == status
    keys.revoke_all_user_keys.assert_not_called()
    assert grants.calls == [] and provider.accounts[account.external_id].password == "old-password-123"


async def test_a_failure_to_end_connections_is_reported_not_swallowed(own, grants, caplog):
    provider, account, user = own
    grants.fail = True
    with pytest.raises(HTTPException) as failed:
        await auth_routes.change_own_password(ChangePasswordRequest(
            current_password="old-password-123", new_password="new-password-4567"), REQUEST, user)
    assert failed.value.status_code == 500 and failed.value.detail["code"] == "connections_not_ended"
    assert "new-password-4567" not in caplog.text and "old-password-123" not in caplog.text


async def test_keys_that_could_not_be_revoked_are_reported_and_connections_still_end(own, grants, keys, caplog):
    provider, account, user = own
    keys.revoke_all_user_keys.side_effect = RuntimeError("database went away")
    with pytest.raises(HTTPException) as failed:
        await auth_routes.change_own_password(ChangePasswordRequest(
            current_password="old-password-123", new_password="new-password-4567"), REQUEST, user)
    assert failed.value.status_code == 500 and failed.value.detail["code"] == "keys_not_revoked"
    assert len(grants.calls) == 1
    assert "new-password-4567" not in caplog.text and "old-password-123" not in caplog.text


def test_an_administrators_password_reset_revokes_keys_and_ends_connections(monkeypatch, grants, keys):
    monkeypatch.setattr("api.middleware.permissions.is_auth_enabled", lambda: False)
    target = User(id=uuid4(), email="a@example.test", is_active=True, is_super_admin=False, created_at=NOW,
                  updated_at=NOW, supabase_id=uuid4())
    repo = MagicMock()
    repo.get_user.return_value = target
    monkeypatch.setattr(user_routes, "_get_auth_repository", lambda: repo)
    client = MagicMock()
    client.update_user_password = AsyncMock(return_value=(True, None))
    monkeypatch.setattr("core.supabase_client.get_supabase_client", lambda: client)
    app = FastAPI()
    app.include_router(user_routes.router)
    http = TestClient(app)

    response = http.put(f"/users/{target.id}/password", json={"password": "A-new-password-123"})
    assert response.status_code == 200, response.text
    ((user_id, reason, actor),) = grants.calls
    assert (user_id, reason) == (str(target.id), "password_changed") and actor
    assert response.json()["keys_revoked"] == 3
    (revoked,) = keys.revoke_all_user_keys.call_args_list
    assert revoked.kwargs["user_id"] == target.id and str(revoked.kwargs["changed_by"]) == actor
    repo.log_password_reset.assert_called_once()

    grants.calls.clear()
    keys.revoke_all_user_keys.reset_mock()
    client.update_user_password = AsyncMock(return_value=(False, "weak"))
    assert http.put(f"/users/{target.id}/password", json={"password": "A-new-password-123"}).status_code == 502
    assert grants.calls == []                       # the password did not change: nothing ends
    keys.revoke_all_user_keys.assert_not_called()


def _signed(body: dict, secret: str = "s3cret-for-the-webhook") -> tuple[bytes, dict]:
    raw = json.dumps(body).encode()
    return raw, {"X-Webhook-Signature": hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest(),
                 "Content-Type": "application/json"}


@pytest.fixture
def webhook(monkeypatch, provider):
    settings = MagicMock()
    settings.auth.webhook_secret = "s3cret-for-the-webhook"
    monkeypatch.setattr(auth_routes, "get_settings", lambda: settings)
    monkeypatch.setattr(auth_routes, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(auth_routes, "get_app_db_uri", lambda: "postgresql://unused")
    user = MagicMock(id=uuid4(), email="w@example.test")
    accounts, keys = MagicMock(), MagicMock()
    accounts.get_user_by_supabase_id.return_value = user
    keys.revoke_all_user_keys.return_value = 1
    monkeypatch.setattr("core.auth_repository.AuthRepository", lambda uri: accounts)
    monkeypatch.setattr("core.user_api_keys_repository.UserApiKeysRepository", lambda uri: keys)
    app = FastAPI()
    app.include_router(auth_routes.router)
    return TestClient(app), user, accounts


def test_the_password_changed_webhook_ends_connections_as_well_as_keys(webhook, grants):
    http, user, _ = webhook
    raw, headers = _signed({"user_id": str(uuid4()), "event_type": "password_change"})
    response = http.post("/auth/webhook/password-changed", content=raw, headers=headers)
    assert response.status_code == 200
    assert response.json() == {"success": True, "keys_revoked": 1, "connections_ended": 2}
    assert grants.calls == [(str(user.id), "password_changed", None)]


def test_the_webhook_ends_nothing_without_a_valid_signature_or_a_known_person(webhook, grants):
    http, user, accounts = webhook
    raw, headers = _signed({"user_id": str(uuid4())}, secret="not-the-secret")
    assert http.post("/auth/webhook/password-changed", content=raw, headers=headers).status_code == 401
    accounts.get_user_by_supabase_id.return_value = None
    raw, headers = _signed({"user_id": str(uuid4())})
    assert http.post("/auth/webhook/password-changed", content=raw, headers=headers).status_code == 200
    assert grants.calls == []


def test_the_webhook_answers_500_when_connections_could_not_be_ended(webhook, grants):
    http, _, _ = webhook
    grants.fail = True
    raw, headers = _signed({"user_id": str(uuid4())})
    assert http.post("/auth/webhook/password-changed", content=raw, headers=headers).status_code == 500


def _startup(enabled: str):
    from tests.unit.sso.helpers import FakeStore, make_config, make_provider

    store = FakeStore(make_provider())
    store.upsert_secret_provider = MagicMock(return_value=make_provider())
    bootstrap.run_startup(store, make_config(SSO_ENABLED=enabled))
    return store


def test_the_sso_kill_switch_ends_connections_of_sso_only_people(grants):
    _startup("false")
    assert grants.calls == [("sso_only", "sso_disabled")]


def test_with_sso_on_start_up_ends_nothing(grants):
    _startup("true")
    assert grants.calls == []


def test_a_failure_there_does_not_stop_the_other_start_up_tasks(grants):
    grants.fail = True
    store = _startup("false")
    store.upsert_secret_provider.assert_called_once()
