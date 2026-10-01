"""Agent definitions (spec fc2ee8af D5): markdown + YAML frontmatter.

* :func:`parse_markdown` / :func:`render_markdown` convert between the file
  form (``---`` frontmatter, body = system prompt) and (frontmatter, prompt).
* :class:`AgentFrontmatter` validates the fields; the model alias must be in
  the live gateway catalog (``validate_model_alias`` names the catalog).
* :class:`ModelCatalog` reads the models adapter's ``/models`` with the
  caller's credentials and caches the aliases briefly.
* :func:`load_repo_definitions` reads ``.catalyst/agents/*.md`` from a
  Project repository (read-only source) through the compute Forgejo client.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Literal, Any, Optional

import httpx
import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator

from models.agents import ApprovalMode

logger = logging.getLogger(__name__)

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.S)
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")
CATALOG_TTL_S = 60.0
REPO_AGENTS_DIR = ".catalyst/agents"
MAX_PROMPT_CHARS = 100_000
MAX_DEFINITION_BYTES = 256 * 1024
INTERNAL_KEY_PREFIX = "_"


class DefinitionError(ValueError):
    """Invalid definition content (maps to 422)."""


class ToolPolicy(BaseModel):
    model_config = {"frozen": True, "extra": "forbid"}
    allow: list[str] = Field(default_factory=list, max_length=200)
    deny: list[str] = Field(default_factory=list, max_length=200)


class AgentFrontmatter(BaseModel):
    """The validated YAML header of an agent definition."""
    model_config = {"frozen": True, "extra": "forbid"}
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    model: str = Field(default="catalyst/code", max_length=128)
    skills: list[str] = Field(default_factory=list, max_length=100)
    # D6: "exclusive" → the session loads only the agent's own skills (user-enabled ones are left out)
    skills_mode: Optional[Literal["exclusive"]] = None
    mcp_servers: list[str] = Field(default_factory=list, max_length=50)
    tools: ToolPolicy = Field(default_factory=ToolPolicy)
    approval: ApprovalMode = ApprovalMode.ASK_ON_WRITE
    icon: Optional[str] = Field(default=None, max_length=64)

    @field_validator("skills", "mcp_servers")
    @classmethod
    def _slugs(cls, items: list[str]) -> list[str]:
        bad = [i for i in items if not isinstance(i, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", i)]
        if bad:
            raise ValueError(f"invalid reference(s): {bad}")
        return items


def public_frontmatter(frontmatter: dict[str, Any]) -> dict[str, Any]:
    """Frontmatter without the platform's internal ``_*`` bookkeeping keys."""
    return {k: v for k, v in frontmatter.items() if not str(k).startswith(INTERNAL_KEY_PREFIX)}


def parse_markdown(text: str) -> tuple[dict[str, Any], str]:
    """Split ``---`` frontmatter from the body. Raises DefinitionError."""
    if len(text.encode("utf-8", "replace")) > MAX_DEFINITION_BYTES:
        raise DefinitionError(f"definition exceeds {MAX_DEFINITION_BYTES} bytes")
    m = FRONTMATTER_RE.match(text.lstrip("﻿"))
    if not m:
        raise DefinitionError("definition must start with a '---' YAML frontmatter block")
    try:
        data = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as e:
        raise DefinitionError(f"frontmatter is not valid YAML: {e}") from e
    if not isinstance(data, dict):
        raise DefinitionError("frontmatter must be a mapping")
    body = m.group(2).strip()
    if len(body) > MAX_PROMPT_CHARS:
        raise DefinitionError(f"system prompt exceeds {MAX_PROMPT_CHARS} characters")
    return data, body


def render_markdown(frontmatter: dict[str, Any], system_prompt: str) -> str:
    return "---\n" + yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True).rstrip("\n") + "\n---\n" + system_prompt.rstrip("\n") + "\n"


def validate_frontmatter(data: dict[str, Any]) -> AgentFrontmatter:
    try:
        return AgentFrontmatter(**public_frontmatter(data))
    except ValidationError as e:
        issues = "; ".join(f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors())
        raise DefinitionError(f"invalid frontmatter: {issues}") from e


