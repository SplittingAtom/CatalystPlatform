"""Wake-time materializer (spec fc2ee8af, ticket 45224610).

Compute resolves the effective agent set and settings for the pod's
(user, workspace) and POSTs them here at wake. This module writes the PV
working copy — ``<workspace>/.pi/agents/<slug>.md`` and
``<workspace>/.pi/settings.json`` — atomically and idempotently: unchanged
files are left alone, agents that left the set are removed, and foreign files
in the agents directory are never touched. The report carries names only.

Secrets never pass through here: the system env is injected by the platform
at spin-up and only its *names* are reported back (for the aggregated
``agent.runtime.materialized`` event compute emits).
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

logger = logging.getLogger(__name__)

AGENTS_SUBDIR = ".pi/agents"
SETTINGS_SUBPATH = ".pi/settings.json"
# What we wrote last time: only slugs listed here are ever removed, so files the
# user or Pi dropped into the agents dir are never ours to delete.
MANIFEST_SUBPATH = ".pi/agents/.materialized.json"
# Same rule as the control plane (core/compute/agent_definitions.SLUG_RE); pinned by a
# platform test so a definition the platform accepts can never make the pod reject a push.
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")
# Skills (D6): Agent Skills bundles the control plane resolved for this pod's owner.
SKILLS_SUBDIR = ".pi/skills"
SKILLS_MANIFEST_SUBPATH = ".pi/skills/.materialized.json"
MAX_SKILLS = 200
MAX_SKILL_FILES = 50
MAX_SKILL_FILE_BYTES = 256 * 1024
MAX_SKILLS_TOTAL_BYTES = 32 * 1024 * 1024  # one push
_SKILL_PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")
MAX_AGENTS = 200
MAX_AGENT_BYTES = 65_536
MAX_SETTINGS_BYTES = 16_384
# What the control plane's settings resolver can set (models.agents.AgentSettings).
SETTINGS_KEYS = frozenset({"default_agent_id", "default_model", "approval_mode", "enabled_skills",
                           "disabled_skills",
                           "enabled_connections", "ui_prefs"})
# The reserved system tier (core/compute/reserved_env.py) as seen from inside the pod.
SYSTEM_ENV_NAMES: tuple[str, ...] = (
    "OPENAI_BASE_URL", "OPENAI_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN",
    "CATALYST_MCP_URL", "CATALYST_API_URL", "CATALYST_FOUNDRY_API_URL", "CATALYST_API_KEY",
)


class MaterializeError(ValueError):
    """The request is malformed (→ 422)."""


@dataclass(frozen=True)
class AgentFile:
    slug: str
    content: str


@dataclass(frozen=True)
class SkillBundle:
    slug: str
    files: dict[str, str]  # relative path → text (SKILL.md, scripts/…, resources/…)


@dataclass(frozen=True)
class MemoryEntry:
    path: str  # MEMORY.md or topics/<name>.md
    content: str


@dataclass(frozen=True)
class MaterializeRequest:
    agents: tuple[AgentFile, ...]
    settings: dict[str, Any]
    skills: tuple[SkillBundle, ...] = ()
    mcp: dict[str, dict[str, Any]] | None = None  # None = leave mcp.json alone; {} = platform server only
    memory: tuple[MemoryEntry, ...] | None = None  # None = leave .pi/memory alone; () = empty it


@dataclass(frozen=True)
class MaterializeReport:
    agents_written: tuple[str, ...]
    agents_unchanged: tuple[str, ...]
    agents_removed: tuple[str, ...]
    settings: str  # written | unchanged
    env: tuple[str, ...]  # system env NAMES present in the pod
    materialized_at: float
    skills_written: tuple[str, ...] = ()
    skills_unchanged: tuple[str, ...] = ()
    skills_removed: tuple[str, ...] = ()
    # skill dirs the PV refused to rewrite (permissions, disk): reported, never fatal for the push
    skills_failed: tuple[str, ...] = ()
    mcp: tuple[str, ...] | None = None  # server names written to mcp.json (None = untouched)
    memory_written: tuple[str, ...] = ()
    memory_unchanged: tuple[str, ...] = ()
    memory_removed: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "agents": {"written": list(self.agents_written), "unchanged": list(self.agents_unchanged),
                       "removed": list(self.agents_removed)},
            "skills": {"written": list(self.skills_written), "unchanged": list(self.skills_unchanged),
                       "removed": list(self.skills_removed), "failed": list(self.skills_failed)},
            "mcp": None if self.mcp is None else list(self.mcp),
            "memory": {"written": list(self.memory_written), "unchanged": list(self.memory_unchanged), "removed": list(self.memory_removed)},
            "settings": self.settings,
            "env": list(self.env),
            "materialized_at": self.materialized_at,
        }


def parse_request(body: Any) -> MaterializeRequest:
    """Validate the wire body. Raises MaterializeError with a specific message."""
    if not isinstance(body, dict):
        raise MaterializeError("body must be an object")
    agents = body.get("agents", [])
    settings = body.get("settings", {})
    if not isinstance(agents, list):
        raise MaterializeError("agents must be a list")
    if len(agents) > MAX_AGENTS:
        raise MaterializeError(f"at most {MAX_AGENTS} agents")
    if not isinstance(settings, dict):
        raise MaterializeError("settings must be an object")
    unknown = sorted(set(settings) - SETTINGS_KEYS)
    if unknown:
        raise MaterializeError(f"unknown settings key(s): {', '.join(unknown)}")
    if len(json.dumps(settings)) > MAX_SETTINGS_BYTES:
        raise MaterializeError(f"settings exceed {MAX_SETTINGS_BYTES} bytes")
    seen: set[str] = set()
    files: list[AgentFile] = []
    for item in agents:
        if not isinstance(item, dict):
            raise MaterializeError("each agent must be an object with slug and content")
        slug, content = item.get("slug"), item.get("content")
        if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
            raise MaterializeError(f"invalid agent slug {slug!r}")
        if not isinstance(content, str) or not content.strip():
            raise MaterializeError(f"agent {slug}: content must be a non-empty string")
        if len(content.encode("utf-8")) > MAX_AGENT_BYTES:
            raise MaterializeError(f"agent {slug}: content exceeds {MAX_AGENT_BYTES} bytes")
        if slug in seen:
            raise MaterializeError(f"duplicate agent slug {slug!r}")
        seen.add(slug)
        files.append(AgentFile(slug=slug, content=content))
    return MaterializeRequest(agents=tuple(files), settings=dict(settings), skills=_parse_skills(body.get("skills", [])),
                              mcp=_parse_mcp(body.get("mcp")), memory=parse_memory(body.get("memory")))


# D11: memory files for /home/workspace/.pi/memory — the index plus typed topic files.
MEMORY_SUBDIR = ".pi/memory"
MEMORY_MANIFEST_SUBPATH = ".pi/memory/.materialized.json"
MEMORY_INDEX = "MEMORY.md"
MAX_MEMORY_FILES = 200
MAX_MEMORY_FILE_BYTES = 256 * 1024
_MEMORY_TOPIC_RE = re.compile(r"^topics/[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.md$")


def parse_memory(raw: Any) -> tuple[MemoryEntry, ...] | None:
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise MaterializeError("memory must be a list of {path, content}")
    if len(raw) > MAX_MEMORY_FILES:
        raise MaterializeError(f"at most {MAX_MEMORY_FILES} memory files")
    out: list[MemoryEntry] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise MaterializeError("each memory file must be an object with path and content")
        path, content = item.get("path"), item.get("content")
        if not isinstance(path, str) or not (path == MEMORY_INDEX or (_MEMORY_TOPIC_RE.fullmatch(path) and ".." not in path)):
            raise MaterializeError(f"invalid memory path {path!r}")
        if not isinstance(content, str):
            raise MaterializeError(f"memory file {path}: content must be a string")
        if len(content.encode("utf-8")) > MAX_MEMORY_FILE_BYTES:
            raise MaterializeError(f"memory file {path} exceeds {MAX_MEMORY_FILE_BYTES} bytes")
        if path in seen:
            raise MaterializeError(f"duplicate memory path {path!r}")
        seen.add(path)
        out.append(MemoryEntry(path=path, content=content))
    return tuple(out)


def materialize_memory(workspace_dir: Path, entries: tuple[MemoryEntry, ...]) -> tuple[list[str], list[str], list[str]]:
    """Write the memory tree idempotently; remove only files WE wrote before that left the set."""
    with _WRITE_LOCK:
        return _materialize_memory_locked(workspace_dir, entries)


# D7: third-party MCP servers for mcp.json. Header values may only be ${ENV} references —
# a literal credential in the payload is rejected so nothing secret can reach the agent dir.
MAX_MCP_SERVERS = 50
MCP_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_ENV_REF_RE = re.compile(r"^(Bearer )?\$\{[A-Z][A-Z0-9_]*\}$")
MCP_EXPOSURES = ("direct", "hidden", "deferred", "codemode")


def _parse_mcp(raw: Any) -> dict[str, dict[str, Any]] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise MaterializeError("mcp must be an object of server name → config")
    if len(raw) > MAX_MCP_SERVERS:
        raise MaterializeError(f"at most {MAX_MCP_SERVERS} mcp servers")
    out: dict[str, dict[str, Any]] = {}
    for name, spec in raw.items():
        if not isinstance(name, str) or not MCP_NAME_RE.fullmatch(name):
            raise MaterializeError(f"invalid mcp server name {name!r}")
        if not isinstance(spec, dict) or not isinstance(spec.get("url"), str) or not spec["url"].startswith("https://"):
            raise MaterializeError(f"mcp server {name}: url must be an https URL")
        headers = spec.get("headers") or {}
        if not isinstance(headers, dict) or any(not isinstance(v, str) or not _ENV_REF_RE.fullmatch(v) for v in headers.values()):
            raise MaterializeError(f"mcp server {name}: header values must be ${{ENV}} references, never literal credentials")
        exposure = spec.get("exposure", "hidden")
        tool_exposure = spec.get("toolExposure") or {}
        if exposure not in MCP_EXPOSURES or not isinstance(tool_exposure, dict) or any(v not in MCP_EXPOSURES for v in tool_exposure.values()):
            raise MaterializeError(f"mcp server {name}: invalid exposure")
        entry = {"url": spec["url"], "exposure": exposure, "toolExposure": {str(k): v for k, v in tool_exposure.items()},
                 "enabled": bool(spec.get("enabled", True))}
        if headers:
            entry["headers"] = {str(k): v for k, v in headers.items()}
        if isinstance(spec.get("description"), str) and spec["description"]:
            entry["description"] = spec["description"][:512]
        if isinstance(spec.get("timeout"), (int, float)) and spec["timeout"] > 0:
            entry["timeout"] = spec["timeout"]
        out[name] = entry
    return out


SKILL_MAX_DEPTH = 6


def _check_skill_path(path: str) -> None:
    """Plain relative paths only (Anthropic's layout: scripts/, references/, assets/, … or a
    root LICENSE.txt): no hidden entries, no traversal, bounded depth."""
    parts = path.split("/")
    if path == "SKILL.md":
        return
    if not parts or len(parts) > SKILL_MAX_DEPTH or any(not _SKILL_PATH_SEGMENT_RE.match(seg) or seg in (".", "..") for seg in parts):
        raise MaterializeError(f"invalid skill file path {path!r}")


def _parse_skills(raw: Any) -> tuple[SkillBundle, ...]:
    if not isinstance(raw, list):
        raise MaterializeError("skills must be a list")
    if len(raw) > MAX_SKILLS:
        raise MaterializeError(f"at most {MAX_SKILLS} skills")
    out: list[SkillBundle] = []
    seen: set[str] = set()
    total = 0
    for item in raw:
        if not isinstance(item, dict):
            raise MaterializeError("each skill must be an object with slug and files")
        slug, files = item.get("slug"), item.get("files")
        if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
            raise MaterializeError(f"invalid skill slug {slug!r}")
        if not isinstance(files, dict) or "SKILL.md" not in files:
            raise MaterializeError(f"skill {slug}: files must include SKILL.md")
        if len(files) > MAX_SKILL_FILES:
            raise MaterializeError(f"skill {slug}: at most {MAX_SKILL_FILES} files")
        clean: dict[str, str] = {}
        for path, content in files.items():
            if not isinstance(content, str):
                raise MaterializeError(f"skill {slug}: file {path!r} must be text")
            size = len(content.encode("utf-8"))
            if size > MAX_SKILL_FILE_BYTES:
                raise MaterializeError(f"skill {slug}: file {path!r} exceeds {MAX_SKILL_FILE_BYTES} bytes")
            total += size
            if total > MAX_SKILLS_TOTAL_BYTES:
                raise MaterializeError(f"skills exceed {MAX_SKILLS_TOTAL_BYTES} bytes in one push")
            _check_skill_path(str(path))
            clean[str(path)] = content
        if slug in seen:
            raise MaterializeError(f"duplicate skill slug {slug!r}")
        seen.add(slug)
        out.append(SkillBundle(slug=slug, files=clean))
    return tuple(out)


_WRITE_LOCK = threading.Lock()  # one push at a time per pod; concurrent wakes must not interleave


def _write_if_changed(path: Path, content: str) -> bool:
    """Atomic write via a private temp file; False when ``path`` already holds ``content``."""
    try:
        if path.is_file() and path.read_text(encoding="utf-8") == content:
            return False
    except (OSError, UnicodeDecodeError):
        pass  # unreadable or binary: overwrite
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, path)
    except BaseException:
        with _suppress_oserror():
            os.unlink(tmp_name)
        raise
    return True


class _suppress_oserror:
    def __enter__(self) -> None:
        return None

    def __exit__(self, exc_type, exc, tb) -> bool:
        return exc_type is not None and issubclass(exc_type, OSError)


def _read_manifest(path: Path) -> tuple[str, ...]:
    """Slugs we materialized last time; empty on first run or a corrupt file."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    agents = data.get("agents") if isinstance(data, dict) else None
    return tuple(a for a in agents if isinstance(a, str) and SLUG_RE.fullmatch(a)) if isinstance(agents, list) else ()


