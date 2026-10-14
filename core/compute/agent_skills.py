"""Skills (spec fc2ee8af D6, ticket 6c6717c5): Agent Skills bundles.

A skill is a directory with ``SKILL.md`` (YAML frontmatter ``name`` +
``description``; body = instructions) plus any supporting files in plain-named
subdirectories (Anthropic's layout: ``scripts/``, ``references/``, ``assets/``,
… and e.g. a root ``LICENSE.txt``). Bundles are text-only in v1 (uploaded as a
path→text map), validated here, stored as ``tar.gz`` in MinIO and indexed in
``skills``. The effective set for a session is ``agent.skills ∪ user.enabled``
unless the agent's frontmatter says ``skills_mode: exclusive`` (then its own
only); ``user.enabled`` includes every skill whose SKILL.md declares
``metadata.catalyst.default_enabled: true`` unless the user turned it off.
Pure functions and immutable results; nothing here touches the network.
"""

from __future__ import annotations

import hashlib
import io
import re
import tarfile
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional

import yaml

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")
SKILL_MD = "SKILL.md"
EXECUTABLE_DIR = "scripts"   # scripts/* are chmod +x on the pod
MAX_DEPTH = 6
MAX_FILES = 50
MAX_FILE_BYTES = 256 * 1024
MAX_BUNDLE_BYTES = 2 * 1024 * 1024
MAX_NAME = 120
MAX_DESCRIPTION = 1024
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.S)
_PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")
EXCLUSIVE = "exclusive"


class SkillError(ValueError):
    """Invalid skill content (maps to 422)."""


@dataclass(frozen=True)
class SkillMeta:
    name: str
    description: str
    disable_model_invocation: bool = False
    # ``metadata.catalyst.default_enabled`` (or top-level ``default-enabled``): on for every
    # user who can see the skill until they turn it off (catalog "enabled for all users")
    default_enabled: bool = False


def _default_enabled(data: Mapping[str, Any]) -> bool:
    meta = data.get("metadata")
    catalyst = meta.get("catalyst") if isinstance(meta, dict) else None
    flag = catalyst.get("default_enabled") if isinstance(catalyst, dict) else data.get("default-enabled")
    return flag is True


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
                     disable_model_invocation=bool(data.get("disable-model-invocation", False)),
                     default_enabled=_default_enabled(data)), body


def _check_path(path: str) -> None:
    """Plain relative paths only: every segment a simple name (no hidden/dot entries, no
    traversal, no absolute paths), at most MAX_DEPTH deep."""
    if path == SKILL_MD:
        return
    parts = path.split("/")
    if (not parts or len(parts) > MAX_DEPTH or any(not _PATH_SEGMENT_RE.match(p) or p in (".", "..") for p in parts)):
        raise SkillError(f"invalid bundle path '{path}': plain file and directory names only (no hidden entries, no traversal)")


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


def bundle_digest(files: Mapping[str, str]) -> str:
    """Content identity of a bundle (sha256 over sorted path\\0content\\0): the pod adapter computes
    the same, so a pod-authored or pod-edited skill is recognised without shipping its files."""
    h = hashlib.sha256()
    for path in sorted(files):
        h.update(path.encode("utf-8")); h.update(b"\0"); h.update(files[path].encode("utf-8")); h.update(b"\0")
    return h.hexdigest()


def pack_bundle(files: Mapping[str, str]) -> bytes:
    """Deterministic tar.gz of the bundle (scripts/* executable)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as tar:
        for path in sorted(files):
            data = files[path].encode("utf-8")
            info = tarfile.TarInfo(name=path)
            info.size = len(data)
            info.mtime = 0
            info.mode = 0o755 if path.startswith(EXECUTABLE_DIR + "/") else 0o644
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


def enabled_skill_slugs(rows: Iterable[Any], enabled_ids: Optional[Iterable[Any]], disabled_ids: Optional[Iterable[Any]] = None) -> list[str]:
    """The slugs a user has on: every row whose id is in ``enabled_ids`` plus every
    default-enabled row (``frontmatter.default_enabled``) unless any version of that
    family is in ``disabled_ids``. Families = (scope, owner_ref, slug)."""
    enabled = {str(i) for i in (enabled_ids or [])}
    disabled = {str(i) for i in (disabled_ids or [])}
    family_of = {}
    for r in rows:
        family_of.setdefault((str(getattr(r, "scope", "")), getattr(r, "owner_ref", None) or "", r.slug), []).append(str(r.id))
    out: set[str] = set()
    for r in rows:
        if str(r.id) in enabled:
            out.add(r.slug)
            continue
        if (getattr(r, "frontmatter", None) or {}).get("default_enabled") is True:
            family = family_of[(str(getattr(r, "scope", "")), getattr(r, "owner_ref", None) or "", r.slug)]
            if not any(i in disabled for i in family):
                out.add(r.slug)
    return sorted(out)


def effective_skill_slugs(agent_frontmatter: Optional[Mapping[str, Any]], enabled_slugs: Iterable[str]) -> list[str]:
    """``agent.skills ∪ user.enabled`` — or the agent's own only when ``skills_mode: exclusive``."""
    fm = agent_frontmatter or {}
    declared = fm.get("skills")
    agent_skills = [s for s in declared if isinstance(s, str) and SLUG_RE.match(s)] if isinstance(declared, list) else []
    if str(fm.get("skills_mode") or "").lower() == EXCLUSIVE:
        return sorted(set(agent_skills))
    return sorted(set(agent_skills) | {s for s in enabled_slugs if isinstance(s, str) and SLUG_RE.match(s)})
