"""Skills (spec fc2ee8af D6, ticket 6c6717c5): Agent Skills bundles.

A skill is a directory with ``SKILL.md`` (YAML frontmatter ``name`` +
``description``; body = instructions) plus optional ``scripts/`` and
``resources/``. Bundles are text-only in v1 (uploaded as a path→text map),
validated here, stored as ``tar.gz`` in MinIO and indexed in ``skills``.
The effective set for a session is ``agent.skills ∪ user.enabled`` unless the
agent's frontmatter says ``skills_mode: exclusive`` (then its own only).
Pure functions and immutable results; nothing here touches the network.
"""

from __future__ import annotations

import io
import re
import tarfile
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional

import yaml

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")
SKILL_MD = "SKILL.md"
ALLOWED_DIRS = ("scripts", "resources")
MAX_FILES = 50
MAX_FILE_BYTES = 256 * 1024
MAX_BUNDLE_BYTES = 2 * 1024 * 1024
MAX_NAME = 120
MAX_DESCRIPTION = 1024
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.S)
_PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
EXCLUSIVE = "exclusive"


class SkillError(ValueError):
    """Invalid skill content (maps to 422)."""


@dataclass(frozen=True)
class SkillMeta:
    name: str
    description: str
    disable_model_invocation: bool = False


def parse_skill_md(text: str) -> tuple[SkillMeta, str]:
    """``SKILL.md`` → (frontmatter, instructions body). Raises SkillError."""
    m = _FRONTMATTER_RE.match(text.lstrip("﻿"))
    if not m:
        raise SkillError("SKILL.md must start with a '---' YAML frontmatter block")
    try:
        data = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as e:
        raise SkillError(f"SKILL.md frontmatter is not valid YAML: {e}") from e
    if not isinstance(data, dict):
        raise SkillError("SKILL.md frontmatter must be a mapping")
    name = str(data.get("name") or "").strip()
    description = str(data.get("description") or "").strip()
    if not name or len(name) > MAX_NAME:
        raise SkillError(f"SKILL.md needs a 'name' (1–{MAX_NAME} characters)")
    if not description or len(description) > MAX_DESCRIPTION:
        raise SkillError(f"SKILL.md needs a 'description' (1–{MAX_DESCRIPTION} characters)")
    body = m.group(2).strip()
    if not body:
        raise SkillError("SKILL.md needs instructions after the frontmatter")
    return SkillMeta(name=name, description=description,
                     disable_model_invocation=bool(data.get("disable-model-invocation", False))), body


def _check_path(path: str) -> None:
    if path == SKILL_MD:
        return
    parts = path.split("/")
    if len(parts) < 2 or parts[0] not in ALLOWED_DIRS or any(not _PATH_SEGMENT_RE.match(p) or p in (".", "..") for p in parts):
        raise SkillError(f"invalid bundle path '{path}': only SKILL.md, scripts/… and resources/… (plain names, no traversal)")


def validate_bundle(files: Mapping[str, Any]) -> tuple[SkillMeta, dict[str, str]]:
    """Path→text map → (meta, normalized files). Text only, bounded, safe paths."""
    if not isinstance(files, Mapping) or not files:
        raise SkillError("a skill bundle needs at least SKILL.md")
    if len(files) > MAX_FILES:
        raise SkillError(f"a skill bundle may hold at most {MAX_FILES} files")
    out: dict[str, str] = {}
    total = 0
    for raw_path, content in files.items():
        path = str(raw_path).strip()
        if not isinstance(content, str):
            raise SkillError(f"bundle file '{path}' must be text")
        size = len(content.encode("utf-8"))
        if size > MAX_FILE_BYTES:
            raise SkillError(f"bundle file '{path}' exceeds {MAX_FILE_BYTES} bytes")
        total += size
        _check_path(path)
        out[path] = content
    if total > MAX_BUNDLE_BYTES:
        raise SkillError(f"bundle exceeds {MAX_BUNDLE_BYTES} bytes")
    if SKILL_MD not in out:
        raise SkillError("a skill bundle needs SKILL.md at its root")
    meta, _ = parse_skill_md(out[SKILL_MD])
    return meta, out


def pack_bundle(files: Mapping[str, str]) -> bytes:
    """Deterministic tar.gz of the bundle (scripts/* executable)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as tar:
        for path in sorted(files):
            data = files[path].encode("utf-8")
            info = tarfile.TarInfo(name=path)
            info.size = len(data)
            info.mtime = 0
            info.mode = 0o755 if path.startswith("scripts/") else 0o644
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def unpack_bundle(blob: bytes) -> dict[str, str]:
    """tar.gz → path→text map, re-validated (a stored bundle is still untrusted input)."""
    files: dict[str, str] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                _check_path(member.name)
                fh = tar.extractfile(member)
                files[member.name] = (fh.read() if fh else b"").decode("utf-8", "replace")
    except tarfile.TarError as e:
        raise SkillError(f"bundle is not a valid tar.gz: {e}") from e
    validate_bundle(files)
    return files


def effective_skill_slugs(agent_frontmatter: Optional[Mapping[str, Any]], enabled_slugs: Iterable[str]) -> list[str]:
    """``agent.skills ∪ user.enabled`` — or the agent's own only when ``skills_mode: exclusive``."""
    fm = agent_frontmatter or {}
    declared = fm.get("skills")
    agent_skills = [s for s in declared if isinstance(s, str) and SLUG_RE.match(s)] if isinstance(declared, list) else []
    if str(fm.get("skills_mode") or "").lower() == EXCLUSIVE:
        return sorted(set(agent_skills))
    return sorted(set(agent_skills) | {s for s in enabled_slugs if isinstance(s, str) and SLUG_RE.match(s)})
