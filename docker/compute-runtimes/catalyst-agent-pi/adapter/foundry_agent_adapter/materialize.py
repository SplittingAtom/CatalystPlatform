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
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

AGENTS_SUBDIR = ".pi/agents"
SETTINGS_SUBPATH = ".pi/settings.json"
# What we wrote last time: only slugs listed here are ever removed, so files the
# user or Pi dropped into the agents dir are never ours to delete.
MANIFEST_SUBPATH = ".pi/agents/.materialized.json"
# Same rule as the control plane (core/compute/agent_definitions.SLUG_RE); pinned by a
# platform test so a definition the platform accepts can never make the pod reject a push.
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")
MAX_AGENTS = 200
MAX_AGENT_BYTES = 65_536
MAX_SETTINGS_BYTES = 16_384
# What the control plane's settings resolver can set (models.agents.AgentSettings).
SETTINGS_KEYS = frozenset({"default_agent_id", "default_model", "approval_mode", "enabled_skills",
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
class MaterializeRequest:
    agents: tuple[AgentFile, ...]
    settings: dict[str, Any]


@dataclass(frozen=True)
class MaterializeReport:
    agents_written: tuple[str, ...]
    agents_unchanged: tuple[str, ...]
    agents_removed: tuple[str, ...]
    settings: str  # written | unchanged
    env: tuple[str, ...]  # system env NAMES present in the pod
    materialized_at: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "agents": {"written": list(self.agents_written), "unchanged": list(self.agents_unchanged),
                       "removed": list(self.agents_removed)},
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
    return MaterializeRequest(agents=tuple(files), settings=dict(settings))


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
    settings_path = workspace_dir / SETTINGS_SUBPATH
    settings_text = json.dumps(req.settings, indent=2, sort_keys=True) + "\n"
    settings_state = "written" if _write_if_changed(settings_path, settings_text) else "unchanged"
    return MaterializeReport(
        agents_written=tuple(written), agents_unchanged=tuple(unchanged), agents_removed=tuple(removed),
        settings=settings_state, env=present_system_env(env), materialized_at=time.time(),
    )
