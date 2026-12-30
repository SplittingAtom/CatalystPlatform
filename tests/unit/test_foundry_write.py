"""Membership-enforced Foundry writes (Foundry MCP Phase 3).

What these pin down (against a real ``ForgejoAuthz`` whose HTTP layer is faked,
so the exact Forgejo wire calls are asserted):

* ``POST /foundry/workspaces`` ensures the caller's shadow user, creates the org
  impersonating them (they land in Owners) plus the ``members`` team — the BFF's
  semantics; a taken name is 409, a service account is refused before any write;
* ``POST /foundry/workspaces/{ref}/projects`` is membership-gated and created
  impersonated (never as the raw admin);
* ``POST /foundry/workspaces/{ref}/projects/{p}/files`` resolves blob shas with
  ``Sudo`` and sends ONE ChangeFiles commit; caps are 422s before Forgejo;
* responses carry only the contract's keys (no ids, tokens or raw bodies).
"""

import base64
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes.workspaces import require_workspaces_enabled
from core.compute.forgejo_authz import ForgejoAuthz, ForgejoUnavailable
from services.compute import foundry_read, foundry_write, workspace_membership

WRITES = {"POST", "PUT", "PATCH", "DELETE"}


def _user(email="alice@example.com", *, super_admin=False, service_account=False):
    return SimpleNamespace(id="u1", email=email, display_name="X",
                           is_super_admin=super_admin, is_service_account=service_account)


class FakeHTTP:
    """Routes ``(method, path)`` to canned ``(status, body)``; records every call."""

    def __init__(self):
        self.calls = []
        self.users = {"alice": {"active": True, "email": "alice@example.com"}}
        self.members = {"acme": {"alice"}}
        self.files = {}                 # path -> sha in acme/site
        self.status = {}                # (method, path) -> status override
        self.down = False

    def writes(self):
        return [c for c in self.calls if c["method"] in WRITES]

    async def __call__(self, method, path, *, sudo=None, json=None, basic=False, params=None):
        self.calls.append({"method": method, "path": path, "sudo": sudo, "json": json,
                           "basic": basic, "params": params})
        if self.down:
            raise ForgejoUnavailable("down")
        if (method, path) in self.status:
            return self.status[(method, path)], {"message": "raw forgejo body", "id": 99}
        return self._route(method, path, sudo, json)

    def _route(self, method, path, sudo, json):
        if method == "GET" and path.startswith("/users/"):
            u = self.users.get(path.split("/")[2])
            return (200, {"id": 5, **u}) if u else (404, {})
        if method == "GET" and "/members/" in path:
            org, name = path.split("/orgs/")[1].split("/members/")
            return (204 if name in self.members.get(org, set()) else 404), None
        if method == "GET" and path.endswith("/teams"):
            return 200, []
        if method == "POST" and path == "/admin/users":
            self.users[json["username"]] = {"active": True, "email": json["email"]}
            return 201, {"id": 6}
        if method == "PATCH":
            return 200, {}
        if method == "POST" and path == "/orgs":
            return 201, {"id": 7, "username": json["username"]}
        if method == "POST" and path.endswith("/teams"):
            return 201, {"id": 8}
        if method == "POST" and path.endswith("/repos"):
            return 201, {"id": 9, "name": json["name"], "private": json["private"],
                         "description": json["description"], "owner": {"id": 1},
                         "clone_url": f"https://git.example/acme/{json['name']}.git",
                         "html_url": "https://git.example/x"}
        if method == "GET" and "/contents/" in path:
            sha = self.files.get(path.split("/contents/")[1])
            return (200, {"sha": sha, "type": "file"}) if sha else (404, {})
        if method == "POST" and path.endswith("/contents"):
            return 201, {"commit": {"sha": "c0ffee", "url": "x"}, "files": []}
        return 404, {}


@pytest.fixture
def h(monkeypatch):
    http = FakeHTTP()
    forgejo = ForgejoAuthz("http://forge", "admin-token")
    monkeypatch.setattr(forgejo, "_request", http)

    async def get_json(path, sudo=None):
        return await http("GET", path, sudo=sudo)

    monkeypatch.setattr(forgejo, "_get_json", get_json)
    monkeypatch.setattr(foundry_write, "get_forgejo", lambda: forgejo)
    monkeypatch.setattr(workspace_membership, "get_forgejo", lambda: forgejo)
    monkeypatch.setattr(foundry_read, "get_forgejo", lambda: forgejo)
    app = FastAPI()
    app.include_router(foundry_write.router)
    state = SimpleNamespace(user=_user())
    app.dependency_overrides[get_current_user] = lambda: state.user
    app.dependency_overrides[require_workspaces_enabled] = lambda: None
    return SimpleNamespace(http=http, state=state, client=TestClient(app))


