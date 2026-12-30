"""Read-only export of Catalyst Agents data before retirement (CAT-386, spec R2).

Writes every agent definition, skill, memory file and session (transcript and
artifacts) into a plain directory tree with a ``manifest.json``::

    python -m services.compute.export_agents --out /tmp/agents-export

Run it inside the ``compute`` pod (the ``api`` pod works too): it needs the
application database env (``APP_DB_*``) and the S3/MinIO env the agent stores
use (``MINIO_*`` or ``S3_*``).

What it guarantees:

* **Read-only.** The database session is opened with
  ``default_transaction_read_only=on`` and only runs ``SELECT``. Object storage
  is only read with ``get_object``; no bucket is created, listed or changed.
* **No secrets.** Credential columns (``*_enc``) are never selected: the export
  says only whether one was stored. Values under secret-looking keys and every
  ``env``/``headers`` value are replaced by ``[REDACTED]`` (names are kept), and
  well-known token shapes are scrubbed from all exported text. The manifest
  counts the replacements per item. Nothing secret is printed.
* **Keeps going.** One failing item is recorded in ``manifest.failures`` and the
  rest is still exported. The exit code is 0 when the export ran, even with
  per-item failures (read the manifest), 1 when nothing could be read at all,
  2 for a configuration error.
* **Safe to run twice.** Paths are derived from ids, every file is written to a
  temporary name and renamed, and nothing is appended. A second run overwrites
  the first with the same content (plus a new ``generated_at``).

Where the data lives (compute schema of the application database, and MinIO):

* definitions: ``agent_definitions`` (frontmatter JSONB + system_prompt).
* skills: ``skills`` rows; the files are a tar.gz at ``bundle_ref``
  (bucket ``agents-skills``, key ``<skill id>/v<version>.tar.gz``).
* memory: ``memory_files`` rows; the body is at ``body_ref`` (bucket
  ``agents-memory``, key ``<workspace>/<principal>/<path>/v<n>.md``). Only the
  current version of each file is referenced and exported.
* sessions: ``agent_sessions``; transcript: ``agent_messages`` ordered by
  ``seq``. A message above the size threshold keeps only a preview in the row
  and its full JSON at ``blob_ref`` (bucket ``agents-blobs``, key
  ``<session id>/<message id>.json``); that bucket has an expiry rule, so those
  payloads may be gone. Then the preview is exported and the transcript is
  marked ``expired``.
* artifacts: ``agent_messages`` rows of kind ``artifact``; the body is at
  ``blob_ref`` (bucket ``agents-artifacts``) or inline in ``content``.
* runs: ``agent_runs``, one row per call of an agent Runtime (invoke or chat).
  The transcript of a run is one JSON object at ``transcript_key`` in the
  bucket ``FOUNDRY_TRANSCRIPT_BUCKET`` (default ``foundry-transcripts``, key
  ``transcripts/<run id>.json``). That bucket deletes objects after 30 days, so
  most of these are gone: the row is exported and the transcript is marked
  ``expired``. A run that never stored a transcript is marked ``none``.
* also exported as context (metadata only): agent Runtimes, MCP registrations
  and connections, settings, tool rules, approval requests, Reactions.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import tarfile
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Optional, Protocol
from urllib.parse import urlsplit, urlunsplit

REDACTED = "[REDACTED]"
EXPORT_FORMAT = 1

STATUS_OK = "ok"
STATUS_EXPIRED = "expired"
STATUS_UNREADABLE = "unreadable"
STATUS_NONE = "none"  # nothing was ever stored


# --------------------------------------------------------------------------- interfaces
class Database(Protocol):
    def query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]: ...


class BlobMissing(Exception):
    """The object does not exist (expired by the bucket's lifecycle rule, or deleted)."""


class ObjectStore(Protocol):
    def get(self, ref: str) -> bytes:
        """Bytes of ``<bucket>/<key>``. Raises :class:`BlobMissing` when the object
        is absent and any other exception when it cannot be read."""
        ...


class PostgresDatabase:
    """One read-only connection; every statement is a SELECT in its own transaction."""

    def __init__(self, uri: str) -> None:
        import psycopg2
        from psycopg2.extras import RealDictCursor

        self._cursor_factory = RealDictCursor
        self._conn = psycopg2.connect(
            uri, options="-c default_transaction_read_only=on -c search_path=compute,public")
        self._conn.set_session(readonly=True)

    def query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        try:
            with self._conn.cursor(cursor_factory=self._cursor_factory) as cur:
                cur.execute(sql, params)
                rows = [dict(r) for r in cur.fetchall()]
            self._conn.rollback()  # nothing to commit; end the transaction
            return rows
        except Exception:
            self._conn.rollback()
            raise

    def close(self) -> None:
        self._conn.close()


class S3ObjectStore:
    """``get_object`` only, through the app's :class:`BlobStore` (same credentials and client)."""

    _MISSING = ("NoSuchKey", "NoSuchBucket", "404", "NotFound")

    def __init__(self, blob_store: Any) -> None:
        self._store = blob_store

    def get(self, ref: str) -> bytes:
        try:
            return self._store.get(ref)
        except Exception as e:
            cause = e.__cause__ or e
            response = getattr(cause, "response", None) or {}
            code = str(response.get("Error", {}).get("Code", ""))
            status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if code in self._MISSING or status == 404:
                raise BlobMissing(ref) from None
            # The wrapped message can carry the endpoint; keep only the error class and code.
            raise RuntimeError(f"{type(cause).__name__}{f' ({code})' if code else ''}") from None


# --------------------------------------------------------------------------- redaction
_SECRET_KEY = re.compile(
    r"(?:^|[^a-z])(?:token|secret|password|passwd|pwd|api[_-]?key|apikey|authorization|credentials?|"
    r"private[_-]?key|access[_-]?key|secret[_-]?key|client[_-]?secret|cookie|bearer|session[_-]?key)(?:$|[^a-z])",
    re.IGNORECASE)
_ALL_VALUES_KEY = re.compile(r"^(?:env|envs|environment|env_vars|headers|secrets)$", re.IGNORECASE)
_TOKEN_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b[sp]k_(?:live|test)_[A-Za-z0-9_-]{8,}"), REDACTED),            # Catalyst service / personal keys
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), REDACTED),                            # provider API keys
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), REDACTED),  # JWT
    (re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), REDACTED),                      # AWS access key id
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), REDACTED),                       # GitHub tokens
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), REDACTED),                     # Slack tokens
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL), REDACTED),
    (re.compile(r"(?i)(bearer\s+)(?!\[REDACTED\])[A-Za-z0-9._~+/-]{16,}=*"), r"\g<1>" + REDACTED),
    (re.compile(r"(://)[^/\s:@]+:[^/\s@]+(@)"), r"\g<1>" + REDACTED + r"\g<2>"),   # user:password@ in URLs
    (re.compile(r"(?i)([?&](?:token|key|api_key|apikey|access_token|secret|password)=)(?!\[REDACTED\])[^&\s\"']+"),
     r"\g<1>" + REDACTED),
]


