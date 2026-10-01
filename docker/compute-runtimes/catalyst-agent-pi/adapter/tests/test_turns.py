from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from foundry_agent_adapter.sessions import SessionManager
from foundry_agent_adapter.settings import AdapterSettings
from foundry_agent_adapter.turns import ApprovalNotFound, TurnRunner

FAKE = str(Path(__file__).with_name("fake_pi.py"))


@pytest.fixture
def settings(base_env):
    return AdapterSettings.from_env({**base_env, "FOUNDRY_PI_BIN": FAKE, "FOUNDRY_PI_MAX_PROCESSES": "4"})


@pytest.fixture
async def mgr(settings):
    m = SessionManager(settings)
    yield m
    await m.close_all()


async def _collect(gen):
    return [e async for e in gen]


async def test_turn_maps_pi_events_to_protocol(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create()
    events = await _collect(runner.run(s.id, "hello world"))
    kinds = [e.event for e in events]
    assert kinds[0] == "turn.started" and kinds[-1] == "turn.end"
    deltas = "".join(e.data["delta"] for e in events if e.event == "text.delta")
    assert deltas == f"echo from {s.id}: hello world"
    end = events[-1].data
    assert end["status"] == "completed" and end["usage"]["tokens_out"] > 0 and end["usage"]["tokens_in"] == 2
    assert all(e.data["session_id"] == s.id and e.data["turn_id"] for e in events)


async def test_tool_call_pauses_on_approval_and_resumes_after_allow(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create()
    seen = []
    approved = False
    async for e in runner.run(s.id, "tool please"):
        seen.append(e)
        if e.event == "approval.requested" and not approved:
            approved = True
            assert e.data["tool"] == "bash" and e.data["args"] == {"command": "touch x"}
            assert e.data["risk"]["destructive"] is True
            await runner.respond(s.id, {"type": "approval", "approval_id": e.data["approval_id"], "decision": "allow"})
    kinds = [e.event for e in seen]
    assert "approval.requested" in kinds and "approval.resolved" in kinds
    assert "tool.call" in kinds and "tool.result" in kinds
    assert kinds.index("approval.requested") < kinds.index("tool.call") < kinds.index("tool.result")
    res = next(e for e in seen if e.event == "tool.result")
    assert res.data["is_error"] is False
    assert "".join(e.data["delta"] for e in seen if e.event == "text.delta").startswith("tool done")


async def test_tool_call_denied_blocks_tool(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create()
    seen = []
    async for e in runner.run(s.id, "tool please"):
        seen.append(e)
        if e.event == "approval.requested":
            await runner.respond(s.id, {"type": "approval", "approval_id": e.data["approval_id"], "decision": "deny"})
    res = next(e for e in seen if e.event == "tool.result")
    assert res.data["is_error"] is True
    resolved = next(e for e in seen if e.event == "approval.resolved")
    assert resolved.data["decision"] == "deny"


async def test_unanswered_approval_expires_and_turn_ends_visibly(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create()
    seen = await _collect(runner.run(s.id, "tool please"))  # never respond; fake pi times out at 1s
    kinds = [e.event for e in seen]
    assert "approval.expired" in kinds and "tool.call" not in kinds  # the turn is stopped, not continued
    assert seen[-1].event == "turn.end" and seen[-1].data["status"] == "expired"
    # the session is usable afterwards
    again = await _collect(runner.run(s.id, "hello again"))
    assert again[-1].data["status"] == "completed"


async def test_respond_unknown_approval_raises(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create()
    with pytest.raises(ApprovalNotFound):
        await runner.respond(s.id, {"type": "approval", "approval_id": "nope", "decision": "allow"})


async def test_two_sessions_interleave_without_cross_talk(mgr):
    runner = TurnRunner(mgr)
    a, b = await mgr.create(), await mgr.create()
    ra, rb = await asyncio.gather(_collect(runner.run(a.id, "slow a")), _collect(runner.run(b.id, "slow b")))
    ta = "".join(e.data["delta"] for e in ra if e.event == "text.delta")
    tb = "".join(e.data["delta"] for e in rb if e.event == "text.delta")
    assert ta.startswith(f"slow reply from {a.id}") and tb.startswith(f"slow reply from {b.id}")
    assert all(e.data["session_id"] == a.id for e in ra) and all(e.data["session_id"] == b.id for e in rb)


async def test_process_crash_mid_turn_ends_turn_with_error(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create()
    seen = await _collect(runner.run(s.id, "crash"))
    assert seen[-1].event == "turn.end" and seen[-1].data["status"] == "error"
    assert "exit" in seen[-1].data["error"].lower()
    # the session is usable again (fresh process)
    again = await _collect(runner.run(s.id, "hello again"))
    assert again[-1].data["status"] == "completed"


async def test_steer_and_abort_responses(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create()
    await mgr.acquire(s.id); mgr.release(s.id)
    assert (await runner.respond(s.id, {"type": "steer", "message": "change course"}))["disposition"] == "queued"
    assert (await runner.respond(s.id, {"type": "abort"}))["ok"] is True
    with pytest.raises(ValueError):
        await runner.respond(s.id, {"type": "dance"})


async def test_sse_encoding():
    from foundry_agent_adapter.protocol import ProtocolEvent, to_sse
    ev = ProtocolEvent(event="text.delta", data={"delta": "hi", "session_id": "s", "turn_id": "t"})
    out = to_sse(ev)
    assert out.startswith("event: text.delta\n") and "data: " in out and out.endswith("\n\n")
    assert json.loads(out.split("data: ", 1)[1].strip()) == ev.data


async def test_extension_command_ui_request_does_not_deadlock(mgr):
    """A real extension command only responds to `prompt` after its handler
    finishes — and the handler may be waiting on our UI reply."""
    runner = TurnRunner(mgr)
    s = await mgr.create()
    seen = []
    async for e in runner.run(s.id, "/ui-command"):
        seen.append(e)
        if e.event == "approval.requested":
            await runner.respond(s.id, {"type": "approval", "approval_id": e.data["approval_id"], "decision": "allow"})
    kinds = [e.event for e in seen]
    assert kinds[0] == "turn.started" and "approval.requested" in kinds and kinds[-1] == "turn.end"
    assert seen[-1].data["status"] == "completed" and seen[-1].data.get("handled") is True


async def test_handled_command_without_ui_ends_immediately(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create()
    seen = await _collect(runner.run(s.id, "/plain-command"))
    assert [e.event for e in seen] == ["turn.started", "turn.end"] and seen[-1].data.get("handled") is True


async def test_unanswered_extension_command_approval_expires(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create()
    kinds = [e.event for e in await _collect(runner.run(s.id, "/ui-command"))]
    assert kinds == ["turn.started", "approval.requested", "approval.expired", "turn.end"]


async def test_abandoned_turn_aborts_pi_and_frees_session(mgr):
    """A consumer that stops early (client disconnect) must not leave Pi
    streaming, dialogs open, or the session busy."""
    runner = TurnRunner(mgr)
    s = await mgr.create()
    gen = runner.run(s.id, "tool please")
    async for e in gen:
        if e.event == "approval.requested":
            break
    await gen.aclose()
    session = mgr.get(s.id)
    assert session.busy is False and runner.pending_for(s.id) == []
    assert session.process is not None and session.process.alive
    assert (await session.process.command("get_state"))["isStreaming"] is False
    again = await _collect(runner.run(s.id, "hello again"))
    assert again[-1].data["status"] == "completed"
    assert "".join(e.data["delta"] for e in again if e.event == "text.delta").endswith("hello again")


async def test_resolved_approvals_are_pruned(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create()
    async for e in runner.run(s.id, "tool please"):
        if e.event == "approval.requested":
            await runner.respond(s.id, {"type": "approval", "approval_id": e.data["approval_id"], "decision": "allow"})
    assert runner._approvals == {}


async def test_unsupported_dialog_is_cancelled_not_left_hanging(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create()
    seen = await _collect(runner.run(s.id, "dialog please"))
    assert seen[-1].event == "turn.end" and seen[-1].data["status"] == "completed"
    assert "".join(e.data["delta"] for e in seen if e.event == "text.delta").startswith("dialog cancelled")


async def test_model_is_re_read_per_turn_via_set_model(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create(session_id="model-1", agent={"model": "catalyst/code"})
    first = "".join(e.data["delta"] for e in await _collect(runner.run(s.id, "which model")) if e.event == "text.delta")
    assert first == "model=catalyst/code"
    # the control plane re-sends the spec with a new model: the LIVE process switches, no restart
    proc_before = mgr.get(s.id).process
    await mgr.create(session_id="model-1", agent={"model": "catalyst/fast"})
    second = "".join(e.data["delta"] for e in await _collect(runner.run(s.id, "which model")) if e.event == "text.delta")
    assert second == "model=catalyst/fast" and mgr.get(s.id).process is proc_before
    # an unknown alias is logged and the turn continues on the current model
    await mgr.create(session_id="model-1", agent={"model": "bogus/model"})
    third = "".join(e.data["delta"] for e in await _collect(runner.run(s.id, "which model")) if e.event == "text.delta")
    assert third == "model=catalyst/fast"


async def test_remember_extends_policy_and_expiry_ends_turn_visibly(mgr):
    import json
    runner = TurnRunner(mgr)
    s = await mgr.create(agent={"policy": {"v": 1, "mode": "ask-on-write", "rules": []}})
    seen = []
    async for e in runner.run(s.id, "tool please"):
        seen.append(e)
        if e.event == "approval.requested":
            await runner.respond(s.id, {"type": "approval", "approval_id": e.data["approval_id"], "decision": "allow", "remember": {"scope": "user"}})
    rules = json.loads(mgr.policy_path(s.id).read_text())["rules"]
    assert rules == [{"scope": "user", "effect": "allow", "tool_glob": "bash", "arg_pattern": None}]
    assert seen[-1].data["status"] == "completed"
    # unanswered approval: fake pi denies at its timeout → turn ends with status expired
    s2 = await mgr.create()
    seen2 = await _collect(runner.run(s2.id, "tool please"))
    kinds = [e.event for e in seen2]
    assert "approval.expired" in kinds and seen2[-1].event == "turn.end" and seen2[-1].data["status"] == "expired"
    assert "expired" in next(e for e in seen2 if e.event == "approval.expired").data["message"]


async def test_headless_session_denies_approvals_immediately(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create(headless=True)
    seen = await _collect(runner.run(s.id, "tool please"))
    kinds = [e.event for e in seen]
    assert "approval.requested" not in kinds and "approval.resolved" in kinds
    resolved = next(e for e in seen if e.event == "approval.resolved")
    assert resolved.data["decision"] == "deny" and "headless" in resolved.data["reason"]
    assert next(e for e in seen if e.event == "tool.result").data["is_error"] is True
    assert seen[-1].data["status"] == "completed" and runner.pending_for(s.id) == []


async def test_create_artifact_result_becomes_an_artifact_event_and_is_not_duplicated_in_tool_result(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create()
    events = await _collect(runner.run(s.id, "artifact please"))
    kinds = [e.event for e in events]
    assert kinds.index("tool.call") < kinds.index("tool.result") < kinds.index("artifact") < kinds.index("turn.end")
    art = next(e for e in events if e.event == "artifact")
    assert art.data["tool_call_id"] == "call_art_" + s.id[:4]
    assert art.data["kind"] == "html" and art.data["title"] == "Chart" and art.data["bytes"] == 40  # recomputed, not the tool's 41
    assert art.data["content"].startswith("<html>") and art.data["language"] is None
    res = next(e for e in events if e.event == "tool.result")
    assert "content" not in json.dumps(res.data["result"]["details"])  # the body travels once, in the artifact event
    assert res.data["result"]["details"]["artifact"] == {"kind": "html", "title": "Chart", "bytes": 40}
    call = next(e for e in events if e.event == "tool.call")
    assert "content" not in call.data["args"] and call.data["args"]["title"] == "Chart"  # args summarized too


def test_lift_artifact_validates_and_recomputes_size():
    from foundry_agent_adapter.turns import ARTIFACT_MAX_BYTES, _lift_artifact
    ok = {"content": [], "details": {"artifact": {"kind": "svg", "title": " Logo ", "content": "<svg/>", "bytes": "nope", "language": 7}}}
    slim, art = _lift_artifact("create_artifact", ok)
    assert art == {"kind": "svg", "title": "Logo", "bytes": 6, "language": None, "content": "<svg/>"}
    assert slim["details"]["artifact"] == {"kind": "svg", "title": "Logo", "bytes": 6}
    for bad in ({"kind": "exe", "title": "x", "content": "y"}, {"kind": "html", "title": "", "content": "y"},
                {"kind": "html", "title": "x", "content": ""}, {"kind": "html", "title": "x" * 201, "content": "y"},
                {"kind": "html", "title": "x", "content": "z" * (ARTIFACT_MAX_BYTES + 1)}):
        slim, art = _lift_artifact("create_artifact", {"content": [], "details": {"artifact": bad}})
        assert art is None and slim["details"]["artifact"]["invalid"] is True
        assert bad["content"][:5] not in json.dumps(slim["details"]) if bad["content"] else True  # the body never leaks through the result
    assert _lift_artifact("bash", {"details": {"artifact": {"kind": "html", "title": "x", "content": "y"}}}) == ({"details": {"artifact": {"kind": "html", "title": "x", "content": "y"}}}, None)


async def test_remember_result_becomes_a_memory_event(mgr):
    runner = TurnRunner(mgr)
    s = await mgr.create()
    events = await _collect(runner.run(s.id, "remember this"))
    kinds = [e.event for e in events]
    assert kinds.index("tool.result") < kinds.index("memory") < kinds.index("turn.end")
    m = next(e for e in events if e.event == "memory")
    assert m.data == {**{k: m.data[k] for k in ("session_id", "turn_id")}, "tool_call_id": "call_mem_" + s.id[:4], "type": "project", "title": "Perf", "body": "p95 is 1 s"}


def test_lift_memory_validates():
    from foundry_agent_adapter.turns import _lift_memory
    ok = {"details": {"memory": {"type": "user", "title": " T ", "body": " b "}}}
    assert _lift_memory("remember", ok) == {"type": "user", "title": "T", "body": "b"}
    assert _lift_memory("bash", ok) is None
    assert _lift_memory("remember", {"details": {"memory": {"type": "nope", "title": "T", "body": "b"}}}) is None
    assert _lift_memory("remember", {"details": {"memory": {"type": "user", "title": "", "body": "b"}}}) is None


async def test_policy_denied_tool_results_become_explicit_deny_events(mgr):
    """D12: a call the policy extension blocked (no dialog) is still an approval.resolved deny on the wire."""
    runner = TurnRunner(mgr)
    s = await mgr.create(headless=True)
    events = await _collect(runner.run(s.id, "policy-deny please"))
    kinds = [e.event for e in events]
    assert kinds.index("tool.result") < kinds.index("approval.resolved") < kinds.index("turn.end")
    d = next(e for e in events if e.event == "approval.resolved")
    assert d.data["decision"] == "deny" and d.data["tool"] == "write" and d.data["source"] == "policy" and "headless" in d.data["reason"]


def test_policy_denial_parser():
    from foundry_agent_adapter.turns import _policy_denial
    r = {"content": [{"type": "text", "text": "bash denied: denied by platform policy (bash)"}]}
    assert _policy_denial("bash", r, True) == "denied by platform policy (bash)"
    assert _policy_denial("bash", {"content": [{"type": "text", "text": "bash was not approved (tool is not read-only)"}]}, True) == "tool is not read-only"
    assert _policy_denial("read", r, True) is None  # another tool's text never counts
    assert _policy_denial("bash", r, False) is None  # only error results
    assert _policy_denial("bash", {"content": [{"type": "text", "text": "command failed: denied"}]}, True) is None
