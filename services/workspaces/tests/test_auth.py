import time

import jwt
import pytest
from httpx import ASGITransport, AsyncClient

from .conftest import JWT_SECRET, ADMIN_TOKEN

pytestmark = pytest.mark.asyncio


async def client_for(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://bff.test")


async def test_no_token_is_rejected(app):
    async with await client_for(app) as client:
        resp = await client.get("/workspaces")
    assert resp.status_code == 401


async def test_garbage_token_is_rejected(app):
    async with await client_for(app) as client:
        resp = await client.get("/workspaces", headers={"Authorization": "Bearer nope"})
    assert resp.status_code == 401


async def test_expired_token_is_rejected(app):
    expired = jwt.encode(
        {"sub": "user-1", "email": "a@b.c", "aud": "authenticated",
         "exp": int(time.time()) - 60},
        JWT_SECRET, algorithm="HS256",
    )
    async with await client_for(app) as client:
        resp = await client.get("/workspaces", headers={"Authorization": f"Bearer {expired}"})
    assert resp.status_code == 401


def _token(**claims):
    base = {"sub": "user-1", "email": "a@b.c", "exp": int(time.time()) + 600}
    return jwt.encode({**base, **claims}, JWT_SECRET, algorithm="HS256")


async def test_token_with_wrong_audience_is_rejected(app):
    async with await client_for(app) as client:
        resp = await client.get(
            "/workspaces", headers={"Authorization": f"Bearer {_token(aud='someone-else')}"}
        )
    assert resp.status_code == 401


async def test_token_without_audience_is_still_accepted(app, fake_forgejo):
    async with await client_for(app) as client:
        resp = await client.get("/workspaces", headers={"Authorization": f"Bearer {_token()}"})
    assert resp.status_code == 200


async def test_valid_token_passes_and_sudo_is_derived(app, auth_headers, fake_forgejo):
    async with await client_for(app) as client:
        resp = await client.get("/workspaces", headers=auth_headers)
    assert resp.status_code == 200
    # sudo derived from the JWT email localpart
    assert ("GET", "/user/orgs", "alice") in fake_forgejo.calls


async def test_admin_token_never_appears_in_responses(app, auth_headers):
    async with await client_for(app) as client:
        for path in ("/workspaces", "/healthz"):
            resp = await client.get(path, headers=auth_headers)
            assert ADMIN_TOKEN not in resp.text


async def test_healthz_is_public(app):
    async with await client_for(app) as client:
        resp = await client.get("/healthz")
    assert resp.status_code == 200
