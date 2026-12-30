"""BFF half of per-user stars (spec e9523fa8 D15, WS aae5c402).

Compute owns the rows and hydrates the Workload cards. This service finishes
the PROJECT cards, because repo access and the last commit live in Forgejo —
and it is where a project the caller can no longer read gets dropped, silently
and without echoing its name.
"""

import httpx
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def compute_spy(monkeypatch):
    """Capture what the proxy forwards to compute; return a canned response."""
    calls = []

    def _spy(status=200, body=None):
        async def fake_request(self, method, url, **kwargs):
            calls.append({"method": method, "url": url, "headers": kwargs.get("headers")})
            return httpx.Response(
                status,
                json=(body if isinstance(body, (dict, list)) else None),
                headers={"content-type": "application/json"},
            )

        monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
        return calls

    return _spy


WORKLOAD_CARD = {
    "id": "22222222-2222-2222-2222-222222222222",
    "name": "alice-proj1--dev", "status": "ready", "type": "development",
    "container": "JupyterLab", "mine": True, "project_ref": "alice/proj1",
}


def test_workload_cards_pass_through_untouched(app, auth_headers, compute_spy):
    compute_spy(body={"workloads": [WORKLOAD_CARD], "projects": []})
    r = TestClient(app).get("/favorites", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["workloads"] == [WORKLOAD_CARD]


def test_project_cards_gain_the_last_commit_from_forgejo(app, auth_headers, compute_spy):
    compute_spy(body={"workloads": [], "projects": [
        {"ref": "alice/proj1", "workspace": "alice", "project": "proj1",
         "workload_count": 2, "running_count": 1},
    ]})
    r = TestClient(app).get("/favorites", headers=auth_headers)
    (card,) = r.json()["projects"]
    assert card["last_commit"] == "init"
    # Counts from compute survive the enrichment.
    assert card["running_count"] == 1


def test_unreadable_project_is_dropped_without_leaking_its_name(app, auth_headers, compute_spy):
    # FakeForgejoAPI 404s /repos/secret/hidden — access is gone, or was never
    # there. The row stays in compute; the card must not come back.
    compute_spy(body={"workloads": [], "projects": [
        {"ref": "secret/hidden", "workspace": "secret", "project": "hidden",
         "workload_count": 0, "running_count": 0},
    ]})
    r = TestClient(app).get("/favorites", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["projects"] == []
    assert "hidden" not in r.text


def test_one_unreadable_project_does_not_hide_the_readable_ones(app, auth_headers, compute_spy):
    compute_spy(body={"workloads": [], "projects": [
        {"ref": "secret/hidden", "workspace": "secret", "project": "hidden",
         "workload_count": 0, "running_count": 0},
        {"ref": "alice/proj1", "workspace": "alice", "project": "proj1",
         "workload_count": 1, "running_count": 1},
    ]})
    projects = TestClient(app).get("/favorites", headers=auth_headers).json()["projects"]
    assert [p["ref"] for p in projects] == ["alice/proj1"]


def test_somebody_elses_account_reads_no_project_card(app, auth_headers, compute_spy, fake_forgejo):
    fake_forgejo.shadow_users["alice"]["email"] = "alice@other.example"
    compute_spy(body={"workloads": [WORKLOAD_CARD], "projects": [
        {"ref": "alice/proj1", "workspace": "alice", "project": "proj1"}]})
    body = TestClient(app).get("/favorites", headers=auth_headers).json()
    assert body == {"workloads": [WORKLOAD_CARD], "projects": []}
    assert fake_forgejo.calls == []


def test_star_forwards_and_relays_204(app, auth_headers, compute_spy):
    calls = compute_spy(status=204)
    r = TestClient(app).put(
        "/favorites/workload/22222222-2222-2222-2222-222222222222", headers=auth_headers)
    assert r.status_code == 204
    assert calls[0]["method"] == "PUT"
    assert calls[0]["url"].endswith("/favorites/workload/22222222-2222-2222-2222-222222222222")
    assert calls[0]["headers"]["Authorization"].startswith("Bearer ")


def test_project_ref_keeps_its_slash_through_the_proxy(app, auth_headers, compute_spy):
    calls = compute_spy(status=204)
    r = TestClient(app).put("/favorites/project/alice/proj1", headers=auth_headers)
    assert r.status_code == 204
    assert calls[0]["url"].endswith("/favorites/project/alice/proj1")


def test_unstar_forwards_delete(app, auth_headers, compute_spy):
    calls = compute_spy(status=204)
    r = TestClient(app).delete("/favorites/project/alice/proj1", headers=auth_headers)
    assert r.status_code == 204
    assert calls[0]["method"] == "DELETE"


def test_compute_404_is_relayed_with_its_reason(app, auth_headers, compute_spy):
    compute_spy(status=404, body={"detail": "workload not found"})
    r = TestClient(app).put("/favorites/workload/22222222-2222-2222-2222-222222222222",
                            headers=auth_headers)
    assert r.status_code == 404
    assert r.json()["detail"] == "workload not found"


def test_requires_authentication(app, compute_spy):
    compute_spy()
    assert TestClient(app).get("/favorites").status_code == 401
