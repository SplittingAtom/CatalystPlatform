"""CAT-399: ``POST /runtimes/{id}/transfer`` through the BFF. Compute decides;
the BFF passes the caller's token and compute's answer on unchanged."""

import httpx
import pytest
from fastapi.testclient import TestClient

from .test_runtime_access_proxy import RUNTIME, compute  # noqa: F401

PATH = f"/runtimes/{RUNTIME}/transfer"
BODY = {"new_owner_email": "mo@example.com"}


def test_transfer_reaches_compute_as_the_caller(app, auth_headers, compute):  # noqa: F811
    calls, answer = compute
    started = {"transfer_id": "t1", "status": "running", "done": False}
    answer["value"] = (202, started)
    r = TestClient(app).post(PATH, json=BODY, headers=auth_headers)
    assert r.status_code == 202 and r.json() == started
    (call,) = calls
    assert (call["method"], call["json"]) == ("POST", BODY)
    assert call["url"].endswith(PATH)
    assert call["headers"] == {"Authorization": auth_headers["Authorization"]}


@pytest.mark.parametrize("status", [403, 404, 409, 422, 502, 503])
def test_refusals_keep_status_and_reason(app, auth_headers, compute, status):  # noqa: F811
    _, answer = compute
    answer["value"] = (status, {"detail": "why"})
    r = TestClient(app).post(PATH, json=BODY, headers=auth_headers)
    assert (r.status_code, r.json()["detail"]) == (status, "why")


def test_nothing_is_sent_without_a_session_or_a_body(app, auth_headers, compute):  # noqa: F811
    calls, answer = compute
    client = TestClient(app)
    assert client.post(PATH, json=BODY).status_code == 401
    assert client.post(PATH, content=b"[1]", headers=auth_headers).status_code == 400
    assert client.post("/runtimes/not-an-id/transfer", json=BODY,
                       headers=auth_headers).status_code == 422
    assert calls == []
    answer["value"] = httpx.ConnectError("down")
    assert client.post(PATH, json=BODY, headers=auth_headers).status_code == 502


def test_a_transfer_is_followed_as_the_caller(app, auth_headers, compute):  # noqa: F811
    calls, answer = compute
    path = f"/runtimes/{RUNTIME}/transfers/{RUNTIME}"
    answer["value"] = (200, {"status": "succeeded", "done": True})
    client = TestClient(app)
    assert client.get(path, headers=auth_headers).json() == {"status": "succeeded", "done": True}
    assert calls[-1]["url"].endswith(path)
    assert calls[-1]["headers"] == {"Authorization": auth_headers["Authorization"]}
    answer["value"] = (404, {"detail": "transfer not found"})
    r = client.get(path, headers=auth_headers)
    assert (r.status_code, r.json()["detail"]) == (404, "transfer not found")
    assert client.get(path).status_code == 401