class Redactor:
    """Counts what it replaces so the manifest can say where redaction happened."""

    def __init__(self) -> None:
        self.count = 0

    def text(self, value: str) -> str:
        for pattern, replacement in _TOKEN_PATTERNS:
            value, n = pattern.subn(replacement, value)
            self.count += n
        return value

    def _blank(self, value: Any) -> Any:
        """Replace every leaf of a value, keeping names (dict keys) and list lengths."""
        if isinstance(value, dict):
            return {str(k): self._blank(v) for k, v in value.items()}
        if isinstance(value, list):
            # ["KEY=value", ...] keeps the name before '='
            out = []
            for item in value:
                if isinstance(item, str) and "=" in item:
                    self.count += 1
                    out.append(f"{item.split('=', 1)[0]}={REDACTED}")
                else:
                    out.append(self._blank(item))
            return out
        if value is None or isinstance(value, bool):
            return value
        self.count += 1
        return REDACTED

    def data(self, value: Any) -> Any:
        if isinstance(value, dict):
            out: dict[str, Any] = {}
            for k, v in value.items():
                key = str(k)
                if _ALL_VALUES_KEY.match(key) and isinstance(v, (dict, list)):
                    out[key] = self._blank(v)
                elif _SECRET_KEY.search(key) and isinstance(v, (str, dict, list)) and v:
                    out[key] = self._blank(v)
                else:
                    out[key] = self.data(v)
            return out
        if isinstance(value, list):
            return [self.data(v) for v in value]
        if isinstance(value, str):
            return self.text(value)
        return value


def _safe_url(url: Any, redactor: Redactor) -> Any:
    """Scheme, host and path only: a query string or userinfo can carry a key."""
    if not isinstance(url, str):
        return url
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        if parts.query or parts.fragment or parts.username or parts.password:
            redactor.count += 1
        return urlunsplit((parts.scheme, host, parts.path, "", ""))
    except ValueError:
        redactor.count += 1
        return REDACTED


# --------------------------------------------------------------------------- files
def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (bytes, memoryview)):
        return f"<{len(bytes(value))} bytes>"
    if isinstance(value, (set, tuple)):
        return list(value)
    return str(value)


def _dumps(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True, default=_jsonable, ensure_ascii=False) + "\n"


_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _segment(value: Any, fallback: str = "none") -> str:
    """One safe path segment (no separators, no leading dot)."""
    s = _UNSAFE.sub("_", str(value) if value is not None else "").strip("._")
    return s[:120] or fallback


def _relative_path(path: str) -> Optional[Path]:
    """A stored relative path as a safe relative Path; None if it tries to escape."""
    parts = [p for p in str(path).replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts) or str(path).startswith("/"):
        return None
    return Path(*[_segment(p, "_") for p in parts])


