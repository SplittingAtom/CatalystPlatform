"""CAT-400: ``GET /deployments`` puts compute's and serving's lists together,
and a deploy from the portal says so."""

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.test_runtime_access_proxy import RUNTIME, compute  # noqa: F401

APPS = {"deployments": [{"id": "a1", "kind": "application", "subdomain": "shop"},
                        {"id": "a2", "kind": "application", "subdomain": None}]}
MODELS = {"deployments": [{"id": "m1", "kind": "model", "slug": "churn"}],
          "calls": [{"runtime_id": "a1", "deployment_id": "m1", "name": "Churn"},
                    {"runtime_id": "not-listed", "deployment_id": "m1", "name": "Churn"}],
          "calls_known_since": "2026-12-30T00:00:00+00:00"}


@pytest.fixture
def upstream(monkeypatch):
    answers, tokens = {"apps": (200, APPS), "models": (200, MODELS)}, []

    async def fake_get(self, url, headers=None, **_kwargs):
        tokens.append(headers["Authorization"])
        status, body = answers["apps" if url.endswith("/deployments/applications") else "models"]
        if status is None:
            raise httpx.ConnectError("down")
        return httpx.Response(status, json=body)
    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    return answers, tokens


def test_one_list_with_addresses_and_calls(app, auth_headers, upstream):
    _, tokens = upstream
    r = TestClient(app).get("/deployments", headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [d["id"] for d in body["deployments"]] == ["a1", "a2", "m1"]
    shop, bare, _ = body["deployments"]
    assert shop["url"].startswith("https://shop.") and bare["url"] is None
    assert shop["calls"] == [{"deployment_id": "m1", "name": "Churn"}] and bare["calls"] == []
    assert "not-listed" not in r.text and body["unavailable"] == []
    assert tokens == [auth_headers["Authorization"]] * 2


@pytest.mark.parametrize("failing,left", [("apps", ["m1"]), ("models", ["a1", "a2"])])
@pytest.mark.parametrize("status", [None, 500, 503])
def test_a_missing_half_is_named(app, auth_headers, upstream, failing, left, status):
    upstream[0][failing] = (status, {})
    body = TestClient(app).get("/deployments", headers=auth_headers).json()
    assert [d["id"] for d in body["deployments"]] == left
    assert body["unavailable"] == ["applications" if failing == "apps" else "models"]


def test_no_answer_and_no_session_are_errors(app, auth_headers, upstream):
    answers, _ = upstream
    assert TestClient(app).get("/deployments").status_code == 401
    answers["apps"] = (401, {})
    assert TestClient(app).get("/deployments", headers=auth_headers).status_code == 401
    answers["apps"] = answers["models"] = (None, {})
    assert TestClient(app).get("/deployments", headers=auth_headers).status_code == 502


@pytest.mark.parametrize("action", ["deploy", "rollback"])
def test_a_deploy_says_which_client_it_came_from(app, auth_headers, compute, action):  # noqa: F811
    calls, answer = compute
    answer["value"] = (202, {"deploy_id": "d"})
    client = TestClient(app)
    client.post(f"/runtimes/{RUNTIME}/{action}", json={"ref": "main"}, headers=auth_headers)
    assert calls[0]["headers"]["X-Foundry-Client"] == "Foundry portal"
    said = {"X-Foundry-Client": "Kaiju", "X-Foundry-Agent": "a", "X-Foundry-Conversation": "c"}
    client.post(f"/runtimes/{RUNTIME}/{action}", json={"ref": "main"},
                headers={**auth_headers, **said})
    assert {k: calls[1]["headers"][k] for k in said} == said
    assert calls[1]["headers"]["Authorization"] == auth_headers["Authorization"]


@pytest.mark.parametrize("action", ["deploy", "rollback"])
def test_a_client_name_that_is_not_ascii_arrives_as_it_was_sent(app, auth_headers, compute, action):  # noqa: F811
    import httpx

    calls, answer = compute
    answer["value"] = (202, {"deploy_id": "d"})
    name = "Zo\u00eb \u732b".encode()
    r = TestClient(app).post(f"/runtimes/{RUNTIME}/{action}", json={"ref": "main"},
                             headers={**auth_headers, "X-Foundry-Agent": name})
    assert r.status_code == 202
    # httpx is what refused the text; it has to accept what it is given now.
    sent = httpx.Request("POST", "http://compute", headers=calls[0]["headers"])
    assert dict(sent.headers.raw)[b"X-Foundry-Agent"] == name


def test_stop_and_delete_pass_computes_refusal_through(app, auth_headers, compute):  # noqa: F811
    calls, answer = compute
    client = TestClient(app)
    assert client.post(f"/runtimes/{RUNTIME}/stop", headers=auth_headers).status_code == 200
    assert calls[0]["url"].endswith(f"/runtimes/{RUNTIME}/stop")
    answer["value"] = (400, {"detail": "Workspace is locked"})
    for r in (client.post(f"/runtimes/{RUNTIME}/stop", headers=auth_headers),
              client.delete(f"/runtimes/{RUNTIME}", headers=auth_headers)):
        assert (r.status_code, r.json()["detail"]) == (400, "Workspace is locked")
