"""Compute session routes + SSE relay for Agent Runtimes (fc2ee8af, cc1ee5af)."""

from __future__ import annotations

import json
from types import SimpleNamespace
import asyncio
from uuid import UUID, uuid4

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
            if body.get("history"):
                state.setdefault("history", {})[sid] = body["history"]
                state.setdefault("files", set()).add(sid)
                return httpx.Response(201 if new else 200, json={"id": sid, "process": "cold", "session_file": "rebuilt"})
            present = sid in state.get("files", set())
            return httpx.Response(201 if new else 200, json={"id": sid, "process": "cold", "session_file": "present" if present else "absent",
                                                             "materialized": state.get("materialized", True)})
        if path == "/memory":
            state.setdefault("memory_pushes", []).append(json.loads(request.content))
            return httpx.Response(200, json={"memory": {"written": ["MEMORY.md"], "unchanged": [], "removed": []}})
        if path == "/materialize":
            if state.get("materialize_status", 200) != 200:
                return httpx.Response(state["materialize_status"], json={"detail": "cannot write the workspace volume"})
            body = json.loads(request.content)
            state.setdefault("materialized_bodies", []).append(body)
            state["materialized"] = True
            return httpx.Response(200, json={"agents": {"written": [a["slug"] for a in body["agents"]], "unchanged": [], "removed": []},
                                             "settings": "written", "env": ["OPENAI_API_KEY"], "materialized_at": 1.0})
        if path.endswith("/turns"):
            sid = path.split("/")[2]
            if sid not in state["sessions"]:
                return httpx.Response(404, json={"detail": "session not found"})
            if state.get("pod_busy"):
                return httpx.Response(409, json={"detail": "a turn is already running on this session"})
            msg = json.loads(request.content).get("message", "")
            chunks = [b"event: turn.started\ndata: {\"session_id\": \"" + sid.encode() + b"\"}\n\n"]
            if "remember" in msg:
                chunks += [
                    b"event: tool.call\ndata: {\"tool_call_id\": \"c7\", \"tool\": \"remember\", \"args\": {\"type\": \"project\", \"title\": \"Perf\"}}\n\n",
                    b"event: tool.result\ndata: {\"tool_call_id\": \"c7\", \"tool\": \"remember\", \"result\": {\"details\": {\"memory\": {\"type\": \"project\", \"title\": \"Perf\"}}}, \"is_error\": false}\n\n",
                    b"event: memory\ndata: {\"tool_call_id\": \"c7\", \"type\": \"" + (b"secret" if "badtype" in msg else b"project") + b"\", \"title\": \"Perf\", \"body\": \"p95 is 1 s\"}\n\n",
                    b"event: text.delta\ndata: {\"delta\": \"noted\"}\n\n",
                    b"event: turn.end\ndata: {\"status\": \"completed\", \"usage\": {\"tokens_in\": 3, \"tokens_out\": 1}}\n\n",
                ]
                return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b"".join(chunks))
            if "artifact" in msg:
                chunks += [
                    b"event: tool.call\ndata: {\"tool_call_id\": \"c9\", \"tool\": \"create_artifact\", \"args\": {\"kind\": \"html\", \"title\": \"Chart\"}}\n\n",
                    b"event: tool.result\ndata: {\"tool_call_id\": \"c9\", \"tool\": \"create_artifact\", \"result\": {\"details\": {\"artifact\": {\"kind\": \"html\", \"title\": \"Chart\", \"bytes\": 27}}}, \"is_error\": false}\n\n",
                    b"event: artifact\ndata: {\"tool_call_id\": \"c9\", \"kind\": \"html\", \"title\": \"Chart\", \"bytes\": 27, \"language\": null, \"content\": \"<html><body>hi</body></html>\"}\n\n",
                    b"event: text.delta\ndata: {\"delta\": \"made it\"}\n\n",
                    b"event: turn.end\ndata: {\"status\": \"completed\", \"usage\": {\"tokens_in\": 3, \"tokens_out\": 1}}\n\n",
                ]
                return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b"".join(chunks))
            if "approve" in msg:
                chunks.append(b"event: approval.requested\ndata: {\"approval_id\": \"ui-1\", \"tool\": \"bash\", \"args\": {\"command\": \"touch x\"}, \"risk\": {\"readOnly\": false}, \"tool_call_id\": \"c1\"}\n\n")
                if "expire" in msg:
                    chunks.append(b"event: approval.expired\ndata: {\"approval_id\": \"ui-1\", \"tool\": \"bash\", \"message\": \"expired\"}\n\n")
                    chunks.append(b"event: turn.end\ndata: {\"status\": \"expired\", \"error\": \"an approval expired\", \"usage\": {}}\n\n")
                    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b"".join(chunks))
            chunks += [
                b"event: text.delta\ndata: {\"delta\": \"hello\"}\n\n",
                b"event: turn.end\ndata: {\"status\": \"completed\", \"usage\": {\"tokens_in\": 12, \"tokens_out\": 3}}\n\n",
            ]
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b"".join(chunks))
        if path.endswith("/responses"):
            body = json.loads(request.content) if request.content else {}
            state["last_response_body"] = body
            return httpx.Response(state.get("responses_status", 200), json={"approval_id": body.get("approval_id", "a1"), "decision": body.get("decision", "allow")} if state.get("responses_status", 200) == 200 else {"detail": "approval not found"})
        if path.endswith("/fork"):
            return httpx.Response(201, json={"id": "child1", "parent_id": path.split("/")[2]})
        if path.startswith("/sessions/") and request.method == "GET":
            sid = path.split("/")[2]
            if sid not in state["sessions"]:
                return httpx.Response(404, json={"detail": "session not found"})
            return httpx.Response(200, json={"id": sid, "messages": [{"role": "user", "content": "hi"}], "process": "live"})
        return httpx.Response(500, json={"detail": "unexpected"})
    return handle


