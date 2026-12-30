"""CAT-418: who may read a Workspace's member list, and adding a Member to a
Workspace whose organization has no ``members`` team."""

import pytest
from fastapi.testclient import TestClient

from app.identity_db import IdentityUser

from .conftest import FakeIdentityDB, _Resp

ACME = "/workspaces/acme/members"
NEWCOMER = {"email": "carol@example.com"}


class Org:
    """Organizations as Forgejo answers for them. alice is the caller."""

    def __init__(self):
        self.teams = {"acme": {"Owners": ["dora"]}}
        self.calls, self.refuse_team, self.down = [], None, False
        self.team_bodies, self.emails = [], {}
        self.no_account, self.created, self.repo_admins = set(), [], ["dora"]

    def _ids(self, org):
        return {name: i for i, name in enumerate(self.teams[org], 1)}

    async def admin(self, method, path, json=None, params=None):
        self.calls.append((method, path))
        if self.down:
            return _Resp(500, {})
        parts = path.strip("/").split("/")
        if path == "/admin/users":
            self.created.append(json["username"])
            return _Resp(201, {})
        if parts[0] == "users" and method == "GET":
            if parts[1] in self.no_account and parts[1] not in self.created:
                return _Resp(404, {})
            return _Resp(200, {"active": True, "prohibit_login": False,
                               "email": self.emails.get(parts[1], f"{parts[1]}@example.com")})
        if parts[0] == "teams":
            name = list(self.teams["acme"])[int(parts[1]) - 1]
            if method == "PUT":
                self.teams["acme"][name].append(parts[3])
                return _Resp(204, None)
            if method == "DELETE":
                if name == "Owners" and self.teams["acme"][name] == [parts[3]]:
                    return _Resp(500, {"message": "user is the last member of owner team"})
                self.teams["acme"][name] = [u for u in self.teams["acme"][name] if u != parts[3]]
                return _Resp(204, None)
            if len(parts) == 4:
                return _Resp(200 if parts[3] in self.teams["acme"][name] else 404, {})
            return _Resp(200, [{"login": u} for u in self.teams["acme"][name]])
        if parts[0] != "orgs" or parts[1] not in self.teams:
            return _Resp(404, {})
        org = parts[1]
        members = sorted({u for t in self.teams[org].values() for u in t})
        if len(parts) == 2:
            return _Resp(200, {"username": org})
        if parts[2] == "teams":
            return _Resp(200, [{"id": i, "name": n} for n, i in self._ids(org).items()])
        if len(parts) == 3:
            return _Resp(200, [{"login": u} for u in members])
        return _Resp(204 if parts[3] in members else 404, None)

    async def read(self, method, path, sudo=None, params=None):
        """Impersonated reads. Organizations are public, as Forgejo makes them."""
        parts = path.strip("/").split("/")
        if parts[0] == "orgs":
            return _Resp(200, []) if parts[1] in self.teams else _Resp(404, {})
        inside = sudo in {u for t in self.teams["acme"].values() for u in t}
        if parts[:3] != ["repos", "acme", "web"] or not inside:
            return _Resp(404, {})
        return _Resp(200, {"permissions": {"admin": sudo in self.repo_admins}})

    async def sudo(self, method, path, sudo, json=None, params=None):
        self.calls.append((method, path, sudo))
        if "/collaborators/" in path:
            return _Resp(204, None)
        if path.endswith("/repos"):
            return _Resp(403 if path.split("/")[2] in self.teams else 404, {})
        if self.refuse_team == "race":          # somebody else was faster
            self.teams["acme"]["members"] = []
            return _Resp(422, {})
        if self.refuse_team:
            return _Resp(500, {})
        self.team_bodies.append(json)
        self.teams[path.split("/")[2]][json["name"]] = []
        return _Resp(201, {})


@pytest.fixture
def org(app, monkeypatch):
    from app import forgejo

    fake = Org()
    monkeypatch.setattr(forgejo.ForgejoClient, "admin",
                        lambda self, *a, **kw: fake.admin(*a, **kw))
    monkeypatch.setattr(forgejo.ForgejoClient, "sudo",
                        lambda self, *a, **kw: fake.sudo(*a, **kw))
    monkeypatch.setattr(forgejo.ForgejoClient, "_request",
                        lambda self, *a, **kw: fake.read(*a, **kw))
    fake.people = [IdentityUser("u1", "alice@example.com", "Alice", True, False),
                   IdentityUser("u3", "carol@example.com", "Carol", True, False)]
    app.state.identity = FakeIdentityDB(fake.people)
    return fake