def validate_model_alias(alias: str, catalog: list[str]) -> None:
    """The alias must be an available gateway alias; the error names the live catalog."""
    if alias not in catalog:
        raise DefinitionError(f"model alias {alias!r} is not in the live gateway catalog; available: {', '.join(catalog) or '(none)'}")


class CatalogUnavailable(RuntimeError):
    """The models adapter could not be reached (maps to 503, not a user error)."""


@dataclass
class ModelCatalog:
    """Available ``catalyst/*`` aliases from the models adapter, cached briefly
    per credential (the adapter may answer per caller)."""
    adapter_url: str
    ttl_s: float = CATALOG_TTL_S
    _cache: dict[str, tuple[float, list[str]]] = field(default_factory=dict)

    async def aliases(self, bearer: str) -> list[str]:
        if not self.adapter_url:
            raise CatalogUnavailable("models adapter not configured")
        key = hashlib.sha256((bearer or "").encode()).hexdigest()
        stamp, cached = self._cache.get(key, (0.0, None))
        if cached is not None and time.monotonic() - stamp < self.ttl_s:
            return cached
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0)) as client:
                resp = await client.get(f"{self.adapter_url.rstrip('/')}/models", headers={"Authorization": bearer})
            resp.raise_for_status()
            data = resp.json()
            raw = data.get("aliases", []) if isinstance(data, dict) else []
            aliases = [str(a.get("alias")) for a in raw if isinstance(a, dict) and a.get("alias") and a.get("available")]
        except (httpx.HTTPError, ValueError, AttributeError) as e:
            if cached is not None:
                logger.warning("model catalog refresh failed (%s); serving cached aliases", e)
                return cached
            raise CatalogUnavailable(f"model catalog unavailable: {e}") from e
        self._cache[key] = (time.monotonic(), aliases)
        if len(self._cache) > 1000:  # bounded: drop the oldest entries
            for k in sorted(self._cache, key=lambda k: self._cache[k][0])[: len(self._cache) - 500]:
                self._cache.pop(k, None)
        return aliases


@dataclass(frozen=True)
class RepoDefinition:
    slug: str
    frontmatter: dict[str, Any]
    system_prompt: str
    sha: str
    path: str


async def load_repo_definitions(forgejo: Any, owner: str, repo: str, username: str) -> list[RepoDefinition]:
    """``.catalyst/agents/*.md`` of a Project, read as the user (fail-closed on access)."""
    status, entries = await forgejo._get_json(f"/repos/{owner}/{repo}/contents/{REPO_AGENTS_DIR}", sudo=username)
    if status == 404:
        return []
    if status != 200 or not isinstance(entries, list):
        raise DefinitionError(f"cannot list {REPO_AGENTS_DIR} in {owner}/{repo} (HTTP {status})")
    out: list[RepoDefinition] = []
    for entry in entries:
        name = str(entry.get("name") or "")
        if entry.get("type") != "file" or not name.endswith(".md"):
            continue
        slug = name[:-3].lower()
        if not SLUG_RE.match(slug):
            logger.warning("skipping repo agent with invalid slug: %s/%s %s", owner, repo, name)
            continue
        fstatus, body = await forgejo._get_json(f"/repos/{owner}/{repo}/contents/{REPO_AGENTS_DIR}/{name}", sudo=username)
        if fstatus != 200 or not isinstance(body, dict) or body.get("encoding") != "base64":
            raise DefinitionError(f"cannot read {name} in {owner}/{repo} (HTTP {fstatus})")
        text = base64.b64decode(body.get("content") or "").decode("utf-8", "replace")
        try:
            frontmatter, prompt = parse_markdown(text)
            validate_frontmatter({**frontmatter, "name": frontmatter.get("name") or slug})
        except DefinitionError as e:
            logger.warning("skipping invalid repo agent %s/%s %s: %s", owner, repo, name, e)
            continue
        sha = str(body.get("sha") or hashlib.sha256(text.encode()).hexdigest())
        out.append(RepoDefinition(slug=slug, frontmatter={**frontmatter, "name": frontmatter.get("name") or slug},
                                  system_prompt=prompt, sha=sha, path=f"{REPO_AGENTS_DIR}/{name}"))
    return out
