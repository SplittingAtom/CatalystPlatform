"""Wake-time materializer (spec fc2ee8af D4/D5/D8, ticket 45224610).

Postgres is the record; the PV is Pi's working copy. When an agent pod wakes
(or reports a fresh boot), compute resolves the principal's *effective* agent
set and settings and pushes them to the pod's ``POST /materialize``, which
writes ``/home/workspace/.pi/agents/<slug>.md`` and ``.pi/settings.json``
idempotently. The pod's report and the single ``agent.runtime.materialized``
event carry names and counts only — never prompt bodies, setting values or
credentials. The system env (``OPENAI_*``, ``ANTHROPIC_*``, ``CATALYST_*``) is
injected by the provisioner at spin-up under the reserved registry; the
materializer only reports which of those names the pod sees.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional

import httpx

from core.compute.agent_definitions import public_frontmatter, render_markdown
from core.compute.agent_sessions import pod_request
from models.agents import AgentDefinition, AgentSettings

# The reserved system variables an agent pod relies on (ac-2 keeps every one of
# them write-reserved in core/compute/reserved_env.py).
AGENT_SYSTEM_ENV: tuple[str, ...] = (
    "OPENAI_BASE_URL", "OPENAI_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN",
    "CATALYST_MCP_URL", "CATALYST_API_URL", "CATALYST_FOUNDRY_API_URL", "CATALYST_API_KEY",
)
# Finest scope wins when the same slug exists at several levels (D5: personal
# copies shadow workspace ones, which shadow the gallery).
_SCOPE_RANK: Mapping[str, int] = {"gallery": 0, "workspace": 1, "personal": 2}


@dataclass(frozen=True)
class MaterializedAgent:
    slug: str
    scope: str
    version: int
    content: str


@dataclass(frozen=True)
class MaterializedSkill:
    slug: str
    files: dict[str, str]


@dataclass(frozen=True)
class MaterializedMemory:
    path: str
    content: str


@dataclass(frozen=True)
class Materialization:
    agents: tuple[MaterializedAgent, ...]
    settings: dict[str, Any]
    skills: tuple[MaterializedSkill, ...] = ()
    # D11: the owner's memory files (MEMORY.md + topics/*) for /home/workspace/.pi/memory; None = leave the PV alone
    memory: Optional[tuple[MaterializedMemory, ...]] = ()
    # D7: secret-free mcp.json entries for the owner's enabled connections (None = leave the pod's mcp.json alone)
    mcp: Optional[dict[str, dict[str, Any]]] = None

    def wire(self) -> dict[str, Any]:
        """The pod request body (carries content; goes to the pod only)."""
        body = {"agents": [{"slug": a.slug, "content": a.content} for a in self.agents], "settings": dict(self.settings),
                "skills": [{"slug": k.slug, "files": dict(k.files)} for k in self.skills]}
        if self.mcp is not None:
            body["mcp"] = {name: dict(spec) for name, spec in self.mcp.items()}
        if self.memory is not None:
            body["memory"] = [{"path": m.path, "content": m.content} for m in self.memory]
        return body

    def keys(self) -> dict[str, list[str]]:
        """Names only, for logs and events."""
        return {"agents": [a.slug for a in self.agents], "settings_keys": sorted(self.settings), "skills": [k.slug for k in self.skills],
                "mcp": sorted(self.mcp) if self.mcp is not None else [], "memory": [m.path for m in (self.memory or ())]}


def select_effective_agents(rows: Iterable[AgentDefinition]) -> tuple[MaterializedAgent, ...]:
    """Latest non-deprecated version per family, then the finest scope per slug, sorted by slug."""
    latest: dict[tuple[str, Optional[str], str], AgentDefinition] = {}
    for row in rows:
        if row.deprecated_at is not None:
            continue
        key = (row.scope.value, row.owner_ref, row.slug)
        if key not in latest or row.version > latest[key].version:
            latest[key] = row
    by_slug: dict[str, AgentDefinition] = {}
    for row in latest.values():
        current = by_slug.get(row.slug)
        if current is None or _SCOPE_RANK.get(row.scope.value, -1) > _SCOPE_RANK.get(current.scope.value, -1):
            by_slug[row.slug] = row
    return tuple(
        MaterializedAgent(slug=row.slug, scope=row.scope.value, version=row.version,
                          content=render_markdown(public_frontmatter(row.frontmatter), row.system_prompt))
        for row in sorted(by_slug.values(), key=lambda r: r.slug)
    )


def build_materialization(rows: Iterable[AgentDefinition], settings: AgentSettings,
                          skills: Iterable[MaterializedSkill] = (), mcp: Optional[Mapping[str, Mapping[str, Any]]] = None,
                          memory: Optional[Iterable[MaterializedMemory]] = ()) -> Materialization:
    return Materialization(agents=select_effective_agents(rows),
                           settings=settings.model_dump(mode="json", exclude_none=True),
                           skills=tuple(sorted(skills, key=lambda k: k.slug)),
                           mcp=None if mcp is None else {n: dict(v) for n, v in mcp.items()},
                           memory=None if memory is None else tuple(memory))


async def materialize_pod(client: httpx.AsyncClient, base: str, m: Materialization) -> dict[str, Any]:
    """Push to the pod; raises PodError on any non-2xx / transport failure."""
    report = await pod_request(client, "POST", f"{base}/materialize", json_body=m.wire())
    return report if isinstance(report, dict) else {}


def _names(value: Any) -> list[str]:
    return [str(v) for v in value] if isinstance(value, list) else []


def event_payload(m: Materialization, report: Mapping[str, Any], *, reason: str, session_id: str,
                  session_file: Optional[str]) -> dict[str, Any]:
    """The aggregated ``agent.runtime.materialized`` data: keys and counts, no values."""
    agents = report.get("agents") if isinstance(report.get("agents"), dict) else {}
    skills = report.get("skills") if isinstance(report.get("skills"), dict) else {}
    settings_state = report.get("settings")
    return {
        "reason": reason,
        "session_id": session_id,
        "session_file": session_file,
        **m.keys(),
        "env": _names(report.get("env")),
        "written": len(_names(agents.get("written"))),
        "unchanged": len(_names(agents.get("unchanged"))),
        "removed": len(_names(agents.get("removed"))),
        "skills_written": len(_names(skills.get("written"))),
        "skills_removed": len(_names(skills.get("removed"))),
        "skills_failed": len(_names(skills.get("failed"))),
        "mcp_written": len(_names(report.get("mcp"))),
        "memory_written": len(_names((report.get("memory") or {}).get("written") if isinstance(report.get("memory"), dict) else [])),
        "settings": settings_state if isinstance(settings_state, str) else "unknown",
    }
