"""Turn execution: Pi session events → Foundry Agent Protocol events (D3).

Mapping: ``turn.started`` → ``message_update`` text/thinking deltas →
``text.delta``/``thinking.delta``; ``tool_execution_start|end`` →
``tool.call``/``tool.result``; extension ``confirm`` requests titled
``catalyst.approval`` → ``approval.requested`` (held until ``respond()`` or
Pi's own timeout → ``approval.expired``); ``agent_settled`` → ``turn.end``
with the usage delta from ``get_session_stats``.

An abandoned turn (client gone) is aborted in Pi and its open dialogs are
cancelled, so the next turn on the session starts from an idle process.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Optional

from .pi_rpc import PiProcess, PiProcessError, PiRpcError
from .protocol import ProtocolEvent
from .sessions import SessionManager

logger = logging.getLogger(__name__)

APPROVAL_TITLE = "catalyst.approval"
MODEL_PROVIDER = "catalyst"
DIALOG_METHODS = ("confirm", "select", "input", "editor")
NO_USAGE = {"tokens_in": 0, "tokens_out": 0}
ABORT_TIMEOUT_S = 30.0


ARTIFACT_TOOL = "create_artifact"
MEMORY_TOOL = "remember"
MEMORY_TYPES = ("project", "feedback", "user", "reference")
MEMORY_MAX_TITLE = 120
MEMORY_MAX_BODY = 20_000
ARTIFACT_KINDS = ("html", "svg", "code", "markdown")
ARTIFACT_MAX_BYTES = 2_000_000
ARTIFACT_MAX_TITLE = 200


def _summarize_artifact_args(tool: Any, args: Any) -> Any:
    """The artifact body travels once (in the ``artifact`` event), never in tool.call args."""
    if tool != ARTIFACT_TOOL or not isinstance(args, dict):
        return args
    return {k: v for k, v in args.items() if k != "content"}


_POLICY_DENIAL_RE = re.compile(r"^(?P<tool>[A-Za-z0-9_.:-]+) (?:denied: (?P<reason>.+)|was not approved \((?P<reason2>.+)\))$", re.S)


def _policy_denial(tool: Any, result: Any, is_error: bool) -> Optional[str]:
    """The approval extension blocks a call by returning an error result whose text is
    ``<tool> denied: <reason>`` (policy / headless deny) or ``<tool> was not approved (<reason>)``.
    Those never pass through a confirm dialog, so the runner lifts them into an explicit
    ``approval.resolved`` deny event — D12: denials are logged, never silent."""
    if not is_error or not isinstance(result, dict):
        return None
    content = result.get("content")
    texts = [c.get("text") for c in content if isinstance(c, dict) and c.get("type") == "text"] if isinstance(content, list) else []
    for text in texts:
        m = _POLICY_DENIAL_RE.match(str(text or "").strip())
        if m and m.group("tool") == str(tool):
            return (m.group("reason") or m.group("reason2") or "denied").strip()
    return None


def _lift_memory(tool: Any, result: Any) -> Optional[dict[str, Any]]:
    """The ``remember`` tool's ``details.memory`` → the ``memory`` protocol event payload (validated)."""
    if tool != MEMORY_TOOL or not isinstance(result, dict):
        return None
    details = result.get("details") if isinstance(result.get("details"), dict) else {}
    m = details.get("memory") if isinstance(details.get("memory"), dict) else None
    if m is None:
        return None
    type_, title, body = m.get("type"), m.get("title"), m.get("body")
    if (type_ not in MEMORY_TYPES or not isinstance(title, str) or not title.strip() or len(title) > MEMORY_MAX_TITLE
            or not isinstance(body, str) or not body.strip() or len(body) > MEMORY_MAX_BODY):
        logger.warning("remember produced an invalid note; dropped")
        return None
    return {"type": type_, "title": title.strip(), "body": body.strip()}


