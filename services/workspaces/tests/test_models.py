"""WS bbe15ebd: /models/* is a thin proxy — identity forwarded, zero authz."""

import httpx
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def adapter_spy(monkeypatch):
    """Capture the outbound adapter call; reply with a canned response."""
    seen = {}

    def install(status=200, body=None, error=None):
        async def fake_get(self, url, headers=None, **kwargs):
            if error:
                raise error
            seen["url"] = url
            seen["headers"] = headers or {}
            return httpx.Response(status, json=body if body is not None else {})
        monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
        return seen

    return install


def test_catalog_forwards_identity(app, auth_headers, adapter_spy):
    seen = adapter_spy(200, {"aliases": [], "gateway": {"healthy": True}})
    resp = TestClient(app).get("/models", headers=auth_headers)
    assert resp.status_code == 200
    assert seen["url"].endswith("/models")
    assert seen["headers"]["Authorization"] == auth_headers["Authorization"]


def test_usage_forwards_identity(app, auth_headers, adapter_spy):
    seen = adapter_spy(200, {"available": False})
    resp = TestClient(app).get("/models/usage", headers=auth_headers)
    assert resp.status_code == 200
    assert seen["url"].endswith("/usage")
    assert seen["headers"]["Authorization"] == auth_headers["Authorization"]


def test_adapter_verdict_passes_through_unchanged(app, adapter_spy):
    """No authz branching in the BFF: the adapter's 401 IS the response."""
    adapter_spy(401, {"detail": "Not authenticated"})
    resp = TestClient(app).get("/models")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Not authenticated"


def test_adapter_unreachable_is_502(app, auth_headers, adapter_spy):
    adapter_spy(error=httpx.ConnectError("boom"))
    resp = TestClient(app).get("/models", headers=auth_headers)
    assert resp.status_code == 502
