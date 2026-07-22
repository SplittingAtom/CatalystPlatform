"""Perf Cycle 1 T5 regression: the AuthMiddleware caches the resolved user so
repeat authenticated requests skip the ~5-query get_user_by_supabase_id lookup
(the per-request cost that dominated /runtimes under load). The JWT itself is
still validated on every request."""

import types
from datetime import datetime
from uuid import uuid4

import pytest

import api.middleware.auth as authmod
from models.auth import PermissionMatrix, User

_TS = datetime(2026, 1, 1, 0, 0, 0)


def _make_user(sub):
    return User(
        email="a@b.c", display_name="A", id=uuid4(), supabase_id=sub, role_id=None,
        role=None, is_active=True, is_super_admin=True, last_login_at=None,
        groups=[], effective_permissions=PermissionMatrix({}), created_at=_TS,
        updated_at=_TS,
    )


@pytest.mark.asyncio
async def test_user_resolution_is_cached(monkeypatch):
    sub = uuid4()
    payload = {"sub": str(sub), "email": "a@b.c"}
    monkeypatch.setattr(
        authmod, "get_supabase_client",
        lambda: types.SimpleNamespace(validate_token_sync=lambda t: payload),
    )

    calls = {"n": 0}
    user = _make_user(sub)

    class FakeRepo:
        def get_user_by_supabase_id(self, sid):
            calls["n"] += 1
            return user
        def update_last_login(self, uid):
            pass

    mw = authmod.AuthMiddleware(app=lambda: None)
    mw._user_cache_ttl = 30.0
    monkeypatch.setattr(mw, "_get_auth_repository", lambda: FakeRepo())

    req = types.SimpleNamespace()
    first = await mw._validate_jwt("tok", req)
    second = await mw._validate_jwt("tok", req)

    assert first is not None and second is not None
    assert first.id == user.id and second.id == user.id
    assert calls["n"] == 1, "second validation must be served from the user cache"


@pytest.mark.asyncio
async def test_cache_disabled_when_ttl_zero(monkeypatch):
    sub = uuid4()
    payload = {"sub": str(sub), "email": "a@b.c"}
    monkeypatch.setattr(
        authmod, "get_supabase_client",
        lambda: types.SimpleNamespace(validate_token_sync=lambda t: payload),
    )
    calls = {"n": 0}
    user = _make_user(sub)

    class FakeRepo:
        def get_user_by_supabase_id(self, sid):
            calls["n"] += 1
            return user
        def update_last_login(self, uid):
            pass

    mw = authmod.AuthMiddleware(app=lambda: None)
    mw._user_cache_ttl = 0.0  # disabled
    monkeypatch.setattr(mw, "_get_auth_repository", lambda: FakeRepo())
    req = types.SimpleNamespace()
    await mw._validate_jwt("tok", req)
    await mw._validate_jwt("tok", req)
    assert calls["n"] == 2, "ttl=0 must disable the cache (DB lookup each time)"
