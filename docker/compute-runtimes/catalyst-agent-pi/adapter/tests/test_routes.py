from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from foundry_agent_adapter.main import create_app

FAKE = str(Path(__file__).with_name("fake_pi.py"))


@pytest.fixture
def client(base_env):
    env = {**base_env, "FOUNDRY_PI_BIN": FAKE, "FOUNDRY_PI_MAX_PROCESSES": "4"}
    with TestClient(create_app(env)) as c:
        yield c


def _sse_events(text):
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(l.split(": ", 1) for l in block.splitlines() if ": " in l)
        out.append((lines["event"], json.loads(lines["data"])))
    return out


def test_create_and_get_session(client):
    r = client.post("/sessions", json={})
    assert r.status_code == 201
    sid = r.json()["id"]
    g = client.get(f"/sessions/{sid}")
    assert g.status_code == 200 and g.json()["id"] == sid and g.json()["messages"] == []


def test_get_unknown_session_404(client):
    assert client.get("/sessions/nope").status_code == 404


def test_turn_streams_sse(client):
    sid = client.post("/sessions", json={}).json()["id"]
    with client.stream("POST", f"/sessions/{sid}/turns", json={"message": "hello"}) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        body = "".join(r.iter_text())
    events = _sse_events(body)
    assert events[0][0] == "turn.started" and events[-1][0] == "turn.end"
    assert "".join(d["delta"] for k, d in events if k == "text.delta") == f"echo from {sid}: hello"
    # history is readable afterwards
    assert len(client.get(f"/sessions/{sid}").json()["messages"]) == 2


def test_turn_requires_message(client):
    sid = client.post("/sessions", json={}).json()["id"]
    assert client.post(f"/sessions/{sid}/turns", json={}).status_code == 422


async def test_busy_session_returns_409_and_approval_round_trip(base_env):
    """Neither Starlette's TestClient nor httpx's ASGITransport stream bodies
    incrementally, so the parked turn is driven through the runner while the
    HTTP routes are exercised against it."""
    import httpx
    env = {**base_env, "FOUNDRY_PI_BIN": FAKE, "FOUNDRY_PI_MAX_PROCESSES": "4"}
    app = create_app(env)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            sid = (await c.post("/sessions", json={})).json()["id"]
            # a session with a turn in flight rejects a second turn
            await app.state.sessions.acquire(sid)
            assert (await c.post(f"/sessions/{sid}/turns", json={"message": "again"})).status_code == 409
            app.state.sessions.release(sid)
            # approval round-trip over POST /responses while the turn is parked
            kinds = []
            async for ev in app.state.runner.run(sid, "tool please"):
                kinds.append(ev.event)
                if ev.event == "approval.requested":
                    approval_id = ev.data["approval_id"]
                    ok = await c.post(f"/sessions/{sid}/responses",
                                      json={"type": "approval", "approval_id": approval_id, "decision": "allow"})
                    assert ok.status_code == 200 and ok.json()["decision"] == "allow"
            assert "approval.resolved" in kinds and "tool.result" in kinds and kinds[-1] == "turn.end"
            again = await c.post(f"/sessions/{sid}/responses",
                                 json={"type": "approval", "approval_id": approval_id, "decision": "deny"})
            assert again.status_code == 404
            # steer/abort/unknown through the route
            await app.state.sessions.acquire(sid); app.state.sessions.release(sid)
            assert (await c.post(f"/sessions/{sid}/responses", json={"type": "steer", "message": "go"})).status_code == 200
            assert (await c.post(f"/sessions/{sid}/responses", json={"type": "abort"})).status_code == 200
            assert (await c.post(f"/sessions/{sid}/responses", json={"type": "nope"})).status_code == 422
            assert (await c.post("/sessions/missing/responses", json={"type": "abort"})).status_code == 404


def test_responses_unknown_approval_404(client):
    sid = client.post("/sessions", json={}).json()["id"]
    r = client.post(f"/sessions/{sid}/responses", json={"type": "approval", "approval_id": "x", "decision": "allow"})
    assert r.status_code == 404


def test_fork_creates_child_session(client):
    sid = client.post("/sessions", json={}).json()["id"]
    # a parent without any turn has no session file: the child starts plain
    plain = client.post(f"/sessions/{sid}/fork", json={})
    assert plain.status_code == 201 and plain.json()["parent_id"] is None
    client.post(f"/sessions/{sid}/turns", json={"message": "hello"}).read()
    r = client.post(f"/sessions/{sid}/fork", json={})
    assert r.status_code == 201 and r.json()["parent_id"] == sid
    assert client.post("/sessions/nope/fork", json={}).status_code == 404


def test_chat_and_invoke_share_the_driver(client):
    c = client.post("/chat", json={"messages": [{"role": "user", "content": "hi there"}]})
    assert c.status_code == 200
    body = c.json()
    assert body["message"]["role"] == "assistant" and "hi there" in body["message"]["content"]
    assert body["tokens_in"] == 2 and body["tokens_out"] > 0 and body["run_id"]
    i = client.post("/invoke", json={"input": "tool please"})
    assert i.status_code == 200
    # headless: approvals auto-denied → tool blocked, run still completes
    assert "blocked" in i.json()["output"]
    runs = client.get("/runs").json()
    assert len(runs) == 2 and runs[0]["status"] == "completed"
    assert client.get(f"/runs/{runs[0]['id']}").json()["id"] == runs[0]["id"]
    assert client.get("/runs/nope").status_code == 404


def test_chat_requires_user_message(client):
    assert client.post("/chat", json={"messages": []}).status_code == 422


