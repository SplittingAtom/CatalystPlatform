"""Agent memory files, layer 4 of spec fc2ee8af D11 (ticket acdd983d).

Per (user, workspace): a ``MEMORY.md`` index capped at :data:`MAX_INDEX_LINES`
lines plus typed topic files under ``topics/``. Postgres (``memory_files``) +
MinIO are the record; the PV copy under ``/home/workspace/.pi/memory`` is
materialized at wake and the index is appended to the Pi system prompt. The
agent writes through the gated ``remember(type, title, body)`` tool; the user
edits in the UI. Everything here is pure: validation, path rules and the
``remember`` transformation (new index text + topic file), so the cap is
enforced identically on every write path.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Optional

INDEX_PATH = "MEMORY.md"
TOPICS_DIR = "topics"
MAX_INDEX_LINES = 200
MAX_FILE_BYTES = 256 * 1024
MAX_FILES = 200
MAX_TITLE_CHARS = 120
MAX_BODY_CHARS = 20_000
MEMORY_TYPES = ("project", "feedback", "user", "reference")
PATH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f\u2028\u2029\x85]")


class MemoryValidationError(ValueError):
    """The write is refused; the message is meant for the user / the agent."""


@dataclass(frozen=True)
class MemoryEntry:
    path: str
    content: str


def validate_path(path: str) -> str:
    """``MEMORY.md`` or ``topics/<file>.md`` — nothing else, no traversal."""
    p = (path or "").strip()
    if p == INDEX_PATH:
        return p
    prefix = f"{TOPICS_DIR}/"
    if not p.startswith(prefix):
        raise MemoryValidationError(f"memory path must be {INDEX_PATH} or {prefix}<name>.md")
    name = p[len(prefix):]
    if not PATH_RE.fullmatch(name) or not name.endswith(".md") or ".." in name:
        raise MemoryValidationError("topic file names use letters, digits, '.', '_' and '-' and end with .md")
    return p


def index_line_count(text: str) -> int:
    """Lines as a user counts them (every line separator Python knows; a trailing newline adds none)."""
    return len(text.splitlines()) if text else 0


def validate_content(path: str, text: str) -> str:
    if not isinstance(text, str):
        raise MemoryValidationError("content must be text")
    if "\x00" in text:
        raise MemoryValidationError("content must not contain NUL bytes")
    size = len(text.encode("utf-8"))
    if size > MAX_FILE_BYTES:
        raise MemoryValidationError(f"{path} is {size} bytes; the limit is {MAX_FILE_BYTES} bytes")
    if path == INDEX_PATH:
        n = index_line_count(text)
        if n > MAX_INDEX_LINES:
            raise MemoryValidationError(
                f"{INDEX_PATH} has {n} lines; the index is capped at {MAX_INDEX_LINES} lines — move detail into a topic file and keep one line per entry")
    return text


def slugify(title: str) -> str:
    """ASCII slug; titles that slug to nothing (non-Latin) get a short stable hash so they never collide."""
    import hashlib
    s = _SLUG_RE.sub("-", title.lower()).strip("-")[:60]
    return s or "note-" + hashlib.sha1(title.strip().encode("utf-8")).hexdigest()[:8]


def topic_path(type_: str, title: str) -> str:
    return f"{TOPICS_DIR}/{type_}-{slugify(title)}.md"


def validate_note(type_: str, title: str, body: str) -> tuple[str, str, str]:
    if type_ not in MEMORY_TYPES:
        raise MemoryValidationError(f"type must be one of {', '.join(MEMORY_TYPES)}")
    t = (title or "").strip()
    if not t or len(t) > MAX_TITLE_CHARS:
        raise MemoryValidationError(f"title must be 1–{MAX_TITLE_CHARS} characters")
    if _CONTROL_RE.search(t):
        raise MemoryValidationError("title must be a single line without control characters")
    b = (body or "").strip()
    if not b or len(b) > MAX_BODY_CHARS:
        raise MemoryValidationError(f"body must be 1–{MAX_BODY_CHARS} characters")
    if "\x00" in t or "\x00" in b:
        raise MemoryValidationError("note must not contain NUL bytes")
    return type_, t, b


def render_topic(type_: str, title: str, body: str, *, now: Optional[datetime] = None, existing: Optional[str] = None) -> str:
    """A topic file: frontmatter + body; a second note with the same path is appended as a new section."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
    if existing and existing.strip():
        return existing.rstrip("\n") + f"\n\n## {stamp}\n\n{body}\n"
    return f"---\ntype: {type_}\ntitle: {title}\ncreated: {stamp}\n---\n\n{body}\n"


def index_line(title: str, path: str, body: str) -> str:
    hook = " ".join(body.split())
    hook = hook[:80].rstrip() + ("…" if len(hook) > 80 else "")
    safe_title = title.replace("[", "\\[").replace("]", "\\]")
    return f"- [{safe_title}]({path}) — {hook}"


def remember(index_text: str, type_: str, title: str, body: str, *, now: Optional[datetime] = None,
             existing_topic: Optional[str] = None) -> tuple[MemoryEntry, MemoryEntry]:
    """Apply one ``remember`` call: returns the new index entry and the topic entry.
    Refuses (with the cap message) when the index would exceed :data:`MAX_INDEX_LINES`."""
    type_, title, body = validate_note(type_, title, body)
    path = topic_path(type_, title)
    line = index_line(title, path, body)
    base = index_text if isinstance(index_text, str) else ""
    lines = base.splitlines()
    if any(f"]({path})" in l for l in lines):
        new_index = base if base.endswith("\n") or not base else base + "\n"
    else:
        new_index = (base.rstrip("\n") + "\n" if base.strip() else f"# Memory\n\n") + line + "\n"
    validate_content(INDEX_PATH, new_index)
    topic = render_topic(type_, title, body, now=now, existing=existing_topic)
    validate_content(path, topic)
    return MemoryEntry(INDEX_PATH, new_index), MemoryEntry(path, topic)


def bounded(entries: Iterable[MemoryEntry]) -> list[MemoryEntry]:
    """What goes to the pod: valid paths only, at most MAX_FILES, index first."""
    out = []
    for e in entries:
        try:
            validate_path(e.path)
        except MemoryValidationError:
            continue
        out.append(e)
    out.sort(key=lambda e: (0 if e.path == INDEX_PATH else 1, e.path))
    return out[:MAX_FILES]
