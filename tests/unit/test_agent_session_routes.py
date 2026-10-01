"""Compute session routes + SSE relay for Agent Runtimes (fc2ee8af, cc1ee5af)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from core.compute import agent_sessions as sess
from models.compute import RuntimeType, WorkspaceStatus
from services.compute import agents


# --------------------------------------------------------------------------- #
# SseParser / helpers
# --------------------------------------------------------------------------- #

def test_sse_parser_handles_split_chunks_and_multiline_data():
    p = sess.SseParser()
    out = p.feed(b"event: text.delta\ndata: {\"delta\": \"hi")
    assert out == []
    out = p.feed(b" there\"}\n\nevent: turn.end\ndata: {\"status\": \"completed\",\ndata:  \"usage\": {\"tokens_in\": 1}}\n\n")
    assert out == [("text.delta", {"delta": "hi there"}), ("turn.end", {"status": "completed", "usage": {"tokens_in": 1}})]


def test_sse_parser_tolerates_non_json_data():
    assert sess.SseParser().feed(b"event: x\ndata: not json\n\n") == [("x", {"raw": "not json"})]


def test_pod_base_url_is_cluster_fqdn():
    ws = SimpleNamespace(slug="abc123", namespace="catalyst-ws-abc123")
    assert sess.pod_base_url(ws) == "http://ws-abc123.catalyst-ws-abc123.svc.cluster.local:80"


def test_sse_event_bytes():
    assert sess.sse_event("runtime.waking", {"a": 1}) == b'event: runtime.waking\ndata: {"a": 1}\n\n'


# --------------------------------------------------------------------------- #
# Fake pod (httpx.MockTransport) + fake platform
# --------------------------------------------------------------------------- #

def _pod_handler(state):
    def handle(request: httpx.Request) -> httpx.Response:
        state["calls"].append((request.method, request.url.path, request.content.decode() if request.content else ""))
        path = request.url.path
        if path == "/sessions" and request.method == "POST":
            body = json.loads(request.content)
            sid = body.get("id")
            new = sid not in state["sessions"]
            state["sessions"].add(sid)
            return httpx.Response(201 if new else 200, json={"id": sid, "process": "cold"})
        if path.endswith("/turns"):
            sid = path.split("/")[2]
            if sid not in state["sessions"]:
                return httpx.Response(404, json={"detail": "session not found"})
            if state.get("pod_busy"):
                return httpx.Response(409, json={"detail": "a turn is already running on this session"})
            chunks = [
                b"event: turn.started\ndata: {\"session_id\": \"" + sid.encode() + b"\"}\n\n",
                b"event: text.delta\ndata: {\"delta\": \"hello\"}\n\n",
                b"event: turn.end\ndata: {\"status\": \"completed\", \"usage\": {\"tokens_in\": 12, \"tokens_out\": 3}}\n\n",
            ]
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b"".join(chunks))
        if path.endswith("/responses"):
            return httpx.Response(state.get("responses_status", 200), json={"approval_id": "a1", "decision": "allow"} if state.get("responses_status", 200) == 200 else {"detail": "approval not found"})
        if path.endswith("/fork"):
            return httpx.Response(201, json={"id": "child1", "parent_id": path.split("/")[2]})
        if path.startswith("/sessions/") and request.method == "GET":
            sid = path.split("/")[2]
            if sid not in state["sessions"]:
                return httpx.Response(404, json={"detail": "session not found"})
            return httpx.Response(200, json={"id": sid, "messages": [{"role": "user", "content": "hi"}], "process": "live"})
        return httpx.Response(500, json={"detail": "unexpected"})
    return handle


class _Repo:
    def __init__(self, ws):
        self.ws = ws
        self.runs = {}
        self.active = 0
        self.month_tokens = 0

    def get_workspace(self, _id):
        return self.ws

    def list_workspaces_for_user(self, _uid, include_terminated=False):
        return []

    def count_active_agent_runs(self, _id):
        return self.active

    def agent_month_tokens(self, _id):
        return self.month_tokens

    def create_agent_run(self, ws_id, slug, caller, kind="invoke", status="running"):
        rid = uuid4(); self.runs[rid] = {"kind": kind, "status": status}; return rid

    def finish_agent_run(self, run_id, status, **f):
        self.runs[run_id] = {**self.runs[run_id], "status": status, **f}


class _Prov:
    def __init__(self, repo):
        self.repo = repo; self.started = []

    async def start_workspace(self, ws_id, owner):
        self.started.append(ws_id)
        self.repo.ws = SimpleNamespace(**{**vars(self.repo.ws), "status": WorkspaceStatus.READY})


@pytest.fixture
def owner():
    return uuid4()


@pytest.fixture
def ws(owner):
    return SimpleNamespace(id=uuid4(), slug="abc123", namespace="catalyst-ws-abc123", type=RuntimeType.AGENT,
                           status=WorkspaceStatus.READY, owner_id=owner, token_quota_monthly=None)


@pytest.fixture
def harness(ws, owner, monkeypatch):
    state = {"calls": [], "sessions": set()}
    repo = _Repo(ws); prov = _Prov(repo)
    monkeypatch.setattr(agents, "_transport", httpx.MockTransport(_pod_handler(state)))
    monkeypatch.setattr(agents, "WAKE_TIMEOUT_S", 2)
    monkeypatch.setattr(agents, "get_repository", lambda: repo)
    monkeypatch.setattr(agents, "get_provisioner", lambda: prov)
    monkeypatch.setattr("core.compute.agent_wake.DEFAULT_POLL_S", 0.01)
    emitted = []
    monkeypatch.setattr(agents, "_emit", lambda event, w, rid, data: emitted.append((event, data)))
    app = FastAPI(); app.include_router(agents.router)
    user = SimpleNamespace(id=owner, email="u@x", is_super_admin=False)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    return SimpleNamespace(client=TestClient(app), state=state, repo=repo, prov=prov, emitted=emitted, user=user, app=app)


def _events(text):
    return sess.SseParser().feed(text.encode())


# --------------------------------------------------------------------------- #
# routes
# --------------------------------------------------------------------------- #

def test_create_session_mints_id_without_touching_pod(harness, ws):
    r = harness.client.post(f"/agents/{ws.id}/sessions", json={})
    assert r.status_code == 201 and len(r.json()["id"]) == 32 and r.json()["agent_id"] == str(ws.id)
    assert harness.state["calls"] == []


def test_turn_relays_sse_and_records_run(harness, ws):
    sid = harness.client.post(f"/agents/{ws.id}/sessions", json={}).json()["id"]
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    kinds = [k for k, _ in _events(r.text)]
    assert kinds == ["turn.started", "text.delta", "turn.end"]
    # the pod was told the session id first (idempotent ensure), then the turn
    assert [c[:2] for c in harness.state["calls"]] == [("POST", "/sessions"), ("POST", f"/sessions/{sid}/turns")]
    assert json.loads(harness.state["calls"][0][2])["id"] == sid
    run = next(iter(harness.repo.runs.values()))
    assert run["status"] == "completed" and run["tokens_in"] == 12 and run["tokens_out"] == 3 and run["kind"] == "turn"
    assert [e for e, _ in harness.emitted] == ["agent.run.started", "agent.run.completed"]


def test_turn_on_hibernated_pod_emits_waking_then_turn(harness, ws):
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "status": WorkspaceStatus.STOPPED})
    sid = "sess1"
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    kinds = [k for k, _ in _events(r.text)]
    assert kinds == ["runtime.waking", "turn.started", "text.delta", "turn.end"]
    assert harness.prov.started == [ws.id]


def test_turn_wake_failure_is_a_visible_error_event(harness, ws, monkeypatch):
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "status": WorkspaceStatus.STOPPED})

    async def boom(ws_id, owner):
        raise RuntimeError("k8s down")
    harness.prov.start_workspace = boom
    r = harness.client.post(f"/agents/{ws.id}/sessions/s1/turns", json={"message": "hi"})
    kinds = [k for k, d in _events(r.text)]
    assert kinds == ["runtime.waking", "error"]
    assert next(iter(harness.repo.runs.values()))["status"] == "failed"
    assert harness.emitted[-1][0] == "agent.run.failed"


def test_turn_pod_409_is_relayed_as_error_event(harness, ws):
    harness.state["pod_busy"] = True
    r = harness.client.post(f"/agents/{ws.id}/sessions/s1/turns", json={"message": "hi"})
    ev = _events(r.text)
    assert ev[-1][0] == "error" and ev[-1][1]["status"] == 409


def test_turn_budget_guards(harness, ws):
    harness.repo.active = 11
    assert harness.client.post(f"/agents/{ws.id}/sessions/s1/turns", json={"message": "hi"}).status_code == 429
    harness.repo.active = 0
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "token_quota_monthly": 10}); harness.repo.month_tokens = 10
    assert harness.client.post(f"/agents/{ws.id}/sessions/s1/turns", json={"message": "hi"}).status_code == 429


def test_turn_validates_session_id_and_message(harness, ws):
    assert harness.client.post(f"/agents/{ws.id}/sessions/Bad%20Id/turns", json={"message": "hi"}).status_code == 422
    assert harness.client.post(f"/agents/{ws.id}/sessions/s1/turns", json={}).status_code == 422


def test_get_session_cold_and_live(harness, ws):
    cold = harness.client.get(f"/agents/{ws.id}/sessions/never").json()
    assert cold["process"] == "cold" and cold["messages"] == []
    harness.state["sessions"].add("live1")
    live = harness.client.get(f"/agents/{ws.id}/sessions/live1").json()
    assert live["process"] == "live" and live["messages"]
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "status": WorkspaceStatus.STOPPED})
    hib = harness.client.get(f"/agents/{ws.id}/sessions/live1").json()
    assert hib["process"] == "hibernated"  # browse never wakes (D4)
    assert harness.prov.started == []


def test_responses_forwarded_only_to_running_pod(harness, ws):
    r = harness.client.post(f"/agents/{ws.id}/sessions/s1/responses", json={"type": "approval", "approval_id": "a1", "decision": "allow"})
    assert r.status_code == 200 and r.json()["decision"] == "allow"
    harness.state["responses_status"] = 404
    assert harness.client.post(f"/agents/{ws.id}/sessions/s1/responses", json={"type": "approval"}).status_code == 404
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "status": WorkspaceStatus.STOPPED})
    assert harness.client.post(f"/agents/{ws.id}/sessions/s1/responses", json={"type": "abort"}).status_code == 409


def test_fork_wakes_and_returns_child(harness, ws):
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "status": WorkspaceStatus.STOPPED})
    r = harness.client.post(f"/agents/{ws.id}/sessions/p1/fork")
    assert r.status_code == 201 and r.json()["id"] == "child1" and r.json()["parent_id"] == "p1"
    assert harness.prov.started == [ws.id]


def test_non_member_is_403_and_never_reaches_pod(harness, ws):
    harness.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid4(), email="x@y", is_super_admin=False)
    assert harness.client.post(f"/agents/{ws.id}/sessions", json={}).status_code == 403
    assert harness.client.post(f"/agents/{ws.id}/sessions/s1/turns", json={"message": "hi"}).status_code == 403
    assert harness.state["calls"] == []


def test_missing_bearer_is_401_at_compute(harness, ws):
    """Real auth dependency: no credentials → 401 before any pod traffic."""
    harness.app.dependency_overrides.pop(get_current_user)
    r = harness.client.post(f"/agents/{ws.id}/sessions/s1/turns", json={"message": "hi"})
    assert r.status_code == 401
    assert harness.state["calls"] == []


def test_non_agent_runtime_is_409(harness, ws):
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "type": RuntimeType.DEVELOPMENT})
    assert harness.client.post(f"/agents/{ws.id}/sessions", json={}).status_code == 409
