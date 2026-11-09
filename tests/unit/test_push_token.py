"""Per-commit push tokens (WS c234101b): minted write:repository for the
caller's own shadow user, revoked right after the push, pruned if left over."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from core.compute.forgejo_authz import (CLONE_TOKEN_PREFIX, PUSH_TOKEN_PREFIX, ForgejoAuthz,
                                        ForgejoUnavailable, _clone_token_issued)
from services.compute import push_token, workspace_membership


class FakeHTTP:
    def __init__(self):
        self.calls = []
        self.users = {"chris": "chris@example.com"}
        self.mint_status = 201

    async def __call__(self, method, path, *, sudo=None, json=None, basic=False, params=None):
        self.calls.append((method, path, basic, json))
        if method == "GET" and path.startswith("/users/"):
            name = path.split("/")[2]
            return (200, {"active": True, "email": self.users[name]}) if name in self.users else (404, {})
        if method == "POST" and path.endswith("/tokens"):
            return self.mint_status, {"sha1": "t0k3n", "id": 77, "name": json["name"]}
        if method == "DELETE":
            return 204, None
        return 404, None


def _client(http: FakeHTTP) -> ForgejoAuthz:
    c = ForgejoAuthz("http://forgejo", "admin-token", admin_user="root", admin_password="pw")
    c._request = http  # type: ignore[method-assign]
    return c


def _user(email="chris@example.com", service_account=False):
    return SimpleNamespace(email=email, is_service_account=service_account, is_super_admin=False)


@pytest.mark.asyncio
async def test_mint_token_requests_write_repository_with_the_push_prefix():
    http = FakeHTTP()
    tok = await _client(http).mint_token("chris", prefix=PUSH_TOKEN_PREFIX, scopes=["write:repository"])
    assert tok == (77, "t0k3n")
    method, path, basic, body = http.calls[-1]
    assert (method, path, basic) == ("POST", "/users/chris/tokens", True)
    assert body["scopes"] == ["write:repository"] and body["name"].startswith(PUSH_TOKEN_PREFIX)


@pytest.mark.asyncio
async def test_delete_token_uses_basic_auth_and_reports_success():
    http = FakeHTTP()
    assert await _client(http).delete_token("chris", 77) is True
    assert http.calls[-1][:3] == ("DELETE", "/users/chris/tokens/77", True)


def test_stale_push_tokens_are_pruned_like_clone_tokens():
    cutoff = datetime(2026, 1, 2, tzinfo=timezone.utc)
    old = (cutoff - timedelta(hours=2)).strftime("%Y%m%d%H%M%S")
    assert _clone_token_issued(f"{PUSH_TOKEN_PREFIX}{old}-ab12", cutoff) is True
    assert _clone_token_issued(f"{CLONE_TOKEN_PREFIX}{old}-ab12", cutoff) is True
    assert _clone_token_issued("my-own-token", cutoff) is False


@pytest.mark.asyncio
async def test_mint_push_token_for_the_callers_shadow_user(monkeypatch):
    http = FakeHTTP()
    monkeypatch.setattr(workspace_membership, "_forgejo", _client(http))
    cred = await push_token.mint_push_token(_user())
    assert cred == push_token.PushCredential(username="chris", token="t0k3n", token_id=77)
    assert await push_token.revoke_push_token(cred) is True
    assert http.calls[-1][1] == "/users/chris/tokens/77"


@pytest.mark.asyncio
async def test_no_token_for_service_accounts_or_when_forgejo_refuses(monkeypatch):
    http = FakeHTTP()
    monkeypatch.setattr(workspace_membership, "_forgejo", _client(http))
    assert await push_token.mint_push_token(_user(service_account=True)) is None
    http.mint_status = 403
    assert await push_token.mint_push_token(_user()) is None


@pytest.mark.asyncio
async def test_forgejo_outage_degrades_to_no_token(monkeypatch):
    class Down(FakeHTTP):
        async def __call__(self, *a, **k):
            raise ForgejoUnavailable("down")
    monkeypatch.setattr(workspace_membership, "_forgejo", _client(Down()))
    assert await push_token.mint_push_token(_user()) is None
