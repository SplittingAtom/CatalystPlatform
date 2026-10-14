"""Rebuild Pi's session file from the control-plane record (spec fc2ee8af, D4).

The PV is only Pi's working copy. When it is gone (or the session was forked
in the control plane), compute hands the adapter the session's messages in
Pi's ``AgentMessage`` shape and this module writes a session-format v3 JSONL
(``<session_dir>/<timestamp>_<id>.jsonl``, one linear chain of ``message``
entries) that ``pi --session-id <id>`` then resumes. Writes are atomic and
never overwrite an existing file.
"""

from __future__ import annotations

import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

SESSION_VERSION = 3
# Pi names files <ISO-ish timestamp>_<id>.jsonl; ids may contain '_' so the
# prefix must be a complete timestamp, never part of another id.
import re
_TIMESTAMP_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-\d{3}Z$")
ROLES = ("user", "assistant", "toolResult", "custom")


class HistoryError(ValueError):
    """The supplied history cannot be written as a Pi session."""


def find_session_file(session_dir: Path, session_id: str) -> Optional[Path]:
    """Pi names files ``<timestamp>_<id>.jsonl``; the id is the suffix."""
    if not session_dir.is_dir():
        return None
    suffix = f"_{session_id}.jsonl"
    matches = sorted(p for p in session_dir.iterdir()
                     if p.is_file() and p.name.endswith(suffix) and _TIMESTAMP_PREFIX.match(p.name[: -len(suffix)]))
    return matches[-1] if matches else None


def _entry_id() -> str:
    return secrets.token_hex(8)


def _validate(message: dict[str, Any]) -> dict[str, Any]:
    role = message.get("role")
    if role not in ROLES:
        raise HistoryError(f"unsupported message role: {role!r}")
    if role == "user" and not isinstance(message.get("content"), (str, list)):
        raise HistoryError("user message content must be a string or content blocks")
    if role == "assistant" and not isinstance(message.get("content"), list):
        raise HistoryError("assistant message content must be a list of content blocks")
    if role == "toolResult" and not (message.get("toolCallId") and message.get("toolName")):
        raise HistoryError("toolResult message needs toolCallId and toolName")
    return message


def build_entries(session_id: str, cwd: Path, messages: Iterable[dict[str, Any]], *,
                  now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """Header + a linear chain of message entries (ids/parentIds assigned here)."""
    stamp = (now or datetime.now(timezone.utc))
    iso = stamp.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    ms = int(stamp.timestamp() * 1000)
    entries: list[dict[str, Any]] = [{"type": "session", "version": SESSION_VERSION, "id": session_id, "timestamp": iso, "cwd": str(cwd)}]
    parent: Optional[str] = None
    for raw in messages:
        message = {**_validate(dict(raw))}
        message.setdefault("timestamp", ms)
        if message["role"] == "assistant":
            message.setdefault("api", "openai-completions")
            message.setdefault("provider", "catalyst")
            message.setdefault("model", "catalyst/code")
            message.setdefault("stopReason", "stop")
            message.setdefault("usage", {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "totalTokens": 0,
                                         "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0}})
        if message["role"] == "toolResult":
            message.setdefault("isError", False)
        eid = _entry_id()
        entries.append({"type": "message", "id": eid, "parentId": parent, "timestamp": iso, "message": message})
        parent = eid
    return entries


def write_session_file(session_dir: Path, session_id: str, cwd: Path, messages: list[dict[str, Any]]) -> Path:
    """Write the JSONL atomically. Raises HistoryError if a file for the id exists."""
    if find_session_file(session_dir, session_id) is not None:
        raise HistoryError(f"session file for {session_id} already exists")
    entries = build_entries(session_id, cwd, messages)
    now = datetime.now(timezone.utc)
    name = now.strftime("%Y-%m-%dT%H-%M-%S-") + f"{now.microsecond // 1000:03d}Z_{session_id}.jsonl"
    session_dir.mkdir(parents=True, exist_ok=True)
    final = session_dir / name
    tmp = final.with_suffix(".jsonl.tmp")
    tmp.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    os.replace(tmp, final)
    return final