class _Record:
    """In-memory stand-in for AgentsRepository (scope-checked)."""
    def __init__(self):
        self.sessions = {}; self.messages = {}
        self.workspace_defaults = {}; self.user_settings = {}; self.rules = []; self.approvals = {}
        self.definitions = {}
        self.skills = []

    def list_skills(self, scope):
        return [r for r in self.skills if r.deprecated_at is None]

    memory = {}
    def upsert_memory_file(self, scope, *, path, body_ref, size_bytes=None, updated_by="user", expected_version=None):
        from models.agents import MemoryFile
        from datetime import datetime, timezone
        k = (scope.workspace_ref, str(scope.principal.id), path); prev = self.memory.get(k)
        row = MemoryFile(id=prev.id if prev else uuid4(), workspace_ref=scope.workspace_ref, path=path, body_ref=body_ref, version=(prev.version + 1) if prev else 1,
                         size_bytes=size_bytes, updated_by=updated_by, created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc))
        self.memory[k] = row; return row
    def list_memory_files(self, scope):
        return sorted([r for (ws, uid, _), r in self.memory.items() if ws == scope.workspace_ref and uid == str(scope.principal.id)], key=lambda r: r.path)
    def get_memory_file(self, scope, path): return self.memory.get((scope.workspace_ref, str(scope.principal.id), path))

    def list_definitions(self, scope, *, include_deprecated=False):
        return [d for d in self.definitions.values() if include_deprecated or d.deprecated_at is None]

    def _ok(self, scope, s):
        return s.workspace_ref == scope.workspace_ref and s.user_id == scope.principal.user_id

    def create_session(self, scope, *, session_id, runtime_id, agent_definition_id=None, agent_version=None, project_ref=None, title=None, forked_from_message_id=None):
        from models.agents import AgentSession
        from datetime import datetime, timezone
        s = AgentSession(id=session_id, runtime_id=runtime_id, workspace_ref=scope.workspace_ref, user_id=scope.principal.user_id, service_account_id=None,
                         agent_definition_id=agent_definition_id, agent_version=agent_version, project_ref=project_ref, title=title, status="active",
                         forked_from_message_id=forked_from_message_id, created_at=datetime.now(timezone.utc), last_turn_at=None)
        self.sessions[session_id] = s; self.messages[session_id] = []; return s

    def get_session(self, scope, sid):
        s = self.sessions.get(sid); return s if s and self._ok(scope, s) else None

    def list_sessions(self, scope, *, limit=50, status="active"):
        return [s for s in self.sessions.values() if self._ok(scope, s)][:limit]

    def touch_session(self, scope, sid, *, title=None):
        pass

    # settings levels (D8) — unset by default; tests override to probe precedence
    def get_workspace_defaults(self, workspace_ref):
        return self.workspace_defaults.get(workspace_ref)

    def get_user_settings(self, user_id, workspace_ref):
        return self.user_settings.get((user_id, workspace_ref))

    def list_rules(self, scope):
        return list(self.rules)

    def create_rule(self, scope, *, rule_scope, effect, tool_glob, arg_pattern=None, created_by=None):
        from models.agents import ToolRule
        from datetime import datetime, timezone
        r = ToolRule(id=uuid4(), scope=rule_scope, scope_ref="x", workspace_ref=scope.workspace_ref, user_id=scope.principal.user_id,
                     service_account_id=None, effect=effect, tool_glob=tool_glob, arg_pattern=arg_pattern, created_by=created_by, created_at=datetime.now(timezone.utc))
        self.rules.append(r); return r

    def create_approval(self, scope, *, session_id, request_id, tool, args_hash_hmac, args, risk, expires_at, turn_id=None, call_id=None):
        from models.agents import ApprovalRequest, ApprovalStatus
        from datetime import datetime, timezone
        row = ApprovalRequest(id=uuid4(), session_id=session_id, turn_id=turn_id, call_id=call_id, request_id=request_id, tool=tool,
                              args_hash_hmac=args_hash_hmac, args=args, risk=risk, status=ApprovalStatus.PENDING, expires_at=expires_at,
                              decided_by=None, decided_at=None, created_at=datetime.now(timezone.utc))
        self.approvals[(session_id, request_id)] = row; return row

    def get_approval(self, scope, sid, request_id):
        return self.approvals.get((sid, request_id))

    def decide_approval(self, scope, sid, request_id, *, status, decided_by):
        row = self.approvals.get((sid, request_id))
        if row is None or row.status.value != "pending": return None
        row = row.model_copy(update={"status": status, "decided_by": decided_by}); self.approvals[(sid, request_id)] = row; return row

    def expire_pending_approvals(self, *, now=None):
        return []

    def claim_turn(self, scope, sid, turn_id, *, stale_after_seconds):
        s = self.get_session(scope, sid)
        if s is None or getattr(s, "_claim", None):
            return False
        object.__setattr__(s, "_claim", turn_id); return True

    def release_turn(self, scope, sid, turn_id):
        s = self.sessions.get(sid)
        if s is not None and getattr(s, "_claim", None) == turn_id:
            object.__setattr__(s, "_claim", None)

    def last_message(self, scope, sid):
        rows = self.messages.get(sid, []); return rows[-1] if rows else None

    def append_message(self, scope, *, session_id, seq, role, kind, content, turn_id=None, parent_message_id=None, blob_ref=None, usage=None, message_id=None):
        from models.agents import AgentMessage
        from datetime import datetime, timezone
        if self.get_session(scope, session_id) is None:
            raise LookupError("not visible")
        row = AgentMessage(id=message_id or uuid4(), session_id=session_id, parent_message_id=parent_message_id, turn_id=turn_id, seq=seq, role=role,
                           kind=kind, content=content, blob_ref=blob_ref, usage=usage, created_at=datetime.now(timezone.utc))
        self.messages[session_id].append(row); return row

    def list_artifacts(self, scope, sid, *, limit=500):
        return [m for m in self.messages.get(sid, []) if self.get_session(scope, sid) and m.kind.value == "artifact"][:limit]

    def list_messages(self, scope, sid, *, since_seq=0, limit=1000):
        if self.get_session(scope, sid) is None:
            return []
        return [m for m in self.messages[sid] if m.seq > since_seq][:limit]

    def search_messages(self, scope, q, *, limit=50):
        return [m for sid, rows in self.messages.items() if self.get_session(scope, sid) for m in rows if q in json.dumps(m.content)][:limit]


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
                           status=WorkspaceStatus.READY, owner_id=owner, token_quota_monthly=None,
                           workspace_ref="acme", project_ref=None)


@pytest.fixture
def harness(ws, owner, monkeypatch):
    state = {"calls": [], "sessions": set(), "files": set(), "history": {}}
    repo = _Repo(ws); prov = _Prov(repo)
    monkeypatch.setattr(agents, "_transport", httpx.MockTransport(_pod_handler(state)))
    monkeypatch.setattr(agents, "WAKE_TIMEOUT_S", 2)
    monkeypatch.setattr(agents, "get_repository", lambda: repo)
    monkeypatch.setattr(agents, "get_provisioner", lambda: prov)
    record = _Record()
    monkeypatch.setattr(agents, "get_agents_repository", lambda: record)
    monkeypatch.setattr(agents, "get_blob_store", lambda: None)
    from core.compute.agent_approvals import ApprovalConfig
    monkeypatch.setattr(agents, "_approval_config", ApprovalConfig.from_env({"AGENTS_APPROVAL_HMAC_KEY": "k" * 40, "AGENTS_APPROVAL_TTL_SECONDS": "60"}))
    monkeypatch.setattr("core.compute.agent_wake.DEFAULT_POLL_S", 0.01)
    emitted = []
    monkeypatch.setattr(agents, "_emit", lambda event, w, rid, data: emitted.append((event, data)))
    monkeypatch.setattr(agents, "_emit_tool_event", lambda verb, w, data: emitted.append((f"agent.tool.{verb}", data)))
    monkeypatch.setattr(agents, "_emit_runtime_event", lambda verb, w, data: emitted.append((f"agent.runtime.{verb}", data)))
    app = FastAPI(); app.include_router(agents.router)
    user = SimpleNamespace(id=owner, email="u@x", is_super_admin=False)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    return SimpleNamespace(client=TestClient(app), state=state, repo=repo, prov=prov, emitted=emitted, user=user, app=app, record=record)


