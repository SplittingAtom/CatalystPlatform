"""WS b4378503: a Runtime created with ``project_clone_url`` can clone a private Project.

Forgejo refuses anonymous clones, so after the membership gate passes compute mints a
short-lived ``read:repository`` token for the caller's shadow user (basic auth, the only
auth Forgejo accepts for token management), prunes that user's stale ``catalyst-clone-*``
tokens, and hands the token to ``resolve_config`` as ``project_git_token``. Pinned: the
token is never minted for refused callers, an explicit token, or when
admin basic creds are unset; minting failures degrade to today's behaviour; the token
appears in no log record.
"""

from __future__ import annotations

import re
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from api.routes import workspaces as ws_routes
from core.compute.forgejo_authz import ForgejoAuthz, ForgejoUnavailable
from core.compute.repository import SubdomainTaken
from models.compute import RuntimeType, WorkspaceCreate
from services.compute import clone_token, workspace_membership
from tests.unit.test_create_runtime_membership import SETTINGS, FakeProvisioner, FakeRepo

ACME_URL = "https://git.example/acme/site.git"
TOKEN = "f00dfacef00dfacef00dfacef00dfacef00dface"


def _stamp(delta):
    return "catalyst-clone-" + (datetime.now(timezone.utc) - delta).strftime("%Y%m%d%H%M%S")


class FakeHTTP:
    def __init__(self):
        self.calls = []
        self.users = {"alice": "alice@example.com"}
        self.tokens = [{"id": 1, "name": _stamp(timedelta(hours=30))},
                       {"id": 2, "name": _stamp(timedelta(hours=1))},
                       {"id": 3, "name": "my-own-token"},
                       {"id": 4, "name": "catalyst-clone-garbage"}]
        self.mint_status = 201
        self.down = False

    async def __call__(self, method, path, *, sudo=None, json=None, basic=False, params=None):
        self.calls.append((method, path, basic, json))
        if self.down:
            raise ForgejoUnavailable("down")
        if method == "GET" and "/members/" in path:
            org, name = path.split("/orgs/")[1].split("/members/")
            return (204 if (org, name) == ("acme", "alice") else 404), None
        if method == "GET" and path.endswith("/teams"):
            return 200, []
        if method == "GET" and path.endswith("/tokens"):
            return 200, list(self.tokens)
        if method == "GET" and path.startswith("/users/"):
            name = path.split("/")[2]
            return (200, {"active": True, "email": self.users[name]}) if name in self.users else (404, {})
        if method == "POST" and path == "/admin/users":
            self.users[json["username"]] = json["email"]
            return 201, {}
        if method == "POST" and path.endswith("/tokens"):
            return self.mint_status, {"sha1": TOKEN, "id": 9, "name": json["name"]}
        return 204, None


def _user(email="alice@example.com", *, super_admin=False, service_account=False):
    return SimpleNamespace(id=uuid4(), email=email, is_super_admin=super_admin,
                           is_service_account=service_account)


def _payload(**kw):
    return WorkspaceCreate(**{"name": "my-runtime", "type": RuntimeType.DEVELOPMENT,
                              "project_clone_url": ACME_URL, **kw})


@pytest.fixture
def h(monkeypatch):
    repo, prov, http = FakeRepo(), FakeProvisioner(), FakeHTTP()
    forgejo = ForgejoAuthz("http://forge", "admin-token", admin_user="root", admin_password="pw")
    monkeypatch.setattr(forgejo, "_request", http)

    async def get_json(path, sudo=None):
        return await http("GET", path, sudo=sudo)

    monkeypatch.setattr(forgejo, "_get_json", get_json)
    monkeypatch.setattr(ws_routes, "get_repository", lambda: repo)
    monkeypatch.setattr(ws_routes, "get_provisioner", lambda: prov)
    monkeypatch.setattr(ws_routes, "get_compute_settings", lambda: SETTINGS)
    monkeypatch.setattr(ws_routes, "_require_module_edit", lambda _u: None)
    monkeypatch.setattr(ws_routes, "_hydrate_workspace_effective", lambda _u, ws: ws)
    monkeypatch.setattr(ws_routes, "publish_runtime_event", lambda *a, **k: None)
    monkeypatch.setattr(ws_routes, "observe_workspace_counts", lambda _r: None)
    monkeypatch.setattr(workspace_membership, "get_forgejo", lambda: forgejo)
    monkeypatch.setattr(clone_token, "allowed_clone_hosts", lambda: frozenset({"git.example"}))
    return SimpleNamespace(prov=prov, http=http, forgejo=forgejo)


def _mints(h):
    return [c for c in h.http.calls if c[0] == "POST" and c[1].endswith("/tokens")]


