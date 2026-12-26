"""Adjusted existing endpoints: Set Password 403, managed_membership 409,
deactivation revokes sessions, expected-link break-glass refusal, start-up tasks."""

from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import groups as group_routes
from api.routes import users as user_routes
from core.sso.bootstrap import run_startup
from models.auth import Group, GroupSummary, User, UserSummary

from .helpers import PROVIDER_ID, FakeStore, make_config, make_provider

NOW = datetime.now(timezone.utc)
GROUP_ID = uuid4()
MANAGED = f"idp:{PROVIDER_ID}"


def _user(**kw):
    base = dict(id=uuid4(), email="alice@contoso.com", is_active=True, is_super_admin=False,
                created_at=NOW, updated_at=NOW, supabase_id=uuid4())
    base.update(kw)
    return User(**base)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr("api.middleware.permissions.is_auth_enabled", lambda: False)
    repo = MagicMock()
    monkeypatch.setattr(user_routes, "_get_auth_repository", lambda: repo)
    monkeypatch.setattr(group_routes, "_get_auth_repository", lambda: repo)
    app = FastAPI()
    app.include_router(user_routes.router)
    app.include_router(group_routes.router)
    return TestClient(app), repo


def test_admin_set_password_refused_for_sso_only_user(client):
    http, repo = client
    target = _user(is_idp_managed=True)
    repo.get_user.return_value = target
    resp = http.put(f"/users/{target.id}/password", json={"password": "a-very-long-password"})
    assert resp.status_code == 403 and resp.json()["detail"]["code"] == "sso_only_account"


def test_group_member_removal_refused_for_managed_row(client):
    http, repo = client
    member = UserSummary(id=uuid4(), email="a@b.co", is_active=True, is_super_admin=False, created_at=NOW,
                         added_via=MANAGED, managed_by_provider="Microsoft")
    repo.get_group.return_value = Group(id=GROUP_ID, name="Data Engineers", members=[member],
                                        created_at=NOW, updated_at=NOW)
    resp = http.delete(f"/groups/{GROUP_ID}/members/{member.id}")
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "managed_membership"
    repo.update_group.assert_not_called()


def test_group_member_removal_allowed_for_manual_row(client):
    http, repo = client
    member = UserSummary(id=uuid4(), email="a@b.co", is_active=True, is_super_admin=False, created_at=NOW)
    repo.get_group.return_value = Group(id=GROUP_ID, name="G1", members=[member], created_at=NOW, updated_at=NOW)
    assert http.delete(f"/groups/{GROUP_ID}/members/{member.id}").status_code == 200


def test_user_update_dropping_managed_group_refused(client):
    http, repo = client
    target = _user(groups=[GroupSummary(id=GROUP_ID, name="Data Engineers", created_at=NOW, added_via=MANAGED)])
    repo.get_user.return_value = target
    resp = http.put(f"/users/{target.id}", json={"group_ids": []})
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "managed_membership"


class _Cursor:
    def __init__(self, fail_on=None):
        self.sql, self.rowcount, self.fail_on = [], 1, fail_on

    def execute(self, sql, params=None):
        flat = " ".join(sql.split())
        if self.fail_on and flat.startswith(self.fail_on):
            raise RuntimeError("revocation failed")
        self.sql.append(flat)

    def fetchone(self):
        return {"is_active": True, "role_id": None, "is_super_admin": False, "supabase_id": "s1"}

    def fetchall(self):
        return []


def _auth_repo(monkeypatch, cursor):
    from contextlib import contextmanager

    from core.auth_repository import AuthRepository

    repo = AuthRepository("postgresql://unused")

    @contextmanager
    def fake():
        yield cursor

    monkeypatch.setattr(repo, "_get_cursor", fake)
    monkeypatch.setattr(repo, "get_user", lambda uid: None)
    monkeypatch.setattr("core.auth_repository.record_audit_event", MagicMock())
    monkeypatch.setattr("core.sso.repository_base.record_audit_event", MagicMock())
    return repo