def _events(text):
    return sess.SseParser().feed(text.encode())


# --------------------------------------------------------------------------- #
# routes
# --------------------------------------------------------------------------- #

def _sid(harness, ws):
    return harness.client.post(f"/agents/{ws.id}/sessions", json={}).json()["id"]


def test_create_session_records_without_touching_pod(harness, ws):
    r = harness.client.post(f"/agents/{ws.id}/sessions", json={"agent": {"title": "My chat"}})
    assert r.status_code == 201 and r.json()["agent_id"] == str(ws.id) and r.json()["title"] == "My chat"
    assert harness.state["calls"] == [] and len(harness.record.sessions) == 1
    assert harness.emitted[-1][0] == "agent.session.created"


def test_turn_records_every_event_and_relays(harness, ws):
    sid = _sid(harness, ws)
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    assert r.status_code == 200 and [k for k, _ in _events(r.text)] == ["turn.started", "text.delta", "turn.end"]
    # pod was told the id (file absent, but no prior history → single ensure), then the turn; the
    # turn-end skill sync (GET /skills/authored, fail-soft) is the only other pod call
    assert [c[:2] for c in harness.state["calls"] if c[0] != "GET"] == [("POST", "/sessions"), ("POST", f"/sessions/{sid}/turns")]
    assert ("GET", "/skills/authored") in [c[:2] for c in harness.state["calls"]]
    rows = harness.record.messages[UUID(sid)]
    assert [(m.role, m.kind.value) for m in rows] == [("user", "text"), ("assistant", "text"), ("system", "event")]
    assert harness.record.sessions[UUID(sid)]._claim is None
    assert rows[1].content == {"text": "hello"} and rows[2].usage == {"tokens_in": 12, "tokens_out": 3}
    run = next(iter(harness.repo.runs.values()))
    assert run["status"] == "completed" and run["tokens_in"] == 12 and run["kind"] == "turn"


def test_turn_rebuilds_pod_session_from_record_when_pv_lacks_it(harness, ws):
    sid = _sid(harness, ws)
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "first"}).read()
    harness.state["files"].discard(sid)  # the PV was lost → the pod has no file for this id
    harness.state["sessions"].discard(sid)
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "second"}).read()
    ensures = [c for c in harness.state["calls"] if c[1] == "/sessions"]
    assert len(ensures) == 3  # first turn: 1; second turn: probe (absent) + rebuild with history
    hist = harness.state["history"][sid]
    assert [h["role"] for h in hist] == ["user", "assistant"] and hist[0]["content"] == "first"


def test_turn_on_hibernated_pod_emits_waking_then_turn(harness, ws):
    sid = _sid(harness, ws)
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "status": WorkspaceStatus.STOPPED})
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    assert [k for k, _ in _events(r.text)] == ["runtime.waking", "turn.started", "text.delta", "turn.end"]
    assert harness.prov.started == [ws.id]


def test_turn_unknown_session_is_404_before_any_pod_traffic(harness, ws):
    assert harness.client.post(f"/agents/{ws.id}/sessions/{uuid4()}/turns", json={"message": "hi"}).status_code == 404
    assert harness.state["calls"] == []


def test_turn_wake_failure_is_a_visible_error_event(harness, ws, monkeypatch):
    sid = _sid(harness, ws)
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "status": WorkspaceStatus.STOPPED})

    async def boom(ws_id, owner):
        raise RuntimeError("k8s down")
    harness.prov.start_workspace = boom
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    assert [k for k, d in _events(r.text)] == ["runtime.waking", "error"]
    assert next(iter(harness.repo.runs.values()))["status"] == "failed"
    assert harness.emitted[-1][0] == "agent.run.failed"


def test_turn_pod_409_is_relayed_as_error_event_without_orphan_user_message(harness, ws):
    sid = _sid(harness, ws)
    harness.state["pod_busy"] = True
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    ev = _events(r.text)
    assert ev[-1][0] == "error" and ev[-1][1]["status"] == 409
    assert harness.record.messages[UUID(sid)] == []  # nothing recorded for a rejected turn
    assert harness.record.sessions[UUID(sid)]._claim is None  # claim released


def test_second_turn_on_a_claimed_session_is_409(harness, ws):
    sid = _sid(harness, ws)
    harness.record.sessions[UUID(sid)]  # exists
    assert harness.record.claim_turn(next(iter([s for s in [None]])) or SimpleNamespace(workspace_ref="acme", principal=SimpleNamespace(user_id=harness.user.id)), UUID(sid), uuid4(), stale_after_seconds=1) is True
    assert harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "again"}).status_code == 409
    assert harness.state["calls"] == []


def test_workspace_member_cannot_use_another_users_pod(harness, ws, monkeypatch):
    other = SimpleNamespace(id=uuid4(), email="o@x", is_super_admin=False)
    harness.repo.list_workspaces_for_user = lambda uid, include_terminated=False: [ws]  # member sees the pod
    harness.app.dependency_overrides[get_current_user] = lambda: other
    assert harness.client.post(f"/agents/{ws.id}/sessions", json={}).status_code == 403
    assert harness.client.get(f"/agents/{ws.id}/sessions").status_code == 403


def test_get_session_paginates(harness, ws):
    sid = _sid(harness, ws)
    for i in range(3):
        harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": f"m{i}"}).read()
    page = harness.client.get(f"/agents/{ws.id}/sessions/{sid}", params={"limit": 4}).json()
    assert len(page["messages"]) == 4 and page["has_more"] is True and page["next_seq"] == 4
    rest = harness.client.get(f"/agents/{ws.id}/sessions/{sid}", params={"since_seq": page["next_seq"], "limit": 100}).json()
    assert len(rest["messages"]) == 5 and rest["has_more"] is False


def test_message_blob_endpoint(harness, ws):
    sid = _sid(harness, ws)
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"}).read()
    m = harness.record.messages[UUID(sid)][0]
    r = harness.client.get(f"/agents/{ws.id}/sessions/{sid}/messages/{m.id}/blob")
    assert r.status_code == 200 and r.json() == {"text": "hi"}
    assert harness.client.get(f"/agents/{ws.id}/sessions/{sid}/messages/{uuid4()}/blob").status_code == 404


def test_turn_budget_guards(harness, ws):
    sid = _sid(harness, ws)
    harness.repo.active = 11
    assert harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"}).status_code == 429
    harness.repo.active = 0
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "token_quota_monthly": 10}); harness.repo.month_tokens = 10
    assert harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"}).status_code == 429


