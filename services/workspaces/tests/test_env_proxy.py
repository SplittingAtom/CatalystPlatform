"""Thin /env/* BFF proxy (WS spec 2e20b90c): forwards to the compute service
verbatim, with no authz logic of its own."""

import httpx
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def compute_spy(monkeypatch):
    """Capture requests the proxy forwards to the compute service and return a
    canned response."""
    calls = []

    def _spy(status=200, body=None, media_type="application/json"):
        async def fake_request(self, method, url, **kwargs):
            calls.append(
                {
                    "method": method,
                    "url": url,
                    "params": kwargs.get("params"),
                    "content": kwargs.get("content"),
                    "headers": kwargs.get("headers"),
                }
            )
            return httpx.Response(
                status,
                content=(body if isinstance(body, (bytes, str)) else None),
                json=(body if isinstance(body, (dict, list)) else None),
                headers={"content-type": media_type},
            )

        monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
        return calls

    return _spy


def test_list_forwards_query_and_token(app, auth_headers, compute_spy):
    calls = compute_spy(body=[{"key": "API_HOST"}])
    r = TestClient(app).get(
        "/env", params={"scope_level": "workspace", "scope_ref": "acme"}, headers=auth_headers
    )
    assert r.status_code == 200
    assert r.json()[0]["key"] == "API_HOST"
    (call,) = calls
    assert call["method"] == "GET"
    assert call["url"].endswith("/api/v1/env")
    assert call["params"] == {"scope_level": "workspace", "scope_ref": "acme"}
    # bearer token forwarded so compute can authenticate + authorize
    assert call["headers"]["Authorization"].startswith("Bearer ")


def test_create_forwards_body_and_relays_201(app, auth_headers, compute_spy):
    calls = compute_spy(status=201, body={"key": "MY_VAR", "value": "v"})
    r = TestClient(app).post(
        "/env",
        json={"scope_level": "platform", "key": "MY_VAR", "type": "plain", "value": "v"},
        headers=auth_headers,
    )
    assert r.status_code == 201
    assert calls[0]["method"] == "POST"
    assert b"MY_VAR" in calls[0]["content"]


def test_effective_forwards(app, auth_headers, compute_spy):
    calls = compute_spy(body={"project": "acme/web", "entries": []})
    r = TestClient(app).get("/env/effective", params={"project": "acme/web"}, headers=auth_headers)
    assert r.status_code == 200
    assert calls[0]["url"].endswith("/api/v1/env/effective")
    assert calls[0]["params"] == {"project": "acme/web"}


def test_delete_relays_status(app, auth_headers, compute_spy):
    calls = compute_spy(status=204)
    r = TestClient(app).delete("/env/abc-123", headers=auth_headers)
    assert r.status_code == 204
    assert calls[0]["method"] == "DELETE"
    assert calls[0]["url"].endswith("/api/v1/env/abc-123")


def test_relays_compute_403(app, auth_headers, compute_spy):
    # authz denials come FROM compute; the proxy just relays them
    compute_spy(status=403, body={"detail": "not an admin of the workspace scope"})
    r = TestClient(app).post(
        "/env",
        json={"scope_level": "workspace", "scope_ref": "acme", "key": "K", "type": "plain", "value": "v"},
        headers=auth_headers,
    )
    assert r.status_code == 403


def test_requires_authentication(app, compute_spy):
    compute_spy()
    r = TestClient(app).get("/env", params={"scope_level": "platform"})
    assert r.status_code == 401  # no bearer token