@pytest.fixture
def client(app, org, auth_headers):
    return TestClient(app, headers=auth_headers)


def _alice(org, **fields):
    org.people[0] = org.people[0].__class__(**{**org.people[0].__dict__, **fields})


def test_non_member_gets_the_answer_for_a_workspace_that_does_not_exist(client):
    refused, missing = client.get(ACME), client.get("/workspaces/nope/members")
    assert refused.status_code == missing.status_code == 404
    assert refused.content == missing.content and "dora" not in refused.text


def test_unknown_person_and_disabled_super_admin_are_refused(client, org):
    _alice(org, is_super_admin=True, is_active=False)
    assert client.get(ACME).status_code == 404
    org.people.pop(0)
    assert client.get(ACME).status_code == 404


def test_members_read_the_list(client, org):
    org.teams["acme"]["members"] = ["alice"]
    resp = client.get(ACME)
    assert resp.status_code == 200
    assert {m["username"]: m["role"] for m in resp.json()} == {
        "alice": "Member", "dora": "Owner"}


def test_somebody_elses_membership_under_the_same_git_name_does_not_count(client, org):
    """alice@other.com and alice@example.com both derive the name ``alice``."""
    org.teams["acme"]["members"] = ["alice"]
    org.emails["alice"] = "alice@other.com"
    refused = client.get(ACME)
    assert refused.status_code == 404
    assert refused.content == client.get("/workspaces/nope/members").content


def test_super_admin_reads_every_list_that_exists(client, org):
    _alice(org, is_super_admin=True)
    assert [m["username"] for m in client.get(ACME).json()] == ["dora"]
    assert client.get("/workspaces/nope/members").status_code == 404


def test_forge_failure_is_not_taken_for_an_answer(client, org):
    org.teams["acme"]["members"] = ["alice"]
    org.down = True
    assert client.get(ACME).status_code == 502


@pytest.mark.parametrize("ref", ["..", "acme%3Fx=1", "acme%23", "-acme", "a%20b"])
def test_odd_reference_never_reaches_the_forge(client, org, ref):
    assert client.get(f"/workspaces/{ref}/members").status_code == 404
    assert org.calls == []


def test_adding_a_member_creates_the_missing_team_once(client, org):
    org.teams["acme"]["Owners"].append("alice")
    assert client.put(ACME, json=NEWCOMER).status_code == 201
    assert org.teams["acme"]["members"] == ["carol"]
    assert ("POST", "/orgs/acme/teams", "alice") in org.calls
    assert client.put(ACME, json=NEWCOMER).status_code == 201
    assert len(org.team_bodies) == 1


async def test_the_team_has_the_rights_of_a_new_workspace(client, org, app):
    org.teams["acme"]["Owners"].append("alice")
    client.put(ACME, json=NEWCOMER)
    made_on_add = org.team_bodies[0]
    org.teams["fresh"] = {}
    app.state.forgejo.sudo = _creates_org(org)
    await app.state.sync.ensure_workspace_org("fresh", "alice")
    assert org.team_bodies[1] == made_on_add
    assert made_on_add["name"] == "members" and made_on_add["permission"] == "write"


def _creates_org(org):
    async def sudo(method, path, sudo, json=None, params=None):
        return (_Resp(201, {}) if path == "/orgs"
                else await org.sudo(method, path, sudo, json))
    return sudo


def test_team_made_by_somebody_else_meanwhile_is_used(client, org):
    org.teams["acme"]["Owners"].append("alice")
    org.refuse_team = "race"
    assert client.put(ACME, json=NEWCOMER).status_code == 201
    assert org.teams["acme"]["members"] == ["carol"]


def test_team_that_cannot_be_created_is_said_plainly(client, org):
    org.teams["acme"]["Owners"].append("alice")
    org.refuse_team = "error"
    resp = client.put(ACME, json=NEWCOMER)
    assert resp.status_code == 502 and "members team" in resp.json()["detail"]


def test_only_owners_add_or_remove_and_create_no_team(client, org):
    org.teams["acme"]["members"] = ["alice"]
    for ref in ("acme", "nope"):
        path = f"/workspaces/{ref}/members"
        assert client.put(path, json=NEWCOMER).status_code == 403
        assert client.delete(f"{path}/dora").status_code == 403
    assert org.team_bodies == [] and not [c for c in org.calls if c[0] != "GET"]