def test_turn_validates_session_id_and_message(harness, ws):
    assert harness.client.post(f"/agents/{ws.id}/sessions/not-a-uuid/turns", json={"message": "hi"}).status_code == 422
    assert harness.client.post(f"/agents/{ws.id}/sessions/{_sid(harness, ws)}/turns", json={}).status_code == 422


def test_browse_reads_the_record_and_never_wakes(harness, ws):
    sid = _sid(harness, ws)
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "walrus question"}).read()
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "status": WorkspaceStatus.STOPPED})
    calls_before = len(harness.state["calls"])
    g = harness.client.get(f"/agents/{ws.id}/sessions/{sid}").json()
    assert g["process"] == "hibernated" and [m["kind"] for m in g["messages"]] == ["text", "text", "event"]
    lst = harness.client.get(f"/agents/{ws.id}/sessions").json()
    assert [s["id"] for s in lst["sessions"]] == [sid] and lst["agent_status"] == "stopped"
    hits = harness.client.get(f"/agents/{ws.id}/sessions/search", params={"q": "walrus"}).json()["hits"]
    assert hits and hits[0]["session_id"] == sid
    assert harness.client.get(f"/agents/{ws.id}/sessions/search", params={"q": " "}).status_code == 422
    assert harness.client.get(f"/agents/{ws.id}/sessions/{uuid4()}").status_code == 404
    assert len(harness.state["calls"]) == calls_before and harness.prov.started == []


def test_responses_forwarded_only_to_running_pod(harness, ws):
    sid = _sid(harness, ws)
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/responses", json={"type": "steer", "message": "go"})
    assert r.status_code == 200 and harness.state["last_response_body"] == {"type": "steer", "message": "go"}
    # an approval that was never recorded cannot be answered (404 before any pod traffic)
    harness.state.pop("last_response_body", None)
    assert harness.client.post(f"/agents/{ws.id}/sessions/{sid}/responses", json={"type": "approval", "approval_id": "a1", "decision": "allow", "args_hash": "x"}).status_code == 404
    assert "last_response_body" not in harness.state
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "status": WorkspaceStatus.STOPPED})
    assert harness.client.post(f"/agents/{ws.id}/sessions/{sid}/responses", json={"type": "abort"}).status_code == 409


def test_fork_copies_ancestry_in_the_record_without_waking(harness, ws):
    sid = _sid(harness, ws)
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "one"}).read()
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "two"}).read()
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "status": WorkspaceStatus.STOPPED})
    mid = harness.record.messages[UUID(sid)][2]  # first turn.end
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/fork", json={"from_message_id": str(mid.id)})
    assert r.status_code == 201
    child = r.json()
    assert child["forked_from_message_id"] == str(mid.id) and child["id"] != sid
    assert [m.content for m in harness.record.messages[UUID(child["id"])]] == [m.content for m in harness.record.messages[UUID(sid)][:3]]
    assert harness.prov.started == []
    assert harness.client.post(f"/agents/{ws.id}/sessions/{sid}/fork", json={"from_message_id": str(uuid4())}).status_code == 404
    assert harness.client.post(f"/agents/{ws.id}/sessions/{uuid4()}/fork").status_code == 404


def test_non_member_is_403_and_never_reaches_pod(harness, ws):
    harness.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid4(), email="x@y", is_super_admin=False)
    assert harness.client.post(f"/agents/{ws.id}/sessions", json={}).status_code == 403
    assert harness.client.post(f"/agents/{ws.id}/sessions/{uuid4()}/turns", json={"message": "hi"}).status_code == 403
    assert harness.state["calls"] == []


def test_missing_bearer_is_401_at_compute(harness, ws):
    """Real auth dependency: no credentials → 401 before any pod traffic."""
    harness.app.dependency_overrides.pop(get_current_user)
    r = harness.client.post(f"/agents/{ws.id}/sessions/{uuid4()}/turns", json={"message": "hi"})
    assert r.status_code == 401
    assert harness.state["calls"] == []


def test_non_agent_runtime_is_409(harness, ws):
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "type": RuntimeType.DEVELOPMENT})
    assert harness.client.post(f"/agents/{ws.id}/sessions", json={}).status_code == 409


def _definition(harness, ws, **fm):
    from models.agents import AgentDefinition, DefinitionScope
    from datetime import datetime, timezone
    scope_uid = harness.user.id
    d = AgentDefinition(id=uuid4(), scope=DefinitionScope.PERSONAL, owner_ref=str(scope_uid), workspace_ref="acme", user_id=scope_uid,
                        service_account_id=None, slug="helper", version=1, frontmatter={"name": "Helper", "model": "catalyst/fast", **fm},
                        system_prompt="Be terse.", source="db", created_by=scope_uid, created_at=datetime.now(timezone.utc), deprecated_at=None)
    harness.record.definitions = {d.id: d}
    harness.record.get_definition = lambda scope, did: harness.record.definitions.get(did)
    harness.record.latest_definition = lambda s, o, slug: max(harness.record.definitions.values(), key=lambda x: x.version)
    harness.record.get_definition_version = lambda scope, did, v: next((x for x in harness.record.definitions.values() if x.version == v), None)
    return d


def test_session_pins_definition_version_and_hands_spec_to_pod(harness, ws):
    d = _definition(harness, ws)
    r = harness.client.post(f"/agents/{ws.id}/sessions", json={"agent": {"definition_id": str(d.id)}})
    assert r.status_code == 201 and r.json()["agent_definition_id"] == str(d.id) and r.json()["agent_version"] == 1
    sid = r.json()["id"]
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"}).read()
    ensure = json.loads(next(c for c in harness.state["calls"] if c[1] == "/sessions")[2])
    assert ensure["agent"]["system_prompt"] == "Be terse." and ensure["agent"]["model"] == "catalyst/fast" and ensure["agent"]["version"] == 1
    # the author publishes v2: the existing session keeps v1
    d2 = d.model_copy(update={"id": uuid4(), "version": 2, "system_prompt": "Be verbose."}); harness.record.definitions[d2.id] = d2
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "again"}).read()
    ensure2 = json.loads([c for c in harness.state["calls"] if c[1] == "/sessions"][-1][2])
    assert ensure2["agent"]["version"] == 1 and ensure2["agent"]["system_prompt"] == "Be terse."
    # a new session pins the latest
    r2 = harness.client.post(f"/agents/{ws.id}/sessions", json={"agent": {"definition_id": str(d.id)}})
    assert r2.json()["agent_version"] == 2
    assert harness.client.post(f"/agents/{ws.id}/sessions", json={"agent": {"definition_id": str(uuid4())}}).status_code == 404


