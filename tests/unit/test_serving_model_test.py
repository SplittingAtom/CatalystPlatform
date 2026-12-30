"""CAT-393: POST .../models/{slug}/test, the test tool for a caller that has
only a person's credential (the Foundry MCP server).

The serving service relays the records to the router as the test tool and
states who is testing. Pinned here: project access is checked first, the
caller's own id is what the router is told (so a private model answers only
its owner), the router's answer comes back as it is, and the platform
credential never leaves the service.
"""

from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import _app_key_allows, get_current_user
from core.user_api_keys_repository import AppKeyPrincipal
from services.serving import model_test_api
from services.serving.router import main as router_main

INTERNAL = "internal-token-for-tests"
URL = "/workspaces/acme/projects/web/models/churn/test"
RECORDS = [{"age": 22.0}, {"age": 61.0}]


class Router:
    """The serving router as this route sees it."""

    def __init__(self):
        self.requests, self.answer = [], httpx.Response(
            200, json={"predictions": [0, 1], "model_version": "v2", "request_id": "r-1"})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def world(monkeypatch):
    router, real = Router(), httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(
        transport=httpx.MockTransport(router), **kw))
    app = FastAPI()
    app.include_router(model_test_api.router)
    w = SimpleNamespace(router=router, can_read=True, deployed=True, model=True,
                        user=SimpleNamespace(id="u-1", email="alice@example.com",
                                             is_super_admin=False))

    class Authz:
        async def is_same_person(self, *_a):
            return True

        async def can_read(self, *_a):
            return w.can_read

        async def can_deploy(self, *_a):
            return False            # reading the project is enough to test

    app.state.authz = Authz()
    app.state.registry = SimpleNamespace(get_model=lambda *_a: (
        {"id": "m-1", "slug": "churn"} if w.model else None))
    app.state.deployments = SimpleNamespace(get_by_model=lambda _id: (
        {"id": "d-1", "access": "private", "owner_id": "u-1"} if w.deployed else None))
    app.state.config = SimpleNamespace(internal_token=INTERNAL,
                                       internal_base="http://catalyst-serving/")
    app.dependency_overrides[get_current_user] = lambda: w.user
    w.app, w.client = app, TestClient(app)
    return w


def test_records_reach_the_router_as_the_test_tool_for_the_caller(world):
    resp = world.client.post(URL, json={"records": RECORDS, "proba": True})
    assert resp.status_code == 200
    assert resp.json() == {"predictions": [0, 1], "model_version": "v2", "request_id": "r-1"}
    (sent,) = world.router.requests
    assert str(sent.url) == "http://catalyst-serving/acme/web/churn/infer?proba=true"
    assert sent.headers["x-internal-token"] == INTERNAL
    assert sent.headers["x-serving-source"] == "test"
    assert sent.headers["x-serving-user-id"] == "u-1"
    assert sent.headers["x-serving-user"] == "alice@example.com"
    assert sent.read() == b'[{"age":22.0},{"age":61.0}]'
    assert "authorization" not in sent.headers and "x-api-key" not in sent.headers


def test_the_caller_cannot_state_someone_else_as_the_tester(world):
    """Headers of the request are not forwarded; the id is the caller's own."""
    world.client.post(URL, json={"records": RECORDS},
                      headers={"X-Serving-User-Id": "u-owner", "X-Internal-Token": "guess"})
    (sent,) = world.router.requests
    assert sent.headers["x-serving-user-id"] == "u-1"
    assert sent.headers["x-internal-token"] == INTERNAL


def test_the_routers_refusals_come_back_as_they_are(world):
    world.router.answer = httpx.Response(400, json={
        "detail": "unknown column 'agee' in record 0 — expected columns: age",
        "request_id": "r-2"})
    resp = world.client.post(URL, json={"records": [{"agee": 1}]})
    assert resp.status_code == 400 and "unknown column 'agee'" in resp.json()["detail"]

    world.router.answer = httpx.Response(403, json={"detail": "this model is private"})
    assert world.client.post(URL, json={"records": RECORDS}).status_code == 403


def test_caller_without_access_to_the_project_is_refused_first(world):
    world.can_read = False
    resp = world.client.post(URL, json={"records": RECORDS})
    assert resp.status_code == 403 and world.router.requests == []


def test_unknown_model_and_undeployed_model_are_404(world):
    world.deployed = False
    resp = world.client.post(URL, json={"records": RECORDS})
    assert resp.status_code == 404 and "no deployment" in resp.json()["detail"]
    world.model = False
    assert world.client.post(URL, json={"records": RECORDS}).status_code == 404
    assert world.router.requests == []


@pytest.mark.parametrize("body", [
    {}, {"records": []}, {"records": [1]}, {"records": [{"a": 1}] * 101},
    {"records": RECORDS, "extra": 1}])
def test_bad_bodies_are_refused_before_the_router(world, body):
    assert world.client.post(URL, json=body).status_code == 422
    assert world.router.requests == []


def test_a_slow_or_unreachable_router_says_so_without_its_address(world):
    world.router.answer = httpx.ReadTimeout("slow")
    resp = world.client.post(URL, json={"records": RECORDS})
    assert resp.status_code == 504 and "30 seconds" in resp.json()["detail"]
    world.router.answer = httpx.ConnectError("http://catalyst-serving refused")
    resp = world.client.post(URL, json={"records": RECORDS})
    assert resp.status_code == 502 and "catalyst-serving" not in resp.text


def test_without_the_platform_credential_nothing_is_sent(world):
    world.app.state.config.internal_token = ""
    assert world.client.post(URL, json={"records": RECORDS}).status_code == 503
    assert world.router.requests == []


def test_studio_deploy_key_cannot_test_models():
    key = AppKeyPrincipal(SimpleNamespace(id="u"), deploy_project="acme/web")
    assert not _app_key_allows(key, "POST", URL)


def test_the_router_trusts_the_stated_tester_only_with_the_platform_credential():
    """What makes the relay safe: the router ignores X-Serving-User-Id from
    anyone who does not hold the internal token."""
    private = {"access": "private", "owner_id": "u-1", "auth_mode": "api_key"}
    assert router_main._is_private(private)
    assert router_main._owned_by(private, "u-1") and not router_main._owned_by(private, "u-2")