# ── workspaces ───────────────────────────────────────────────────────────


class TestCreateWorkspace:
    def test_creates_org_impersonated_with_members_team(self, h):
        h.http.users = {}
        r = h.client.post("/foundry/workspaces", json={"name": "newco"})
        assert r.status_code == 201
        assert r.json() == {"ref": "newco", "name": "newco", "owner": "alice"}
        w = h.http.writes()
        assert w[0]["path"] == "/admin/users" and w[0]["json"]["username"] == "alice"
        org = next(c for c in w if c["path"] == "/orgs")
        assert org["sudo"] == "alice" and org["json"] == {"username": "newco"}
        team = next(c for c in w if c["path"] == "/orgs/newco/teams")
        assert team["sudo"] == "alice"
        assert team["json"] == {"name": "members", "permission": "write",
                                "units": ["repo.code", "repo.releases", "repo.pulls",
                                          "repo.actions"]}

    def test_existing_user_is_not_recreated(self, h):
        assert h.client.post("/foundry/workspaces", json={"name": "newco"}).status_code == 201
        assert all(c["path"] != "/admin/users" for c in h.http.calls)

    def test_colliding_shadow_user_has_no_identity(self, h):
        """A Forgejo account (or org) under the caller's shadow name that is not
        theirs by email must not be impersonated (security review HIGH 2)."""
        h.http.users = {"alice": {"active": True, "email": "someone-else@example.com"}}
        r = h.client.post("/foundry/workspaces", json={"name": "newco"})
        assert r.status_code == 403 and r.json()["detail"] == "this account has no Workspace identity"
        assert h.http.writes() == []

    def test_suspended_shadow_user_has_no_identity(self, h):
        h.http.users = {"alice": {"active": False, "email": "alice@example.com"}}
        r = h.client.post("/foundry/workspaces", json={"name": "newco"})
        assert r.status_code == 403 and r.json()["detail"] == "this account has no Workspace identity"
        assert h.http.writes() == []

    def test_name_taken_is_409(self, h):
        h.http.status[("POST", "/orgs")] = 422
        r = h.client.post("/foundry/workspaces", json={"name": "acme"})
        assert r.status_code == 409 and r.json() == {"detail": "workspace name already taken"}

    @pytest.mark.parametrize("name", ["alice", "api"])    # taken; reserved by Forgejo
    def test_refused_name_creates_no_git_account(self, h, name):
        h.state.user = _user("newcomer@example.com")
        assert h.client.post("/foundry/workspaces", json={"name": name}).status_code == 409
        assert h.http.writes() == []

    def test_team_failure_is_only_logged(self, h):
        h.http.status[("POST", "/orgs/newco/teams")] = 500
        assert h.client.post("/foundry/workspaces", json={"name": "newco"}).status_code == 201

    def test_service_account_refused_before_any_forgejo_call(self, h):
        h.state.user = _user("ci@service-account.local", service_account=True)
        r = h.client.post("/foundry/workspaces", json={"name": "newco"})
        assert r.status_code == 403
        assert r.json() == {"detail": "service accounts have no Workspace identity"}
        assert h.http.calls == []

    def test_no_shadow_username_is_403(self, h):
        h.state.user = _user("@example.com")
        r = h.client.post("/foundry/workspaces", json={"name": "newco"})
        assert r.status_code == 403 and r.json()["detail"] == "this account has no Workspace identity"

    @pytest.mark.parametrize("name", ["a", "1abc", "Acme", "ac_me", "a" * 41, "ac me"])
    def test_invalid_name_is_422(self, h, name):
        assert h.client.post("/foundry/workspaces", json={"name": name}).status_code == 422
        assert h.http.calls == []

    def test_super_admin_uses_own_shadow_user(self, h):
        h.state.user = _user("root@example.com", super_admin=True)
        r = h.client.post("/foundry/workspaces", json={"name": "newco"})
        assert r.status_code == 201 and r.json()["owner"] == "root"
        assert next(c for c in h.http.calls if c["path"] == "/orgs")["sudo"] == "root"

    def test_forgejo_down_is_502(self, h):
        h.http.down = True
        r = h.client.post("/foundry/workspaces", json={"name": "newco"})
        assert r.status_code == 502 and r.json() == {"detail": "Workspace directory is unavailable"}


