"""Tests for the admin Git overview (/admin/git/overview)."""

import pytest
from fastapi.testclient import TestClient

from app.auth import CatalystUser
from app.routes import git_admin


class _Resp:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self.body = body


ORGS = [{"name": "zeta"}, {"name": "acme", "description": "Acme corp"}]
REPOS = {
    "acme": [
        {"name": "proj-b", "full_name": "acme/proj-b", "private": True,
         "empty": False, "size": 2048, "updated_at": "2026-08-01T00:00:00Z"},
        {"name": "proj-a", "full_name": "acme/proj-a", "private": False,
         "empty": True, "size": 1024, "updated_at": "2026-07-01T00:00:00Z"},
    ],
    "zeta": [],
}


async def _fake_admin(method, path, json=None, params=None):
    page = (params or {}).get("page", 1)
    if path == "/version":
        return _Resp(200, {"version": "9.0.1"})
    if path == "/admin/orgs":
        return _Resp(200, ORGS if page == 1 else [])
    if path.startswith("/orgs/") and path.endswith("/repos"):
        org = path.split("/")[2]
        return _Resp(200, REPOS.get(org, []) if page == 1 else [])
    return _Resp(404, {"message": f"unhandled {path}"})


@pytest.fixture
def git_app(app, monkeypatch):
    from app import forgejo
    monkeypatch.setattr(
        forgejo.ForgejoClient, "admin",
        lambda self, m, p, json=None, params=None: _fake_admin(m, p, json, params),
    )
    app.dependency_overrides[git_admin.require_admin] = lambda: CatalystUser(
        sub="u1", email="alice@example.com", forgejo_username="alice")
    return app


def test_git_overview_aggregates_the_forge(git_app):
    client = TestClient(git_app)
    resp = client.get("/admin/git/overview")
    assert resp.status_code == 200
    data = resp.json()

    assert data["forgejo"]["version"] == "9.0.1"
    assert data["forgejo"]["org_count"] == 2
    assert data["forgejo"]["repo_count"] == 2
    assert data["forgejo"]["total_size_kb"] == 3072

    # Workspaces sorted A→Z regardless of forge order.
    assert [w["name"] for w in data["workspaces"]] == ["acme", "zeta"]
    acme = data["workspaces"][0]
    assert acme["repo_count"] == 2
    assert acme["total_size_kb"] == 3072
    # Projects sorted by name, carrying size + last-activity.
    assert [p["name"] for p in acme["projects"]] == ["proj-a", "proj-b"]
    assert acme["projects"][1] == {
        "name": "proj-b", "full_name": "acme/proj-b", "private": True,
        "empty": False, "default_branch": None, "size_kb": 2048,
        "updated_at": "2026-08-01T00:00:00Z", "created_at": None,
        "html_url": None,
    }
    assert data["workspaces"][1]["repo_count"] == 0


def test_git_overview_requires_a_token(app):
    client = TestClient(app)
    assert client.get("/admin/git/overview").status_code == 401


def test_git_overview_rejects_non_admins(app, auth_headers, monkeypatch):
    class _FakeHTTPResp:
        status_code = 200

        @staticmethod
        def json():
            return {"is_super_admin": False, "role": {"name": "user"}}

    class _FakeClient:
        def __init__(self, *a, **kw): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, *a, **kw): return _FakeHTTPResp()

    monkeypatch.setattr(git_admin.httpx, "AsyncClient", _FakeClient)
    client = TestClient(app)
    resp = client.get("/admin/git/overview", headers=auth_headers)
    assert resp.status_code == 403
