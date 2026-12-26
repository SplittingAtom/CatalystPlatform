"""Foundry session vs SSO caps, deactivation and GoTrue session revocation (CAT-302).

The BFF records the GoTrue session id (``gsid``) in its session cookie and asks
the identity DB at establish and at every refresh whether the session may go on.
"""

import time

import jwt
import pytest
from httpx import ASGITransport, AsyncClient

from app.session_tokens import SESSION_AUDIENCE, derive_session_key

from .conftest import JWT_SECRET

pytestmark = pytest.mark.asyncio

SESSION_KEY = derive_session_key(JWT_SECRET)
GSID = "6f1c1b7e-4a35-4d8e-9a43-1b2d3c4e5f60"


def _gotrue_token(**extra):
    claims = {"sub": "user-1", "email": "alice@example.com", "aud": "authenticated",
              "session_id": GSID, "exp": int(time.time()) + 3600, **extra}
    return jwt.encode(claims, JWT_SECRET, algorithm="HS256")


async def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://bff.test")


def _session_cookie(resp):
    for header in resp.headers.get_list("set-cookie"):
        if header.startswith("foundry_session="):
            return header.split(";", 1)[0].split("=", 1)[1]
    return None


async def _establish(client):
    resp = await client.post("/auth/session", headers={"Authorization": f"Bearer {_gotrue_token()}"})
    assert resp.status_code == 200
    return _session_cookie(resp)


async def _refresh(client, cookie):
    client.cookies.set("foundry_session", cookie)
    return await client.post("/auth/refresh", headers={"X-Foundry-Session": "1"})


async def test_session_cookie_records_gotrue_session_id(app):
    async with await _client(app) as client:
        cookie = await _establish(client)
    claims = jwt.decode(cookie, SESSION_KEY, algorithms=["HS256"], audience=SESSION_AUDIENCE)
    assert claims["gsid"] == GSID


async def test_minted_access_token_does_not_carry_gsid(app):
    async with await _client(app) as client:
        cookie = await _establish(client)
        resp = await _refresh(client, cookie)
    assert resp.status_code == 200
    minted = jwt.decode(resp.json()["access_token"], JWT_SECRET, algorithms=["HS256"],
                        audience="authenticated")
    assert "gsid" not in minted and "session_id" not in minted


async def test_establish_refused_for_expired_sso_session(app, session_refusals):
    session_refusals[GSID] = "expired"
    async with await _client(app) as client:
        resp = await client.post("/auth/session", headers={"Authorization": f"Bearer {_gotrue_token()}"})
    assert resp.status_code == 401
    assert _session_cookie(resp) in (None, "", '""')  # no session issued (only a deletion)


async def test_refresh_refused_and_cookies_cleared_past_sso_cap(app, session_refusals):
    async with await _client(app) as client:
        cookie = await _establish(client)
        session_refusals[GSID] = "expired"
        resp = await _refresh(client, cookie)
    assert resp.status_code == 401
    cleared = [h for h in resp.headers.get_list("set-cookie") if h.startswith("foundry_session=")]
    assert cleared and ("max-age=0" in cleared[0].lower() or "expires=" in cleared[0].lower())


async def test_refresh_refused_for_deactivated_user(app, session_refusals):
    async with await _client(app) as client:
        cookie = await _establish(client)
        session_refusals["user-1"] = "inactive"
        resp = await _refresh(client, cookie)
    assert resp.status_code == 401


async def test_refresh_refused_when_gotrue_session_purged(app, session_refusals):
    async with await _client(app) as client:
        cookie = await _establish(client)
        session_refusals[GSID] = "session_ended"
        resp = await _refresh(client, cookie)
    assert resp.status_code == 401


async def test_refresh_checks_the_recorded_session(app):
    async with await _client(app) as client:
        cookie = await _establish(client)
        await _refresh(client, cookie)
    assert app.state.identity.session_checks[-1] == ("user-1", GSID)


async def test_identity_db_outage_fails_closed_without_clearing(app):
    async with await _client(app) as client:
        cookie = await _establish(client)
        app.state.identity.refusals = RuntimeError("db down")
        resp = await _refresh(client, cookie)
    assert resp.status_code == 503
    assert not [h for h in resp.headers.get_list("set-cookie") if h.startswith("foundry_session=")]


async def test_kill_switch_setting_reaches_the_session_check(app):
    app.state.settings = app.state.settings.model_copy(update={"sso_enabled": False})
    async with await _client(app) as client:
        await _establish(client)
    assert app.state.identity.sso_enabled_seen is False


class _Pool:
    """asyncpg pool double for IdentityDB.session_refusal."""

    def __init__(self, active=True, alive=True, sso_row=None):
        self.active, self.alive, self.sso_row = active, alive, sso_row

    async def fetchval(self, sql, *args):
        return self.active if "public.users" in sql else self.alive

    async def fetchrow(self, sql, *args):
        return self.sso_row


async def _refusal(pool, gsid=GSID, sso_enabled=True):
    from app.identity_db import IdentityDB

    db = IdentityDB("postgresql://unused")
    db._pool = pool
    return await db.session_refusal("user-1", gsid, sso_enabled=sso_enabled)


async def test_identity_db_rules():
    assert await _refusal(_Pool(active=False)) == "inactive"
    assert await _refusal(_Pool(alive=False)) == "session_ended"
    assert await _refusal(_Pool()) is None  # password session
    assert await _refusal(_Pool(), gsid=None) is None
    assert await _refusal(_Pool(sso_row={"expired": False, "enabled": True})) is None
    assert await _refusal(_Pool(sso_row={"expired": True, "enabled": True})) == "expired"
    assert await _refusal(_Pool(sso_row={"expired": False, "enabled": False})) == "provider_disabled"
    assert await _refusal(_Pool(sso_row={"expired": False, "enabled": True}), sso_enabled=False) == "kill_switch"
    assert await _refusal(_Pool(), sso_enabled=False) is None  # password sessions untouched
