"""CAT-391: ``PATCH /runtimes/{id}/access`` through the BFF.

The route existed only in compute, so the portal and outside callers got 404.
The BFF adds no rule of its own: compute authorizes from the caller's token
(owner or super-admin; a Workspace admin to go public). What is pinned here is
that the call reaches compute as the caller, and that compute's refusals come
back with their status and reason instead of being flattened.
"""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

RUNTIME = "aaaaaaaa-0000-4000-8000-000000000001"
PATH = f"/runtimes/{RUNTIME}/access"


@pytest.fixture
def compute(monkeypatch):
    calls = []
    answer = {"value": (200, {"id": RUNTIME, "access_tier": "private", "rolled": False})}

    async def fake_request(self, method, url, **kwargs):
        calls.append({"method": method, "url": str(url),
                      "headers": dict(kwargs.get("headers") or {}),
                      "json": kwargs.get("json")})
        if isinstance(answer["value"], Exception):
            raise answer["value"]
        status, body = answer["value"]
        return httpx.Response(status, json=body)

    monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
    return calls, answer


def test_access_change_reaches_compute_as_the_caller(app, auth_headers, compute):
    calls, _ = compute
    r = TestClient(app).patch(PATH, json={"access_tier": "private"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"id": RUNTIME, "access_tier": "private", "rolled": False}
    assert len(calls) == 1
    call = calls[0]
    assert call["method"] == "PATCH"
    assert call["url"].endswith(f"/runtimes/{RUNTIME}/access")
    assert call["json"] == {"access_tier": "private"}
    # Compute authorizes from this token: it must be the caller's, unchanged.
    assert call["headers"] == {"Authorization": auth_headers["Authorization"]}


@pytest.mark.parametrize("status,detail", [
    (403, "not your runtime"),
    (403, "Only a Workspace admin can make an application public."),
    (403, "Public apps are not enabled on this platform (apps.allow_public)."),
    (404, "runtime not found"),
    (409, "access tiers apply to Application Runtimes only"),
    (409, "runtime is locked"),
    (401, "Not authenticated"),
    (502, "the access tier was saved but the application could not be "
          "restarted with it; start it again"),
])
def test_computes_refusals_keep_status_and_reason(app, auth_headers, compute, status, detail):
    _, answer = compute
    answer["value"] = (status, {"detail": detail})
    r = TestClient(app).patch(PATH, json={"access_tier": "public"}, headers=auth_headers)
    assert r.status_code == status
    assert r.json()["detail"] == detail


def test_computes_validation_refusal_is_passed_on(app, auth_headers, compute):
    _, answer = compute
    answer["value"] = (422, {"detail": [{"loc": ["body", "access_tier"], "msg": "bad"}]})
    r = TestClient(app).patch(PATH, json={"access_tier": "everyone"}, headers=auth_headers)
    assert r.status_code == 422


@pytest.mark.parametrize("headers", [
    {},
    {"Authorization": "Bearer not-a-token"},
    {"Authorization": "Basic abc"},
    {"X-Catalyst-User-Id": "someone", "X-API-Key": "pk_live_x"},
])
def test_no_valid_session_never_reaches_compute(app, compute, headers):
    calls, _ = compute
    r = TestClient(app).patch(PATH, json={"access_tier": "public"}, headers=headers)
    assert r.status_code == 401
    assert calls == []


@pytest.mark.parametrize("raw", [b"", b"not json", b'"private"', b"[1]", b"null"])
def test_body_must_be_a_json_object(app, auth_headers, compute, raw):
    calls, _ = compute
    r = TestClient(app).patch(PATH, content=raw, headers={
        **auth_headers, "Content-Type": "application/json"})
    assert r.status_code == 400
    assert calls == []


def test_runtime_id_must_be_a_uuid(app, auth_headers, compute):
    """Nothing but an id is ever put in compute's path."""
    calls, _ = compute
    for bad in ("not-an-id", "quota", "..%2Fadmin"):
        r = TestClient(app).patch(f"/runtimes/{bad}/access",
                                  json={"access_tier": "private"}, headers=auth_headers)
        assert r.status_code in (404, 422), bad
    assert calls == []


def test_compute_unreachable_is_502(app, auth_headers, compute):
    _, answer = compute
    answer["value"] = httpx.ConnectError("down")
    r = TestClient(app).patch(PATH, json={"access_tier": "private"}, headers=auth_headers)
    assert r.status_code == 502


def test_other_methods_on_the_path_are_not_routes(app, auth_headers, compute):
    calls, _ = compute
    for method in ("put", "post", "delete"):
        r = getattr(TestClient(app), method)(PATH, headers=auth_headers)
        assert r.status_code == 405, method
    assert calls == []
