"""CAT-422: deleting a Project or a Workspace takes exactly its own Runtimes."""

import pytest
from fastapi.testclient import TestClient

from app.routes import favorites, instances

from .conftest import _Resp


def _runtime(rid, ref, name=None, **extra):
    return {"id": rid, "project_ref": ref, "type": "application",
            "name": name or str(ref).replace("/", "-") + "--dev", **extra}


FOO, FOOBAR = _runtime("r1", "acme/foo"), _runtime("r2", "acme/foobar")
RUNTIMES = [
    FOO, FOOBAR,
    _runtime("r3", "Acme/Foo", type="development"),            # git ignores case
    _runtime("r4", "acme-foo/x"),                              # its name begins acme-foo too
    _runtime("r5", None, name="acme-foo--old"),                # belongs to no Project
    _runtime("r6", "acme/foo", name="iris", type="model"),     # serving manages it
]


class _Answer:
    def __init__(self, body, status=200):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


@pytest.fixture
def world(app, monkeypatch):
    """What compute and the forge are asked. alice is the caller."""
    class World:
        admin, owner, listing, deleted, purged, repos = True, True, 200, [], [], []
        projects = ["foo"]
    w = World()
    w.deleted, w.purged, w.repos = [], [], []

    async def compute(request, method, path, **kw):
        if method == "DELETE" and path.startswith("/runtimes/"):
            w.deleted.append(path.rsplit("/", 1)[1])
            return _Answer({}, 204)
        if method == "DELETE":
            w.purged.append(path)
            return _Answer({}, 204)
        return _Answer(RUNTIMES, w.listing)
    monkeypatch.setattr(instances, "_compute", compute)
    monkeypatch.setattr(favorites, "_compute", compute)

    async def read(method, path, sudo=None, params=None):
        if path == "/orgs/acme/repos":
            start = (params["page"] - 1) * params["limit"]
            return _Resp(200, [{"name": n} for n in w.projects[start:start + params["limit"]]])
        return _Resp(200, {"permissions": {"admin": w.admin}})

    async def sudo(method, path, sudo, **kw):
        w.repos.append(path)
        return _Resp(204, None)

    async def admin(method, path, json=None, params=None):
        if path == "/orgs/acme/teams":
            return _Resp(200, [{"id": 7, "name": "Owners"}])
        if path == "/teams/7/members/alice":
            return _Resp(200 if w.owner else 404, {})
        if path == "/teams/7/members":              # alice is not on the first page
            start = (params["page"] - 1) * params["limit"]
            return _Resp(200, [{"login": f"o{i}"} for i in range(60)][start:start + params["limit"]])
        return _Resp(200, {"email": "alice@example.com", "active": True})
    monkeypatch.setattr(app.state.forgejo, "_request", read)
    monkeypatch.setattr(app.state.forgejo, "sudo", sudo)
    monkeypatch.setattr(app.state.forgejo, "admin", admin)
    return w


@pytest.fixture
def client(app, world, auth_headers):
    return TestClient(app, headers=auth_headers)


def test_deleting_a_project_leaves_one_with_a_longer_name(client, world):
    assert client.delete("/projects/acme/foo").status_code == 204
    assert world.deleted == ["r1", "r3"]
    assert world.repos == ["/repos/acme/foo"]
    assert world.purged == ["/favorites/purge/project/acme/foo"]


def test_somebody_without_the_right_loses_nothing(client, world):
    world.admin = False
    assert client.delete("/projects/acme/foo").status_code == 403
    assert (world.deleted, world.repos, world.purged) == ([], [], [])


def test_nothing_is_deleted_when_the_runtimes_are_not_known(client, world):
    world.listing = 503
    assert client.delete("/projects/acme/foo").status_code == 502
    assert (world.deleted, world.repos, world.purged) == ([], [], [])


def test_the_project_page_lists_only_its_own(client):
    rows = client.get("/projects/acme/foo/runtimes").json()
    assert [r["id"] for r in rows] == ["r1", "r3"]


def test_deleting_a_workspace_takes_every_page_of_its_projects(client, world):
    world.projects = ["foo"] + [f"p{i}" for i in range(60)]
    assert client.delete("/workspaces/acme?cascade=true").status_code == 204
    assert world.deleted == ["r1", "r3"]
    assert len(world.repos) == 62 and world.repos[-1] == "/orgs/acme"
    assert len(world.purged) == 61


def test_an_owner_beyond_the_first_page_is_an_owner(client, world, app):
    assert client.delete("/workspaces/acme").status_code == 409     # it has projects
    world.owner = False
    assert client.delete("/workspaces/acme").status_code == 403


@pytest.mark.asyncio
async def test_member_lists_have_every_page(app, world):
    assert len(await app.state.forgejo.team_members(7)) == 60
