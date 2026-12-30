"""Agent data export (CAT-386): tree and manifest, redaction, expired and
unreadable payloads, per-item failures, and a second run."""

from __future__ import annotations

import io
import json
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import pytest

from services.compute import export_agents as ex

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
USER = UUID("11111111-1111-1111-1111-111111111111")
DEF_ID = UUID("22222222-2222-2222-2222-222222222222")
SKILL_ID = UUID("33333333-3333-3333-3333-333333333333")
SKILL_BAD = UUID("33333333-3333-3333-3333-33333333bad0")
MEM_ID = UUID("44444444-4444-4444-4444-444444444444")
S_OK = UUID("55555555-5555-5555-5555-555555555501")
S_EXPIRED = UUID("55555555-5555-5555-5555-555555555502")
S_BROKEN = UUID("55555555-5555-5555-5555-555555555503")
S_NOQUERY = UUID("55555555-5555-5555-5555-555555555504")
RUN_OK = UUID("66666666-6666-6666-6666-666666666601")
RUN_EXPIRED = UUID("66666666-6666-6666-6666-666666666602")
RUN_NONE = UUID("66666666-6666-6666-6666-666666666603")
SECRET = "sk_live_abcdefgh12345678"
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlLXZhbHVl"


def _bundle(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _msg(n: int, sid: UUID, role: str, kind: str, content: dict, blob_ref=None) -> dict:
    return {"id": UUID(int=(sid.int & ~0xFFFF) + 0x1000 + n), "parent_message_id": None, "turn_id": None, "seq": n,
            "role": role, "kind": kind, "content": content, "blob_ref": blob_ref, "usage": None, "created_at": NOW,
            "session_id": sid}


def _session(sid: UUID, title: str, status: str = "active") -> dict:
    return {"id": sid, "runtime_id": None, "workspace_ref": "acme", "user_id": USER, "service_account_id": None,
            "agent_definition_id": DEF_ID, "agent_version": 1, "project_ref": None, "title": title, "status": status,
            "forked_from_message_id": None, "created_at": NOW, "last_turn_at": NOW, "agent_slug": "lake-analyst",
            "agent_scope": "gallery"}


class FakeDb:
    """Routes a statement to canned rows by the table it selects from; records every statement."""

    def __init__(self):
        self.statements: list[str] = []
        self.fail_tables: set[str] = set()
        self.tables: dict[str, list[dict]] = {
            "public.users": [{"id": USER, "email": "ana@example.com", "display_name": "Ana"}],
            "public.service_accounts": [],
            "agent_definitions": [{
                "id": DEF_ID, "scope": "personal", "owner_ref": f"acme/{USER}", "workspace_ref": "acme", "user_id": USER,
                "service_account_id": None, "slug": "lake-analyst", "version": 2,
                "frontmatter": {"name": "Lake Analyst", "model": "catalyst/code", "env": {"WAREHOUSE_PASSWORD": "hunter2"},
                                "api_key": SECRET, "max_tokens": 4000},
                "system_prompt": f"You are an analyst. Use Bearer {JWT} when asked.", "source": "db",
                "created_by": USER, "created_at": NOW, "deprecated_at": None}],
            "skills": [
                {"id": SKILL_ID, "scope": "catalog", "owner_ref": None, "workspace_ref": None, "user_id": None,
                 "service_account_id": None, "slug": "lake-sql", "version": 1, "frontmatter": {"name": "lake-sql"},
                 "bundle_ref": f"agents-skills/{SKILL_ID}/v1.tar.gz", "source": "seed", "created_by": None,
                 "created_at": NOW, "deprecated_at": None},
                {"id": SKILL_BAD, "scope": "personal", "owner_ref": f"acme/{USER}", "workspace_ref": "acme",
                 "user_id": USER, "service_account_id": None, "slug": "broken", "version": 1, "frontmatter": {},
                 "bundle_ref": f"agents-skills/{SKILL_BAD}/v1.tar.gz", "source": "db", "created_by": USER,
                 "created_at": NOW, "deprecated_at": None}],
            "memory_files": [{"id": MEM_ID, "workspace_ref": "acme", "user_id": USER, "service_account_id": None,
                              "path": "topics/taxi.md", "body_ref": f"agents-memory/acme/{USER}/topics/taxi.md/v3.md",
                              "version": 3, "size_bytes": 20, "updated_by": "agent", "created_at": NOW, "updated_at": NOW}],
            "agent_sessions": [_session(S_OK, "Taxi forecast"), _session(S_EXPIRED, "Old one", "archived"),
                               _session(S_BROKEN, "Broken blob"), _session(S_NOQUERY, "No messages")],
            "agent_messages": [
                _msg(1, S_OK, "user", "text", {"text": f"my key is {SECRET}"}),
                _msg(2, S_OK, "assistant", "tool_call", {"tool": "bash", "args": {"cmd": "ls", "token": "t0p-s3cret"}}),
                _msg(3, S_OK, "tool", "tool_result", {"blob": True, "bytes": 99999, "preview": "big...", "kind": "tool_result"},
                     f"agents-blobs/{S_OK}/big.json"),
                _msg(4, S_OK, "assistant", "artifact", {"kind": "html", "title": "Chart", "bytes": 12},
                     f"agents-artifacts/{S_OK}/chart.html"),
                _msg(5, S_OK, "assistant", "artifact", {"kind": "markdown", "title": "Notes", "content": "# inline"}),
                _msg(1, S_EXPIRED, "tool", "tool_result", {"blob": True, "bytes": 99999, "preview": "kept preview", "kind": "tool_result"},
                     f"agents-blobs/{S_EXPIRED}/gone.json"),
                _msg(1, S_BROKEN, "tool", "tool_result", {"blob": True, "preview": "p", "kind": "tool_result"},
                     f"agents-blobs/{S_BROKEN}/denied.json"),
            ],
            "agent_runs": [
                {"id": RUN_OK, "workspace_id": UUID(int=9), "agent_slug": "lake-agent", "caller_id": USER,
                 "kind": "invoke", "status": "completed", "tokens_in": 10, "tokens_out": 20,
                 "transcript_key": f"transcripts/{RUN_OK}.json", "error": None, "started_at": NOW,
                 "finished_at": NOW, "duration_ms": 1200},
                {"id": RUN_EXPIRED, "workspace_id": UUID(int=9), "agent_slug": "lake-agent", "caller_id": USER,
                 "kind": "chat", "status": "completed", "tokens_in": 1, "tokens_out": 2,
                 "transcript_key": f"transcripts/{RUN_EXPIRED}.json", "error": None, "started_at": NOW,
                 "finished_at": NOW, "duration_ms": 5},
                {"id": RUN_NONE, "workspace_id": UUID(int=9), "agent_slug": "lake-agent", "caller_id": None,
                 "kind": "invoke", "status": "failed", "tokens_in": 0, "tokens_out": 0, "transcript_key": None,
                 "error": f"upstream said Bearer {JWT}", "started_at": NOW, "finished_at": NOW, "duration_ms": 1}],
            "mcp_registrations": [{"id": UUID(int=7), "scope": "personal", "owner_ref": "o", "workspace_ref": "acme",
                                   "user_id": USER, "service_account_id": None, "name": "github",
                                   "url": "https://mcp.example.com/sse?api_key=q-secret", "auth_kind": "api_key",
                                   "tools_hash": "h", "created_at": NOW, "updated_at": NOW}],
            "mcp_connections": [{"id": UUID(int=8), "registration_id": UUID(int=7), "registration_name": "github",
                                 "workspace_ref": "acme", "user_id": USER, "service_account_id": None, "issuer": None,
                                 "scopes": ["repo"], "expires_at": None, "status": "connected", "exposed_tools": [],
                                 "has_access_token": False, "has_refresh_token": False, "has_api_key": True,
                                 "created_at": NOW, "updated_at": NOW}],
        }

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        self.statements.append(sql)
        table = sql.split("FROM", 1)[1].split()[0]
        if table in self.fail_tables:
            raise RuntimeError(f"relation {table} is broken postgresql://u:pw@db/x")
        rows = self.tables.get(table, [])
        if table == "agent_messages":
            if params[0] == str(S_NOQUERY):
                raise RuntimeError("statement timeout")
            rows = [r for r in rows if str(r["session_id"]) == params[0]]
        return [dict(r) for r in rows]


class FakeStore:
    def __init__(self):
        self.reads: list[str] = []
        self.objects: dict[str, bytes] = {
            f"agents-skills/{SKILL_ID}/v1.tar.gz": _bundle({"SKILL.md": "---\nname: lake-sql\n---\nUse SQL.",
                                                            "scripts/run.sh": f"export KEY={SECRET}\n"}),
            f"agents-skills/{SKILL_BAD}/v1.tar.gz": b"not a tarball",
            f"agents-memory/acme/{USER}/topics/taxi.md/v3.md": b"Taxi trips peak on Fridays.",
            f"agents-blobs/{S_OK}/big.json": json.dumps({"tool": "query_sql", "result": "full result", "password": "pw1"}).encode(),
            f"agents-artifacts/{S_OK}/chart.html": b"<h1>chart</h1>",
            f"foundry-transcripts/transcripts/{RUN_OK}.json": json.dumps(
                {"input": "top 3?", "output": "a, b, c", "headers": {"X-API-Key": SECRET}}).encode(),
        }

    def get(self, ref: str) -> bytes:
        self.reads.append(ref)
        if ref.endswith("denied.json"):
            raise RuntimeError("AccessDenied")
        if ref not in self.objects:
            raise ex.BlobMissing(ref)
        return self.objects[ref]


def _run(tmp_path: Path, db=None, store=None):
    db, store = db or FakeDb(), FakeStore() if store is None else store
    exporter = ex.Exporter(db=db, store=store, tree=ex.Tree(tmp_path))
    return exporter.run(now=NOW), db, store


def _all_text(root: Path) -> str:
    return "\n".join(p.read_text() for p in sorted(root.rglob("*")) if p.is_file())


def test_tree_and_manifest(tmp_path):
    manifest, _, _ = _run(tmp_path)
    on_disk = json.loads((tmp_path / "manifest.json").read_text())
    assert on_disk["counts"] == manifest["counts"]
    assert manifest["counts"] | {"failures": 0} == {"definitions": 1, "skills": 2, "memory_files": 1, "sessions": 3,
                                                    "messages": 7, "artifacts": 2, "runs": 3, "failures": 0}
    d = manifest["definitions"]["items"][0]
    assert d["owner"]["email"] == "ana@example.com" and d["name"] == "Lake Analyst" and d["version"] == 2
    assert d["created_at"] == NOW
    base = tmp_path / d["path"]
    assert json.loads((base / "definition.json").read_text())["slug"] == "lake-analyst"
    assert "You are an analyst." in (base / "AGENT.md").read_text()

    skill = next(i for i in manifest["skills"]["items"] if i["slug"] == "lake-sql")
    assert skill["bundle_status"] == "ok" and skill["files"] == ["SKILL.md", "scripts/run.sh"]
    assert "Use SQL." in (tmp_path / skill["path"] / "files" / "SKILL.md").read_text()

    mem = manifest["memory"]["items"][0]
    assert (tmp_path / mem["file"]).read_text() == "Taxi trips peak on Fridays."
    assert mem["owner"]["email"] == "ana@example.com" and mem["path"] == "topics/taxi.md"

    s = next(i for i in manifest["sessions"]["items"] if i["id"] == S_OK)
    assert s["transcript_status"] == "ok" and s["messages"] == 5 and s["title"] == "Taxi forecast"
    lines = [json.loads(line) for line in (tmp_path / s["path"] / "transcript.jsonl").read_text().splitlines()]
    assert [m["seq"] for m in lines] == [1, 2, 3, 4, 5]
    assert lines[2]["content"]["result"] == "full result" and lines[2]["blob_status"] == "ok"  # blob resolved
    arts = {a["title"]: a for a in s["artifacts"]}
    assert (tmp_path / arts["Chart"]["file"]).read_text() == "<h1>chart</h1>" and arts["Chart"]["storage"] == "object"
    assert (tmp_path / arts["Notes"]["file"]).read_text() == "# inline" and arts["Notes"]["storage"] == "inline"
    assert "Taxi forecast" in (tmp_path / s["path"] / "transcript.md").read_text()
    assert (tmp_path / "README.txt").exists()


def test_only_selects_and_never_reads_credential_values(tmp_path):
    _, db, _ = _run(tmp_path)
    for sql in db.statements:
        assert sql.strip().upper().startswith("SELECT")
        assert not any(w in sql.upper().split() for w in ("INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE"))
        # a credential column may only appear inside an "IS NOT NULL" presence test
        for column in ("access_token_enc", "refresh_token_enc", "api_key_enc", "client_secret_enc", "code_verifier_enc"):
            assert sql.count(column) == sql.count(f"{column} IS NOT NULL")
        assert "client_id" not in sql and "mcp_oauth_states" not in sql and "SELECT *" not in sql


def test_redaction(tmp_path):
    manifest, _, _ = _run(tmp_path)
    text = _all_text(tmp_path)
    for secret in (SECRET, JWT, "hunter2", "t0p-s3cret", "pw1", "q-secret", "u:pw@"):
        assert secret not in text
    d = json.loads((tmp_path / manifest["definitions"]["items"][0]["path"] / "definition.json").read_text())
    assert d["frontmatter"]["env"] == {"WAREHOUSE_PASSWORD": ex.REDACTED}  # the name is kept
    assert d["frontmatter"]["api_key"] == ex.REDACTED and d["frontmatter"]["max_tokens"] == 4000
    regs = json.loads((tmp_path / "context" / "mcp_registrations.json").read_text())
    assert regs[0]["url"] == "https://mcp.example.com/sse" and regs[0]["name"] == "github"
    conns = json.loads((tmp_path / "context" / "mcp_connections.json").read_text())
    assert conns[0]["has_api_key"] is True and not any(k.endswith("_enc") for k in conns[0])
    assert manifest["redaction"]["replacements"] >= 6 and "No secret" in manifest["redaction"]["statement"]
    assert manifest["definitions"]["items"][0]["redactions"] >= 3


def test_expired_and_unreadable_transcripts(tmp_path):
    manifest, _, _ = _run(tmp_path)
    by_id = {i["id"]: i for i in manifest["sessions"]["items"]}
    assert by_id[S_EXPIRED]["transcript_status"] == "expired"
    line = json.loads((tmp_path / by_id[S_EXPIRED]["path"] / "transcript.jsonl").read_text())
    assert line["blob_status"] == "expired" and line["content"]["preview"] == "kept preview"
    assert by_id[S_BROKEN]["transcript_status"] == "unreadable"
    assert by_id[S_NOQUERY]["transcript_status"] == "unreadable" and "path" not in by_id[S_NOQUERY]
    assert manifest["sessions"]["transcripts"] == {"expired": 1, "ok": 1, "unreadable": 2}
    assert manifest["sessions"]["rows"] == 4 and manifest["sessions"]["by_session_status"] == {"active": 3, "archived": 1}


def test_failures_are_recorded_and_the_run_continues(tmp_path):
    db = FakeDb()
    db.fail_tables.add("memory_files")
    manifest, _, _ = _run(tmp_path, db=db)
    kinds = {(f["kind"], f["id"]) for f in manifest["failures"]}
    assert ("skill_bundle", str(SKILL_BAD)) in kinds          # a corrupt bundle
    assert ("session", str(S_NOQUERY)) in kinds               # one session's messages could not be read
    assert ("memory", None) in kinds                          # a whole section failed
    assert any(f["kind"] == "message_blob" for f in manifest["failures"])
    assert manifest["memory"]["query_ok"] is False and manifest["memory"]["rows"] == 0
    # everything else was still exported
    assert manifest["counts"]["definitions"] == 1 and manifest["counts"]["sessions"] == 3
    bad = next(i for i in manifest["skills"]["items"] if i["slug"] == "broken")
    assert bad["bundle_status"] == "unreadable" and (tmp_path / bad["path"] / "skill.json").exists()
    assert manifest["counts"]["failures"] == len(manifest["failures"]) > 0
    assert "pw@" not in json.dumps(manifest["failures"])     # error text is scrubbed too


def test_without_object_storage(tmp_path):
    exporter = ex.Exporter(db=FakeDb(), store=None, tree=ex.Tree(tmp_path))
    manifest = exporter.run(now=NOW)
    assert manifest["object_storage_configured"] is False
    assert manifest["counts"]["definitions"] == 1 and manifest["memory"]["statuses"] == {"unreadable": 1}
    assert manifest["sessions"]["transcripts"] == {"unreadable": 4}


def test_second_run_is_identical_and_leaves_no_temp_files(tmp_path):
    def snapshot() -> dict[str, bytes]:
        return {p.relative_to(tmp_path).as_posix(): p.read_bytes() for p in sorted(tmp_path.rglob("*")) if p.is_file()}

    _, _, store = _run(tmp_path)
    first = snapshot()
    _run(tmp_path)
    second = snapshot()
    assert first == second
    assert not [name for name in second if name.endswith(".tmp-export")]
    assert all(ref in store.objects or ref.endswith(("gone.json", "denied.json", f"{RUN_EXPIRED}.json")) for ref in store.reads)


def test_paths_cannot_escape_the_output_directory(tmp_path):
    db = FakeDb()
    db.tables["memory_files"][0]["path"] = "../../etc/passwd"
    store = FakeStore()
    store.objects[f"agents-skills/{SKILL_ID}/v1.tar.gz"] = _bundle({"../evil.sh": "x"})
    out = tmp_path / "out"
    manifest, _, _ = _run(out, db=db, store=store)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["out"]
    assert {f["kind"] for f in manifest["failures"]} >= {"memory_file", "skill_bundle"}


@pytest.mark.parametrize("code,expected", [("NoSuchKey", ex.BlobMissing), ("AccessDenied", RuntimeError)])
def test_s3_store_tells_missing_from_unreadable(code, expected):
    class _ClientError(Exception):
        response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": 404 if code == "NoSuchKey" else 403}}

    class _Blob:
        def get(self, ref):
            try:
                raise _ClientError("http://minio.internal:9000 said no")
            except _ClientError as e:
                raise RuntimeError(f"blob download failed for {ref}: {e}") from e

    with pytest.raises(expected) as info:
        ex.S3ObjectStore(_Blob()).get("agents-blobs/x")
    assert "minio.internal" not in str(info.value)


def test_runs_and_their_transcripts(tmp_path):
    manifest, _, store = _run(tmp_path)
    runs = manifest["runs"]
    assert runs["rows"] == 3 and runs["transcripts"] == {"expired": 1, "none": 1, "ok": 1}
    by_id = {i["id"]: i for i in runs["items"]}
    ok = by_id[RUN_OK]
    assert ok["caller"]["email"] == "ana@example.com" and ok["agent_slug"] == "lake-agent"
    stored = json.loads((tmp_path / ok["transcript_file"]).read_text())
    assert stored["output"] == "a, b, c" and stored["headers"] == {"X-API-Key": ex.REDACTED}
    assert by_id[RUN_EXPIRED]["transcript_file"] is None
    assert json.loads((tmp_path / by_id[RUN_EXPIRED]["path"] / "run.json").read_text())["transcript_status"] == "expired"
    assert by_id[RUN_NONE]["transcript_status"] == "none" and JWT not in by_id[RUN_NONE]["error"]
    assert f"foundry-transcripts/transcripts/{RUN_OK}.json" in store.reads
    # an expired run transcript is expected, not a failure
    assert not [f for f in manifest["failures"] if f["kind"].startswith("run")]