def test_create_session_with_client_id_is_idempotent(client):
    r1 = client.post("/sessions", json={"id": "sess-abc.1"})
    assert r1.status_code == 201 and r1.json()["id"] == "sess-abc.1"
    r2 = client.post("/sessions", json={"id": "sess-abc.1"})
    assert r2.status_code == 200 and r2.json()["id"] == "sess-abc.1"
    assert client.post("/sessions", json={"id": "Bad Id!"}).status_code == 422
    assert client.post("/sessions", json={"id": "-leading"}).status_code == 422
    # a turn on the client id drives pi with --session-id <id> (resumable from the PV)
    events = _sse_events(client.post("/sessions/sess-abc.1/turns", json={"message": "hello"}).text)
    assert "".join(d["delta"] for k, d in events if k == "text.delta") == "echo from sess-abc.1: hello"


def test_create_session_rebuilds_file_from_history_once(client, base_env):
    from foundry_agent_adapter.history import find_session_file
    sd = Path(base_env["PI_CODING_AGENT_SESSION_DIR"])
    hist = [{"role": "user", "content": "remember pelican"}, {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}]
    r1 = client.post("/sessions", json={"id": "rebuild-1", "history": hist})
    assert r1.status_code == 201 and r1.json()["session_file"] == "rebuilt"
    assert find_session_file(sd, "rebuild-1") is not None
    # second call: file present → not rewritten
    r2 = client.post("/sessions", json={"id": "rebuild-1", "history": [{"role": "user", "content": "other"}]})
    assert r2.status_code == 200 and r2.json()["session_file"] == "present"
    assert "pelican" in find_session_file(sd, "rebuild-1").read_text()
    assert client.post("/sessions", json={"id": "rebuild-2", "history": [{"role": "nope", "content": "x"}]}).status_code == 422
    assert client.post("/sessions", json={"id": "rebuild-3"}).json()["session_file"] == "absent"


def test_materialize_route_writes_pv_state_and_flags_sessions(client, base_env):
    workspace = Path(base_env["FOUNDRY_WORKSPACE_DIR"])
    before = client.post("/sessions", json={})
    assert before.status_code == 201 and before.json()["materialized"] is False
    assert client.get("/healthz").json()["materialized"] is False
    r = client.post("/materialize", json={"agents": [{"slug": "lake-analyst", "content": "---\nname: x\n---\nhi\n"}],
                                          "settings": {"default_model": "catalyst/code"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["agents"] == {"written": ["lake-analyst"], "unchanged": [], "removed": []}
    assert body["settings"] == "written" and "OPENAI_API_KEY" in body["env"] and "sk-" not in r.text
    assert (workspace / ".pi" / "agents" / "lake-analyst.md").read_text().endswith("hi\n")
    assert client.get("/healthz").json()["materialized"] is True
    assert client.post("/sessions", json={}).json()["materialized"] is True
    again = client.post("/materialize", json={"agents": [{"slug": "lake-analyst", "content": "---\nname: x\n---\nhi\n"}],
                                              "settings": {"default_model": "catalyst/code"}}).json()
    assert again["agents"]["unchanged"] == ["lake-analyst"] and again["settings"] == "unchanged"
    assert client.post("/materialize", json={"agents": [{"slug": "../etc", "content": "x"}], "settings": {}}).status_code == 422


def test_memory_route_rewrites_the_memory_tree(client, base_env):
    r = client.post("/memory", json={"memory": [{"path": "MEMORY.md", "content": "# m\n- a\n"}, {"path": "topics/user-a.md", "content": "a"}]})
    assert r.status_code == 200 and r.json()["memory"]["written"] == ["MEMORY.md", "topics/user-a.md"]
    from pathlib import Path
    assert (Path(base_env["FOUNDRY_WORKSPACE_DIR"]) / ".pi/memory/MEMORY.md").read_text() == "# m\n- a\n"
    assert client.post("/memory", json={"memory": [{"path": "../x", "content": "x"}]}).status_code == 422
    assert client.post("/memory", json={}).status_code == 422


def test_invoke_takes_an_agent_spec_and_reports_headless_denials(client):
    """D12: one-shot runs realize the definition and surface every auto-denied tool call."""
    r = client.post("/invoke", json={"input": "tool please", "agent": {"system_prompt": "Be terse.", "model": "catalyst/fast",
                                                                       "policy": {"v": 1, "mode": "auto", "rules": [], "headless": True}}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["denials"] == ["bash"] and body["status"] == "completed_denied" and "blocked" in body["output"]
    plain = client.post("/invoke", json={"input": "hi there"}).json()
    assert plain["denials"] == [] and plain["status"] == "completed"


def test_invoke_reports_policy_denials_that_never_reached_a_dialog(client):
    r = client.post("/invoke", json={"input": "policy-deny please", "agent": {"policy": {"v": 1, "mode": "auto", "rules": [], "headless": True}}})
    assert r.status_code == 200 and r.json()["denials"] == ["write"] and r.json()["status"] == "completed_denied"


def test_skills_authored_routes_expose_pod_written_skills(client, base_env):
    root = Path(base_env["FOUNDRY_WORKSPACE_DIR"]) / ".pi" / "skills" / "profile-table"
    root.mkdir(parents=True)
    (root / "SKILL.md").write_text("---\nname: Profile\ndescription: d\n---\nbody\n")
    listing = client.get("/skills/authored").json()["skills"]
    assert [e["slug"] for e in listing] == ["profile-table"] and listing[0]["managed"] is False and len(listing[0]["digest"]) == 64
    one = client.get("/skills/authored/profile-table").json()
    assert one["files"] == {"SKILL.md": "---\nname: Profile\ndescription: d\n---\nbody\n"} and one["digest"] == listing[0]["digest"]
    assert client.get("/skills/authored/nope").status_code == 404
    assert client.get("/skills/authored/..").status_code in (404, 422)

