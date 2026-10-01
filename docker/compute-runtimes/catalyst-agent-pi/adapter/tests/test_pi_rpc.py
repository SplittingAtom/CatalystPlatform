from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from foundry_agent_adapter.pi_rpc import PiProcess, PiProcessError, PiRpcError

FAKE = str(Path(__file__).with_name("fake_pi.py"))


@pytest.fixture
async def proc(tmp_path):
    p = PiProcess(FAKE, ["--session-id", "s1"], cwd=tmp_path, env={"PATH": "/usr/bin:/bin"})
    await p.start()
    yield p
    await p.close()


async def test_command_response_correlation(proc):
    state = await proc.command("get_state")
    assert state["sessionId"] == "s1"
    stats = await proc.command("get_session_stats")
    assert stats["sessionId"] == "s1"


async def test_failed_command_raises_rpc_error(proc):
    with pytest.raises(PiRpcError, match="unknown command"):
        await proc.command("bogus")


async def test_events_stream_to_subscriber(proc):
    events = []
    async with proc.subscribe() as queue:
        resp = await proc.command("prompt", message="hello there")
        assert resp["disposition"] == "started"
        while True:
            ev = await asyncio.wait_for(queue.get(), 5)
            events.append(ev)
            if ev["type"] == "agent_settled":
                break
    types = [e["type"] for e in events]
    assert "message_update" in types and types[-1] == "agent_settled"


async def test_ui_requests_are_routed_to_handler(proc):
    seen = []

    async def on_ui(req):
        seen.append(req)
        await proc.respond_ui(req["id"], confirmed=True)

    proc.set_ui_handler(on_ui)
    async with proc.subscribe() as queue:
        await proc.command("prompt", message="tool please")
        texts = []
        while True:
            ev = await asyncio.wait_for(queue.get(), 5)
            if ev["type"] == "message_update":
                texts.append(ev["assistantMessageEvent"]["delta"])
            if ev["type"] == "agent_settled":
                break
    assert seen and seen[0]["method"] == "confirm" and seen[0]["title"] == "catalyst.approval"
    assert "".join(texts).startswith("tool done")


async def test_start_failure_raises(tmp_path):
    p = PiProcess(FAKE, [], cwd=tmp_path, env={"PATH": "/usr/bin:/bin", "FAKE_PI_FAIL_START": "1"})
    with pytest.raises(PiProcessError):
        await p.start()
        await p.command("get_state", timeout_s=2)


async def test_missing_binary_raises(tmp_path):
    p = PiProcess(str(tmp_path / "nope"), [], cwd=tmp_path, env={})
    with pytest.raises(PiProcessError):
        await p.start()


async def test_process_exit_mid_turn_fails_pending_and_subscribers(proc):
    async with proc.subscribe() as queue:
        await proc.command("prompt", message="crash")
        got_exit = False
        while True:
            ev = await asyncio.wait_for(queue.get(), 5)
            if ev["type"] == "process_exit":
                got_exit = True
                break
    assert got_exit and not proc.alive
    with pytest.raises(PiProcessError):
        await proc.command("get_state")


async def test_close_is_idempotent(proc):
    await proc.close()
    await proc.close()
    assert not proc.alive
