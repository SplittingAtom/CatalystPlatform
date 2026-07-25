"""Project stream resolution and the pause proxies
(spec e9523fa8 D12 + D13, WS 2889b4f4 / 19bc35e4).

The BFF is where a Project turns into a list of Runtime ids — Runtimes are
associated with a Project by name prefix, and compute knows nothing about
projects. It is also the layer that must NOT swallow compute's 409 reasons:
those refusals exist to explain themselves in a tooltip.
"""

import httpx
import pytest
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.routes import instances


@pytest.fixture
def compute_spy(monkeypatch):
    calls = []

    def _spy(status=200, body=None):
        async def fake_request(self, method, url, **kwargs):
            calls.append({"method": method, "url": url})
            return httpx.Response(
                status,
                json=(body if isinstance(body, (dict, list)) else None),
                headers={"content-type": "application/json"},
            )

        monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
        return calls

    return _spy


@pytest.fixture
def sse_spy(monkeypatch):
    """Replace the streaming proxy so tests can assert what it was asked for
    without opening a real long-lived response."""
    seen = {}

    def fake_sse_proxy(_request, path, params):
        seen["path"] = path
        seen["params"] = params
        # A real Response — returning an httpx.Response would send FastAPI
        # into jsonable_encoder on a client object.
        return JSONResponse({"stubbed": True})

    monkeypatch.setattr(instances, "_sse_proxy", fake_sse_proxy)
    return seen


# The project tag COLLAPSES runs of non-alphanumerics, so alice + proj1
# becomes "alice-proj1" (one dash), and a Workload is "<tag>--<label>".
# Getting this wrong makes every name miss the prefix filter.
RUNTIMES = [
    {"id": "aaaaaaaa-0000-0000-0000-000000000001", "name": "alice-proj1--dev"},
    {"id": "aaaaaaaa-0000-0000-0000-000000000002", "name": "alice-proj1--notebook"},
    {"id": "bbbbbbbb-0000-0000-0000-000000000003", "name": "alice-other--dev"},
]


class TestProjectStreamResolution:
    def test_project_tag_collapses_repeated_separators(self):
        # Pinned because the whole prefix filter rests on it: "alice" + "proj1"
        # is "alice-proj1", NOT "alice--proj1".
        assert instances._project_tag("alice", "proj1") == "alice-proj1"
        # Every run of non-alphanumerics collapses, the owner/repo separator
        # included — which is why a tag cannot be reversed to owner + repo.
        assert instances._project_tag("Acme.Corp", "web_app") == "acme-corp-web-app"

    def test_streams_only_this_projects_runtimes(self, app, auth_headers, compute_spy, sse_spy):
        compute_spy(body=RUNTIMES)
        r = TestClient(app).get("/projects/alice/proj1/runtimes/stream", headers=auth_headers)
        assert r.status_code == 200
        assert sse_spy["path"] == "/metrics/runtimes/stream"
        ids = sse_spy["params"]["ids"].split(",")
        assert ids == [RUNTIMES[0]["id"], RUNTIMES[1]["id"]]

    def test_lists_all_members_runtimes_not_just_the_callers(self, app, auth_headers,
                                                             compute_spy, sse_spy):
        # Shared visibility: the tiles show a teammate's Workloads, so the
        # stream has to ask for them too.
        calls = compute_spy(body=RUNTIMES)
        TestClient(app).get("/projects/alice/proj1/runtimes/stream", headers=auth_headers)
        assert calls[0]["url"].endswith("/runtimes?all=true")

    def test_empty_project_gets_a_heartbeat_not_an_error(self, app, auth_headers,
                                                         compute_spy, sse_spy, monkeypatch):
        # A 4xx here would just make the client reconnect in a loop.
        async def one_beat(_request):
            yield ": keep-alive\n\n"

        monkeypatch.setattr(instances, "_idle_stream", one_beat)
        compute_spy(body=[])
        r = TestClient(app).get("/projects/alice/proj1/runtimes/stream", headers=auth_headers)
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert "path" not in sse_spy  # compute was never asked to stream

    def test_upstream_failure_is_relayed(self, app, auth_headers, compute_spy, sse_spy):
        compute_spy(status=502, body={"detail": "compute down"})
        r = TestClient(app).get("/projects/alice/proj1/runtimes/stream", headers=auth_headers)
        assert r.status_code == 502

    def test_requires_authentication(self, app, compute_spy, sse_spy):
        compute_spy(body=RUNTIMES)
        assert TestClient(app).get("/projects/alice/proj1/runtimes/stream").status_code == 401


PAUSE_PATHS = [
    "/projects/alice/proj1/runtimes/aaaaaaaa-0000-0000-0000-000000000001/pause",
    "/runtimes/aaaaaaaa-0000-0000-0000-000000000001/pause",
]


class TestPauseProxy:
    @pytest.mark.parametrize("path", PAUSE_PATHS)
    def test_pause_forwards_and_relays_the_body(self, app, auth_headers, compute_spy, path):
        calls = compute_spy(body={"paused": True, "processes": 4, "full": False})
        r = TestClient(app).post(path, headers=auth_headers)
        assert r.status_code == 200
        assert r.json()["full"] is False
        assert calls[0]["url"].endswith(
            "/runtimes/aaaaaaaa-0000-0000-0000-000000000001/pause")

    @pytest.mark.parametrize("path", PAUSE_PATHS)
    def test_409_reason_survives_the_proxy(self, app, auth_headers, compute_spy, path):
        # Regression: both routers used to flatten this to "pause failed",
        # throwing away the only thing that tells the user what to do next.
        compute_spy(status=409,
                    body={"detail": "Pause applies to Development Workloads only (application given)."})
        r = TestClient(app).post(path, headers=auth_headers)
        assert r.status_code == 409
        assert "Development Workloads only" in r.json()["detail"]

    def test_unpause_is_a_distinct_verb_from_resume(self, app, auth_headers, compute_spy):
        # /resume is already un-hibernate; overloading it would make an
        # un-pause silently restart a hibernated Workload.
        calls = compute_spy(body={"paused": False, "processes": 4})
        TestClient(app).post(
            "/runtimes/aaaaaaaa-0000-0000-0000-000000000001/unpause", headers=auth_headers)
        assert calls[0]["url"].endswith("/unpause")

    def test_resume_still_maps_to_start(self, app, auth_headers, compute_spy):
        calls = compute_spy(body={"status": "starting"})
        TestClient(app).post(
            "/runtimes/aaaaaaaa-0000-0000-0000-000000000001/resume", headers=auth_headers)
        assert calls[0]["url"].endswith("/start")


class TestQuotaProxy:
    def test_quota_is_forwarded(self, app, auth_headers, compute_spy):
        calls = compute_spy(body={"unlimited": False, "limits": {}, "running": {},
                                  "pause": {"enabled": False, "max_minutes": 60}})
        r = TestClient(app).get("/runtimes/quota", headers=auth_headers)
        assert r.status_code == 200
        assert r.json()["pause"]["max_minutes"] == 60
        assert calls[0]["url"].endswith("/runtimes/quota")

    def test_quota_path_is_not_swallowed_by_the_id_routes(self, app, auth_headers, compute_spy):
        # "quota" must not be read as a runtime_id.
        calls = compute_spy(body={"unlimited": True, "limits": {}, "running": {},
                                  "pause": {"enabled": False, "max_minutes": 60}})
        TestClient(app).get("/runtimes/quota", headers=auth_headers)
        assert not any("quota/" in c["url"] for c in calls)
