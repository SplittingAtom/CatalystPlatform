"""Session record: event→message mapping, blob offload, Pi history, fork (6ab42b01)."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from core.compute import agent_record as rec
from core.compute.agent_blobs import BlobConfig, BlobStore, BlobStoreError
from models.agents import AgentMessage, AgentSession, MessageKind, Principal, Scope

NOW = datetime.now(timezone.utc)


class _Repo:
    def __init__(self):
        self.rows: dict[UUID, list[AgentMessage]] = {}
        self.sessions: dict[UUID, AgentSession] = {}

    def last_message(self, scope, sid):
        rows = self.rows.get(sid, [])
        return rows[-1] if rows else None

    def append_message(self, scope, *, session_id, seq, role, kind, content, turn_id=None, parent_message_id=None,
                       blob_ref=None, usage=None, message_id=None):
        row = AgentMessage(id=message_id or uuid4(), session_id=session_id, parent_message_id=parent_message_id, turn_id=turn_id,
                           seq=seq, role=role, kind=kind, content=content, blob_ref=blob_ref, usage=usage, created_at=NOW)
        self.rows.setdefault(session_id, []).append(row)
        return row

    def list_messages(self, scope, sid, *, since_seq=0, limit=1000):
        return [m for m in self.rows.get(sid, []) if m.seq > since_seq][:limit]

    def create_session(self, scope, *, session_id, runtime_id, agent_definition_id=None, agent_version=None,
                       project_ref=None, title=None, forked_from_message_id=None):
        s = AgentSession(id=session_id, runtime_id=runtime_id, workspace_ref=scope.workspace_ref, user_id=scope.principal.user_id,
                         service_account_id=None, agent_definition_id=agent_definition_id, agent_version=agent_version,
                         project_ref=project_ref, title=title, status="active", forked_from_message_id=forked_from_message_id,
                         created_at=NOW, last_turn_at=None)
        self.sessions[session_id] = s
        return s


@pytest.fixture
def scope():
    return Scope(workspace_ref="acme", principal=Principal(user_id=uuid4()))


def _turn(recorder, events):
    for e, d in events:
        recorder.event(e, d)


def test_recorder_maps_a_turn_into_a_linear_chain(scope):
    repo = _Repo(); sid = uuid4()
    r = rec.SessionRecorder(repo, scope, sid)
    r.user_message("list files")
    tid = uuid4().hex
    _turn(r, [("turn.started", {"turn_id": tid}), ("thinking.delta", {"delta": "hmm"}), ("text.delta", {"delta": "I will "}),
              ("text.delta", {"delta": "run ls."}), ("approval.requested", {"approval_id": "a1", "tool": "bash", "args": {"command": "ls"}, "risk": {}}),
              ("approval.resolved", {"approval_id": "a1", "decision": "allow"}),
              ("tool.call", {"tool_call_id": "c1", "tool": "bash", "args": {"command": "ls"}}),
              ("tool.result", {"tool_call_id": "c1", "tool": "bash", "result": {"content": [{"type": "text", "text": "a.txt"}]}, "is_error": False}),
              ("text.delta", {"delta": "Done."}), ("turn.end", {"status": "completed", "usage": {"tokens_in": 10, "tokens_out": 4}})])
    rows = repo.rows[sid]
    assert [(m.role, m.kind.value) for m in rows] == [
        ("user", "text"), ("assistant", "text"), ("system", "approval"), ("system", "approval"), ("assistant", "tool_call"),
        ("tool", "tool_result"), ("assistant", "text"), ("system", "event")]
    assert [m.seq for m in rows] == list(range(1, 9))
    assert rows[0].parent_message_id is None and all(rows[i].parent_message_id == rows[i - 1].id for i in range(1, 8))
    assert rows[1].content == {"text": "I will run ls."} and rows[6].content == {"text": "Done."}
    assert rows[-1].usage == {"tokens_in": 10, "tokens_out": 4} and all(m.turn_id == UUID(tid) for m in rows[1:])


def test_recorder_continues_an_existing_session(scope):
    repo = _Repo(); sid = uuid4()
    first = rec.SessionRecorder(repo, scope, sid); first.user_message("one"); first.event("turn.end", {"status": "completed"})
    second = rec.SessionRecorder(repo, scope, sid); second.user_message("two")
    rows = repo.rows[sid]
    assert rows[-1].seq == 3 and rows[-1].parent_message_id == rows[-2].id


class _FakeS3:
    def __init__(self, fail=False):
        self.objects = {}; self.fail = fail

    def head_bucket(self, Bucket):
        return {}

    def put_object(self, Bucket, Key, Body, ContentType):
        if self.fail:
            raise RuntimeError("minio down")
        self.objects[f"{Bucket}/{Key}"] = Body

    def get_object(self, Bucket, Key):
        import io
        return {"Body": io.BytesIO(self.objects[f"{Bucket}/{Key}"])}


def _store(fail=False, threshold=100):
    cfg = BlobConfig(endpoint="http://minio", access_key="a", secret_key="s", bucket="agents-blobs", retention_days=90,
                     threshold_bytes=threshold, region="us-east-1")
    return BlobStore(cfg, client=_FakeS3(fail)), cfg


def test_large_payloads_are_offloaded_with_preview_and_blob_ref(scope):
    repo = _Repo(); sid = uuid4(); store, _ = _store()
    r = rec.SessionRecorder(repo, scope, sid, blobs=store)
    big = "x" * 5000
    r.event("tool.result", {"tool_call_id": "c1", "tool": "bash", "result": big, "is_error": False})
    row = repo.rows[sid][0]
    assert row.blob_ref == f"agents-blobs/{sid}/{row.id}.json"
    assert row.content["blob"] is True and row.content["bytes"] > 5000 and len(row.content["preview"]) == rec.PREVIEW_CHARS
    assert b"xxxx" in store.get(row.blob_ref)


def test_blob_failure_keeps_the_event_inline(scope):
    repo = _Repo(); sid = uuid4(); store, _ = _store(fail=True)
    r = rec.SessionRecorder(repo, scope, sid, blobs=store)
    r.event("text.delta", {"delta": "y" * 500}); r.event("turn.end", {"status": "completed"})
    row = repo.rows[sid][0]
    assert row.blob_ref is None and row.content == {"text": "y" * 500}


def test_small_payloads_stay_inline(scope):
    repo = _Repo(); sid = uuid4(); store, _ = _store()
    rec.SessionRecorder(repo, scope, sid, blobs=store).user_message("short")
    assert repo.rows[sid][0].blob_ref is None


def test_blob_config_from_env_requires_credentials():
    assert BlobConfig.from_env({}) is None
    cfg = BlobConfig.from_env({"MINIO_ENDPOINT": "http://m", "MINIO_ACCESS_KEY": "a", "MINIO_SECRET_KEY": "s", "AGENTS_BLOB_THRESHOLD_BYTES": "10"})
    assert cfg.threshold_bytes == 10 and cfg.bucket == "agents-blobs" and cfg.retention_days == 90


def test_blob_store_errors_are_explicit():
    store, _ = _store(fail=True)
    with pytest.raises(BlobStoreError):
        store.put("k", b"x")
    with pytest.raises(BlobStoreError):
        store.get("agents-blobs/missing")


def test_to_pi_history_round_trips_model_context(scope):
    repo = _Repo(); sid = uuid4()
    r = rec.SessionRecorder(repo, scope, sid)
    r.user_message("hi")
    _turn(r, [("text.delta", {"delta": "calling"}), ("approval.requested", {"approval_id": "a", "tool": "bash", "args": {}}),
              ("tool.call", {"tool_call_id": "c1", "tool": "bash", "args": {"command": "ls"}}),
              ("tool.result", {"tool_call_id": "c1", "tool": "bash", "result": {"content": [{"type": "text", "text": "a.txt"}]}, "is_error": False}),
              ("text.delta", {"delta": "done"}), ("turn.end", {"status": "completed", "usage": {}})])
    hist = rec.to_pi_history(repo.rows[sid])
    assert [h["role"] for h in hist] == ["user", "assistant", "assistant", "toolResult", "assistant"]
    assert hist[2]["content"][0] == {"type": "toolCall", "id": "c1", "name": "bash", "arguments": {"command": "ls"}}
    assert hist[3] == {"role": "toolResult", "toolCallId": "c1", "toolName": "bash", "content": [{"type": "text", "text": "a.txt"}], "isError": False}
    # approvals / turn events are not model context
    assert not any("approval" in str(h) for h in hist)


def test_to_pi_history_uses_previews_for_blobs():
    sid = uuid4()
    call = AgentMessage(id=uuid4(), session_id=sid, parent_message_id=None, turn_id=None, seq=1, role="assistant", kind=MessageKind.TOOL_CALL,
                        content={"tool_call_id": "c9", "tool": "bash", "args": {"command": "ls"}}, blob_ref=None, usage=None, created_at=NOW)
    res = AgentMessage(id=uuid4(), session_id=sid, parent_message_id=call.id, turn_id=None, seq=2, role="tool", kind=MessageKind.TOOL_RESULT,
                       content={"blob": True, "preview": "big output...", "tool": "bash", "tool_call_id": "c9", "is_error": False},
                       blob_ref="agents-blobs/x", usage=None, created_at=NOW)
    hist = rec.to_pi_history([call, res])
    assert hist[1]["content"] == [{"type": "text", "text": "big output..."}]
    # a stray result with no call is not model context
    assert rec.to_pi_history([res]) == []


def test_fork_copies_ancestry_up_to_message(scope):
    repo = _Repo(); sid = uuid4()
    r = rec.SessionRecorder(repo, scope, sid)
    r.user_message("one"); r.event("text.delta", {"delta": "A"}); r.event("turn.end", {"status": "completed"})
    r.user_message("two"); r.event("text.delta", {"delta": "B"}); r.event("turn.end", {"status": "completed"})
    parent = repo.create_session(scope, session_id=sid, runtime_id=uuid4(), title="root")
    cut = repo.rows[sid][2]  # the first turn.end
    child = rec.fork_session(repo, scope, parent, from_message_id=cut.id)
    assert child.id != sid and child.forked_from_message_id == cut.id and child.title == "Fork of root"
    copied = repo.rows[child.id]
    assert [m.content for m in copied] == [m.content for m in repo.rows[sid][:3]]
    assert [m.seq for m in copied] == [1, 2, 3] and copied[0].parent_message_id is None and copied[1].parent_message_id == copied[0].id
    with pytest.raises(LookupError):
        rec.fork_session(repo, scope, parent, from_message_id=uuid4())
    whole = rec.fork_session(repo, scope, parent)
    assert len(repo.rows[whole.id]) == 6 and whole.forked_from_message_id == repo.rows[sid][-1].id


def test_to_pi_history_merges_parallel_calls_and_synthesizes_missing_results(scope):
    repo = _Repo(); sid = uuid4()
    r = rec.SessionRecorder(repo, scope, sid)
    r.user_message("go")
    _turn(r, [("tool.call", {"tool_call_id": "a", "tool": "read", "args": {"p": 1}}),
              ("tool.call", {"tool_call_id": "b", "tool": "read", "args": {"p": 2}}),
              ("tool.result", {"tool_call_id": "a", "tool": "read", "result": "A", "is_error": False}),
              ("tool.result", {"tool_call_id": "b", "tool": "read", "result": "B", "is_error": False}),
              ("tool.call", {"tool_call_id": "c", "tool": "bash", "args": {}}),
              ("turn.end", {"status": "error", "error": "pod exited"})])
    hist = rec.to_pi_history(repo.rows[sid])
    assert [h["role"] for h in hist] == ["user", "assistant", "toolResult", "toolResult", "assistant", "toolResult"]
    assert [b["id"] for b in hist[1]["content"]] == ["a", "b"] and hist[2]["toolCallId"] == "a" and hist[3]["toolCallId"] == "b"
    assert hist[5]["toolCallId"] == "c" and hist[5]["isError"] is True and "no result" in hist[5]["content"][0]["text"]


def test_flush_and_note_error(scope):
    repo = _Repo(); sid = uuid4()
    r = rec.SessionRecorder(repo, scope, sid)
    r.event("text.delta", {"delta": "partial"})
    r.flush()
    r.note_error("wake failed")
    rows = repo.rows[sid]
    assert rows[0].content == {"text": "partial"} and rows[1].content == {"event": "error", "message": "wake failed"}


def test_artifact_rows_keep_only_the_reference_and_return_the_row(scope):
    repo = _Repo()
    r = rec.SessionRecorder(repo, scope, uuid4(), blobs=None)
    row = r.event("artifact", {"tool_call_id": "c9", "kind": "svg", "title": "Logo", "bytes": 12, "language": None,
                               "blob_ref": "agents-artifacts/s/m.svg", "content": "<svg/>"})
    assert row is not None and row.kind == MessageKind.ARTIFACT and row.blob_ref == "agents-artifacts/s/m.svg"
    assert "content" not in row.content and row.content["title"] == "Logo"
    # no reference → the body stays inline so the artifact can still be reopened
    inline = r.event("artifact", {"tool_call_id": "c10", "kind": "code", "title": "q", "bytes": 8, "language": "sql", "content": "select 1"})
    assert inline.blob_ref is None and inline.content["content"] == "select 1"