def test_a_look_alike_of_an_owner_manages_nothing(app, auth_headers, org):
    """alice@other.example derives the same username as the Owner alice."""
    org.teams["acme"] = {"Owners": ["alice"], "members": ["bob"]}
    org.emails["alice"] = "alice@other.example"
    client = TestClient(app)
    answers = [client.put(ACME, json=NEWCOMER, headers=auth_headers),
               client.delete(f"{ACME}/bob", headers=auth_headers),
               client.delete("/workspaces/acme", headers=auth_headers)]
    assert [r.status_code for r in answers] == [403, 403, 403]
    assert org.teams["acme"] == {"Owners": ["alice"], "members": ["bob"]}
    assert not [c for c in org.calls if c[0] in ("PUT", "DELETE", "POST")]


# ── CAT-421 ─────────────────────────────────────────────────────────────────

WEB = "/projects/acme/web/collaborators"


def _writes(org):
    return [c for c in org.calls if c[0] != "GET"]


def _make_alice_owner(org):
    org.teams["acme"] = {"Owners": ["dora", "alice"], "members": []}
    org.repo_admins.append("alice")


@pytest.mark.parametrize("path", [ACME, WEB])
def test_adding_a_person_never_adds_somebody_elses_account(client, org, path):
    """The git account carol belongs to carol@other.example."""
    _make_alice_owner(org)
    org.emails["carol"] = "carol@other.example"
    resp = client.put(path, json=NEWCOMER)
    assert resp.status_code == 409 and "belongs to another account" in resp.json()["detail"]
    assert _writes(org) == []


@pytest.mark.parametrize("path", [ACME, WEB])
def test_a_deactivated_person_is_not_added_or_switched_on(client, org, path):
    _make_alice_owner(org)
    org.people[1] = IdentityUser("u3", "carol@example.com", "Carol", False, False)
    assert client.put(path, json=NEWCOMER).status_code == 404
    assert _writes(org) == []


def test_an_owner_made_a_member_is_no_longer_an_owner(client, org):
    _make_alice_owner(org)
    resp = client.put(ACME, json={"email": "alice@example.com", "role": "Member"})
    assert resp.status_code == 201
    assert org.teams["acme"] == {"Owners": ["dora"], "members": ["alice"]}


def test_the_last_owner_is_neither_demoted_nor_removed(client, org):
    org.teams["acme"] = {"Owners": ["alice"], "members": ["bob"]}
    demoted = client.put(ACME, json={"email": "alice@example.com", "role": "Member"})
    removed = client.delete(f"{ACME}/alice")
    assert demoted.status_code == removed.status_code == 409
    assert "last Owner" in demoted.json()["detail"]
    assert org.teams["acme"] == {"Owners": ["alice"], "members": ["bob"]}


def test_a_failed_removal_is_not_reported_as_done(client, org, app, monkeypatch):
    _make_alice_owner(org)

    async def refuse(team_id, username):
        return _Resp(500, {})
    monkeypatch.setattr(app.state.forgejo, "remove_team_member", refuse)
    assert client.delete(f"{ACME}/dora").status_code == 502


@pytest.mark.parametrize("path", [f"{ACME}/%2e%2e", f"{WEB}/%2e%2e"])
def test_odd_username_never_reaches_the_forge(client, org, path):
    _make_alice_owner(org)
    assert client.delete(path).status_code == 404
    assert _writes(org) == []


ROUTES = [("GET", "/workspaces/{}/projects", None),
          ("POST", "/workspaces/{}/projects", {"name": "web"}),
          ("GET", "/workspaces/{}/members", None),
          ("PUT", "/workspaces/{}/members", NEWCOMER),
          ("DELETE", "/workspaces/{}/members/dora", None),
          ("DELETE", "/workspaces/{}", None),
          ("PUT", "/projects/{}/web/collaborators", NEWCOMER)]


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_a_non_member_cannot_tell_whether_a_workspace_exists(client, org, method, path, body):
    org.no_account.add("carol")
    there, missing = (client.request(method, path.format(ref), json=body)
                      for ref in ("acme", "nope"))
    assert there.status_code == missing.status_code >= 400
    assert there.content == missing.content
    assert org.created == [] and _writes(org) == []


def test_a_member_still_lists_the_projects_of_an_empty_workspace(client, org):
    org.teams["acme"]["members"] = ["alice"]
    resp = client.get("/workspaces/acme/projects")
    assert (resp.status_code, resp.json()) == (200, [])


def test_no_account_for_a_collaborator_the_caller_may_not_add(client, org):
    org.teams["acme"]["members"] = ["alice"]          # reads the project, no admin
    org.no_account.add("carol")
    assert client.put(WEB, json=NEWCOMER).status_code == 403
    assert org.created == []
    org.repo_admins.append("alice")
    assert client.put(WEB, json=NEWCOMER).status_code == 201
    assert org.created == ["carol"]
