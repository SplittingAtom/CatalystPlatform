import pytest
from httpx import ASGITransport, AsyncClient

from .conftest import _fake_basic

pytestmark = pytest.mark.asyncio


async def client_for(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://bff.test")


async def test_list_projects_in_workspace(app, auth_headers, fake_forgejo):
    async with await client_for(app) as client:
        resp = await client.get("/workspaces/org-of-alice/projects", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()[0]["name"] == "proj1"
    assert ("GET", "/orgs/org-of-alice/repos", "alice") in fake_forgejo.calls


@pytest.mark.parametrize("method,path", [
    ("GET", "/workspaces"), ("GET", "/workspaces/org-of-alice/projects"),
    ("POST", "/workspaces/org-of-alice/projects"),
    ("GET", "/projects/alice/proj1/tree"), ("GET", "/projects/alice/proj1/tree-meta"),
    ("GET", "/projects/alice/proj1/readme"), ("GET", "/projects/alice/proj1/raw/a.txt"),
    ("GET", "/projects/alice/proj1/commits"), ("GET", "/projects/alice/proj1/commits/abc/diff"),
    ("GET", "/projects/alice/proj1/branches"), ("GET", "/projects/alice/proj1/file?path=a.txt"),
    ("PUT", "/projects/alice/proj1/file"), ("DELETE", "/projects/alice/proj1"),
    ("PATCH", "/projects/alice/proj1"), ("GET", "/projects/alice/proj1/collaborators"),
    ("PUT", "/projects/alice/proj1/collaborators"),
    ("DELETE", "/projects/alice/proj1/collaborators/bob"),
    ("GET", "/me/tokens"), ("POST", "/me/tokens"), ("POST", "/me/ssh-keys"),
])
async def test_nothing_is_done_as_somebody_elses_account(app, auth_headers, fake_forgejo,
                                                         method, path):
    """The account alice belongs to alice@other.example (CAT-421)."""
    fake_forgejo.shadow_users["alice"]["email"] = "alice@other.example"
    body = {"name": "x", "path": "a.txt", "email": "bob@example.com",
            "title": "t", "key": "ssh-ed25519 " + "A" * 40}
    async with await client_for(app) as client:
        resp = await client.request(method, path, headers=auth_headers, json=body)
    assert resp.status_code == 409 and "another account" in resp.json()["detail"]
    assert fake_forgejo.calls == []
    assert {m for m, _ in fake_forgejo.admin_calls} == {"GET"}


async def test_saving_a_file_does_not_tell_whether_the_workspace_exists(
        app, auth_headers, monkeypatch):
    from app import forgejo

    async def sudo(self, method, path, sudo, json=None, params=None):
        return forgejo.ForgejoResponse(404, {"message": path})      # differs by owner
    monkeypatch.setattr(forgejo.ForgejoClient, "sudo", sudo)
    async with await client_for(app) as client:
        a, b = [await client.put(f"/projects/{owner}/p/file", headers=auth_headers,
                                 json={"path": "a.txt"}) for owner in ("acme", "nope")]
    assert a.status_code == b.status_code == 404 and a.content == b.content


async def test_tree_resolves_ref_and_serves(app, auth_headers):
    async with await client_for(app) as client:
        resp = await client.get("/projects/alice/proj1/tree?ref=main", headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["sha"] == "abc123"
    assert body["tree"][0]["path"] == "hello.txt"


async def test_tree_is_cached_by_commit_sha(app, auth_headers, fake_forgejo):
    async with await client_for(app) as client:
        await client.get("/projects/alice/proj1/tree?ref=main", headers=auth_headers)
        first = fake_forgejo.tree_serves
        await client.get("/projects/alice/proj1/tree?ref=main", headers=auth_headers)
    # second request must be served from the SHA-keyed cache
    assert fake_forgejo.tree_serves == first == 1


async def test_tree_meta_includes_last_commit_author(app, auth_headers):
    async with await client_for(app) as client:
        resp = await client.get("/projects/alice/proj1/tree-meta?ref=main", headers=auth_headers)
    assert resp.status_code == 200
    entry = resp.json()["tree"][0]
    assert entry["path"] == "hello.txt"
    assert entry["last_commit_message"] == "init"
    assert entry["last_commit_at"] == "2026-08-01T00:00:00Z"
    assert entry["last_commit_by"] == "alice"


async def test_readme_served_and_cached(app, auth_headers, fake_forgejo):
    async with await client_for(app) as client:
        r1 = await client.get("/projects/alice/proj1/readme?ref=main", headers=auth_headers)
        r2 = await client.get("/projects/alice/proj1/readme?ref=main", headers=auth_headers)
    assert r1.status_code == 200
    assert r1.json()["content"]
    readme_calls = [c for c in fake_forgejo.calls if "README" in c[1]]
    assert len(readme_calls) == 1
    assert r2.json() == r1.json()


async def test_commits_and_diff(app, auth_headers):
    async with await client_for(app) as client:
        commits = await client.get("/projects/alice/proj1/commits", headers=auth_headers)
        diff = await client.get("/projects/alice/proj1/commits/abc123/diff", headers=auth_headers)
    assert commits.status_code == 200
    assert commits.json()[0]["sha"] == "abc123"
    assert diff.status_code == 200
    assert diff.text.startswith("diff --git")


async def test_permission_denied_maps_upstream_404(app, auth_headers):
    async with await client_for(app) as client:
        resp = await client.get("/projects/secret/hidden/tree?ref=main", headers=auth_headers)
    assert resp.status_code == 404


async def test_refused_runtime_creates_no_git_account(app, auth_headers, fake_forgejo, monkeypatch):
    """Compute decides whether the caller may; until then nothing is created (CAT-421)."""
    import httpx

    from app.routes import instances
    fake_forgejo.shadow_users.clear()

    async def refuse(*_a, **_kw):
        return httpx.Response(403, json={"detail": "not a member"})
    monkeypatch.setattr(instances, "_compute", refuse)
    async with await client_for(app) as client:
        resp = await client.post("/projects/acme/web/runtimes", headers=auth_headers,
                                 json={"container_id": "c1"})
    assert resp.status_code == 403 and fake_forgejo.shadow_users == {}


@pytest.mark.parametrize("body, status, answer, left", [
    ({"app_port": 0}, 400, None, 0),       # refused here: nothing is minted
    ({}, 409, 409, 0),                     # refused by compute: revoked
    ({}, 201, 201, 1)])
async def test_only_an_accepted_runtime_leaves_a_git_token(
        app, auth_headers, fake_forgejo, monkeypatch, body, status, answer, left):
    """CAT-423."""
    import httpx

    from app.routes import instances
    sent = []

    async def account(*_a):
        return True

    async def compute(*_a, json, **_kw):
        sent.append(json["project_git_token"])
        return httpx.Response(answer, json={"detail": "x"})
    monkeypatch.setattr(instances, "_compute", compute)
    monkeypatch.setattr(app.state.forgejo, "is_account_of", account)
    monkeypatch.setattr(app.state.forgejo, "admin_basic",
                        lambda m, p, json=None: _fake_basic(fake_forgejo, m, p, json))
    async with await client_for(app) as client:
        resp = await client.post("/projects/acme/web/runtimes", headers=auth_headers,
                                 json={"container_id": "c1", **body})
    assert resp.status_code == status
    assert len(sent) == (answer is not None) and all(sent)
    assert sum(map(len, fake_forgejo.tokens.values())) == left
    assert len([c for c in fake_forgejo.basic_calls if c[0] == "POST"]) == len(sent)
