from __future__ import annotations

import json
from pathlib import Path

import pytest

from foundry_agent_adapter.history import HistoryError, build_entries, find_session_file, write_session_file


def test_build_entries_is_a_linear_v3_chain(tmp_path):
    entries = build_entries("sess1", tmp_path, [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": [{"type": "text", "text": "hello"}]},
        {"role": "assistant", "content": [{"type": "toolCall", "id": "c1", "name": "bash", "arguments": {"command": "ls"}}]},
        {"role": "toolResult", "toolCallId": "c1", "toolName": "bash", "content": [{"type": "text", "text": "ok"}]},
    ])
    assert entries[0] == {**entries[0], "type": "session", "version": 3, "id": "sess1", "cwd": str(tmp_path)}
    msgs = entries[1:]
    assert [m["message"]["role"] for m in msgs] == ["user", "assistant", "assistant", "toolResult"]
    assert msgs[0]["parentId"] is None and all(msgs[i]["parentId"] == msgs[i - 1]["id"] for i in range(1, 4))
    assert msgs[1]["message"]["provider"] == "catalyst" and msgs[1]["message"]["stopReason"] == "stop"
    assert msgs[3]["message"]["isError"] is False and "timestamp" in msgs[3]["message"]


@pytest.mark.parametrize("bad", [
    {"role": "system", "content": "x"},
    {"role": "user"},
    {"role": "assistant", "content": "not blocks"},
    {"role": "toolResult", "content": []},
])
def test_build_entries_rejects_invalid_messages(tmp_path, bad):
    with pytest.raises(HistoryError):
        build_entries("s", tmp_path, [bad])


def test_write_and_find_session_file(tmp_path):
    sd = tmp_path / "sessions"
    assert find_session_file(sd, "abc") is None
    path = write_session_file(sd, "abc", tmp_path, [{"role": "user", "content": "hi"}])
    assert path.name.endswith("_abc.jsonl") and not list(sd.glob("*.tmp"))
    lines = [json.loads(l) for l in path.read_text().splitlines()]
    assert lines[0]["type"] == "session" and lines[1]["message"]["content"] == "hi"
    assert find_session_file(sd, "abc") == path
    with pytest.raises(HistoryError):
        write_session_file(sd, "abc", tmp_path, [{"role": "user", "content": "again"}])
