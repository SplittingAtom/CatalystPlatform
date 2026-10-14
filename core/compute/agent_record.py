"""The session record (spec fc2ee8af D4): compute appends every protocol event
of a turn to ``agent_messages`` and can hand the pod back a Pi-shaped history.

* :class:`SessionRecorder` consumes the relayed SSE events of one turn and
  writes messages in order (user text → assistant text / tool calls / tool
  results / approvals → a ``turn.end`` event with usage). ``parent_message_id``
  is the previous message, so the record is Pi's linear chain.
* Payloads above the blob threshold are offloaded to MinIO; the row keeps a
  preview and ``blob_ref``.
* :func:`to_pi_history` converts the record back into Pi ``AgentMessage``
  objects for the adapter's rebuild (PV lost, or a fork).
* :func:`fork_session` copies the ancestry up to a message into a new session.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field, replace
from typing import Any, Optional
from uuid import UUID

from core.compute.agent_blobs import BlobStore, BlobStoreError
from models.agents import AgentMessage, AgentSession, MessageKind, Scope

logger = logging.getLogger(__name__)

PREVIEW_CHARS = 1_000


def _size(content: dict[str, Any]) -> int:
    return len(json.dumps(content, default=str).encode("utf-8"))


def _preview(content: dict[str, Any]) -> str:
    text = content.get("text") or content.get("result") or content
    s = text if isinstance(text, str) else json.dumps(text, default=str)
    return s[:PREVIEW_CHARS]


@dataclass
class SessionRecorder:
    """Append the events of one turn to the record. Not thread-safe; one per turn."""
    repo: Any
    scope: Scope
    session_id: UUID
    turn_id: Optional[UUID] = None
    blobs: Optional[BlobStore] = None
    _seq: int = 0
    _parent: Optional[UUID] = None
    _text: list[str] = field(default_factory=list)
    _primed: bool = False

    def _prime(self) -> None:
        if self._primed:
            return
        last = self.repo.last_message(self.scope, self.session_id)
        if last is not None:
            self._seq, self._parent = last.seq, last.id
        self._primed = True

    def _append(self, *, role: str, kind: MessageKind, content: dict[str, Any], usage: Optional[dict] = None,
                blob_ref: Optional[str] = None, message_id: Optional[uuid.UUID] = None) -> AgentMessage:
        self._prime()
        self._seq += 1
        message_id = message_id or uuid.uuid4()
        stored = content
        if blob_ref is None and kind is not MessageKind.ARTIFACT and self.blobs is not None and _size(content) > self.blobs.threshold_bytes:
            key = f"{self.session_id}/{message_id}.json"
            try:
                blob_ref = self.blobs.put(key, json.dumps(content, default=str).encode("utf-8"))
                stored = {"blob": True, "bytes": _size(content), "preview": _preview(content), "kind": kind.value}
            except BlobStoreError as e:  # keep the record complete rather than lose the event
                logger.error("blob offload failed for message %s; storing inline: %s", message_id, e)
        row = self.repo.append_message(
            self.scope, session_id=self.session_id, seq=self._seq, role=role, kind=kind, content=stored,
            turn_id=self.turn_id, parent_message_id=self._parent, blob_ref=blob_ref, usage=usage, message_id=message_id,
        )
        self._parent = row.id
        return row

    def _flush_text(self) -> None:
        if self._text:
            self._append(role="assistant", kind=MessageKind.TEXT, content={"text": "".join(self._text)})
            self._text = []

    def user_message(self, text: str) -> AgentMessage:
        return self._append(role="user", kind=MessageKind.TEXT, content={"text": text})

    def flush(self) -> None:
        """Persist any buffered assistant text (e.g. after a client disconnect)."""
        self._flush_text()

    def note_error(self, message: str) -> None:
        """Record a control-plane failure (wake, pod rejection) so the record stays complete."""
        self._flush_text()
        self._append(role="system", kind=MessageKind.EVENT, content={"event": "error", "message": message})

    def event(self, event: str, data: dict[str, Any]) -> Optional[AgentMessage]:
        """Map one protocol event onto the record. Returns the row for events that
        produce exactly one (artifacts need their id for later blob fetches)."""
        if event == "turn.started":
            self.turn_id = _uuid_or_none(data.get("turn_id")) or self.turn_id
        elif event == "text.delta":
            self._text.append(str(data.get("delta", "")))
        elif event == "tool.call":
            self._flush_text()
            self._append(role="assistant", kind=MessageKind.TOOL_CALL,
                         content={"tool_call_id": data.get("tool_call_id"), "tool": data.get("tool"), "args": data.get("args")})
        elif event == "tool.result":
            self._append(role="tool", kind=MessageKind.TOOL_RESULT,
                         content={"tool_call_id": data.get("tool_call_id"), "tool": data.get("tool"),
                                  "result": data.get("result"), "is_error": bool(data.get("is_error"))})
        elif event in ("approval.requested", "approval.resolved", "approval.expired"):
            self._flush_text()
            self._append(role="system", kind=MessageKind.APPROVAL,
                         content={"event": event, **{k: v for k, v in data.items() if k not in ("session_id", "turn_id")}})
        elif event == "artifact":
            self._flush_text()
            # The body lives in MinIO when the control plane stored it (blob_ref); the
            # row then carries metadata only. Without a reference the body stays inline
            # so the artifact can still be reopened from history.
            meta = {k: v for k, v in data.items() if k not in ("session_id", "turn_id", "blob_ref", "message_id", "content")}
            blob_ref = data.get("blob_ref") or None
            content = meta if blob_ref else {**meta, "content": data.get("content")}
            return self._append(role="assistant", kind=MessageKind.ARTIFACT, content=content, blob_ref=blob_ref,
                                message_id=_uuid_or_none(data.get("message_id")))
        elif event == "turn.end":
            self._flush_text()
            self._append(role="system", kind=MessageKind.EVENT,
                         content={"event": "turn.end", "status": data.get("status"), "error": data.get("error")},
                         usage=dict(data.get("usage") or {}))
        elif event == "error":
            self._flush_text()
            self._append(role="system", kind=MessageKind.EVENT, content={"event": "error", "message": data.get("message")})
        # thinking.delta / runtime.waking are not part of the record
        return None


def _uuid_or_none(value: Any) -> Optional[UUID]:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def to_pi_history(messages: list[AgentMessage]) -> list[dict[str, Any]]:
    """Record → Pi AgentMessages (user / assistant text+toolCall / toolResult).

    Approval and turn events are control-plane bookkeeping and are not part of
    the model context. Offloaded blobs are represented by their preview.
    Providers require every toolCall to be answered directly: consecutive tool
    calls are merged into one assistant message and each call is followed by
    its result (a synthesized error result when the record has none).
    """
    out: list[dict[str, Any]] = []
    pending_calls: list[dict[str, Any]] = []  # toolCall blocks awaiting results
    results: dict[str, dict[str, Any]] = {}

    def flush_calls() -> None:
        if not pending_calls:
            return
        out.append({"role": "assistant", "stopReason": "toolUse", "content": list(pending_calls)})
        for call in pending_calls:
            res = results.pop(call["id"], None) or {
                "role": "toolResult", "toolCallId": call["id"], "toolName": call["name"],
                "content": [{"type": "text", "text": "[no result recorded: the call did not complete]"}], "isError": True}
            out.append(res)
        pending_calls.clear()

    for m in messages:
        c = m.content
        if m.kind == MessageKind.TOOL_CALL:
            args = c.get("args") if isinstance(c.get("args"), dict) else {}
            pending_calls.append({"type": "toolCall", "id": str(c.get("tool_call_id") or m.id), "name": str(c.get("tool") or "tool"), "arguments": args})
            continue
        if m.kind == MessageKind.TOOL_RESULT:
            result = c.get("preview") if c.get("blob") else c.get("result")
            if isinstance(result, dict) and isinstance(result.get("content"), list):
                blocks = [b for b in result["content"] if isinstance(b, dict) and b.get("type") == "text"] or [{"type": "text", "text": json.dumps(result, default=str)[:PREVIEW_CHARS]}]
            else:
                blocks = [{"type": "text", "text": result if isinstance(result, str) else json.dumps(result, default=str)}]
            call_id = str(c.get("tool_call_id") or m.id)
            results[call_id] = {"role": "toolResult", "toolCallId": call_id, "toolName": str(c.get("tool") or "tool"), "content": blocks, "isError": bool(c.get("is_error"))}
            if all(call["id"] in results for call in pending_calls):
                flush_calls()
            continue
        flush_calls()
        if m.kind == MessageKind.TEXT and m.role == "user":
            out.append({"role": "user", "content": str(c.get("text", ""))})
        elif m.kind == MessageKind.TEXT and m.role == "assistant":
            text = str(c.get("preview") if c.get("blob") else c.get("text", ""))
            out.append({"role": "assistant", "content": [{"type": "text", "text": text}]})
        elif m.kind == MessageKind.ARTIFACT:
            out.append({"role": "assistant", "content": [{"type": "text", "text": f"[artifact: {c.get('title', '')} ({c.get('kind', '')})]"}]})
    flush_calls()
    # a stray result without a call is dropped (nothing to answer)
    return out


def fork_session(repo: Any, scope: Scope, parent: AgentSession, *, from_message_id: Optional[UUID] = None,
                 title: Optional[str] = None) -> AgentSession:
    """New session sharing the parent's ancestry up to ``from_message_id`` (default: everything)."""
    messages = repo.list_messages(scope, parent.id, limit=100_000)
    if from_message_id is not None:
        cut = next((i for i, m in enumerate(messages) if m.id == from_message_id), None)
        if cut is None:
            raise LookupError(f"message {from_message_id} is not in session {parent.id}")
        messages = messages[: cut + 1]
    child = repo.create_session(
        scope, session_id=uuid.uuid4(), runtime_id=parent.runtime_id, agent_definition_id=parent.agent_definition_id,
        agent_version=parent.agent_version, project_ref=parent.project_ref,
        title=title or (f"Fork of {parent.title}" if parent.title else None),
        forked_from_message_id=from_message_id or (messages[-1].id if messages else None),
    )
    previous: Optional[UUID] = None
    for i, m in enumerate(messages, start=1):
        row = repo.append_message(scope, session_id=child.id, seq=i, role=m.role, kind=m.kind, content=m.content,
                                  turn_id=m.turn_id, parent_message_id=previous, blob_ref=m.blob_ref, usage=m.usage)
        previous = row.id
    return child
