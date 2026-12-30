"""The /compute proxy must not label a decoded body as gzip (CAT-412)."""

import gzip
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import compute_proxy

PAYLOAD = {"items": [{"id": "rt-1", "name": "demo"}] * 50}


def _upstream(request: httpx.Request) -> httpx.Response:
    raw = json.dumps(PAYLOAD).encode()
    if "gzip" in request.headers.get("accept-encoding", ""):
        return httpx.Response(
            200,
            content=gzip.compress(raw),
            headers={"content-type": "application/json", "content-encoding": "gzip"},
        )
    return httpx.Response(200, content=raw, headers={"content-type": "application/json"})


@pytest.fixture
def client(monkeypatch):
    upstream = httpx.AsyncClient(
        base_url="http://compute.test", transport=httpx.MockTransport(_upstream)
    )
    monkeypatch.setattr(compute_proxy, "_client", upstream)
    app = FastAPI()
    app.include_router(compute_proxy.router)
    return TestClient(app)


@pytest.mark.parametrize("accept", ["gzip", "identity", "gzip, deflate, br"])
def test_proxied_body_decodes_whatever_the_client_accepts(client, accept):
    response = client.get("/compute/runtimes", headers={"Accept-Encoding": accept})
    assert response.status_code == 200
    assert response.json() == PAYLOAD


def test_upstream_gzip_label_is_not_passed_on(client):
    response = client.get("/compute/runtimes", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in response.headers
    assert response.headers["content-type"] == "application/json"
