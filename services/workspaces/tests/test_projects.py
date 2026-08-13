import pytest
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.asyncio


async def client_for(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://bff.test")


async def test_list_projects_in_workspace(app, auth_headers, fake_forgejo):
    async with await client_for(app) as client:
        resp = await client.get("/workspaces/org-of-alice/projects", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()[0]["name"] == "proj1"
    assert ("GET", "/orgs/org-of-alice/repos", "alice") in fake_forgejo.calls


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
