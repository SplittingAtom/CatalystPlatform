"""Turn execution: Pi session events → Foundry Agent Protocol events (D3).

Mapping: ``agent_start``/first event → ``turn.started``; ``message_update``
text/thinking deltas → ``text.delta``/``thinking.delta``; ``tool_execution_start``
→ ``tool.call``; ``tool_execution_end`` → ``tool.result``; extension
``confirm`` requests titled ``catalyst.approval`` → ``approval.requested`` (held
until ``respond()`` or Pi's own timeout → ``approval.expired``); ``agent_settled``
→ ``turn.end`` with the usage delta from ``get_session_stats``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Optional

from .pi_rpc import PiProcess, PiProcessError, PiRpcError
from .protocol import ProtocolEvent
from .sessions import SessionManager

logger = logging.getLogger(__name__)

APPROVAL_TITLE = "catalyst.approval"


class ApprovalNotFound(KeyError):
    pass


@dataclass
class _PendingApproval:
    request_id: str
    session_id: str
    tool: str
    args: Any
    risk: dict[str, Any]
    timeout_ms: int
    created: float = field(default_factory=time.time)
    decision: Optional[str] = None


def _tokens(stats: dict[str, Any]) -> tuple[int, int]:
    t = stats.get("tokens") or {}
    return int(t.get("input") or 0), int(t.get("output") or 0)


class TurnRunner:
    def __init__(self, sessions: SessionManager) -> None:
        self._sessions = sessions
        self._approvals: dict[str, _PendingApproval] = {}
        self._ui_queues: dict[str, asyncio.Queue] = {}

    # ---- approvals ----------------------------------------------------------
    def pending_for(self, session_id: str) -> list[_PendingApproval]:
        return [a for a in self._approvals.values() if a.session_id == session_id and a.decision is None]

    async def respond(self, session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Client responses: approval decisions, steer, abort."""
        kind = str(body.get("type") or "")
        session = self._sessions.get(session_id)
        if kind == "approval":
            approval = self._approvals.get(str(body.get("approval_id")))
            if approval is None or approval.session_id != session_id or approval.decision is not None:
                raise ApprovalNotFound(str(body.get("approval_id")))
            decision = "allow" if body.get("decision") == "allow" else "deny"
            if session.process is None or not session.process.alive:
                raise PiProcessError("session process is not running")
            approval.decision = decision
            await session.process.respond_ui(approval.request_id, confirmed=(decision == "allow"))
            queue = self._ui_queues.get(session_id)
            if queue is not None:
                await queue.put({"type": "_approval_resolved", "id": approval.request_id,
                                 "tool": approval.tool, "decision": decision})
            return {"approval_id": approval.request_id, "decision": decision}
        if kind == "steer":
            message = str(body.get("message") or "").strip()
            if not message:
                raise ValueError("steer requires a message")
            if session.process is None or not session.process.alive:
                raise PiProcessError("session process is not running")
            data = await session.process.command("steer", message=message)
            return {"disposition": data.get("disposition", "queued")}
        if kind == "abort":
            if session.process is None or not session.process.alive:
                return {"ok": True, "note": "no active process"}
            await session.process.command("abort")
            return {"ok": True}
        raise ValueError(f"unknown response type: {kind!r}")

    # ---- turn -----------------------------------------------------------------
    async def run(self, session_id: str, message: str, *, timeout_s: Optional[float] = None) -> AsyncIterator[ProtocolEvent]:
        turn_id = uuid.uuid4().hex
        base = {"session_id": session_id, "turn_id": turn_id}
        process = await self._sessions.acquire(session_id)
        completed = False
        ui_events: asyncio.Queue = asyncio.Queue()

        async def on_ui(req: dict[str, Any]) -> None:
            await ui_events.put(req)

        process.set_ui_handler(on_ui)
        self._ui_queues[session_id] = ui_events
        started = time.time()
        try:
            try:
                before = _tokens(await process.command("get_session_stats"))
            except (PiRpcError, PiProcessError):
                before = (0, 0)
            yield ProtocolEvent("turn.started", {**base, "message": message})
            async with process.subscribe() as queue:
                # The prompt response can arrive AFTER an extension UI request
                # (extension commands run to completion before responding), so
                # it is awaited inside the same loop that services UI requests.
                prompt_task = asyncio.create_task(process.command("prompt", message=message))
                deadline = started + (timeout_s or self._sessions._settings.turn_timeout_seconds)
                async for ev in self._stream(process, queue, ui_events, base, deadline, before, prompt_task):
                    if ev.event == "turn.end":
                        completed = ev.data.get("status") == "completed"
                    yield ev
        except PiProcessError as e:
            yield ProtocolEvent("turn.end", {**base, "status": "error", "error": str(e), "usage": {"tokens_in": 0, "tokens_out": 0}})
        finally:
            process.set_ui_handler(None)
            self._ui_queues.pop(session_id, None)
            for a in self.pending_for(session_id):
                a.decision = a.decision or "expired"
            self._sessions.release(session_id, turn_completed=completed)
            if not process.alive:
                logger.warning("session %s process died during turn %s", session_id, turn_id)

    async def _stream(self, process: PiProcess, queue: asyncio.Queue, ui_events: asyncio.Queue,
                      base: dict[str, Any], deadline: float, before: tuple[int, int],
                      prompt_task: "asyncio.Task") -> AsyncIterator[ProtocolEvent]:
        pending_here: dict[str, _PendingApproval] = {}
        no_usage = {"tokens_in": 0, "tokens_out": 0}
        get_ev: Optional[asyncio.Task] = None
        get_ui: Optional[asyncio.Task] = None
        try:
            while True:
                remaining = deadline - time.time()
                if remaining <= 0:
                    await _safe_abort(process)
                    yield ProtocolEvent("turn.end", {**base, "status": "timeout", "error": "turn exceeded its time budget", "usage": no_usage})
                    return
                get_ev = get_ev or asyncio.create_task(queue.get())
                get_ui = get_ui or asyncio.create_task(ui_events.get())
                waiting = {get_ev, get_ui} | ({prompt_task} if not prompt_task.done() else set())
                done, _ = await asyncio.wait(waiting, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
                if prompt_task in done:
                    try:
                        resp = prompt_task.result()
                    except (PiRpcError, PiProcessError) as e:
                        yield ProtocolEvent("turn.end", {**base, "status": "error", "error": f"prompt rejected: {e}", "usage": no_usage})
                        return
                    if resp.get("disposition") == "handled":
                        for a in pending_here.values():
                            if a.decision is None:
                                a.decision = "expired"
                                yield ProtocolEvent("approval.expired", {**base, "approval_id": a.request_id, "tool": a.tool})
                        yield ProtocolEvent("turn.end", {**base, "status": "completed", "usage": no_usage, "handled": True})
                        return
                if get_ui in done:
                    req = get_ui.result()
                    get_ui = None
                    ev = self._on_ui_request(req, base, pending_here)
                    if ev is not None:
                        yield ev
                if get_ev not in done:
                    continue
                rec = get_ev.result()
                get_ev = None
                kind = rec.get("type")
                if kind == "process_exit":
                    yield ProtocolEvent("turn.end", {**base, "status": "error", "error": f"pi process exited (exit {rec.get('exit_code')})", "usage": no_usage})
                    return
                if kind == "message_update":
                    inner = rec.get("assistantMessageEvent") or {}
                    if inner.get("type") == "text_delta":
                        yield ProtocolEvent("text.delta", {**base, "delta": inner.get("delta", "")})
                    elif inner.get("type") == "thinking_delta":
                        yield ProtocolEvent("thinking.delta", {**base, "delta": inner.get("delta", "")})
                elif kind == "tool_execution_start":
                    for a in pending_here.values():
                        if a.decision is None:
                            a.decision = "expired"
                            yield ProtocolEvent("approval.expired", {**base, "approval_id": a.request_id, "tool": a.tool})
                    yield ProtocolEvent("tool.call", {**base, "tool_call_id": rec.get("toolCallId"), "tool": rec.get("toolName"), "args": rec.get("args")})
                elif kind == "tool_execution_end":
                    yield ProtocolEvent("tool.result", {**base, "tool_call_id": rec.get("toolCallId"), "tool": rec.get("toolName"), "result": rec.get("result"), "is_error": bool(rec.get("isError"))})
                elif kind == "agent_settled":
                    for a in pending_here.values():
                        if a.decision is None:
                            a.decision = "expired"
                            yield ProtocolEvent("approval.expired", {**base, "approval_id": a.request_id, "tool": a.tool})
                    try:
                        after = _tokens(await process.command("get_session_stats"))
                    except (PiRpcError, PiProcessError):
                        after = before
                    usage = {"tokens_in": max(0, after[0] - before[0]), "tokens_out": max(0, after[1] - before[1])}
                    yield ProtocolEvent("turn.end", {**base, "status": "completed", "usage": usage})
                    return
        finally:
            for t in (get_ev, get_ui):
                if t is not None and not t.done():
                    t.cancel()
            if not prompt_task.done():
                prompt_task.cancel()
    def _on_ui_request(self, req: dict[str, Any], base: dict[str, Any], pending_here: dict[str, _PendingApproval]) -> Optional[ProtocolEvent]:
        if req.get("type") == "_approval_resolved":
            return ProtocolEvent("approval.resolved", {**base, "approval_id": req.get("id"), "tool": req.get("tool"), "decision": req.get("decision")})
        if req.get("method") != "confirm" or req.get("title") != APPROVAL_TITLE:
            logger.info("unhandled extension UI request %s (%s)", req.get("method"), req.get("title"))
            return None
        try:
            envelope = json.loads(req.get("message") or "{}")
        except json.JSONDecodeError:
            envelope = {}
        approval = _PendingApproval(
            request_id=str(req.get("id")), session_id=base["session_id"], tool=str(envelope.get("tool") or "?"),
            args=envelope.get("args"), risk=dict(envelope.get("risk") or {}),
            timeout_ms=int(req.get("timeout") or envelope.get("timeoutMs") or 0),
        )
        self._approvals[approval.request_id] = approval
        pending_here[approval.request_id] = approval
        return ProtocolEvent("approval.requested", {
            **base, "approval_id": approval.request_id, "tool": approval.tool, "args": approval.args,
            "risk": approval.risk, "tool_call_id": envelope.get("toolCallId"), "timeout_ms": approval.timeout_ms,
        })


async def _safe_abort(process: PiProcess) -> None:
    try:
        await process.command("abort", timeout_s=10)
    except (PiRpcError, PiProcessError) as e:
        logger.warning("abort after turn timeout failed: %s", e)