# ── projects ─────────────────────────────────────────────────────────────


class TestCreateProject:
    URL = "/foundry/workspaces/acme/projects"

    def test_member_creates_impersonated(self, h):
        r = h.client.post(self.URL, json={"name": "site", "description": "d"})
        assert r.status_code == 201
        assert r.json() == {"ref": "site", "project_ref": "acme/site", "name": "site",
                            "description": "d", "private": True,
                            "clone_url": "https://git.example/acme/site.git"}
        call = next(c for c in h.http.calls if c["path"] == "/orgs/acme/repos")
        assert call["sudo"] == "alice"
        assert call["json"] == {"name": "site", "private": True, "description": "d",
                                "auto_init": True, "default_branch": "main"}

    def test_non_member_is_403_without_write(self, h):
        r = h.client.post("/foundry/workspaces/globex/projects", json={"name": "site"})
        assert r.status_code == 403 and r.json() == {"detail": "not a member of this Workspace"}
        assert h.http.writes() == []

    def test_invalid_ref_is_422(self, h):
        assert h.client.post("/foundry/workspaces/Bad!/projects",
                             json={"name": "site"}).status_code == 422

    @pytest.mark.parametrize("status", [409, 422])
    def test_taken_is_409(self, h, status):
        h.http.status[("POST", "/orgs/acme/repos")] = status
        r = h.client.post(self.URL, json={"name": "site"})
        assert r.status_code == 409 and r.json() == {"detail": "project name already taken"}

    def test_forbidden_is_403(self, h):
        h.http.status[("POST", "/orgs/acme/repos")] = 403
        r = h.client.post(self.URL, json={"name": "site"})
        assert r.status_code == 403
        assert r.json() == {"detail": "no permission to create projects in this Workspace"}

    @pytest.mark.parametrize("body", [{"name": "."}, {"name": ".."}, {"name": "a b"},
                                      {"name": "x" * 101}, {"name": "ok", "description": "d" * 501}])
    def test_invalid_body_is_422(self, h, body):
        assert h.client.post(self.URL, json=body).status_code == 422
        assert h.http.writes() == []

    def test_super_admin_impersonates_own_shadow_user(self, h):
        h.state.user = _user("root@example.com", super_admin=True)
        h.http.users["root"] = {"active": True, "email": "root@example.com"}
        assert h.client.post(self.URL, json={"name": "site"}).status_code == 201
        assert next(c for c in h.http.calls if c["path"] == "/orgs/acme/repos")["sudo"] == "root"

    @pytest.mark.parametrize("super_admin", [False, True])
    def test_a_look_alike_never_acts_as_the_other_account(self, h, super_admin):
        """alice@elsewhere.example derives the username of alice@example.com (CAT-421)."""
        h.state.user = _user("alice@elsewhere.example", super_admin=super_admin)
        for url, body in ((self.URL, {"name": "site"}),
                          (TestWriteFiles.URL, {"message": "m", "files": [
                              {"path": "a.txt", "content": "x"}]})):
            assert h.client.post(url, json=body).status_code == 403
        assert h.http.writes() == []

    def test_service_account_is_403(self, h):
        h.state.user = _user("ci@service-account.local", service_account=True)
        r = h.client.post(self.URL, json={"name": "site"})
        assert r.json() == {"detail": "service accounts have no Workspace identity"}
        assert h.http.calls == []


# ── files ────────────────────────────────────────────────────────────────


