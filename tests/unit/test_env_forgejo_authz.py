"""Compute-owned env-var authorization via Forgejo (WS spec 2e20b90c)."""

from types import SimpleNamespace

import pytest

from core.compute import forgejo_authz
from core.compute.forgejo_authz import (
    ForgejoAuthz,
    authorize_scope,
    forgejo_username_for,
    split_project_ref,
)
from models.env_vars import EnvScopeLevel


# ---- username derivation ---------------------------------------------------


def test_username_normalizes_localpart():
    assert forgejo_username_for("Al.Ice@example.com") == "al-ice"


def test_username_reserved_gets_suffix():
    assert forgejo_username_for("admin@example.com") == "admin-cat"


def test_username_empty_localpart():
    assert forgejo_username_for("@example.com") == ""


def test_split_project_ref():
    assert split_project_ref("acme/web") == ("acme", "web")
    for bad in ["acme", "acme/", "/web", ""]:
        with pytest.raises(ValueError):
            split_project_ref(bad)


# ---- Forgejo lookups (patch the HTTP layer) --------------------------------


def _authz(monkeypatch, responses):
    """Build a ForgejoAuthz whose _get_json returns canned (status, body)
    keyed by path substring."""
    fj = ForgejoAuthz("http://forge", "admin-token")

    async def fake_get_json(path, sudo=None):
        for needle, resp in responses.items():
            if needle in path:
                return resp
        return (404, {})

    monkeypatch.setattr(fj, "_get_json", fake_get_json)
    return fj


def test_disabled_without_admin_token():
    fj = ForgejoAuthz("http://forge", "")
    assert fj.enabled is False


@pytest.mark.asyncio
async def test_is_org_owner_true(monkeypatch):
    fj = _authz(
        monkeypatch,
        {
            "/orgs/acme/teams": (200, [{"id": 7, "name": "Owners"}, {"id": 8, "name": "members"}]),
            "/teams/7/members": (200, [{"login": "al-ice"}, {"login": "bob"}]),
        },
    )
    assert await fj.is_org_owner("acme", "al-ice") is True


@pytest.mark.asyncio
async def test_is_org_owner_false_when_not_member(monkeypatch):
    fj = _authz(
        monkeypatch,
        {
            "/orgs/acme/teams": (200, [{"id": 7, "name": "Owners"}]),
            "/teams/7/members": (200, [{"login": "bob"}]),
        },
    )
    assert await fj.is_org_owner("acme", "al-ice") is False


@pytest.mark.asyncio
async def test_is_org_owner_false_without_owners_team(monkeypatch):
    fj = _authz(monkeypatch, {"/orgs/acme/teams": (200, [{"id": 8, "name": "members"}])})
    assert await fj.is_org_owner("acme", "al-ice") is False


@pytest.mark.asyncio
async def test_has_repo_admin_true(monkeypatch):
    fj = _authz(
        monkeypatch,
        {"/repos/acme/web": (200, {"permissions": {"admin": True, "push": True}})},
    )
    assert await fj.has_repo_admin("acme", "web", "al-ice") is True


@pytest.mark.asyncio
async def test_has_repo_admin_false_when_only_push(monkeypatch):
    fj = _authz(
        monkeypatch,
        {"/repos/acme/web": (200, {"permissions": {"admin": False, "push": True}})},
    )
    assert await fj.has_repo_admin("acme", "web", "al-ice") is False


@pytest.mark.asyncio
async def test_has_repo_admin_false_on_404(monkeypatch):
    fj = _authz(monkeypatch, {"/repos/acme/web": (404, {})})
    assert await fj.has_repo_admin("acme", "web", "al-ice") is False


# ---- authorize_scope with downward reach -----------------------------------


class _FakeForgejo:
    def __init__(self, owner_of=(), repo_admin_of=()):
        self._owner_of = set(owner_of)
        self._repo_admin_of = set(repo_admin_of)

    async def is_org_owner(self, org, username):
        return (org, username) in self._owner_of

    async def has_repo_admin(self, owner, repo, username):
        return (owner, repo, username) in self._repo_admin_of


def _user(email="al-ice@example.com", super_admin=False):
    return SimpleNamespace(email=email, is_super_admin=super_admin)


@pytest.mark.asyncio
async def test_super_admin_reaches_everything():
    fj = _FakeForgejo()
    u = _user(super_admin=True)
    assert await authorize_scope(u, EnvScopeLevel.PLATFORM, None, fj)
    assert await authorize_scope(u, EnvScopeLevel.WORKSPACE, "acme", fj)
    assert await authorize_scope(u, EnvScopeLevel.PROJECT, "acme/web", fj)


@pytest.mark.asyncio
async def test_non_admin_denied_at_platform():
    assert not await authorize_scope(_user(), EnvScopeLevel.PLATFORM, None, _FakeForgejo())


@pytest.mark.asyncio
async def test_workspace_owner_allowed_at_workspace_and_downward_to_project():
    fj = _FakeForgejo(owner_of={("acme", "al-ice")})
    u = _user()
    assert await authorize_scope(u, EnvScopeLevel.WORKSPACE, "acme", fj)
    # downward reach: workspace owner administers all its projects
    assert await authorize_scope(u, EnvScopeLevel.PROJECT, "acme/web", fj)
    # but NOT another workspace
    assert not await authorize_scope(u, EnvScopeLevel.WORKSPACE, "other", fj)


@pytest.mark.asyncio
async def test_project_admin_allowed_only_at_own_project():
    fj = _FakeForgejo(repo_admin_of={("acme", "web", "al-ice")})
    u = _user()
    assert await authorize_scope(u, EnvScopeLevel.PROJECT, "acme/web", fj)
    # no upward reach to the workspace tier
    assert not await authorize_scope(u, EnvScopeLevel.WORKSPACE, "acme", fj)
    # not another project
    assert not await authorize_scope(u, EnvScopeLevel.PROJECT, "acme/api", fj)
