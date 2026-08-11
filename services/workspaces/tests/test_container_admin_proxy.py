"""Container admin proxy routes (WS spec bff58c60 / ticket ae40fac1).

The BFF forwards container versions/dockerfile/lifecycle calls to the compute
service verbatim — compute owns every guard; the proxy relays status codes
and 4xx detail messages so the UI can show them.
"""

import httpx
import pytest
from fastapi.testclient import TestClient

CID = "11111111-1111-1111-1111-111111111111"
BID = "22222222-2222-2222-2222-222222222222"


@pytest.fixture
def compute_spy(monkeypatch):
    """Capture requests the proxy forwards to the compute service."""
    calls = []

    def _spy(status=200, body=None):
        async def fake_request(self, method, url, **kwargs):
            calls.append({
                "method": method,
                "url": url,
                "json": kwargs.get("json"),
                "headers": kwargs.get("headers"),
            })
            return httpx.Response(
                status,
                json=(body if isinstance(body, (dict, list)) else {}),
                headers={"content-type": "application/json"},
            )

        monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
        return calls

    return _spy


def test_versions_list_forwards_and_relays(app, auth_headers, compute_spy):
    calls = compute_spy(body=[{"id": BID, "version_number": 2, "is_active": True}])
    r = TestClient(app).get(f"/admin/containers/{CID}/versions", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()[0]["version_number"] == 2
    (call,) = calls
    assert call["method"] == "GET"
    assert call["url"].endswith(f"/compute/runtimes/{CID}/versions")
    assert call["headers"]["Authorization"].startswith("Bearer ")


def test_activate_posts_through(app, auth_headers, compute_spy):
    calls = compute_spy(body={"id": CID})
    r = TestClient(app).post(
        f"/admin/containers/{CID}/versions/{BID}/activate", headers=auth_headers)
    assert r.status_code == 200
    assert calls[0]["url"].endswith(f"/compute/runtimes/{CID}/versions/{BID}/activate")


def test_deprecate_relays_active_version_400(app, auth_headers, compute_spy):
    compute_spy(status=400,
                body={"detail": "Version v3 is the active version. Activate another version before deprecating this one."})
    r = TestClient(app).post(
        f"/admin/containers/{CID}/versions/{BID}/deprecate", headers=auth_headers)
    assert r.status_code == 400
    assert "active version" in r.json()["detail"]


def test_restore_posts_through(app, auth_headers, compute_spy):
    calls = compute_spy(body={"id": BID, "deprecated_at": None})
    r = TestClient(app).post(
        f"/admin/containers/{CID}/versions/{BID}/restore", headers=auth_headers)
    assert r.status_code == 200
    assert calls[0]["url"].endswith(f"/versions/{BID}/restore")


def test_rebuild_returns_202(app, auth_headers, compute_spy):
    compute_spy(status=202, body={"id": BID, "status": "pending"})
    r = TestClient(app).post(
        f"/admin/containers/{CID}/versions/{BID}/rebuild", headers=auth_headers)
    assert r.status_code == 202


def test_dockerfile_get_and_put_forward_body(app, auth_headers, compute_spy):
    calls = compute_spy(body={"dockerfile": "FROM python:3.12-slim\n"})
    r = TestClient(app).get(f"/admin/containers/{CID}/dockerfile", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["dockerfile"].startswith("FROM")

    payload = {"dockerfile": "FROM python:3.13-slim\n", "rebuild": True, "note": "bump"}
    r = TestClient(app).put(
        f"/admin/containers/{CID}/dockerfile", json=payload, headers=auth_headers)
    assert r.status_code == 200
    put_call = calls[-1]
    assert put_call["method"] == "PUT"
    assert put_call["json"] == payload


def test_patch_and_delete_relay(app, auth_headers, compute_spy):
    calls = compute_spy(body={"id": CID, "status": "disabled"})
    r = TestClient(app).patch(
        f"/admin/containers/{CID}", json={"status": "disabled"}, headers=auth_headers)
    assert r.status_code == 200
    assert calls[0]["json"] == {"status": "disabled"}

    compute_spy(status=204)
    r = TestClient(app).delete(f"/admin/containers/{CID}", headers=auth_headers)
    assert r.status_code == 204


def test_logs_forward(app, auth_headers, compute_spy):
    calls = compute_spy(body={"status": "building", "logs": "step 1/4"})
    r = TestClient(app).get(f"/admin/containers/{CID}/logs", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["logs"] == "step 1/4"
    assert calls[0]["url"].endswith(f"/compute/runtimes/{CID}/logs")


def test_requires_authentication(app, compute_spy):
    compute_spy()
    r = TestClient(app).get(f"/admin/containers/{CID}/versions")
    assert r.status_code == 401


def test_fork_posts_body_and_returns_202(app, auth_headers, compute_spy):
    calls = compute_spy(status=202, body={"id": "new-id", "slug": "my-fork"})
    r = TestClient(app).post(
        f"/admin/containers/{CID}/fork",
        json={"name": "My fork", "slug": "my-fork"}, headers=auth_headers)
    assert r.status_code == 202
    assert r.json()["slug"] == "my-fork"
    (call,) = calls
    assert call["method"] == "POST"
    assert call["url"].endswith(f"/compute/runtimes/{CID}/fork")
    assert call["json"] == {"name": "My fork", "slug": "my-fork"}


def test_fork_relays_duplicate_slug_409(app, auth_headers, compute_spy):
    compute_spy(status=409, body={"detail": "A container with slug 'x' already exists"})
    r = TestClient(app).post(
        f"/admin/containers/{CID}/fork", json={"name": "F", "slug": "x"},
        headers=auth_headers)
    assert r.status_code == 409
    assert "already exists" in r.json()["detail"]
