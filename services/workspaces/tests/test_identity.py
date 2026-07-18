import time

import jwt
import pytest
from httpx import ASGITransport, AsyncClient

from .conftest import JWT_SECRET

pytestmark = pytest.mark.asyncio


def make_token(email="alice@example.com", sub="u1"):
    return jwt.encode(
        {"sub": sub, "email": email, "aud": "authenticated",
         "exp": int(time.time()) + 3600},
        JWT_SECRET, algorithm="HS256",
    )


async def client_for(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://bff.test")


# ── forward-auth (ac-1 / ac-2 trust boundary) ──────────────────────────

async def test_forward_auth_rejects_anonymous(identity_app):
    async with await client_for(identity_app) as client:
        resp = await client.get("/auth/forward")
    assert resp.status_code == 401


async def test_forward_auth_ignores_spoofed_webauth_headers(identity_app):
    async with await client_for(identity_app) as client:
        resp = await client.get("/auth/forward",
                                headers={"X-WEBAUTH-USER": "catalyst-admin"})
    assert resp.status_code == 401


async def test_forward_auth_accepts_cookie_and_sets_identity_headers(identity_app):
    async with await client_for(identity_app) as client:
        client.cookies.set("catalyst_token", make_token())
        resp = await client.get("/auth/forward")
    assert resp.status_code == 200
    assert resp.headers["X-WEBAUTH-USER"] == "alice"
    assert resp.headers["X-WEBAUTH-EMAIL"] == "alice@example.com"
    assert resp.headers["X-WEBAUTH-FULLNAME"]


async def test_forward_auth_accepts_bearer(identity_app):
    async with await client_for(identity_app) as client:
        resp = await client.get("/auth/forward",
                                headers={"Authorization": f"Bearer {make_token()}"})
    assert resp.status_code == 200
    assert resp.headers["X-WEBAUTH-USER"] == "alice"


# ── workspace = org (ac-3) ──────────────────────────────────────────────

async def test_create_workspace_creates_org_and_team(identity_app, fake_forgejo):
    async with await client_for(identity_app) as client:
        resp = await client.post("/workspaces", json={"name": "team-alpha"},
                                 headers={"Authorization": f"Bearer {make_token()}"})
    assert resp.status_code == 201
    assert "team-alpha" in fake_forgejo.orgs
    assert ("team-alpha", "members", "alice") in fake_forgejo.teams
    # shadow user was ensured first
    assert "alice" in fake_forgejo.shadow_users


async def test_create_workspace_conflict(identity_app, fake_forgejo):
    fake_forgejo.orgs.append("taken-name")
    async with await client_for(identity_app) as client:
        resp = await client.post("/workspaces", json={"name": "taken-name"},
                                 headers={"Authorization": f"Bearer {make_token()}"})
    assert resp.status_code == 409


# ── credentials (ac-4) ──────────────────────────────────────────────────

async def test_add_ssh_key(identity_app, fake_forgejo):
    async with await client_for(identity_app) as client:
        resp = await client.post(
            "/me/ssh-keys",
            json={"title": "laptop", "key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIabcdefghij laptop"},
            headers={"Authorization": f"Bearer {make_token()}"})
    assert resp.status_code == 201
    assert ("alice", "laptop") in fake_forgejo.keys


async def test_mint_managed_pat_uses_basic_auth_path(identity_app, fake_forgejo):
    async with await client_for(identity_app) as client:
        resp = await client.post("/me/tokens",
                                 headers={"Authorization": f"Bearer {make_token()}"})
    assert resp.status_code == 201
    body = resp.json()
    assert body["token"].startswith("fjt_")
    assert body["name"].startswith("catalyst-managed-")
    assert any(m == "POST" and p.endswith("/tokens") for m, p in fake_forgejo.basic_calls)


# ── reconciliation (ac-5) ───────────────────────────────────────────────

async def test_reconcile_creates_and_suspends_shadows(identity_app, fake_forgejo):
    # mallory already has a shadow that is wrongly active + an expired PAT
    fake_forgejo.shadow_users["mallory"] = {"active": True, "prohibit_login": False}
    fake_forgejo.tokens["mallory"] = [{"id": 99, "name": "catalyst-managed-20200101000000"}]
    async with await client_for(identity_app) as client:
        resp = await client.post("/sync/reconcile",
                                 headers={"Authorization": f"Bearer {make_token()}"})
    assert resp.status_code == 200
    stats = resp.json()
    assert stats["users"] == 2
    assert stats["created"] == 1        # alice had no shadow
    assert stats["suspended"] == 1      # mallory suspended (inactive in Catalyst)
    assert stats["pats_pruned"] == 1    # 2020 token pruned
    assert fake_forgejo.shadow_users["mallory"]["prohibit_login"] is True
    assert fake_forgejo.tokens["mallory"] == []


async def test_reconcile_requires_super_admin(identity_app):
    async with await client_for(identity_app) as client:
        resp = await client.post(
            "/sync/reconcile",
            headers={"Authorization": f"Bearer {make_token(email='mallory@example.com', sub='u2')}"})
    assert resp.status_code == 403
