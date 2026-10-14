"""Only a super admin may grant or change super-admin status (CAT-198 security review).

Before this guard, any user_management:contributor could PUT /users/{id}
with is_super_admin=true (including on themselves) or POST /users with it,
escalating to a user-wide bypass of every permission check.
"""

from datetime import datetime
from uuid import uuid4

import pytest
from fastapi import HTTPException

import api.routes.users as users_routes
from models.auth import AccessLevel, CurrentUser, PermissionMatrix, User, UserCreate, UserUpdate

_TS = datetime(2026, 1, 1)


def _caller(super_admin=False):
    return CurrentUser(
        id=uuid4(), email="admin@example.com", is_super_admin=super_admin,
        effective_permissions=PermissionMatrix({"user_management": AccessLevel.CONTRIBUTOR}),
    )


def _user(user_id):
    return User(
        email="ada@example.com", display_name="Ada", id=user_id, supabase_id=None,
        role_id=None, role=None, is_active=True, is_super_admin=False, last_login_at=None,
        groups=[], effective_permissions=PermissionMatrix({}), created_at=_TS, updated_at=_TS,
    )


class FakeRepo:
    def __init__(self):
        self.updated = []
        self.created = []

    def get_user(self, user_id):
        return _user(user_id)

    def get_user_by_email(self, email):
        return None

    def update_user(self, user_id, update, actor_id=None):
        self.updated.append(update)
        return _user(user_id)

    def create_user(self, data, actor_id=None):
        self.created.append(data)
        return _user(uuid4())


@pytest.fixture
def repo(monkeypatch):
    r = FakeRepo()
    monkeypatch.setattr(users_routes, "_get_auth_repository", lambda: r)
    return r


@pytest.mark.parametrize("value", [True, False])
def test_contributor_cannot_change_super_admin_on_update(repo, value):
    caller = _caller()
    for target in (caller.id, uuid4()):  # self-escalation and escalating someone else
        with pytest.raises(HTTPException) as exc:
            users_routes.update_user(target, UserUpdate(is_super_admin=value), current_user=caller)
        assert exc.value.status_code == 403
    assert repo.updated == []


def test_contributor_cannot_create_a_super_admin(repo):
    with pytest.raises(HTTPException) as exc:
        users_routes.create_user(
            UserCreate(email="new@example.com", display_name="New", is_super_admin=True),
            current_user=_caller())
    assert exc.value.status_code == 403
    assert repo.created == []


def test_contributor_can_still_make_other_changes(repo):
    users_routes.update_user(uuid4(), UserUpdate(display_name="Ada L"), current_user=_caller())
    users_routes.create_user(UserCreate(email="new@example.com", display_name="New"),
                             current_user=_caller())
    assert len(repo.updated) == 1 and len(repo.created) == 1


def test_super_admin_can_grant_super_admin(repo):
    caller = _caller(super_admin=True)
    users_routes.update_user(uuid4(), UserUpdate(is_super_admin=True), current_user=caller)
    users_routes.create_user(
        UserCreate(email="new@example.com", display_name="New", is_super_admin=True),
        current_user=caller)
    assert len(repo.updated) == 1 and len(repo.created) == 1


def test_super_admin_still_cannot_demote_themselves(repo):
    caller = _caller(super_admin=True)
    with pytest.raises(HTTPException) as exc:
        users_routes.update_user(caller.id, UserUpdate(is_super_admin=False), current_user=caller)
    assert exc.value.status_code == 400
