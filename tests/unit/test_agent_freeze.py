"""Catalyst Agents are frozen: nothing new is created or run, everything can be read (CAT-385)."""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import api.routes.workspaces as workspaces
from api.middleware.auth import get_current_user
from core.compute.agent_freeze import MESSAGE, agents_frozen, refuse_new_agent_work
from core.reactions.dispatcher import ReactionDispatcher
from models.compute import RuntimeType, WorkspaceCreate
from services.compute import agent_headless, reactions, runtimes

ID = str(uuid4())
REFUSED = [("POST", "/reactions"), ("POST", f"/reactions/{ID}/arm")]
USER = SimpleNamespace(id=uuid4(), email="a@example.com", is_super_admin=True)


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    monkeypatch.delenv("COMPUTE_AGENTS_FROZEN")  # as deployed: on without any setting


@pytest.fixture
def client():
    app = FastAPI()
    for r in (runtimes.router, agent_headless.router, reactions.router):
        app.include_router(r)
    app.dependency_overrides[get_current_user] = lambda: USER
    app.dependency_overrides[workspaces.require_workspaces_enabled] = lambda: None
    return TestClient(app)


@pytest.mark.parametrize("method,path", REFUSED)
def test_new_agent_work_is_refused_and_points_to_kaiju(client, method, path):
    r = client.request(method, path, json={"message": "hi", "input": "hi"})
    # The body is checked by FastAPI after the dependencies, so 410 also shows nothing ran.
    assert r.status_code == 410
    assert r.json()["detail"] == MESSAGE and "Kaiju" in MESSAGE


def test_only_those_routes_are_frozen_and_no_read_is():
    def frozen_routes(router):
        return {(m, r.path) for r in router.routes for m in r.methods
                if any(d.dependency is refuse_new_agent_work for d in r.dependencies)}
    found = set().union(*(frozen_routes(r) for r in (agent_headless.router, reactions.router, runtimes.router)))
    assert len(found) == len(REFUSED)
    assert {m for m, _ in found} == {"POST"}


def test_a_caller_who_is_not_signed_in_gets_401_not_the_message(client):
    def nobody():
        raise HTTPException(status_code=401, detail="sign in")
    client.app.dependency_overrides[get_current_user] = nobody
    assert client.post("/reactions", json={}).status_code == 401


def test_headless_runs_are_refused_on_both_ways_in(client):
    body = {"workspace_ref": "acme", "input": "hi"}
    assert client.post(f"/agents/definitions/{ID}/invoke", json=body).status_code == 410
    with pytest.raises(HTTPException) as e:
        asyncio.run(agent_headless.invoke_definition_headless(
            definition_id=uuid4(), workspace_ref="acme", input_text="x", user=USER, source="reaction"))
    assert e.value.status_code == 410


class Reached(Exception):
    """The create path went past the freeze."""


@pytest.fixture
def past_the_freeze(monkeypatch):
    def reached(_user):
        raise Reached
    monkeypatch.setattr(workspaces, "_require_module_edit", reached)


def _payload(kind):
    return WorkspaceCreate(name="x", type=kind, runtime_id=uuid4())


def test_agent_runtimes_are_refused(client, past_the_freeze):
    r = client.post("/runtimes", json={"name": "x", "type": "agent", "runtime_id": ID})
    assert (r.status_code, r.json()["detail"]) == (410, MESSAGE)
    with pytest.raises(HTTPException) as e:  # the in-process headless path
        asyncio.run(workspaces._create_workspace(_payload(RuntimeType.AGENT), USER, headless_service_account_id=uuid4()))
    assert e.value.status_code == 410


@pytest.mark.parametrize("kind", [RuntimeType.APPLICATION, RuntimeType.DEVELOPMENT, RuntimeType.MODEL, None])
def test_other_runtimes_are_unaffected(past_the_freeze, kind):
    with pytest.raises(Reached):
        asyncio.run(workspaces._create_workspace(_payload(kind), USER))


def test_an_armed_reaction_does_not_fire():
    repo = MagicMock()
    d = ReactionDispatcher(reaction_repo=repo, compute_repo=MagicMock(), provisioner=MagicMock(), hub=MagicMock())
    asyncio.run(d._cycle())
    repo.list_armed.assert_not_called()


@pytest.mark.parametrize("value,expected", [("", True), ("1", True), ("typo", True), ("0", False), ("false", False)])
def test_only_an_explicit_off_lifts_the_freeze(monkeypatch, value, expected):
    monkeypatch.setenv("COMPUTE_AGENTS_FROZEN", value)
    assert agents_frozen() is expected