class Tree:
    """The output directory. Atomic writes; tracks what this run wrote."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.written: list[str] = []

    def write(self, rel: Path | str, data: bytes | str) -> str:
        rel = Path(rel)
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp-export")
        tmp.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
        os.replace(tmp, target)
        name = rel.as_posix()
        self.written.append(name)
        return name

    def write_json(self, rel: Path | str, value: Any) -> str:
        return self.write(rel, _dumps(value))


# --------------------------------------------------------------------------- export
@dataclass
class Exporter:
    db: Database
    store: Optional[ObjectStore]
    tree: Tree
    log: Callable[[str], None] = lambda _m: None
    failures: list[dict[str, Any]] = field(default_factory=list)
    _users: dict[str, dict[str, Any]] = field(default_factory=dict)
    _service_accounts: dict[str, str] = field(default_factory=dict)
    sections_read: int = 0

    # ------------------------------------------------------------- helpers
    def _fail(self, kind: str, item_id: Any, name: Any, error: Exception | str) -> None:
        message = error if isinstance(error, str) else f"{type(error).__name__}: {error}"
        # An error message is free text from a driver: scrub it like any other text.
        self.failures.append({"kind": kind, "id": str(item_id) if item_id is not None else None,
                              "name": str(name) if name is not None else None,
                              "error": Redactor().text(message)[:500]})
        self.log(f"  failed: {kind} {item_id if item_id is not None else ''} ({type(error).__name__ if not isinstance(error, str) else 'error'})")

    def _rows(self, kind: str, sql: str, params: tuple = ()) -> Optional[list[dict[str, Any]]]:
        """Rows of one section, or None (recorded) when the query fails."""
        try:
            rows = self.db.query(sql, params)
        except Exception as e:
            self._fail(kind, None, "query", e)
            return None
        self.sections_read += 1
        return rows

    def _load_principals(self) -> None:
        for r in self._rows("users", "SELECT id, email, display_name FROM public.users") or []:
            self._users[str(r["id"])] = {"email": r.get("email"), "display_name": r.get("display_name")}
        for r in self._rows("service_accounts", "SELECT id, name FROM public.service_accounts") or []:
            self._service_accounts[str(r["id"])] = r.get("name")

    def _owner(self, row: dict[str, Any], user_key: str = "user_id") -> dict[str, Any]:
        uid, said = row.get(user_key), row.get("service_account_id")
        if uid is not None:
            u = self._users.get(str(uid), {})
            return {"type": "user", "id": str(uid), "email": u.get("email"), "name": u.get("display_name")}
        if said is not None:
            return {"type": "service_account", "id": str(said), "name": self._service_accounts.get(str(said))}
        return {"type": "none", "id": None}

    def _get_blob(self, ref: str) -> tuple[str, Optional[bytes], Optional[str]]:
        """(status, bytes, error) for one object reference."""
        if self.store is None:
            return STATUS_UNREADABLE, None, "object storage is not configured"
        try:
            return STATUS_OK, self.store.get(ref), None
        except BlobMissing:
            return STATUS_EXPIRED, None, "object not found (expired or deleted)"
        except Exception as e:
            return STATUS_UNREADABLE, None, Redactor().text(f"{type(e).__name__}: {e}")[:300]

    # ------------------------------------------------------------- definitions
    def export_definitions(self) -> dict[str, Any]:
        rows = self._rows("definitions", """
            SELECT id, scope, owner_ref, workspace_ref, user_id, service_account_id, slug, version, frontmatter,
                   system_prompt, source, created_by, created_at, deprecated_at
            FROM agent_definitions ORDER BY scope, owner_ref NULLS FIRST, slug, version, id""")
        items: list[dict[str, Any]] = []
        for r in rows or []:
            try:
                red = Redactor()
                fm = red.data(r.get("frontmatter") or {})
                prompt = red.text(r.get("system_prompt") or "")
                base = Path("definitions") / _segment(r["scope"]) / f"{_segment(r['slug'])}-v{r['version']}-{r['id']}"
                owner = self._owner(r)
                record = {"id": r["id"], "scope": r["scope"], "slug": r["slug"], "version": r["version"],
                          "name": fm.get("name") if isinstance(fm, dict) else None, "owner": owner,
                          "owner_ref": r.get("owner_ref"), "workspace_ref": r.get("workspace_ref"),
                          "source": r.get("source"), "created_by": r.get("created_by"),
                          "created_at": r.get("created_at"), "deprecated_at": r.get("deprecated_at"),
                          "frontmatter": fm, "system_prompt": prompt}
                self.tree.write_json(base / "definition.json", record)
                front = _dumps(fm).rstrip("\n")
                self.tree.write(base / "AGENT.md", f"---\n{front}\n---\n\n{prompt}\n")
                items.append({k: record[k] for k in ("id", "scope", "slug", "version", "name", "owner", "workspace_ref",
                                                     "source", "created_at", "deprecated_at")}
                             | {"path": base.as_posix(), "redactions": red.count})
            except Exception as e:
                self._fail("definition", r.get("id"), r.get("slug"), e)
        return {"rows": len(rows or []), "exported": len(items), "query_ok": rows is not None,
                "families": len({(i["scope"], str(i["owner"].get("id")), i["workspace_ref"], i["slug"]) for i in items}),
                "items": items}

    # ------------------------------------------------------------- skills
    def export_skills(self) -> dict[str, Any]:
        rows = self._rows("skills", """
            SELECT id, scope, owner_ref, workspace_ref, user_id, service_account_id, slug, version, frontmatter,
                   bundle_ref, source, created_by, created_at, deprecated_at
            FROM skills ORDER BY scope, owner_ref NULLS FIRST, slug, version, id""")
        items: list[dict[str, Any]] = []
        for r in rows or []:
            try:
                red = Redactor()
                fm = red.data(r.get("frontmatter") or {})
                base = Path("skills") / _segment(r["scope"]) / f"{_segment(r['slug'])}-v{r['version']}-{r['id']}"
                files: list[str] = []
                bundle_status, bundle_error = "none", None
                if r.get("bundle_ref"):
                    bundle_status, blob, bundle_error = self._get_blob(r["bundle_ref"])
                    if blob is not None:
                        try:
                            files = self._unpack_skill(blob, base / "files", red)
                        except Exception as e:
                            bundle_status, bundle_error = STATUS_UNREADABLE, f"{type(e).__name__}: {e}"[:300]
                    if bundle_status != STATUS_OK:
                        self._fail("skill_bundle", r["id"], r["slug"], bundle_error or bundle_status)
                record = {"id": r["id"], "scope": r["scope"], "slug": r["slug"], "version": r["version"],
                          "name": fm.get("name") if isinstance(fm, dict) else None, "owner": self._owner(r),
                          "owner_ref": r.get("owner_ref"), "workspace_ref": r.get("workspace_ref"),
                          "source": r.get("source"), "created_by": r.get("created_by"),
                          "created_at": r.get("created_at"), "deprecated_at": r.get("deprecated_at"),
                          "frontmatter": fm, "bundle_ref": r.get("bundle_ref"), "bundle_status": bundle_status,
                          "bundle_error": bundle_error, "files": files}
                self.tree.write_json(base / "skill.json", record)
                items.append({k: record[k] for k in ("id", "scope", "slug", "version", "name", "owner", "workspace_ref",
                                                     "source", "created_at", "deprecated_at", "bundle_status", "files")}
                             | {"path": base.as_posix(), "redactions": red.count})
            except Exception as e:
                self._fail("skill", r.get("id"), r.get("slug"), e)
        return {"rows": len(rows or []), "exported": len(items), "query_ok": rows is not None,
                "families": len({(i["scope"], str(i["owner"].get("id")), i["workspace_ref"], i["slug"]) for i in items}),
                "bundles": _tally(i["bundle_status"] for i in items), "items": items}

    def _unpack_skill(self, blob: bytes, base: Path, red: Redactor) -> list[str]:
        names: list[str] = []
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                rel = _relative_path(member.name)
                if rel is None:
                    raise ValueError("bundle member path escapes the bundle")
                fh = tar.extractfile(member)
                text = (fh.read() if fh else b"").decode("utf-8", "replace")
                self.tree.write(base / rel, red.text(text))
                names.append(rel.as_posix())
        return sorted(names)

    # ------------------------------------------------------------- memory
    def export_memory(self) -> dict[str, Any]:
        rows = self._rows("memory", """
            SELECT id, workspace_ref, user_id, service_account_id, path, body_ref, version, size_bytes, updated_by,
                   created_at, updated_at
            FROM memory_files ORDER BY workspace_ref, COALESCE(user_id, service_account_id), path""")
        items: list[dict[str, Any]] = []
        for r in rows or []:
            try:
                red = Redactor()
                owner = self._owner(r)
                rel = _relative_path(r["path"])
                if rel is None:
                    raise ValueError("memory path is not a safe relative path")
                base = Path("memory") / _segment(r["workspace_ref"]) / _segment(owner.get("id"))
                status, blob, error = self._get_blob(r["body_ref"])
                file_path = None
                if blob is not None:
                    file_path = self.tree.write(base / "files" / rel, red.text(blob.decode("utf-8", "replace")))
                else:
                    self._fail("memory_file", r["id"], r["path"], error or status)
                item = {"id": r["id"], "path": r["path"], "workspace_ref": r["workspace_ref"], "owner": owner,
                        "version": r.get("version"), "size_bytes": r.get("size_bytes"), "updated_by": r.get("updated_by"),
                        "created_at": r.get("created_at"), "updated_at": r.get("updated_at"), "body_ref": r["body_ref"],
                        "status": status, "error": error, "file": file_path, "redactions": red.count}
                self.tree.write_json(base / "meta" / f"{r['id']}.json", item)
                items.append(item)
            except Exception as e:
                self._fail("memory_file", r.get("id"), r.get("path"), e)
        return {"rows": len(rows or []), "exported": sum(1 for i in items if i["status"] == STATUS_OK),
                "query_ok": rows is not None, "statuses": _tally(i["status"] for i in items), "items": items}

    # ------------------------------------------------------------- sessions
    def export_sessions(self) -> dict[str, Any]:
        rows = self._rows("sessions", """
            SELECT s.id, s.runtime_id, s.workspace_ref, s.user_id, s.service_account_id, s.agent_definition_id,
                   s.agent_version, s.project_ref, s.title, s.status, s.forked_from_message_id, s.created_at,
                   s.last_turn_at, d.slug AS agent_slug, d.scope AS agent_scope
            FROM agent_sessions s LEFT JOIN agent_definitions d ON d.id = s.agent_definition_id
            ORDER BY s.created_at, s.id""")
        items: list[dict[str, Any]] = []
        for r in rows or []:
            try:
                items.append(self._export_session(r))
            except Exception as e:
                self._fail("session", r.get("id"), r.get("title"), e)
                items.append({"id": r.get("id"), "title": r.get("title"), "owner": self._owner(r),
                              "workspace_ref": r.get("workspace_ref"), "status": r.get("status"),
                              "created_at": r.get("created_at"), "last_turn_at": r.get("last_turn_at"),
                              "transcript_status": STATUS_UNREADABLE, "error": f"{type(e).__name__}"})
        return {"rows": len(rows or []), "exported": sum(1 for i in items if "path" in i),
                "query_ok": rows is not None,
                "by_session_status": _tally(i.get("status") for i in items),
                "transcripts": _tally(i["transcript_status"] for i in items),
                "messages": sum(i.get("messages", 0) for i in items),
                "artifacts": sum(len(i.get("artifacts", [])) for i in items),
                "artifact_statuses": _tally(a["status"] for i in items for a in i.get("artifacts", [])),
                "items": items}

    def _export_session(self, r: dict[str, Any]) -> dict[str, Any]:
        sid = r["id"]
        red = Redactor()
        base = Path("sessions") / str(sid)
        owner = self._owner(r)
        meta = {"id": sid, "title": red.text(r["title"]) if r.get("title") else None, "status": r.get("status"),
                "workspace_ref": r.get("workspace_ref"), "project_ref": r.get("project_ref"), "owner": owner,
                "runtime_id": r.get("runtime_id"), "agent_definition_id": r.get("agent_definition_id"),
                "agent_slug": r.get("agent_slug"), "agent_scope": r.get("agent_scope"),
                "agent_version": r.get("agent_version"), "forked_from_message_id": r.get("forked_from_message_id"),
                "created_at": r.get("created_at"), "last_turn_at": r.get("last_turn_at")}
        messages = self.db.query("""
            SELECT id, parent_message_id, turn_id, seq, role, kind, content, blob_ref, usage, created_at
            FROM agent_messages WHERE session_id = %s ORDER BY seq""", (str(sid),))
        lines: list[str] = []
        readable: list[str] = [f"# {meta['title'] or 'Untitled session'}", "",
                               f"Session {sid} · {owner.get('email') or owner.get('name') or owner.get('id')} · "
                               f"{_jsonable(r.get('created_at')) if r.get('created_at') else ''}", ""]
        artifacts: list[dict[str, Any]] = []
        blobs = {STATUS_OK: 0, STATUS_EXPIRED: 0, STATUS_UNREADABLE: 0}
        for m in messages:
            content = m.get("content") if isinstance(m.get("content"), dict) else {"value": m.get("content")}
            kind, ref = str(m.get("kind")), m.get("blob_ref")
            blob_status = None
            if kind == "artifact":
                artifacts.append(self._export_artifact(sid, m, content, base, red))
                content = {k: v for k, v in content.items() if k != "content"}
            elif ref:
                blob_status, blob, error = self._get_blob(ref)
                blobs[blob_status] += 1
                if blob is not None:
                    try:
                        loaded = json.loads(blob.decode("utf-8", "replace"))
                        content = loaded if isinstance(loaded, dict) else {"value": loaded}
                    except ValueError:
                        blob_status, error = STATUS_UNREADABLE, "stored payload is not JSON"
                        blobs[STATUS_OK] -= 1
                        blobs[STATUS_UNREADABLE] += 1
                if blob_status != STATUS_OK:
                    self._fail("message_blob", m["id"], f"session {sid} seq {m.get('seq')}", error or blob_status)
            content = red.data(content)
            entry = {"id": m["id"], "seq": m.get("seq"), "role": m.get("role"), "kind": kind,
                     "turn_id": m.get("turn_id"), "parent_message_id": m.get("parent_message_id"),
                     "created_at": m.get("created_at"), "content": content, "usage": m.get("usage"),
                     "blob_ref": ref, "blob_status": blob_status}
            lines.append(json.dumps(entry, sort_keys=True, default=_jsonable, ensure_ascii=False))
            readable.extend(_readable(entry))
        if blobs[STATUS_UNREADABLE]:
            transcript_status = STATUS_UNREADABLE
        elif blobs[STATUS_EXPIRED]:
            transcript_status = STATUS_EXPIRED
        else:
            transcript_status = STATUS_OK
        meta.update({"messages": len(messages), "transcript_status": transcript_status,
                     "offloaded_payloads": blobs, "artifacts": artifacts, "redactions": red.count})
        self.tree.write(base / "transcript.jsonl", "".join(line + "\n" for line in lines))
        self.tree.write(base / "transcript.md", "\n".join(readable) + "\n")
        self.tree.write_json(base / "session.json", meta)
        return {"id": sid, "title": meta["title"], "owner": owner, "workspace_ref": r.get("workspace_ref"),
                "status": r.get("status"), "agent_slug": r.get("agent_slug"), "created_at": r.get("created_at"),
                "last_turn_at": r.get("last_turn_at"), "messages": len(messages),
                "transcript_status": transcript_status, "offloaded_payloads": blobs, "artifacts": artifacts,
                "path": base.as_posix(), "redactions": red.count}

    _ARTIFACT_SUFFIX = {"html": ".html", "svg": ".svg", "markdown": ".md", "code": ".txt"}

    def _export_artifact(self, sid: Any, m: dict[str, Any], content: dict[str, Any], base: Path, red: Redactor) -> dict[str, Any]:
        kind = str(content.get("kind") or "")
        suffix = self._ARTIFACT_SUFFIX.get(kind, ".txt")
        item = {"message_id": m["id"], "seq": m.get("seq"), "title": content.get("title"), "kind": kind,
                "language": content.get("language"), "bytes": content.get("bytes"), "created_at": m.get("created_at"),
                "truncated": bool(content.get("truncated")), "blob_ref": m.get("blob_ref"), "file": None, "error": None}
        body: Optional[str] = None
        if m.get("blob_ref"):
            item["status"], blob, item["error"] = self._get_blob(m["blob_ref"])
            item["storage"] = "object"
            if blob is not None:
                body = blob.decode("utf-8", "replace")
        elif isinstance(content.get("content"), str):
            item["status"], item["storage"], body = STATUS_OK, "inline", content["content"]
        else:
            item["status"], item["storage"], item["error"] = STATUS_UNREADABLE, "none", "no body in the record"
        if body is not None:
            item["file"] = self.tree.write(base / "artifacts" / f"{m['id']}{suffix}", red.text(body))
        else:
            self._fail("artifact", m["id"], f"session {sid}: {content.get('title')}", item["error"] or item["status"])
        return item

    # ------------------------------------------------------------- context (metadata only)
    def export_context(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        red = Redactor()

        def section(name: str, sql: str, shape: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
            rows = self._rows(name, sql)
            shaped: list[dict[str, Any]] = []
            for r in rows or []:
                try:
                    shaped.append(shape(r))
                except Exception as e:
                    self._fail(name, r.get("id"), r.get("name"), e)
            path = self.tree.write_json(Path("context") / f"{name}.json", shaped) if rows is not None else None
            out[name] = {"rows": len(rows or []), "query_ok": rows is not None, "path": path}

        section("agent_runtimes", """
            SELECT id, slug, name, description, status, type::text AS type, workspace_ref, project_ref, owner_id,
                   agent_state, agent_exit_code, agent_output, agent_reaction_id, agent_correlation_id,
                   agent_started_at, agent_finished_at, created_at
            FROM compute_workspaces WHERE type::text = 'agent' ORDER BY created_at, id""",
                lambda r: {**{k: v for k, v in r.items() if k not in ("owner_id", "agent_output", "description")},
                           "description": red.text(r["description"]) if r.get("description") else None,
                           "agent_output": red.text(r["agent_output"]) if r.get("agent_output") else None,
                           "owner": self._owner(r, "owner_id")})
        section("mcp_registrations", """
            SELECT id, scope, owner_ref, workspace_ref, user_id, service_account_id, name, url, auth_kind, tools_hash,
                   created_at, updated_at
            FROM mcp_registrations ORDER BY workspace_ref, name, id""",
                lambda r: {**{k: v for k, v in r.items() if k not in ("user_id", "service_account_id", "url")},
                           "url": _safe_url(r.get("url"), red), "owner": self._owner(r)})
        section("mcp_connections", """
            SELECT c.id, c.registration_id, g.name AS registration_name, c.workspace_ref, c.user_id,
                   c.service_account_id, c.issuer, c.scopes, c.expires_at, c.status, c.exposed_tools,
                   (c.access_token_enc IS NOT NULL) AS has_access_token,
                   (c.refresh_token_enc IS NOT NULL) AS has_refresh_token,
                   (c.api_key_enc IS NOT NULL) AS has_api_key, c.created_at, c.updated_at
            FROM mcp_connections c LEFT JOIN mcp_registrations g ON g.id = c.registration_id
            ORDER BY c.workspace_ref, g.name, c.id""",
                lambda r: {**{k: v for k, v in r.items() if k not in ("user_id", "service_account_id", "issuer")},
                           "issuer": _safe_url(r.get("issuer"), red), "owner": self._owner(r)})
        section("mcp_oauth_clients", """
            SELECT o.id, o.registration_id, g.name AS registration_name, o.issuer, o.auth_method,
                   (o.client_secret_enc IS NOT NULL) AS has_client_secret, o.created_at, o.updated_at
            FROM mcp_oauth_clients o LEFT JOIN mcp_registrations g ON g.id = o.registration_id
            ORDER BY g.name, o.id""",
                lambda r: {**r, "issuer": _safe_url(r.get("issuer"), red)})
        section("agent_service_accounts", """
            SELECT workspace_ref, service_account_id, (api_key_enc IS NOT NULL) AS has_api_key, created_by, created_at
            FROM agent_service_accounts ORDER BY workspace_ref""",
                lambda r: {**r, "service_account_name": self._service_accounts.get(str(r.get("service_account_id")))})
        section("user_settings", """
            SELECT id, user_id, workspace_ref, default_agent_id, default_model, approval_mode, enabled_skills,
                   disabled_skills, enabled_connections, ui_prefs, created_at, updated_at
            FROM agent_user_settings ORDER BY workspace_ref NULLS FIRST, user_id""",
                lambda r: {**{k: v for k, v in r.items() if k not in ("user_id", "ui_prefs")},
                           "ui_prefs": red.data(r.get("ui_prefs")), "owner": self._owner(r)})
        section("workspace_defaults", """
            SELECT workspace_ref, default_agent_id, default_model, approval_mode, enabled_skills, disabled_skills,
                   enabled_connections, ui_prefs, set_by, created_at, updated_at
            FROM agent_workspace_defaults ORDER BY workspace_ref""",
                lambda r: {**{k: v for k, v in r.items() if k != "ui_prefs"}, "ui_prefs": red.data(r.get("ui_prefs"))})
        section("tool_rules", """
            SELECT id, scope, scope_ref, workspace_ref, user_id, service_account_id, effect, tool_glob, arg_pattern,
                   created_by, created_at
            FROM tool_rules ORDER BY scope, workspace_ref NULLS FIRST, tool_glob, id""",
                lambda r: {**{k: v for k, v in r.items() if k not in ("user_id", "service_account_id", "arg_pattern")},
                           "arg_pattern": red.text(r["arg_pattern"]) if r.get("arg_pattern") else None,
                           "owner": self._owner(r)})
        section("approval_requests", """
            SELECT id, session_id, workspace_ref, user_id, service_account_id, turn_id, call_id, request_id, tool,
                   args, risk, status, expires_at, decided_by, decided_at, created_at
            FROM approval_requests ORDER BY created_at, id""",
                lambda r: {**{k: v for k, v in r.items() if k not in ("user_id", "service_account_id", "args")},
                           "args": red.data(r.get("args")), "owner": self._owner(r)})
        section("reactions", """
            SELECT id, name, description, status, disarmed_reason, match, dispatch, guardrails, spawn_count,
                   last_triggered_at, owner_id, created_at, updated_at
            FROM reactions ORDER BY created_at, id""",
                lambda r: {**{k: v for k, v in r.items() if k not in ("owner_id", "match", "dispatch", "guardrails")},
                           "match": red.data(r.get("match")), "dispatch": red.data(r.get("dispatch")),
                           "guardrails": red.data(r.get("guardrails")), "owner": self._owner(r, "owner_id")})
        out["redactions"] = red.count
        return out

    # ------------------------------------------------------------- runs
    def export_runs(self, transcript_bucket: Optional[str] = None) -> dict[str, Any]:
        """Calls of agent Runtimes (``agent_runs``) and the transcript each one stored."""
        bucket = transcript_bucket or os.getenv("FOUNDRY_TRANSCRIPT_BUCKET", "foundry-transcripts")
        rows = self._rows("runs", """
            SELECT id, workspace_id, agent_slug, caller_id, kind, status, tokens_in, tokens_out, transcript_key,
                   error, started_at, finished_at, duration_ms
            FROM agent_runs ORDER BY started_at, id""")
        items: list[dict[str, Any]] = []
        for r in rows or []:
            try:
                red = Redactor()
                base = Path("runs") / _segment(r["id"])
                key = r.get("transcript_key")
                status, error, file_path = STATUS_NONE, None, None
                if key:
                    status, blob, error = self._get_blob(f"{bucket}/{key}")
                    if blob is not None:
                        text = blob.decode("utf-8", "replace")
                        try:
                            text = _dumps(red.data(json.loads(text)))
                        except ValueError:
                            pass  # not JSON: keep it as text
                        file_path = self.tree.write(base / "transcript.json", red.text(text))
                    elif status == STATUS_UNREADABLE:
                        self._fail("run_transcript", r["id"], r.get("agent_slug"), error or status)
                item = {"id": r["id"], "agent_slug": r.get("agent_slug"), "runtime_id": r.get("workspace_id"),
                        "caller": self._owner(r, "caller_id"), "kind": r.get("kind"), "status": r.get("status"),
                        "tokens_in": r.get("tokens_in"), "tokens_out": r.get("tokens_out"),
                        "error": red.text(r["error"]) if r.get("error") else None,
                        "started_at": r.get("started_at"), "finished_at": r.get("finished_at"),
                        "duration_ms": r.get("duration_ms"), "transcript_key": key,
                        "transcript_status": status, "transcript_error": error, "transcript_file": file_path,
                        "path": base.as_posix(), "redactions": red.count}
                self.tree.write_json(base / "run.json", item)
                items.append(item)
            except Exception as e:
                self._fail("run", r.get("id"), r.get("agent_slug"), e)
        return {"rows": len(rows or []), "exported": len(items), "query_ok": rows is not None,
                "transcript_bucket": bucket, "transcripts": _tally(i["transcript_status"] for i in items),
                "by_run_status": _tally(i["status"] for i in items), "items": items}

    # ------------------------------------------------------------- run
    def run(self, *, now: Optional[datetime] = None) -> dict[str, Any]:
        self.log("reading users and service accounts")
        self._load_principals()
        self.log("exporting definitions")
        definitions = self.export_definitions()
        self.log("exporting skills")
        skills = self.export_skills()
        self.log("exporting memory files")
        memory = self.export_memory()
        self.log("exporting sessions, transcripts and artifacts")
        sessions = self.export_sessions()
        self.log("exporting agent Runtime runs and their transcripts")
        runs = self.export_runs()
        self.log("exporting context (runtimes, MCP, settings, rules, approvals, reactions)")
        context = self.export_context()
        manifest = {
            "export": "catalyst-agents", "format": EXPORT_FORMAT, "ticket": "CAT-386",
            "generated_at": (now or datetime.now(timezone.utc)).isoformat(),
            "object_storage_configured": self.store is not None,
            "counts": {
                "definitions": definitions["exported"], "skills": skills["exported"],
                "memory_files": memory["exported"], "sessions": sessions["exported"],
                "messages": sessions["messages"], "artifacts": sessions["artifacts"],
                "runs": runs["exported"],
                "failures": len(self.failures),
            },
            "redaction": {
                "statement": (
                    "No secret is in this export. Stored credentials (MCP access tokens, refresh tokens, API keys, "
                    "OAuth client secrets and ids, PKCE verifiers, the agent service-account key, Runtime access "
                    "tokens) were never read: only whether one exists is recorded (has_*). Runtime environment "
                    "values and pod secrets are not part of the export. In exported JSON, string values under "
                    "secret-looking keys and every value under env/headers/secrets keys are replaced by "
                    f"{REDACTED} with the names kept. In all exported text (prompts, transcripts, skill files, "
                    "memory files, artifacts) well-known token shapes (API keys, JWTs, bearer values, private "
                    "keys, credentials in URLs) are replaced by the same marker; this text scrub is by pattern "
                    "and cannot recognise an unusual secret a person pasted into a conversation. URLs of MCP "
                    "servers are reduced to scheme, host and path."),
                "marker": REDACTED,
                "replacements": (sum(i.get("redactions", 0) for s in (definitions, skills, memory, sessions, runs) for i in s["items"])
                                 + context.get("redactions", 0)),
            },
            "definitions": definitions, "skills": skills, "memory": memory, "sessions": sessions,
            "runs": runs,
            "context": context, "failures": self.failures,
        }
        self.tree.write_json("manifest.json", manifest)
        self.tree.write("README.txt", _README)
        return manifest


def _tally(values: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        out[str(v)] = out.get(str(v), 0) + 1
    return dict(sorted(out.items()))


def _readable(entry: dict[str, Any]) -> list[str]:
    """A message as a few lines of Markdown, for a person skimming the transcript."""
    c, kind, role = entry["content"], entry["kind"], entry["role"]
    note = f" _(full payload {entry['blob_status']}; preview only)_" if entry["blob_status"] in (STATUS_EXPIRED, STATUS_UNREADABLE) else ""
    if kind == "text":
        text = c.get("text") if "text" in c else c.get("preview", "")
        return [f"## {role}{note}", "", str(text), ""]
    if kind == "tool_call":
        return [f"**tool call** `{c.get('tool')}`{note}", "", "```json",
                json.dumps(c.get("args", c.get("preview")), indent=2, default=_jsonable, ensure_ascii=False), "```", ""]
    if kind == "tool_result":
        result = c.get("result", c.get("preview"))
        body = result if isinstance(result, str) else json.dumps(result, indent=2, default=_jsonable, ensure_ascii=False)
        return [f"**tool result** `{c.get('tool')}`{' (error)' if c.get('is_error') else ''}{note}", "", "```", str(body), "```", ""]
    if kind == "artifact":
        return [f"**artifact** {c.get('title')} ({c.get('kind')}): see artifacts/{entry['id']}", ""]
    return [f"_{kind}: {json.dumps(c, default=_jsonable, ensure_ascii=False)}_", ""]


_README = """Catalyst Agents export (CAT-386)

