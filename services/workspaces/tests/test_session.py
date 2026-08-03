"""Foundry session refresh: establish / refresh / logout + key separation.

The session lets a user working only in Foundry outlive the 1-hour GoTrue
access token: an httpOnly cookie (signed with a key derived from the Supabase
secret) mints fresh platform-valid access tokens on demand.
"""

import time

import jwt
import pytest
from httpx import ASGITransport, AsyncClient

from app.session_tokens import (
    create_session_token,
    derive_session_key,
    SESSION_AUDIENCE,
)

from .conftest import JWT_SECRET

pytestmark = pytest.mark.asyncio

SESSION_KEY = derive_session_key(JWT_SECRET)
REFRESH_HEADERS = {"X-Foundry-Session": "1"}
WEEK = 7 * 24 * 3600
MONTH = 30 * 24 * 3600


async def client_for(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://bff.test")


def _cookie_header(resp, name):
    for header in resp.headers.get_list("set-cookie"):
        if header.startswith(f"{name}="):
            return header
    return None


def _cookie_value(header):
    return header.split(";", 1)[0].split("=", 1)[1]


async def establish(client, auth_headers):
    resp = await client.post("/auth/session", headers=auth_headers)
    assert resp.status_code == 200
    return _cookie_value(_cookie_header(resp, "foundry_session"))


async def refresh(client, session_cookie):
    return await client.post(
        "/auth/refresh", headers=REFRESH_HEADERS,
        cookies={"foundry_session": session_cookie})


# ---------------------------------------------------------------- establish

async def test_establish_requires_a_token(app):
    async with await client_for(app) as client:
        resp = await client.post("/auth/session")
    assert resp.status_code == 401


async def test_establish_rejects_garbage_and_expired_tokens(app):
    expired = jwt.encode(
        {"sub": "user-1", "email": "a@b.c", "aud": "authenticated",
         "exp": int(time.time()) - 60},
        JWT_SECRET, algorithm="HS256",
    )
    async with await client_for(app) as client:
        for bearer in ("nope", expired):
            resp = await client.post(
                "/auth/session", headers={"Authorization": f"Bearer {bearer}"})
            assert resp.status_code == 401


async def test_establish_sets_httponly_session_cookie(app, auth_headers):
    async with await client_for(app) as client:
        resp = await client.post("/auth/session", headers=auth_headers)
    assert resp.status_code == 200
    header = _cookie_header(resp, "foundry_session")
    assert header is not None
    assert "httponly" in header.lower()
    assert "samesite=lax" in header.lower()
    assert "secure" in header.lower()
    # host-only: the session cookie must NOT be shared across the domain
    assert "domain=" not in header.lower()
    claims = jwt.decode(
        _cookie_value(header), SESSION_KEY, algorithms=["HS256"],
        audience=SESSION_AUDIENCE)
    assert claims["sub"] == "user-1"
    assert claims["email"] == "alice@example.com"
    assert claims["jti"]
    assert claims["auth_at"] == pytest.approx(time.time(), abs=5)


async def test_establish_rejects_bff_minted_tokens(app, auth_headers):
    """A leaked 1-hour minted token must not be upgradable to a session."""
    async with await client_for(app) as client:
        cookie = await establish(client, auth_headers)
        minted = (await refresh(client, cookie)).json()["access_token"]
        resp = await client.post(
            "/auth/session", headers={"Authorization": f"Bearer {minted}"})
    assert resp.status_code == 401


async def test_session_cookie_is_not_a_bearer_for_establish(app, auth_headers):
    async with await client_for(app) as client:
        cookie = await establish(client, auth_headers)
        resp = await client.post(
            "/auth/session", headers={"Authorization": f"Bearer {cookie}"})
    assert resp.status_code == 401


# ------------------------------------------------------------------ refresh

async def test_refresh_without_csrf_header_is_rejected(app, auth_headers):
    """No custom header → no CORS preflight barrier → treat as CSRF."""
    async with await client_for(app) as client:
        cookie = await establish(client, auth_headers)
        resp = await client.post(
            "/auth/refresh", cookies={"foundry_session": cookie})
    assert resp.status_code == 403


async def test_refresh_without_session_is_rejected(app):
    async with await client_for(app) as client:
        resp = await client.post("/auth/refresh", headers=REFRESH_HEADERS)
    assert resp.status_code == 401


async def test_refresh_mints_platform_valid_access_token(app, auth_headers):
    async with await client_for(app) as client:
        cookie = await establish(client, auth_headers)
        resp = await refresh(client, cookie)
    assert resp.status_code == 200
    body = resp.json()
    claims = jwt.decode(
        body["access_token"], JWT_SECRET, algorithms=["HS256"],
        audience="authenticated")
    assert claims["sub"] == "user-1"
    assert claims["email"] == "alice@example.com"
    assert claims["iss"] == "foundry-bff"
    assert body["expires_at"] == claims["exp"]
    assert claims["exp"] - time.time() > 3500


async def test_refresh_syncs_shared_domain_access_cookie(app, auth_headers):
    async with await client_for(app) as client:
        cookie = await establish(client, auth_headers)
        resp = await refresh(client, cookie)
    header = _cookie_header(resp, "catalyst_token")
    assert header is not None
    lowered = header.lower()
    assert "domain=atom.splittingatom.io" in lowered
    assert "max-age=3600" in lowered
    # the app's JS reads this cookie (WS first frame) — must NOT be httpOnly
    assert "httponly" not in lowered


async def test_refresh_slides_the_session_window(app):
    """A renewal issued later must extend exp (falsifiable: the original is
    minted 1000s in the past, so equal timestamps would fail)."""
    past = int(time.time()) - 1000
    original = create_session_token(
        {"sub": "user-1", "email": "alice@example.com"},
        SESSION_KEY, ttl_seconds=WEEK, max_lifetime_seconds=MONTH, now=past)
    async with await client_for(app) as client:
        resp = await refresh(client, original)
    assert resp.status_code == 200
    renewed = jwt.decode(
        _cookie_value(_cookie_header(resp, "foundry_session")), SESSION_KEY,
        algorithms=["HS256"], audience=SESSION_AUDIENCE)
    original_claims = jwt.decode(original, SESSION_KEY, algorithms=["HS256"],
                                 audience=SESSION_AUDIENCE)
    assert renewed["exp"] > original_claims["exp"]
    # jti + auth_at carry through the renewal chain
    assert renewed["jti"] == original_claims["jti"]
    assert renewed["auth_at"] == original_claims["auth_at"]


async def test_session_cannot_slide_past_absolute_lifetime(app):
    """Renewals cap exp at auth_at + max lifetime; past the cap the session
    is expired regardless of recent activity."""
    now = int(time.time())
    nearly_capped = create_session_token(
        {"sub": "user-1", "email": "alice@example.com",
         "auth_at": now - MONTH + 3600},
        SESSION_KEY, ttl_seconds=WEEK, max_lifetime_seconds=MONTH)
    async with await client_for(app) as client:
        resp = await refresh(client, nearly_capped)
    assert resp.status_code == 200
    renewed = jwt.decode(
        _cookie_value(_cookie_header(resp, "foundry_session")), SESSION_KEY,
        algorithms=["HS256"], audience=SESSION_AUDIENCE)
    assert renewed["exp"] <= now - MONTH + 3600 + MONTH + 5

    past_cap = create_session_token(
        {"sub": "user-1", "email": "alice@example.com",
         "auth_at": now - MONTH - 3600},
        SESSION_KEY, ttl_seconds=WEEK, max_lifetime_seconds=MONTH)
    async with await client_for(app) as client:
        resp = await refresh(client, past_cap)
    assert resp.status_code == 401


async def test_minted_token_authorizes_bff_requests(app, auth_headers, fake_forgejo):
    async with await client_for(app) as client:
        cookie = await establish(client, auth_headers)
        minted = (await refresh(client, cookie)).json()["access_token"]
        resp = await client.get(
            "/workspaces", headers={"Authorization": f"Bearer {minted}"})
    assert resp.status_code == 200


async def test_minted_token_passes_forward_auth_with_metadata(app):
    """Display names from user_metadata must survive the session round-trip
    (Forgejo forward-auth reads them)."""
    original = jwt.encode(
        {"sub": "user-1", "email": "alice@example.com", "aud": "authenticated",
         "user_metadata": {"display_name": "Alice Liddell"},
         "exp": int(time.time()) + 3600},
        JWT_SECRET, algorithm="HS256",
    )
    async with await client_for(app) as client:
        cookie = await establish(
            client, {"Authorization": f"Bearer {original}"})
        minted = (await refresh(client, cookie)).json()["access_token"]
        resp = await client.get(
            "/auth/forward", cookies={"catalyst_token": minted})
    assert resp.status_code == 200
    assert resp.headers["X-WEBAUTH-USER"] == "alice"
    assert resp.headers["X-WEBAUTH-FULLNAME"] == "Alice Liddell"


# --------------------------------------------------------- key separation

async def test_session_cookie_is_not_an_access_token(app, auth_headers):
    async with await client_for(app) as client:
        cookie = await establish(client, auth_headers)
        resp = await client.get(
            "/workspaces", headers={"Authorization": f"Bearer {cookie}"})
    assert resp.status_code == 401


async def test_access_token_is_not_a_session_cookie(app, token):
    async with await client_for(app) as client:
        resp = await refresh(client, token)
    assert resp.status_code == 401


async def test_expired_session_is_rejected(app):
    expired = create_session_token(
        {"sub": "user-1", "email": "alice@example.com"},
        SESSION_KEY, ttl_seconds=-60, max_lifetime_seconds=MONTH)
    async with await client_for(app) as client:
        resp = await refresh(client, expired)
    assert resp.status_code == 401


async def test_session_signed_with_wrong_key_is_rejected(app):
    forged = jwt.encode(
        {"sub": "user-1", "email": "alice@example.com",
         "aud": SESSION_AUDIENCE, "exp": int(time.time()) + 3600},
        JWT_SECRET, algorithm="HS256",  # main secret, not the derived key
    )
    async with await client_for(app) as client:
        resp = await refresh(client, forged)
    assert resp.status_code == 401


# ------------------------------------------------------------------- logout

async def test_logout_clears_both_cookies(app, auth_headers):
    async with await client_for(app) as client:
        await establish(client, auth_headers)
        resp = await client.post("/auth/logout")
    assert resp.status_code == 204
    cleared = resp.headers.get_list("set-cookie")
    names = [h.split("=", 1)[0] for h in cleared]
    assert "foundry_session" in names
    assert "catalyst_token" in names
    for header in cleared:
        assert 'max-age=0' in header.lower() or "expires=" in header.lower()


async def test_logout_revokes_the_session_chain(app, auth_headers, fake_stream):
    """Refresh after logout must fail even though the cookie JWT is still
    cryptographically valid — the jti lands on the Valkey denylist."""
    async with await client_for(app) as client:
        cookie = await establish(client, auth_headers)
        assert (await refresh(client, cookie)).status_code == 200
        await client.post("/auth/logout", cookies={"foundry_session": cookie})
        resp = await refresh(client, cookie)
    assert resp.status_code == 401
    assert any(k.startswith("foundry:session:revoked:") for k in fake_stream.kv)


async def test_logout_without_session_still_clears_cookies(app):
    async with await client_for(app) as client:
        resp = await client.post("/auth/logout")
    assert resp.status_code == 204