def test_turn_fails_closed_when_the_pinned_version_is_gone(harness, ws):
    d = _definition(harness, ws)
    sid = harness.client.post(f"/agents/{ws.id}/sessions", json={"agent": {"definition_id": str(d.id)}}).json()["id"]
    harness.record.definitions.clear()  # the pinned family vanished
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    assert r.status_code == 409 and "pinned" in r.json()["detail"]
    assert harness.state["calls"] == []


def test_session_version_pin_is_validated(harness, ws):
    d = _definition(harness, ws)
    assert harness.client.post(f"/agents/{ws.id}/sessions", json={"agent": {"definition_id": str(d.id), "version": 9}}).status_code == 404
    assert harness.client.post(f"/agents/{ws.id}/sessions", json={"agent": {"definition_id": str(d.id), "version": "x"}}).status_code == 422
    harness.record.definitions[d.id] = d.model_copy(update={"deprecated_at": d.created_at})
    assert harness.client.post(f"/agents/{ws.id}/sessions", json={"agent": {"definition_id": str(d.id)}}).status_code == 409


def test_turn_re_reads_effective_model_without_restart(harness, ws):
    from models.agents import AgentSettings
    sid = _sid(harness, ws)
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "one"}).read()
    first = json.loads([c for c in harness.state["calls"] if c[1] == "/sessions"][-1][2])["agent"]
    assert first["model"] == "catalyst/code"  # platform default
    harness.record.user_settings[(harness.user.id, "acme")] = AgentSettings(default_model="catalyst/fast")
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "two"}).read()
    second = json.loads([c for c in harness.state["calls"] if c[1] == "/sessions"][-1][2])["agent"]
    assert second["model"] == "catalyst/fast" and harness.prov.started == []


def test_turn_spec_carries_the_policy(harness, ws):
    from models.agents import RuleEffect, RuleScope, Scope, Principal
    harness.record.create_rule(Scope(workspace_ref="acme", principal=Principal(user_id=harness.user.id)), rule_scope=RuleScope.USER, effect=RuleEffect.ALLOW, tool_glob="read")
    sid = _sid(harness, ws)
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"}).read()
    spec = json.loads(next(c for c in harness.state["calls"] if c[1] == "/sessions")[2])["agent"]
    assert spec["approval"] == "ask-on-write" and spec["policy"]["mode"] == "ask-on-write" and spec["policy"]["ttl_ms"] == 60000
    assert spec["policy"]["rules"] == [{"scope": "user", "effect": "allow", "tool_glob": "read", "arg_pattern": None}]


def test_approval_is_recorded_with_hmac_and_resolved_via_responses(harness, ws):
    from core.compute import agent_approvals as ap
    sid = _sid(harness, ws)
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "please approve"})
    ev = _events(r.text)
    kinds = [k for k, _ in ev]
    assert kinds.index("approval.recorded") == kinds.index("approval.requested") + 1
    rec = next(d for k, d in ev if k == "approval.recorded")
    row = harness.record.approvals[(UUID(sid), "ui-1")]
    assert rec["args_hash"] == row.args_hash_hmac and ap.hash_matches(agents._approval_config, "bash", {"command": "touch x"}, rec["args_hash"])
    # tampered hash → 409, nothing forwarded, denied event
    harness.state.pop("last_response_body", None)
    bad = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/responses", json={"type": "approval", "approval_id": "ui-1", "decision": "allow", "args_hash": "0" * 64})
    assert bad.status_code == 409 and "mismatch" in bad.json()["detail"] and "last_response_body" not in harness.state
    assert harness.emitted[-1][0] == "agent.tool.denied"
    # correct hash + remember → forwarded with the rule, row allowed, rule created, approved event
    ok = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/responses", json={"type": "approval", "approval_id": "ui-1", "decision": "allow", "args_hash": rec["args_hash"], "remember": {"scope": "user"}})
    assert ok.status_code == 200
    assert harness.state["last_response_body"]["remember"] == {"scope": "user", "arg_pattern": None}
    assert [r.tool_glob for r in harness.record.rules] == ["bash"]
    assert harness.record.approvals[(UUID(sid), "ui-1")].status.value == "allowed"
    assert harness.emitted[-1][0] == "agent.tool.approved"
    # already decided → 409
    assert harness.client.post(f"/agents/{ws.id}/sessions/{sid}/responses", json={"type": "approval", "approval_id": "ui-1", "decision": "deny", "args_hash": rec["args_hash"]}).status_code == 409
    assert harness.client.post(f"/agents/{ws.id}/sessions/{sid}/responses", json={"type": "approval", "approval_id": "nope", "decision": "deny", "args_hash": "x"}).status_code == 404


def test_expired_approval_is_settled_and_turn_ends_visibly(harness, ws):
    sid = _sid(harness, ws)
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "please approve then expire"})
    ev = _events(r.text)
    assert [k for k, _ in ev][-1] == "turn.end" and ev[-1][1]["status"] == "expired"
    assert harness.record.approvals[(UUID(sid), "ui-1")].status.value == "expired"
    assert any(e == "agent.tool.expired" for e, _ in harness.emitted)
    assert next(iter(harness.repo.runs.values()))["status"] == "failed"


def test_bad_remember_is_422(harness, ws):
    sid = _sid(harness, ws)
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "please approve"})
    rec = next(d for k, d in _events(r.text) if k == "approval.recorded")
    bad = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/responses", json={"type": "approval", "approval_id": "ui-1", "decision": "allow", "args_hash": rec["args_hash"], "remember": {"scope": "platform"}})
    assert bad.status_code == 422


async def test_with_keepalive_inserts_comments_while_source_is_silent():
    import asyncio as _a
    from core.compute import agent_sessions as s2

    async def slow():
        yield b"a"
        await _a.sleep(0.12)
        yield b"b"
    out = [c async for c in agents._with_keepalive(slow(), interval_s=0.05)]
    assert out[0] == b"a" and out[-1] == b"b" and s2.KEEPALIVE in out and out.count(s2.KEEPALIVE) >= 1


def test_agent_tool_events_use_the_spec_names(monkeypatch):
    from core import event_publishers as ep
    sent = []
    monkeypatch.setattr(ep, "_safe_publish", lambda stream, env: sent.append((stream, env.event_type, env.data)))
    ep.publish_agent_tool_event("expired", "slug", uuid4(), data={"tool": "bash", "approval_id": "x"})
    assert sent[0][0] == "events:compute" and sent[0][1] == "agent.tool.expired" and "args" not in sent[0][2]
    with pytest.raises(ValueError):
        ep.publish_agent_tool_event("bypassed", "slug", uuid4())