def present_system_env(env: Mapping[str, str]) -> tuple[str, ...]:
    """Names of the reserved system variables that are set and non-blank."""
    return tuple(name for name in SYSTEM_ENV_NAMES if (env.get(name) or "").strip())


def materialize(workspace_dir: Path, req: MaterializeRequest, env: Mapping[str, str]) -> MaterializeReport:
    """Write the PV working copy. Raises OSError on a PV problem (→ 503)."""
    with _WRITE_LOCK:
        return _materialize_locked(workspace_dir, req, env)


def _materialize_locked(workspace_dir: Path, req: MaterializeRequest, env: Mapping[str, str]) -> MaterializeReport:
    agents_dir = workspace_dir / AGENTS_SUBDIR
    agents_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = workspace_dir / MANIFEST_SUBPATH
    wanted = {a.slug: a.content for a in req.agents}
    written, unchanged, removed = [], [], []
    for slug, content in wanted.items():
        (written if _write_if_changed(agents_dir / f"{slug}.md", content) else unchanged).append(slug)
    # Remove only what WE wrote before and that left the effective set.
    for slug in _read_manifest(manifest_path):
        stale = agents_dir / f"{slug}.md"
        if slug not in wanted and stale.is_file():
            stale.unlink()
            removed.append(slug)
    _write_if_changed(manifest_path, json.dumps({"v": 1, "agents": sorted(wanted)}, indent=2) + "\n")
    s_written, s_unchanged, s_removed, s_failed = _materialize_skills(workspace_dir, req.skills)
    m_written, m_unchanged, m_removed = ([], [], []) if req.memory is None else _materialize_memory_locked(workspace_dir, req.memory)
    settings_path = workspace_dir / SETTINGS_SUBPATH
    settings_text = json.dumps(req.settings, indent=2, sort_keys=True) + "\n"
    settings_state = "written" if _write_if_changed(settings_path, settings_text) else "unchanged"
    return MaterializeReport(
        agents_written=tuple(written), agents_unchanged=tuple(unchanged), agents_removed=tuple(removed),
        settings=settings_state, env=present_system_env(env), materialized_at=time.time(),
        skills_written=tuple(s_written), skills_unchanged=tuple(s_unchanged), skills_removed=tuple(s_removed),
        skills_failed=tuple(s_failed),
        memory_written=tuple(m_written), memory_unchanged=tuple(m_unchanged), memory_removed=tuple(m_removed),
    )


