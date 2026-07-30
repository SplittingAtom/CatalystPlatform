"""PyPI version lookup for the Packages page (GET /pypi/{name}/versions).

The BFF proxies pypi.org's JSON API so the UI can offer a version dropdown
("latest" + every release) when a user adds a python library to a bundle.
"""

import httpx
import pytest
from fastapi.testclient import TestClient

from app.routes import pypi as pypi_module

FLASK_JSON = {
    "info": {"name": "flask", "version": "3.1.0"},
    "releases": {
        "3.1.0": [{"yanked": False}],
        "3.0.3": [{"yanked": False}],
        # fully yanked release — must not be offered
        "3.0.2": [{"yanked": True}],
        # release with no installable files — must not be offered
        "0.1-empty": [],
        # pre-release — offered, ordered by PEP 440 (before 3.1.0 final)
        "3.1.0rc1": [{"yanked": False}],
        "2.0.0": [{"yanked": False}, {"yanked": True}],
        # unparseable garbage version — skipped, not a 500
        "not-a-version": [{"yanked": False}],
    },
}


@pytest.fixture(autouse=True)
def clear_cache():
    pypi_module._cache.clear()
    yield
    pypi_module._cache.clear()


@pytest.fixture
def pypi_spy(monkeypatch):
    """Capture outbound PyPI requests and serve a canned response."""
    calls = []

    def _spy(status=200, body=None, exc=None):
        async def fake_request(self, method, url, **kwargs):
            calls.append({"method": method, "url": url})
            if exc is not None:
                raise exc
            return httpx.Response(
                status,
                json=body,
                headers={"content-type": "application/json"},
            )

        monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
        return calls

    return _spy


def test_versions_sorted_newest_first_excluding_yanked(app, auth_headers, pypi_spy):
    calls = pypi_spy(body=FLASK_JSON)
    r = TestClient(app).get("/pypi/flask/versions", headers=auth_headers)
    assert r.status_code == 200
    data = r.json()
    assert data["name"] == "flask"
    assert data["latest"] == "3.1.0"
    assert data["versions"] == ["3.1.0", "3.1.0rc1", "3.0.3", "2.0.0"]
    (call,) = calls
    assert call["url"] == "https://pypi.org/pypi/flask/json"


def test_name_is_pep503_normalized_before_fetch(app, auth_headers, pypi_spy):
    calls = pypi_spy(body=FLASK_JSON)
    r = TestClient(app).get("/pypi/Typing__Extensions/versions", headers=auth_headers)
    assert r.status_code == 200
    assert calls[0]["url"] == "https://pypi.org/pypi/typing-extensions/json"


def test_unknown_package_maps_to_404(app, auth_headers, pypi_spy):
    pypi_spy(status=404, body={"message": "Not Found"})
    r = TestClient(app).get("/pypi/definitely-not-real-xyz/versions", headers=auth_headers)
    assert r.status_code == 404
    assert "not found" in r.json()["detail"].lower()


def test_invalid_name_rejected_without_outbound_call(app, auth_headers, pypi_spy):
    calls = pypi_spy(body=FLASK_JSON)
    for bad in ("-flask", "flask-", "fl ask", "fl$ask"):
        r = TestClient(app).get(f"/pypi/{bad}/versions", headers=auth_headers)
        assert r.status_code == 400, bad
    assert calls == []


def test_pypi_network_error_maps_to_502(app, auth_headers, pypi_spy):
    pypi_spy(exc=httpx.ConnectError("boom"))
    r = TestClient(app).get("/pypi/flask/versions", headers=auth_headers)
    assert r.status_code == 502


def test_second_lookup_served_from_cache(app, auth_headers, pypi_spy):
    calls = pypi_spy(body=FLASK_JSON)
    client = TestClient(app)
    first = client.get("/pypi/flask/versions", headers=auth_headers)
    second = client.get("/pypi/flask/versions", headers=auth_headers)
    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert len(calls) == 1


def test_requires_auth(app, pypi_spy):
    calls = pypi_spy(body=FLASK_JSON)
    r = TestClient(app).get("/pypi/flask/versions")
    assert r.status_code == 401
    assert calls == []