def test_sweeper_emits_expired_events_for_rows_it_expires(harness, ws, monkeypatch):
    """D9: a pod that crashed or hibernated mid-approval never reports approval.expired, so the
    compute sweep must emit agent.tool.expired itself (and the pod's late report must not duplicate it)."""
    from core.compute.agents_repository import ExpiredApproval
    sid, other = uuid4(), uuid4()
    harness.record.expire_pending_approvals = lambda *, now=None: [
        ExpiredApproval(session_id=sid, request_id="ui-9", tool="bash", runtime_id=ws.id),
        ExpiredApproval(session_id=other, request_id="ui-10", tool="write", runtime_id=uuid4()),  # runtime gone
    ]
    emitted = []
    monkeypatch.setattr(agents, "_emit_tool_event", lambda verb, w, data: emitted.append((verb, w.id, data)))
    harness.repo.get_workspace = lambda rid: ws if rid == ws.id else None
    n = asyncio.run(agents._sweep_expired_approvals())
    assert n == 2
    assert emitted == [("expired", ws.id, {"session_id": str(sid), "approval_id": "ui-9", "tool": "bash", "decided_by": None})]


# --------------------------------------------------------------------------- #
# wake-time materializer (45224610)
# --------------------------------------------------------------------------- #

def _materialize_calls(harness):
    return [c for c in harness.state["calls"] if c[1] == "/materialize"]


def test_wake_materializes_agents_and_settings_once_with_a_names_only_event(harness, ws):
    from models.agents import AgentSettings
    d = _definition(harness, ws)
    harness.record.user_settings[(harness.user.id, None)] = AgentSettings(default_model="catalyst/reasoning")
    sid = _sid(harness, ws)
    harness.repo.ws = SimpleNamespace(**{**vars(ws), "status": WorkspaceStatus.STOPPED})
    harness.state["materialized"] = False
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    assert [k for k, _ in _events(r.text)] == ["runtime.waking", "turn.started", "text.delta", "turn.end"]
    assert len(_materialize_calls(harness)) == 1
    body = harness.state["materialized_bodies"][0]
    assert [a["slug"] for a in body["agents"]] == [d.slug] and "Be terse." in body["agents"][0]["content"]
    assert body["settings"]["default_model"] == "catalyst/reasoning" and body["settings"]["approval_mode"] == "ask-on-write"
    ev = [data for k, data in harness.emitted if k == "agent.runtime.materialized"]
    assert len(ev) == 1 and ev[0]["agents"] == ["helper"] and ev[0]["reason"] == "wake" and ev[0]["written"] == 1
    assert "Be terse." not in json.dumps(ev[0]) and "catalyst/reasoning" not in json.dumps(ev[0])
    # a second turn on the now-ready, materialized pod does not push again
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "again"})
    assert len(_materialize_calls(harness)) == 1


def test_ready_pod_that_rebooted_is_materialized_on_the_next_turn(harness, ws):
    sid = _sid(harness, ws)
    harness.state["materialized"] = False  # fresh container: PV may be empty or stale
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    assert [k for k, _ in _events(r.text)] == ["turn.started", "text.delta", "turn.end"]
    assert len(_materialize_calls(harness)) == 1
    assert [data["reason"] for k, data in harness.emitted if k == "agent.runtime.materialized"] == ["boot"]
    # the materialize call precedes the turn relay
    paths = [c[1] for c in harness.state["calls"]]
    assert paths.index("/materialize") < paths.index(f"/sessions/{sid}/turns")


def test_materialize_failure_is_a_notice_and_the_turn_still_runs(harness, ws):
    sid = _sid(harness, ws)
    harness.state["materialized"] = False
    harness.state["materialize_status"] = 503
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    kinds = [k for k, _ in _events(r.text)]
    assert kinds == ["notice", "turn.started", "text.delta", "turn.end"]
    assert "could not be refreshed" in next(d for k, d in _events(r.text) if k == "notice")["message"]
    assert not [k for k, _ in harness.emitted if k == "agent.runtime.materialized"]


def test_super_admin_turn_materializes_the_pod_owner_not_the_admin(harness, ws):
    """The pod is per (owner, workspace): a super-admin running a turn on it must not push
    their own personal agents/settings onto the owner's PV (nor wipe the owner's)."""
    from models.agents import AgentSettings
    admin_id = uuid4()
    harness.user.id = admin_id; harness.user.is_super_admin = True
    seen = []
    orig = harness.record.list_definitions
    harness.record.list_definitions = lambda scope, **kw: (seen.append(("defs", scope.principal.user_id)), orig(scope, **kw))[1]
    orig_settings = harness.record.get_user_settings
    harness.record.get_user_settings = lambda uid, wref: (seen.append(("settings", uid)), orig_settings(uid, wref))[1]
    harness.record.user_settings[(ws.owner_id, None)] = AgentSettings(default_model="catalyst/owner")
    harness.record.user_settings[(admin_id, None)] = AgentSettings(default_model="catalyst/admin")
    sid = _sid(harness, ws)
    harness.state["materialized"] = False
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    assert "turn.end" in r.text and len(_materialize_calls(harness)) == 1
    assert ("defs", ws.owner_id) in seen and ("defs", admin_id) not in seen
    assert harness.state["materialized_bodies"][0]["settings"]["default_model"] == "catalyst/owner"


def test_first_turn_titles_an_untitled_session_from_the_message(harness, ws):
    """D10 rail: sessions need a label; the first user message becomes the title (collapsed, capped)."""
    seen = []
    harness.record.touch_session = lambda scope, sid, *, title=None: seen.append(title)
    sid = _sid(harness, ws)
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "  Show me   the top\nnamespaces " + "x" * 200})
    assert seen and seen[-1] == ("Show me the top namespaces " + "x" * 200)[:agents.SESSION_TITLE_MAX]
    # a titled session keeps its title
    harness.record.sessions[UUID(sid)] = harness.record.sessions[UUID(sid)].model_copy(update={"title": "Kept"})
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "another"})
    assert seen[-1] is None


def test_lookup_is_read_only_and_finds_only_the_callers_pod(harness, ws):
    """Browse paths use GET /agents/lookup: it never provisions (no create call) and returns null when absent."""
    from core.compute.agent_pods import agent_pod_name
    r = harness.client.get("/agents/lookup?workspace_ref=acme")
    assert r.status_code == 200 and r.json()["runtime"] is None
    assert harness.prov.started == []
    mine = SimpleNamespace(**{**vars(ws), "name": agent_pod_name("acme", harness.user.email), "owner_id": harness.user.id})
    harness.repo.list_workspaces_for_user = lambda uid, include_terminated=False: [mine]
    found = harness.client.get("/agents/lookup?workspace_ref=ACME").json()["runtime"]
    assert found["id"] == str(ws.id)
    assert harness.client.get("/agents/lookup?workspace_ref=%20").status_code == 400


class _Blobs:
    threshold_bytes = 10_000_000

    def __init__(self):
        self.objects = {}

    def put(self, key, body, *, content_type="application/json"):
        self.objects[key] = (body, content_type); return f"agents-artifacts/{key}"

    def get(self, blob_ref):
        return self.objects[blob_ref.split("/", 1)[1]][0]