def _read_memory_manifest(path: Path) -> tuple[str, ...]:
    """Memory paths we wrote last time (index or topics/*.md only); empty on first run or a corrupt file."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    files = data.get("files") if isinstance(data, dict) else None
    return tuple(f for f in files if isinstance(f, str) and (f == MEMORY_INDEX or (_MEMORY_TOPIC_RE.fullmatch(f) and ".." not in f))) \
        if isinstance(files, list) else ()


def _materialize_memory_locked(workspace_dir: Path, entries: tuple[MemoryEntry, ...]) -> tuple[list[str], list[str], list[str]]:
    """materialize_memory without re-taking the lock (called from the locked materialize path)."""
    root = workspace_dir / MEMORY_SUBDIR
    (root / "topics").mkdir(parents=True, exist_ok=True)
    # The agent can write under the PV: refuse to follow a symlinked memory tree out of the workspace.
    if root.resolve() != root.resolve(strict=False) or not str(root.resolve()).startswith(str(workspace_dir.resolve())):
        raise OSError(f"memory dir {root} is not inside the workspace")
    manifest = workspace_dir / MEMORY_MANIFEST_SUBPATH
    wanted = {e.path: e.content for e in entries}
    written, unchanged, removed = [], [], []
    for path, content in wanted.items():
        target = root / path
        if target.is_symlink() or not str(target.resolve()).startswith(str(root.resolve())):
            raise OSError(f"memory file {path} escapes the memory dir")
        (written if _write_if_changed(target, content) else unchanged).append(path)
    for path in _read_memory_manifest(manifest):
        stale = root / path
        if path not in wanted and stale.is_file() and not stale.is_symlink():
            stale.unlink()
            removed.append(path)
    _write_if_changed(manifest, json.dumps({"v": 1, "files": sorted(wanted)}, indent=2) + "\n")
    return written, unchanged, removed


SKILL_MAX_FILES = 50
SKILL_MAX_FILE_BYTES = 256 * 1024
SKILL_MAX_BUNDLE_BYTES = 2 * 1024 * 1024


def skill_digest(files: Mapping[str, str]) -> str:
    """Same as core.compute.agent_skills.bundle_digest (sha256 over sorted path\\0content\\0)."""
    import hashlib
    h = hashlib.sha256()
    for path in sorted(files):
        h.update(path.encode("utf-8")); h.update(b"\0"); h.update(files[path].encode("utf-8")); h.update(b"\0")
    return h.hexdigest()


def read_skill_dir(workspace_dir: Path, slug: str) -> dict[str, str]:
    """Every text file of ``.pi/skills/<slug>/`` as a bundle (same path rules as a pushed bundle).
    Raises MaterializeError when the dir is missing, has no SKILL.md, or breaks the bundle rules."""
    if not SLUG_RE.fullmatch(slug):
        raise MaterializeError(f"invalid skill slug {slug!r}")
    skill_dir = (workspace_dir / SKILLS_SUBDIR / slug)
    if not skill_dir.is_dir() or skill_dir.is_symlink():
        raise MaterializeError(f"no skill directory {slug!r}")
    files: dict[str, str] = {}
    total = 0
    for p in sorted(skill_dir.rglob("*")):
        if not p.is_file() or p.is_symlink() or any(part.startswith(".") for part in p.relative_to(skill_dir).parts):
            continue
        rel = p.relative_to(skill_dir).as_posix()
        _check_skill_path(rel)
        size = p.stat().st_size
        if size > SKILL_MAX_FILE_BYTES:
            raise MaterializeError(f"{slug}/{rel} exceeds {SKILL_MAX_FILE_BYTES} bytes")
        total += size
        if total > SKILL_MAX_BUNDLE_BYTES or len(files) >= SKILL_MAX_FILES:
            raise MaterializeError(f"skill {slug!r} exceeds the bundle limits")
        try:
            files[rel] = p.read_text(encoding="utf-8")
        except UnicodeDecodeError as e:
            raise MaterializeError(f"{slug}/{rel} is not text") from e
    if "SKILL.md" not in files:
        raise MaterializeError(f"skill {slug!r} has no SKILL.md")
    return files


def scan_skill_dirs(workspace_dir: Path) -> list[dict[str, Any]]:
    """Every skill directory on the PV with its digest and whether the control plane wrote it
    (``managed``: in the manifest) — a pod-authored or pod-edited skill is one the record does not
    have at that digest. Invalid dirs are reported with a reason instead of raising."""
    root = workspace_dir / SKILLS_SUBDIR
    if not root.is_dir():
        return []
    managed = set(_read_skill_manifest(workspace_dir / SKILLS_MANIFEST_SUBPATH))
    out: list[dict[str, Any]] = []
    for d in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        entry: dict[str, Any] = {"slug": d.name, "managed": d.name in managed}
        try:
            files = read_skill_dir(workspace_dir, d.name)
            entry.update(digest=skill_digest(files), files=len(files), bytes=sum(len(v.encode("utf-8")) for v in files.values()))
        except MaterializeError as e:
            entry.update(invalid=str(e))
        out.append(entry)
    return out


def _read_skill_manifest(path: Path) -> tuple[str, ...]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    slugs = data.get("skills") if isinstance(data, dict) else None
    return tuple(s for s in slugs if isinstance(s, str) and SLUG_RE.fullmatch(s)) if isinstance(slugs, list) else ()


def _write_skill(root: Path, bundle: SkillBundle) -> bool:
    """Write one bundle dir exactly as given (stale files dropped). True when anything changed."""
    skill_dir = root / bundle.slug
    changed = False
    skill_dir.mkdir(parents=True, exist_ok=True)
    wanted = set(bundle.files)
    for existing in sorted(p for p in skill_dir.rglob("*") if p.is_file()):
        rel = existing.relative_to(skill_dir).as_posix()
        if rel not in wanted:
            existing.unlink()
            changed = True
    for rel, content in bundle.files.items():
        target = skill_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if _write_if_changed(target, content):
            changed = True
        if rel.startswith("scripts/"):
            mode = target.stat().st_mode & 0o777
            if mode & 0o111 != 0o111:
                os.chmod(target, 0o755)
    for empty in sorted((p for p in skill_dir.rglob("*") if p.is_dir()), reverse=True):
        if not any(empty.iterdir()):
            empty.rmdir()
    return changed


def _materialize_skills(workspace_dir: Path, bundles: tuple[SkillBundle, ...]) -> tuple[list[str], list[str], list[str], list[str]]:
    root = workspace_dir / SKILLS_SUBDIR
    root.mkdir(parents=True, exist_ok=True)
    manifest_path = workspace_dir / SKILLS_MANIFEST_SUBPATH
    written, unchanged, removed, failed = [], [], [], []
    wanted = {b.slug for b in bundles}
    for bundle in bundles:
        try:
            (written if _write_skill(root, bundle) else unchanged).append(bundle.slug)
        except OSError as e:  # one unwritable dir (foreign owner, read-only) must not block agents/settings
            logger.warning("skill %s not written on the PV: %s", bundle.slug, e)
            failed.append(bundle.slug)
    for slug in _read_skill_manifest(manifest_path):
        stale = root / slug
        if slug not in wanted and stale.is_dir():
            shutil.rmtree(stale, ignore_errors=True)
            removed.append(slug)
    _write_if_changed(manifest_path, json.dumps({"v": 1, "skills": sorted(wanted)}, indent=2) + "\n")
    return written, unchanged, removed, failed
