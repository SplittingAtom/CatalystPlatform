"""``GET /foundry/workspaces/{ref}/projects`` — a Workspace's Forgejo repositories.

Authz rule under test: same gate as the Runtime routes (Forgejo org membership,
no service accounts); a member's listing is impersonated (``Sudo``) so repos
they cannot see in Forgejo stay hidden; only the allowlisted fields leave.
"""

import asyncio
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from core.compute.forgejo_authz import ForgejoAuthz, ForgejoUnavailable
from services.compute import foundry_read

ALICE_ID = UUID("11111111-1111-1111-1111-111111111111")


def _user(email="alice@example.com", *, super_admin=False, service_account=False):
    return SimpleNamespace(id=ALICE_ID, email=email, display_name="X",
                           is_super_admin=super_admin, is_service_account=service_account)


class FakeForgejo:
    def __init__(self, members, repos, *, unavailable=False):
        self.enabled = True
        self.members = members
        self.repos = repos
        self.unavailable = unavailable
        self.repo_calls = []

    async def is_same_person(self, username, email):
        return email == f"{username}@example.com"

    async def is_org_owner(self, org, username):
        return False

    async def _get_json(self, path, sudo=None):
        org, username = path.split("/orgs/")[1].split("/members/")
        return (204 if username in self.members.get(org, set()) else 404), None

    async def list_org_repos(self, org, sudo=None):
        self.repo_calls.append((org, sudo))
        if self.unavailable:
            raise ForgejoUnavailable("down")
        return list(self.repos.get(org, []))


REPOS = {"acme": [
    {"name": "site", "description": "Marketing site", "private": False,
     "updated_at": "2026-10-20T10:00:00Z", "id": 9, "html_url": "http://f/acme/site",
     "clone_url": "http://f/acme/site.git", "owner": {"login": "acme"},
     "permissions": {"admin": True}},
    {"name": "api", "description": None, "private": True},
    {"name": "api", "description": "dup", "private": True},
    {"name": "..", "description": "bad"},
    {"name": ".", "description": "bad"},
    {"name": "bad name", "description": "bad"},
    {"name": "x" * 101},
    {"name": "long", "description": "d" * 600},
]}


@pytest.fixture
def harness(monkeypatch):
    forgejo = FakeForgejo({"acme": {"alice"}}, REPOS)
    monkeypatch.setattr(foundry_read, "get_forgejo", lambda: forgejo)
    app = FastAPI()
    app.include_router(foundry_read.router)
    state = SimpleNamespace(user=_user())
    app.dependency_overrides[get_current_user] = lambda: state.user
    app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    return SimpleNamespace(client=TestClient(app), state=state, forgejo=forgejo)


def test_member_uses_sudo_and_gets_sorted_deduped_valid_repos(harness):
    r = harness.client.get("/foundry/workspaces/Acme/projects")
    assert r.status_code == 200
    body = r.json()
    assert harness.forgejo.repo_calls == [("acme", "alice")]
    assert body["workspace_ref"] == "acme"
    assert [p["ref"] for p in body["projects"]] == ["api", "long", "site"]
    assert body["count"] == 3
    assert body["projects"][2] == {"ref": "site", "project_ref": "acme/site", "name": "site",
                                   "description": "Marketing site", "private": False,
                                   "updated_at": "2026-10-20T10:00:00Z"}
    assert body["projects"][0]["description"] == "" and body["projects"][0]["updated_at"] is None
    assert body["projects"][0]["private"] is True
    assert len(body["projects"][1]["description"]) == 500


def test_no_forgejo_internals_in_body(harness):
    text = harness.client.get("/foundry/workspaces/acme/projects").text
    for leak in ("html_url", "clone_url", "permissions", "owner", "http://f/"):
        assert leak not in text


def test_super_admin_uses_no_sudo(harness):
    harness.state.user = _user("admin@example.com", super_admin=True)
    assert harness.client.get("/foundry/workspaces/acme/projects").status_code == 200
    assert harness.forgejo.repo_calls == [("acme", None)]


def test_non_member_403(harness):
    harness.state.user = _user("carol@example.com")
    assert harness.client.get("/foundry/workspaces/acme/projects").status_code == 403
    assert harness.forgejo.repo_calls == []


def test_bad_ref_422(harness):
    assert harness.client.get("/foundry/workspaces/Bad Name!/projects").status_code == 422


def test_service_account_403(harness):
    harness.state.user = _user("alice@service-account.local", service_account=True)
    assert harness.client.get("/foundry/workspaces/acme/projects").status_code == 403


def test_outage_502(harness):
    harness.forgejo.unavailable = True
    r = harness.client.get("/foundry/workspaces/acme/projects")
    assert r.status_code == 502
    assert r.json() == {"detail": "Workspace directory is unavailable"}


def _authz(pages_result, enabled=True):
    a = ForgejoAuthz("http://forgejo", "tok")
    calls = []

    async def fake(path, sudo=None, *, missing_ok=False):
        calls.append((path, sudo, missing_ok))
        return pages_result

    a._get_all_pages = fake
    return a, calls


def test_list_org_repos_paginates_with_sudo_and_none_becomes_empty():
    a, calls = _authz([{"name": "r"}])
    assert asyncio.run(a.list_org_repos("acme", sudo="alice")) == [{"name": "r"}]
    assert calls == [("/orgs/acme/repos", "alice", True)]
    a, _ = _authz(None)
    assert asyncio.run(a.list_org_repos("acme")) == []