def test_artifact_event_is_stored_in_minio_recorded_by_reference_and_forwarded_with_its_body(harness, ws, monkeypatch):
    blobs = _Blobs()
    monkeypatch.setattr(agents, "get_artifact_store", lambda: blobs)
    sid = _sid(harness, ws)
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "make an artifact"})
    ev = _events(r.text)
    art = next(d for k, d in ev if k == "artifact")
    assert art["content"].startswith("<html>") and art["kind"] == "html" and art["title"] == "Chart"
    assert art["message_id"] and art["blob_ref"].startswith("agents-artifacts/")
    # one object, keyed by session + message, with the artifact's own media type
    (key, (body, ctype)), = blobs.objects.items()
    assert key.startswith(f"{sid}/") and key.endswith(".html") and body == b"<html><body>hi</body></html>" and ctype == "text/html; charset=utf-8"
    row = next(m for m in harness.record.messages[UUID(sid)] if m.kind.value == "artifact")
    assert row.blob_ref == art["blob_ref"] and "content" not in row.content
    assert row.content == {"tool_call_id": "c9", "kind": "html", "title": "Chart", "bytes": 28, "language": None}  # size recomputed server-side (pod said 27)
    # the session's artifacts list and the blob come from the record, never the pod
    lst = harness.client.get(f"/agents/{ws.id}/sessions/{sid}/artifacts").json()
    assert [a["title"] for a in lst["artifacts"]] == ["Chart"] and lst["artifacts"][0]["message_id"] == art["message_id"]
    assert lst["artifacts"][0]["stored"] is True and "blob_ref" not in lst["artifacts"][0]
    blob = harness.client.get(f"/agents/{ws.id}/sessions/{sid}/messages/{art['message_id']}/blob")
    assert blob.status_code == 200 and blob.text == "<html><body>hi</body></html>"
    assert blob.headers["content-type"].startswith("text/plain")  # never served as html from the API origin
    assert "nosniff" in blob.headers.get("x-content-type-options", "")


def test_artifact_without_a_store_is_still_recorded_and_forwarded(harness, ws, monkeypatch):
    monkeypatch.setattr(agents, "get_artifact_store", lambda: None)
    sid = _sid(harness, ws)
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "make an artifact"})
    art = next(d for k, d in _events(r.text) if k == "artifact")
    assert art["content"].startswith("<html>") and art["blob_ref"] is None and art["message_id"]
    row = next(m for m in harness.record.messages[UUID(sid)] if m.kind.value == "artifact")
    assert row.blob_ref is None and row.content["content"].startswith("<html>")  # inline fallback keeps it reopenable
    blob = harness.client.get(f"/agents/{ws.id}/sessions/{sid}/messages/{art['message_id']}/blob")
    assert blob.status_code == 200 and blob.text == "<html><body>hi</body></html>"


def test_invalid_or_oversized_artifacts_from_the_pod_are_dropped_with_a_notice(harness, ws, monkeypatch):
    monkeypatch.setattr(agents, "get_artifact_store", lambda: None)
    monkeypatch.setattr(agents, "ARTIFACT_MAX_BYTES", 10)
    sid = _sid(harness, ws)
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "make an artifact"})  # body is 27 bytes > 10
    kinds = [k for k, _ in _events(r.text)]
    assert "artifact" not in kinds and "notice" in kinds
    assert not [m for m in harness.record.messages[UUID(sid)] if m.kind.value == "artifact"]


def test_inline_fallback_is_bounded_when_the_store_is_down(harness, ws, monkeypatch):
    class Down:
        def put(self, *a, **k): raise RuntimeError("minio unreachable")
    monkeypatch.setattr(agents, "get_artifact_store", lambda: Down())
    monkeypatch.setattr(agents, "ARTIFACT_INLINE_MAX_BYTES", 8)
    sid = _sid(harness, ws)
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "make an artifact"})
    art = next(d for k, d in _events(r.text) if k == "artifact")
    assert art["content"].startswith("<html>") and art["blob_ref"] is None and art["truncated"] is True  # the client still gets the full body live
    row = next(m for m in harness.record.messages[UUID(sid)] if m.kind.value == "artifact")
    assert row.blob_ref is None and row.content["content"] == "<html><b" and row.content["truncated"] is True and row.content["storage"] == "unavailable"


def _skill(slug, *, scope="catalog", version=1, bundle_ref=None):
    from models.agents import Skill, SkillScope
    from datetime import datetime, timezone
    return Skill(id=uuid4(), scope=SkillScope(scope), owner_ref=None if scope == "catalog" else "acme", workspace_ref=None if scope == "catalog" else "acme",
                 slug=slug, version=version, frontmatter={"name": slug, "description": "d"}, bundle_ref=bundle_ref or f"agents-skills/{slug}/v{version}.tar.gz",
                 source="seed" if scope == "catalog" else "db", created_at=datetime.now(timezone.utc), deprecated_at=None)


def test_session_skills_spec_is_agent_union_enabled_and_wake_materializes_bundles(harness, ws, monkeypatch):
    """D6: the pod gets every visible bundle on wake; the session spec names the ones Pi loads."""
    from core.compute import agent_skills as sk
    from models.agents import AgentSettings
    from services.compute import agent_skills_routes as skills_routes
    lake, other, old, unused = _skill("lake-sql"), _skill("other", scope="workspace"), _skill("lake-sql", version=2), _skill("unused")
    harness.record.skills = [lake, other, old, unused]
    harness.record.user_settings[(harness.user.id, None)] = AgentSettings(enabled_skills=[other.id])
    d = _definition(harness, ws, skills=["lake-sql"])
    files = {"SKILL.md": "---\nname: s\ndescription: d\n---\nbody\n", "scripts/go.sh": "#!/bin/sh\necho hi\n"}
    blobs = {lake.bundle_ref: sk.pack_bundle(files), other.bundle_ref: sk.pack_bundle(files), old.bundle_ref: sk.pack_bundle({**files, "SKILL.md": files["SKILL.md"] + "v2\n"})}

    class Store:
        def get(self, ref): return blobs[ref]
    monkeypatch.setattr(skills_routes, "get_skill_store", lambda: Store())
    agents._bundle_cache.clear()
    sid = harness.client.post(f"/agents/{ws.id}/sessions", json={"agent": {"definition_id": str(d.id)}}).json()["id"]
    harness.state["materialized"] = False
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    assert "turn.end" in r.text
    body = harness.state["materialized_bodies"][0]
    assert sorted(k["slug"] for k in body["skills"]) == ["lake-sql", "other"]  # latest per family; 'unused' (neither enabled nor declared) stays off the PV
    assert body["skills"][0]["files"]["SKILL.md"].endswith("v2\n") if body["skills"][0]["slug"] == "lake-sql" else True
    spec = json.loads(next(c[2] for c in harness.state["calls"] if c[1] == "/sessions" and "definition_id" in c[2]))["agent"]
    assert spec["skills"] == ["lake-sql", "other"]  # agent's own ∪ user-enabled
    ev = next(data for k, data in harness.emitted if k == "agent.runtime.materialized")
    assert ev["skills"] == ["lake-sql", "other"] and "body" not in json.dumps(ev)