@pytest.mark.parametrize("action", ["soft_delete", "update"])
def test_deactivation_revokes_sessions_in_the_same_transaction(monkeypatch, action):
    from models.auth import UserUpdate

    cursor = _Cursor()
    repo = _auth_repo(monkeypatch, cursor)
    if action == "soft_delete":
        assert repo.delete_user(uuid4(), actor_id=uuid4(), hard=False)
    else:
        repo.update_user(uuid4(), UserUpdate(is_active=False), actor_id=uuid4())
    assert "DELETE FROM auth.refresh_tokens WHERE user_id = %s" in cursor.sql
    assert "DELETE FROM auth.sessions WHERE user_id = %s" in cursor.sql
    assert "DELETE FROM public.sso_sessions WHERE user_id = %s" in cursor.sql


def test_revocation_failure_propagates(monkeypatch):
    repo = _auth_repo(monkeypatch, _Cursor(fail_on="DELETE FROM auth.sessions"))
    with pytest.raises(RuntimeError):
        repo.delete_user(uuid4(), actor_id=uuid4(), hard=False)


def test_deactivation_route_fails_closed(client):
    http, repo = client
    target = _user()
    repo.get_user.return_value = target
    repo.delete_user.side_effect = RuntimeError("revocation failed")
    resp = http.delete(f"/users/{target.id}")
    assert resp.status_code == 500 and resp.json()["detail"]["code"] == "deactivation_failed"
    repo.update_user.side_effect = RuntimeError("revocation failed")
    resp = http.put(f"/users/{target.id}", json={"is_active": False})
    assert resp.status_code == 500 and resp.json()["detail"]["code"] == "deactivation_failed"


def test_kill_switch_startup_purges_sso_sessions():
    store = FakeStore(make_provider())
    store.insert_session(session_id="s1", provider_id=PROVIDER_ID, user_id="u", mfa_satisfied=False,
                         acrs=[], amr=[], auth_time=None, expires_at=None)
    store.upsert_secret_provider = MagicMock(return_value=make_provider())
    run_startup(store, make_config(SSO_ENABLED="false"))
    assert store.purged[0][0] == "all" and not store.sessions


def test_startup_upserts_secret_provider_without_secret_and_seeds_first():
    store = FakeStore()
    store.groups_by_name = {"Viewers": "b0000001-0000-0000-0000-000000000005"}
    store.upsert_secret_provider = MagicMock(return_value=make_provider())
    run_startup(store, make_config())
    kwargs = store.upsert_secret_provider.call_args.kwargs
    assert kwargs["slug"] == "entra" and "client_secret" not in kwargs
    assert store.mappings == [(PROVIDER_ID, "Catalyst.Viewer", "b0000001-0000-0000-0000-000000000005")]
    assert not store.purged  # SSO enabled: no purge


def test_startup_never_raises():
    store = MagicMock()
    store.purge_sessions.side_effect = RuntimeError("db down")
    run_startup(store, make_config(SSO_ENABLED="false"))  # no exception


def test_expected_link_refused_for_setup_super_admin(monkeypatch):
    from api.middleware.permissions import require_super_admin
    from api.routes import sso_admin, sso_common
    from models.auth import CurrentUser, PermissionMatrix

    from .helpers import make_user

    store = FakeStore(make_provider())
    admin = store.add_user(make_user(setup_super_admin=True, is_super_admin=True))
    monkeypatch.setattr(sso_common, "get_repo", lambda: store)
    app = FastAPI()
    app.include_router(sso_admin.router)
    app.dependency_overrides[require_super_admin] = lambda: CurrentUser(
        id=UUID(admin.id), email=admin.email, is_super_admin=True, effective_permissions=PermissionMatrix())
    resp = TestClient(app).post(f"/auth/sso/admin/users/{admin.id}/expected-link",
                                json={"provider_id": PROVIDER_ID})
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "break_glass_account"