class TestCloneToken:
    async def test_member_gets_read_only_token_passed_to_resolve_config(self, h, caplog):
        caplog.set_level(logging.DEBUG)
        ws = await ws_routes.create_workspace(_payload(), _user())
        assert h.prov.resolved[0]["project_git_token"] == TOKEN
        (mint,) = _mints(h)
        assert mint[1] == "/users/alice/tokens" and mint[2] is True  # basic auth
        assert mint[3]["scopes"] == ["read:repository"]
        assert re.fullmatch(r"catalyst-clone-\d{14}-[0-9a-f]{6}", mint[3]["name"])
        assert TOKEN not in caplog.text
        assert TOKEN not in repr(ws)

    async def test_stale_clone_tokens_are_pruned_before_minting(self, h):
        await ws_routes.create_workspace(_payload(), _user())
        deletes = [c[1] for c in h.http.calls if c[0] == "DELETE"]
        assert deletes == ["/users/alice/tokens/1"]
        assert all(c[2] for c in h.http.calls if "/tokens" in c[1])
        order = [c[0] for c in h.http.calls if "/tokens" in c[1]]
        assert order.index("DELETE") < order.index("POST")

    async def test_missing_shadow_user_is_created_first(self, h):
        h.http.users.pop("alice")  # only a super-admin passes the gate without one
        await ws_routes.create_workspace(_payload(), _user(super_admin=True))
        paths = [c[1] for c in h.http.calls]
        assert paths.index("/admin/users") < paths.index("/users/alice/tokens")

    async def test_explicit_token_is_not_replaced(self, h):
        await ws_routes.create_workspace(_payload(project_git_token="mine"), _user())
        assert h.prov.resolved[0]["project_git_token"] == "mine"
        assert _mints(h) == []

    async def test_no_admin_basic_creds_means_no_mint_no_error(self, h, monkeypatch):
        monkeypatch.setattr(h.forgejo, "_admin_password", "")
        await ws_routes.create_workspace(_payload(), _user())
        assert h.prov.resolved[0]["project_git_token"] is None
        assert [c for c in h.http.calls if "/tokens" in c[1]] == []

    async def test_mint_failure_degrades_to_no_token(self, h, caplog):
        h.http.mint_status = 500
        await ws_routes.create_workspace(_payload(), _user())
        assert h.prov.resolved[0]["project_git_token"] is None
        assert len(h.prov.provisioned) == 1
        assert TOKEN not in caplog.text

    async def test_non_member_is_403_before_minting(self, h):
        with pytest.raises(HTTPException) as e:
            await ws_routes.create_workspace(_payload(), _user("bob@example.com"))
        assert e.value.status_code == 403
        assert [c for c in h.http.calls if "/tokens" in c[1]] == []

    async def test_service_account_is_403_before_minting(self, h):
        sa = _user("ci@service-account.local", service_account=True)
        with pytest.raises(HTTPException):
            await ws_routes.create_workspace(_payload(), sa)
        assert [c for c in h.http.calls if "/tokens" in c[1]] == []

    async def test_foreign_git_host_never_gets_a_token(self, h, caplog):
        """The membership gate passes on the org NAME, so a clone URL on another host
        would otherwise carry the caller's token there (security review HIGH 1)."""
        with caplog.at_level(logging.WARNING):
            await ws_routes.create_workspace(
                _payload(project_clone_url="https://evil.example/acme/site.git"), _user())
        assert _mints(h) == []
        assert h.prov.resolved[0]["project_git_token"] is None
        assert TOKEN not in caplog.text

    async def test_colliding_shadow_user_never_gets_a_token(self, h):
        """``a.lice@other`` maps to the same shadow name as ``alice@example.com``: a
        shadow whose email is not the caller's is no identity (security review HIGH 2)."""
        h.http.users = {"alice": "alice@other.example"}
        with pytest.raises(HTTPException) as e:      # nor a Runtime in the Workspace (CAT-421)
            await ws_routes.create_workspace(_payload(), _user("alice@example.com"))
        assert e.value.status_code == 403
        await ws_routes.create_workspace(_payload(), _user("alice@example.com", super_admin=True))
        assert _mints(h) == []
        assert h.prov.resolved[0]["project_git_token"] is None
        assert all(p != "/admin/users" for _, p, _, _ in h.http.calls)

    async def test_no_clone_url_never_mints(self, h):
        await ws_routes.create_workspace(_payload(project_clone_url=None), _user())
        assert h.http.calls == []


class TestARefusedCreateLeavesNoToken:
    """CAT-423: some refusals are only known after the token was needed."""

    @pytest.mark.parametrize("step, error, status", [
        ("resolve_config", ValueError("bad subdomain"), 400),
        ("create_workspace", SubdomainTaken("web"), 409),
        ("create_workspace", RuntimeError("cluster"), 500)])
    async def test_it_is_revoked(self, h, monkeypatch, step, error, status):
        def refuse(**_kw):
            raise error
        monkeypatch.setattr(h.prov, step, refuse)
        with pytest.raises(HTTPException) as e:
            await ws_routes.create_workspace(_payload(), _user())
        assert e.value.status_code == status and len(_mints(h)) == 1
        assert h.http.calls[-1][:3] == ("DELETE", "/users/alice/tokens/9", True)

    async def test_the_token_of_an_accepted_create_stays(self, h):
        await ws_routes.create_workspace(_payload(), _user())
        assert "/users/alice/tokens/9" not in [c[1] for c in h.http.calls]

    async def test_a_token_the_caller_brought_is_not_ours_to_revoke(self, h, monkeypatch):
        def refuse(**_kw):
            raise ValueError("no")
        monkeypatch.setattr(h.prov, "resolve_config", refuse)
        with pytest.raises(HTTPException):
            await ws_routes.create_workspace(_payload(project_git_token="mine"), _user())
        assert [c for c in h.http.calls if "/tokens" in c[1]] == []