class TestWriteFiles:
    URL = "/foundry/workspaces/acme/projects/site/files"

    def test_one_commit_with_create_update_delete(self, h):
        h.http.files = {"README.md": "sha-readme", "old.txt": "sha-old"}
        r = h.client.post(self.URL, json={"files": [
            {"path": "README.md", "content": "# hi"},
            {"path": "src/app.py", "content": base64.b64encode(b"\x00\x01").decode(),
             "encoding": "base64"},
            {"path": "old.txt", "operation": "delete"}]})
        assert r.status_code == 200
        assert r.json() == {"workspace_ref": "acme", "project_ref": "acme/site",
                            "branch": "main", "commit_sha": "c0ffee",
                            "files": [{"path": "README.md", "operation": "updated"},
                                      {"path": "src/app.py", "operation": "created"},
                                      {"path": "old.txt", "operation": "deleted"}]}
        commits = [c for c in h.http.writes()]
        assert len(commits) == 1
        c = commits[0]
        assert c["path"] == "/repos/acme/site/contents" and c["sudo"] == "alice"
        assert c["json"]["branch"] == "main"
        assert c["json"]["message"] == "Update 3 file(s) via Catalyst Foundry MCP"
        ops = c["json"]["files"]
        assert ops[0] == {"operation": "update", "path": "README.md", "sha": "sha-readme",
                          "content": base64.b64encode(b"# hi").decode()}
        assert ops[1] == {"operation": "create", "path": "src/app.py",
                          "content": base64.b64encode(b"\x00\x01").decode()}
        assert ops[2] == {"operation": "delete", "path": "old.txt", "sha": "sha-old"}
        reads = [x for x in h.http.calls if "/contents/" in x["path"]]
        assert all(x["sudo"] == "alice" and x["params"] == {"ref": "main"} for x in reads)

    def test_custom_message_and_branch(self, h):
        r = h.client.post(self.URL, json={"files": [{"path": "a.txt"}], "message": "m",
                                          "branch": "dev"})
        assert r.status_code == 200 and r.json()["branch"] == "dev"
        assert h.http.writes()[0]["json"]["message"] == "m"
        assert h.http.writes()[0]["json"]["branch"] == "dev"

    def test_delete_missing_file_is_404(self, h):
        r = h.client.post(self.URL, json={"files": [{"path": "nope.txt", "operation": "delete"}]})
        assert r.status_code == 404 and r.json() == {"detail": "file not found: nope.txt"}
        assert h.http.writes() == []

    def test_non_member_is_403_without_forgejo_write(self, h):
        r = h.client.post("/foundry/workspaces/globex/projects/site/files",
                          json={"files": [{"path": "a.txt"}]})
        assert r.status_code == 403 and h.http.writes() == []
        assert all("/contents" not in c["path"] for c in h.http.calls)

    @pytest.mark.parametrize("status,code,detail", [
        (403, 403, "no write access to this project"), (404, 404, "Project not found"),
        (409, 409, "commit conflict"), (422, 409, "commit conflict")])
    def test_commit_errors_are_mapped(self, h, status, code, detail):
        h.http.status[("POST", "/repos/acme/site/contents")] = status
        r = h.client.post(self.URL, json={"files": [{"path": "a.txt", "content": "x"}]})
        assert r.status_code == code and r.json() == {"detail": detail}

    @pytest.mark.parametrize("files", [
        [],
        [{"path": f"f{i}"} for i in range(101)],
        [{"path": "/abs"}], [{"path": "a/../b"}], [{"path": "./a"}], [{"path": "a\\b"}],
        [{"path": "a\nb"}], [{"path": ""}], [{"path": "x" * 1025}],
        [{"path": "a"}, {"path": "a"}],
        [{"path": "a", "content": "!!notb64", "encoding": "base64"}],
        [{"path": "a", "content": "x" * (4 * 1024 * 1024 + 1)}],
        [{"path": "a", "encoding": "latin-1"}], [{"path": "a", "operation": "rename"}],
    ])
    def test_caps_are_422_before_forgejo(self, h, files):
        assert h.client.post(self.URL, json={"files": files}).status_code == 422
        assert h.http.calls == []

    @pytest.mark.parametrize("extra", [{"message": "m" * 501}, {"branch": ""},
                                       {"branch": "b" * 201}])
    def test_message_and_branch_caps(self, h, extra):
        r = h.client.post(self.URL, json={"files": [{"path": "a"}], **extra})
        assert r.status_code == 422 and h.http.calls == []

    def test_total_size_cap_spans_files(self, h):
        big = "x" * (2 * 1024 * 1024 + 1)
        r = h.client.post(self.URL, json={"files": [{"path": "a", "content": big},
                                                    {"path": "b", "content": big}]})
        assert r.status_code == 422

    def test_invalid_project_name_is_422(self, h):
        r = h.client.post("/foundry/workspaces/acme/projects/a%20b/files",
                          json={"files": [{"path": "a"}]})
        assert r.status_code == 422 and h.http.writes() == []

    def test_response_hides_forgejo_body(self, h):
        h.http.status[("POST", "/repos/acme/site/contents")] = 500
        r = h.client.post(self.URL, json={"files": [{"path": "a"}]})
        assert r.status_code == 502 and "raw forgejo" not in r.text