manifest.json           counts, every item with id, name, owner and dates, the
                        status of every transcript, the failures and the
                        redaction statement. Start here.
definitions/<scope>/<slug>-v<version>-<id>/
    definition.json     the row: frontmatter, system prompt, owner, dates
    AGENT.md            the same as frontmatter + prompt, for reading
skills/<scope>/<slug>-v<version>-<id>/
    skill.json          the row and the list of files
    files/              the unpacked bundle (SKILL.md, scripts/, resources/)
memory/<workspace>/<principal id>/
    files/<path>        the current body of each memory file
    meta/<id>.json      the row
sessions/<session id>/
    session.json        the session, its owner, agent and artifact list
    transcript.jsonl    one message per line, in order
    transcript.md       the same, for reading
    artifacts/          artifact bodies, named by message id
runs/<run id>/
    run.json            one call of an agent Runtime: agent, caller, status, tokens
    transcript.json     what that call stored, when it is still in object storage
context/*.json          agent Runtimes, MCP registrations and connections,
                        settings, tool rules, approval requests, Reactions
                        (metadata only; no credential is exported)

Transcript status: ok = every stored payload was read; expired = at least one
large payload was no longer in object storage, its preview (first 1,000
characters) is exported instead; unreadable = at least one payload could not
be read for another reason (see failures in manifest.json). For runs, expired
is the expected status after 30 days and none means no transcript was stored.
"""


# --------------------------------------------------------------------------- command line
def _build_store() -> Optional[ObjectStore]:
    from core.compute.agent_blobs import BlobConfig, BlobStore
    cfg = BlobConfig.from_env()
    return S3ObjectStore(BlobStore(cfg)) if cfg is not None else None


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m services.compute.export_agents", description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--out", required=True, help="directory to write the export into (created if absent)")
    parser.add_argument("--quiet", action="store_true", help="print only the final summary")
    args = parser.parse_args(argv)

    def log(message: str) -> None:
        if not args.quiet:
            print(message, file=sys.stderr, flush=True)

    from config.settings import get_app_db_uri
    uri = get_app_db_uri()
    if not uri:
        print("error: the application database is not configured (APP_DB_* env)", file=sys.stderr)
        return 2
    try:
        db = PostgresDatabase(uri)
    except Exception as e:  # the driver's message can include the connection string
        print(f"error: could not connect to the application database ({type(e).__name__})", file=sys.stderr)
        return 2
    store = _build_store()
    if store is None:
        log("warning: no S3/MinIO credentials in the environment; skill files, memory bodies, large payloads and "
            "stored artifacts will be recorded as unreadable")
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    exporter = Exporter(db=db, store=store, tree=Tree(out), log=log)
    try:
        manifest = exporter.run()
    finally:
        db.close()
    c = manifest["counts"]
    print(f"export written to {out}")
    print(f"definitions={c['definitions']} skills={c['skills']} memory_files={c['memory_files']} "
          f"sessions={c['sessions']} messages={c['messages']} artifacts={c['artifacts']} runs={c['runs']} "
          f"failures={c['failures']}")
    print(f"session transcripts: {manifest['sessions']['transcripts']}")
    print(f"run transcripts: {manifest['runs']['transcripts']}")
    if exporter.sections_read == 0:
        print("error: nothing could be read; see failures in manifest.json", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