def test_exclusive_agent_loads_only_its_own_skills(harness, ws):
    from models.agents import AgentSettings
    lake, other = _skill("lake-sql"), _skill("other", scope="workspace")
    harness.record.skills = [lake, other]
    harness.record.user_settings[(harness.user.id, None)] = AgentSettings(enabled_skills=[other.id])
    d = _definition(harness, ws, skills=["lake-sql"], skills_mode="exclusive")
    sid = harness.client.post(f"/agents/{ws.id}/sessions", json={"agent": {"definition_id": str(d.id)}}).json()["id"]
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    spec = json.loads(next(c[2] for c in harness.state["calls"] if c[1] == "/sessions" and "definition_id" in c[2]))["agent"]
    assert spec["skills"] == ["lake-sql"]


def test_a_session_whose_skill_is_not_on_the_pv_yet_triggers_a_skills_materialization(harness, ws, monkeypatch):
    from core.compute import agent_skills as sk
    from models.agents import AgentSettings
    from services.compute import agent_skills_routes as skills_routes
    lake = _skill("lake-recipes")
    harness.record.skills = [lake]
    blobs = {lake.bundle_ref: sk.pack_bundle({"SKILL.md": "---\nname: s\ndescription: d\n---\nbody\n"})}

    class Store:
        def get(self, ref): return blobs[ref]
    monkeypatch.setattr(skills_routes, "get_skill_store", lambda: Store())
    agents._bundle_cache.clear(); agents._materialized_skills.clear()
    harness.state["materialized"] = True  # the pod says it was materialized (before the user enabled anything)
    sid = _sid(harness, ws)
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "one"})
    assert [c for c in harness.state["calls"] if c[1] == "/materialize"] == []  # nothing needed yet
    # the user enables the skill: the next turn pushes it before relaying, with reason 'skills'
    harness.record.user_settings[(harness.user.id, None)] = AgentSettings(enabled_skills=[lake.id])
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "two"})
    pushes = [c for c in harness.state["calls"] if c[1] == "/materialize"]
    assert len(pushes) == 1 and [k["slug"] for k in json.loads(pushes[0][2])["skills"]] == ["lake-recipes"]
    assert [d["reason"] for k, d in harness.emitted if k == "agent.runtime.materialized"] == ["skills"]
    # a third turn with the same skills does not push again
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "three"})
    assert len([c for c in harness.state["calls"] if c[1] == "/materialize"]) == 1


def test_wake_ships_mcp_entries_and_a_definition_pins_its_servers(harness, ws, monkeypatch):
    """D7: the owner's enabled connections reach mcp.json (secret-free); a definition's mcp_servers pin the session."""
    import services.compute.agent_mcp_wake as w
    async def servers(record, owner_id, workspace_ref):
        assert workspace_ref == "acme"
        return {"notes": {"url": "https://n/mcp", "headers": {"Authorization": "Bearer ${CATALYST_MCP_TOKEN_AB12CD34}"}, "exposure": "hidden",
                          "toolExposure": {"echo_read": "direct"}, "enabled": True}}
    monkeypatch.setattr(w, "mcp_servers_for_pod", servers)
    d = _definition(harness, ws, mcp_servers=["notes"])
    sid = harness.client.post(f"/agents/{ws.id}/sessions", json={"agent": {"definition_id": str(d.id)}}).json()["id"]
    harness.state["materialized"] = False
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"})
    assert "turn.end" in r.text
    body = harness.state["materialized_bodies"][0]
    assert body["mcp"] == {"notes": {"url": "https://n/mcp", "headers": {"Authorization": "Bearer ${CATALYST_MCP_TOKEN_AB12CD34}"},
                                     "exposure": "hidden", "toolExposure": {"echo_read": "direct"}, "enabled": True}}
    spec = json.loads(next(c[2] for c in harness.state["calls"] if c[1] == "/sessions" and "definition_id" in c[2]))["agent"]
    assert spec["mcp"] == ["notes"] and spec["mcp_servers"] == ["notes"]
    ev = next(data for k, data in harness.emitted if k == "agent.runtime.materialized")
    assert ev["mcp"] == ["notes"]


def test_remember_event_persists_the_note_pushes_the_pod_and_notifies(harness, ws, monkeypatch):
    """D11: the gated remember tool → memory_files rows + MinIO bodies, pod /memory push, a notice to the client."""
    from services.compute import agent_memory_routes as mr
    store = _Blobs()
    monkeypatch.setattr(mr, "get_memory_store", lambda: store)
    harness.record.memory = {}
    sid = _sid(harness, ws)
    r = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "please remember this"})
    ev = _events(r.text)
    assert not any(k == "memory" for k, _ in ev)  # the raw event never reaches the client
    notice = next(d for k, d in ev if k == "notice")
    assert notice["message"].startswith("Remembered 'Perf' in topics/project-perf.md")
    paths = sorted(p for (_, _, p) in harness.record.memory)
    assert paths == ["MEMORY.md", "topics/project-perf.md"] and all(r.updated_by == "agent" for r in harness.record.memory.values())
    bodies = {k: v[0].decode() for k, v in store.objects.items()}
    assert any("- [Perf](topics/project-perf.md) — p95 is 1 s" in b for b in bodies.values())
    push = harness.state["memory_pushes"][-1]
    assert [f["path"] for f in push["memory"]] == ["MEMORY.md", "topics/project-perf.md"]
    # an invalid note is refused with the reason, never a crashed turn
    r2 = harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "remember badtype"})
    assert "turn.end" in r2.text and "memory not saved: type must be one of" in r2.text


def test_wake_ships_memory_files_to_the_pod(harness, ws, monkeypatch):
    from services.compute import agent_memory_routes as mr
    from models.agents import Principal, Scope
    store = _Blobs()
    monkeypatch.setattr(mr, "get_memory_store", lambda: store)
    harness.record.memory = {}
    scope = Scope(workspace_ref="acme", principal=Principal(user_id=harness.user.id))
    mr.write_memory_file(harness.record, store, scope, "MEMORY.md", "# Memory\n\n- [x](topics/user-x.md) — y\n", updated_by="user")
    sid = _sid(harness, ws)
    harness.state["materialized"] = False
    harness.client.post(f"/agents/{ws.id}/sessions/{sid}/turns", json={"message": "hi"}).read()
    body = harness.state["materialized_bodies"][-1]
    assert body["memory"] == [{"path": "MEMORY.md", "content": "# Memory\n\n- [x](topics/user-x.md) — y\n"}]
    ev = next(data for k, data in harness.emitted if k == "agent.runtime.materialized")
    assert ev["memory"] == ["MEMORY.md"]
