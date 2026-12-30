"""CAT-398: the console reads the catalog, tries filters and sends test events
through the BFF, as the caller. The API decides; its refusals come back whole."""

import httpx
import pytest
from fastapi.testclient import TestClient

SUB = "aaaaaaaa-0000-4000-8000-000000000001"
ROUTES = [
    ("GET", "/event-hub/catalog?event_type=table.created"),
    ("POST", "/event-hub/filter-trial"),
    ("GET", "/event-hub/subscriptions"),
    ("POST", f"/event-hub/subscriptions/{SUB}/test"),
]


@pytest.fixture
def api(monkeypatch):
    calls = []
    answer = {"value": (200, {"ok": True})}

    async def fake_request(self, method, url, **kwargs):
        calls.append({"method": method, "url": str(url), **kwargs})
        status, body = answer["value"]
        return httpx.Response(status, json=body)

    monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
    return calls, answer


@pytest.mark.parametrize("method,path", ROUTES)
def test_reaches_the_api_as_the_caller(app, auth_headers, api, method, path):
    calls, _ = api
    body = b'{"event_type":"table.created"}' if method == "POST" else None
    r = TestClient(app).request(method, path, content=body, headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"ok": True}
    [call] = calls
    assert (call["method"], call["content"]) == (method, body)
    assert call["url"].endswith(path.split("?")[0])
    assert call["params"] == ({"event_type": "table.created"} if "?" in path else {})
    assert call["headers"]["Authorization"] == auth_headers["Authorization"]


@pytest.mark.parametrize("status", [400, 403, 404, 409, 429, 503])
def test_refusals_keep_status_and_reason(app, auth_headers, api, status):
    _, answer = api
    answer["value"] = (status, {"detail": "because"})
    r = TestClient(app).post(ROUTES[3][1], json={"event_type": "x"}, headers=auth_headers)
    assert (r.status_code, r.json()["detail"]) == (status, "because")


@pytest.mark.parametrize("method,path", ROUTES)
def test_needs_a_session(app, api, method, path):
    calls, _ = api
    assert TestClient(app).request(method, path).status_code == 401
    assert calls == []


def test_the_id_cannot_change_the_path(app, auth_headers, api):
    calls, _ = api
    r = TestClient(app).post("/event-hub/subscriptions/not-an-id/test", headers=auth_headers)
    assert r.status_code == 422 and calls == []