def _lift_artifact(tool: Any, result: Any) -> tuple[Any, Optional[dict[str, Any]]]:
    """Split a ``create_artifact`` result into (result-with-summary-details, artifact payload)."""
    if tool != ARTIFACT_TOOL or not isinstance(result, dict):
        return result, None
    details = result.get("details") if isinstance(result.get("details"), dict) else {}
    art = details.get("artifact") if isinstance(details.get("artifact"), dict) else None
    if art is None:
        return result, None
    content, kind, title, language = art.get("content"), art.get("kind"), art.get("title"), art.get("language")
    # Validate what the pod produced (never trust the tool's own bookkeeping); a malformed
    # artifact degrades to a plain tool result with the body dropped, never a crashed turn.
    if (not isinstance(content, str) or not content or kind not in ARTIFACT_KINDS
            or not isinstance(title, str) or not title.strip() or len(title) > ARTIFACT_MAX_TITLE):
        logger.warning("create_artifact produced an invalid artifact (kind=%r); body dropped", kind)
        return {**result, "details": {**details, "artifact": {"invalid": True}}}, None
    size = len(content.encode("utf-8"))
    if size > ARTIFACT_MAX_BYTES:
        logger.warning("create_artifact body is %d bytes (limit %d); dropped", size, ARTIFACT_MAX_BYTES)
        return {**result, "details": {**details, "artifact": {"invalid": True, "bytes": size}}}, None
    summary = {"kind": kind, "title": title.strip(), "bytes": size}
    slim = {**result, "details": {**details, "artifact": summary}}
    payload = {**summary, "language": language if isinstance(language, str) and language else None, "content": content}
    return slim, payload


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
        self._background: set[asyncio.Task] = set()

    # ---- approvals ----------------------------------------------------------
    def pending_for(self, session_id: str) -> list[_PendingApproval]:
        return [a for a in self._approvals.values() if a.session_id == session_id and a.decision is None]

    def _prune(self, session_id: str) -> None:
        for key in [k for k, a in self._approvals.items() if a.session_id == session_id and a.decision is not None]:
            del self._approvals[key]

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
            remember = body.get("remember")
            if decision == "allow" and isinstance(remember, dict):
                # extend the live policy BEFORE answering so the very next
                # identical call in this turn runs unprompted
                self._sessions.add_allow_rule(session_id, approval.tool, remember.get("arg_pattern"))
            await session.process.respond_ui(approval.request_id, confirmed=(decision == "allow"))
            approval.decision = decision  # only once Pi has the answer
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
            await session.process.command("abort", timeout_s=ABORT_TIMEOUT_S)
            return {"ok": True}
        raise ValueError(f"unknown response type: {kind!r}")

    # ---- turn -----------------------------------------------------------------
    async def run(self, session_id: str, message: str, *, timeout_s: Optional[float] = None) -> AsyncIterator[ProtocolEvent]:
        turn_id = uuid.uuid4().hex
        base = {"session_id": session_id, "turn_id": turn_id}
        process = await self._sessions.acquire(session_id)
        settled = False
        ui_events: asyncio.Queue = asyncio.Queue()

        async def on_ui(req: dict[str, Any]) -> None:
            await ui_events.put(req)

        process.set_ui_handler(on_ui)
        self._ui_queues[session_id] = ui_events
        started = time.time()
        stream: Optional[AsyncIterator[ProtocolEvent]] = None
        try:
            self._sessions.write_policy_file(self._sessions.get(session_id))
            model_notice = await self._apply_model(process, self._sessions.get(session_id))
            try:
                before = _tokens(await process.command("get_session_stats"))
            except (PiRpcError, PiProcessError):
                before = (0, 0)
            yield ProtocolEvent("turn.started", {**base, "message": message})
            if model_notice:
                yield ProtocolEvent("notice", {**base, "message": model_notice})
            async with process.subscribe() as queue:
                # The prompt response can arrive AFTER an extension UI request
                # (extension commands run to completion before responding), so
                # it is awaited inside the same loop that services UI requests.
                budget = timeout_s or self._sessions.settings.turn_timeout_seconds
                prompt_task = asyncio.create_task(process.command("prompt", message=message, timeout_s=budget))
                stream = self._stream(process, queue, ui_events, base, started + budget, before, prompt_task)
                async for ev in stream:
                    if ev.event == "turn.end":
                        settled = ev.data.get("status") in ("completed", "timeout", "error")
                    yield ev
        except PiProcessError as e:
            settled = True
            yield ProtocolEvent("turn.end", {**base, "status": "error", "error": str(e), "usage": NO_USAGE})
        finally:
            if stream is not None:
                await stream.aclose()
            process.set_ui_handler(None)
            self._ui_queues.pop(session_id, None)
            if not settled:
                await self._abandon(process, session_id, turn_id)
            for a in self.pending_for(session_id):
                a.decision = a.decision or "expired"
            self._prune(session_id)
            self._sessions.release(session_id, turn_completed=settled)

    async def _apply_model(self, process: PiProcess, session: Any) -> None:
        """D8: the model alias is re-read per turn — switch the live Pi process
        when the session's spec names a different model. Failures are logged
        and the turn continues on the current model (never silently)."""
        wanted = str((getattr(session, "agent", None) or {}).get("model") or "").strip()
        if not wanted:
            return None
        try:
            state = await process.command("get_state")
            current = (state.get("model") or {}).get("id")
            if current == wanted:
                return None
            available = (await process.command("get_available_models")).get("models") or []
            candidates = [m for m in available if m.get("id") == wanted]
            preferred = next((m for m in candidates if m.get("provider") == MODEL_PROVIDER), candidates[0] if candidates else None)
            if preferred is None:
                raise PiRpcError(f"model {wanted!r} is not available to this pod")
            await process.command("set_model", provider=preferred["provider"], modelId=wanted)
            logger.info("session %s: model switched %s → %s", getattr(session, "id", "?"), current, wanted)
            return None
        except (PiRpcError, PiProcessError) as e:
            logger.error("session %s: could not switch model to %s: %s", getattr(session, "id", "?"), wanted, e)
            return f"model {wanted} could not be applied ({e}); continuing on the current model"

    async def _abandon(self, process: PiProcess, session_id: str, turn_id: str) -> None:
        """The consumer went away mid-turn: cancel open dialogs and abort Pi so
        the process is idle for the next turn (never leave a run streaming)."""
        logger.warning("turn %s on session %s abandoned by the client; aborting", turn_id, session_id)
        if not process.alive:
            return
        for a in self.pending_for(session_id):
            try:
                await process.respond_ui(a.request_id, cancelled=True)
            except PiProcessError as e:
                logger.warning("cancel of dialog %s failed: %s", a.request_id, e)
        try:
            await process.command("abort", timeout_s=ABORT_TIMEOUT_S)
        except (PiRpcError, PiProcessError) as e:
            logger.error("abort of abandoned turn failed; closing process: %s", e)
            await process.close()

    async def _stream(self, process: PiProcess, queue: asyncio.Queue, ui_events: asyncio.Queue,
                      base: dict[str, Any], deadline: float, before: tuple[int, int],
                      prompt_task: "asyncio.Task") -> AsyncIterator[ProtocolEvent]:
        pending_here: dict[str, _PendingApproval] = {}
        get_ev: Optional[asyncio.Task] = None
        get_ui: Optional[asyncio.Task] = None

        expired_any = {"v": False}

        def expire_pending() -> list[ProtocolEvent]:
            out = []
            for a in pending_here.values():
                if a.decision is None:
                    a.decision = "expired"
                    expired_any["v"] = True
                    out.append(ProtocolEvent("approval.expired", {**base, "approval_id": a.request_id, "tool": a.tool,
                                                                  "message": f"approval for {a.tool} expired after {a.timeout_ms} ms; the call was denied"}))
            return out

        try:
            while True:
                remaining = deadline - time.time()
                if remaining <= 0:
                    await self._abort_quietly(process)
                    for ev in expire_pending():
                        yield ev
                    yield ProtocolEvent("turn.end", {**base, "status": "timeout", "error": "turn exceeded its time budget", "usage": NO_USAGE})
                    return
                get_ev = get_ev or asyncio.create_task(queue.get())
                get_ui = get_ui or asyncio.create_task(ui_events.get())
                waiting = {get_ev, get_ui} | ({prompt_task} if not prompt_task.done() else set())
                done, _ = await asyncio.wait(waiting, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
                if prompt_task in done:
                    try:
                        resp = prompt_task.result()
                    except (PiRpcError, PiProcessError) as e:
                        yield ProtocolEvent("turn.end", {**base, "status": "error", "error": f"prompt rejected: {e}", "usage": NO_USAGE})
                        return
                    if resp.get("disposition") == "handled":
                        for ev in expire_pending():
                            yield ev
                        yield ProtocolEvent("turn.end", {**base, "status": "completed", "usage": NO_USAGE, "handled": True})
                        return
                if get_ui in done:
                    req = get_ui.result()
                    get_ui = None
                    ev = self._on_ui_request(process, req, base, pending_here)
                    if ev is not None:
                        yield ev
                if get_ev not in done:
                    continue
                rec = get_ev.result()
                get_ev = None
                kind = rec.get("type")
                if kind == "process_exit":
                    yield ProtocolEvent("turn.end", {**base, "status": "error", "error": f"pi process exited (exit {rec.get('exit_code')})", "usage": NO_USAGE})
                    return
                if kind == "message_update":
                    inner = rec.get("assistantMessageEvent") or {}
                    if inner.get("type") == "text_delta":
                        yield ProtocolEvent("text.delta", {**base, "delta": inner.get("delta", "")})
                    elif inner.get("type") == "thinking_delta":
                        yield ProtocolEvent("thinking.delta", {**base, "delta": inner.get("delta", "")})
                elif kind == "tool_execution_start":
                    for ev in expire_pending():
                        yield ev
                    if expired_any["v"]:
                        # D9: an expired approval ends the turn visibly rather than
                        # letting the model carry on as if the call had been judged.
                        await self._abort_quietly(process)
                        yield ProtocolEvent("turn.end", {**base, "status": "expired", "error": "an approval expired; the turn was stopped", "usage": NO_USAGE})
                        return
                    yield ProtocolEvent("tool.call", {**base, "tool_call_id": rec.get("toolCallId"), "tool": rec.get("toolName"),
                                                      "args": _summarize_artifact_args(rec.get("toolName"), rec.get("args"))})
                elif kind == "tool_execution_end":
                    result, artifact = _lift_artifact(rec.get("toolName"), rec.get("result"))
                    yield ProtocolEvent("tool.result", {**base, "tool_call_id": rec.get("toolCallId"), "tool": rec.get("toolName"), "result": result, "is_error": bool(rec.get("isError"))})
                    if artifact is not None:
                        yield ProtocolEvent("artifact", {**base, "tool_call_id": rec.get("toolCallId"), **artifact})
                    memory = _lift_memory(rec.get("toolName"), rec.get("result"))
                    if memory is not None and not rec.get("isError"):
                        yield ProtocolEvent("memory", {**base, "tool_call_id": rec.get("toolCallId"), **memory})
                    denied = _policy_denial(rec.get("toolName"), rec.get("result"), bool(rec.get("isError")))
                    if denied is not None:
                        yield ProtocolEvent("approval.resolved", {**base, "tool_call_id": rec.get("toolCallId"), "approval_id": None,
                                                                  "tool": rec.get("toolName"), "decision": "deny", "reason": denied, "source": "policy"})
                elif kind == "agent_settled":
                    for ev in expire_pending():
                        yield ev
                    try:
                        after = _tokens(await process.command("get_session_stats"))
                    except (PiRpcError, PiProcessError):
                        after = before
                    usage = {"tokens_in": max(0, after[0] - before[0]), "tokens_out": max(0, after[1] - before[1])}
                    status = "expired" if expired_any["v"] else "completed"
                    yield ProtocolEvent("turn.end", {**base, "status": status, "usage": usage,
                                                     **({"error": "an approval expired; the call was denied"} if expired_any["v"] else {})})
                    return
        finally:
            for t in (get_ev, get_ui):
                if t is not None and not t.done():
                    t.cancel()
            if not prompt_task.done():
                prompt_task.cancel()

    def _on_ui_request(self, process: PiProcess, req: dict[str, Any], base: dict[str, Any],
                       pending_here: dict[str, _PendingApproval]) -> Optional[ProtocolEvent]:
        if req.get("type") == "_approval_resolved":
            return ProtocolEvent("approval.resolved", {**base, "approval_id": req.get("id"), "tool": req.get("tool"), "decision": req.get("decision")})
        method = req.get("method")
        if method == "confirm" and req.get("title") == APPROVAL_TITLE:
            try:
                envelope = json.loads(req.get("message") or "{}")
            except json.JSONDecodeError:
                envelope = {}
            approval = _PendingApproval(
                request_id=str(req.get("id")), session_id=base["session_id"], tool=str(envelope.get("tool") or "?"),
                args=envelope.get("args"), risk=dict(envelope.get("risk") or {}),
                timeout_ms=int(req.get("timeout") or envelope.get("timeoutMs") or 0),
            )
            session = self._sessions.get(base["session_id"])
            if session.headless:
                # D12: headless sessions never wait for a human — deny now, loudly.
                approval.decision = "deny"
                task = asyncio.create_task(self._cancel_dialog(process, approval.request_id))
                self._background.add(task); task.add_done_callback(self._background.discard)
                logger.warning("headless session %s: tool %s denied (no approval channel)", session.id, approval.tool)
                return ProtocolEvent("approval.resolved", {**base, "approval_id": approval.request_id, "tool": approval.tool,
                                                           "decision": "deny", "reason": "headless session: not allow-listed"})
            self._approvals[approval.request_id] = approval
            pending_here[approval.request_id] = approval
            return ProtocolEvent("approval.requested", {
                **base, "approval_id": approval.request_id, "tool": approval.tool, "args": approval.args,
                "risk": approval.risk, "tool_call_id": envelope.get("toolCallId"), "timeout_ms": approval.timeout_ms,
                "reason": envelope.get("reason"), "mode": envelope.get("mode"),
            })
        if method in DIALOG_METHODS:
            # Any other dialog would block Pi until its timeout: cancel it now.
            logger.info("cancelling unsupported extension dialog %s (%s)", method, req.get("title"))
            task = asyncio.create_task(self._cancel_dialog(process, str(req.get("id"))))
            self._background.add(task)
            task.add_done_callback(self._background.discard)
        return None

    async def _cancel_dialog(self, process: PiProcess, request_id: str) -> None:
        try:
            await process.respond_ui(request_id, cancelled=True)
        except PiProcessError as e:
            logger.warning("could not cancel dialog %s: %s", request_id, e)

    async def _abort_quietly(self, process: PiProcess) -> None:
        try:
            await process.command("abort", timeout_s=ABORT_TIMEOUT_S)
        except (PiRpcError, PiProcessError) as e:
            logger.warning("abort after turn timeout failed: %s", e)
