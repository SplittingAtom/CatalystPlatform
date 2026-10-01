"""Wake-time materializer (spec fc2ee8af, ticket 45224610): effective agent set + settings
resolved by compute, pushed to the pod, reported by NAME only."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from core.compute import agent_materialize as am
from core.compute import reserved_env
from models.agents import AgentDefinition, AgentSettings, ApprovalMode, DefinitionScope

NOW = datetime.now(timezone.utc)


def _row(scope, slug, version, *, owner="o", prompt="p", deprecated=False, fm=None):
    return AgentDefinition(id=uuid4(), scope=DefinitionScope(scope), owner_ref=owner, workspace_ref=None if scope == "gallery" else "acme",
                           user_id=None, service_account_id=None, slug=slug, version=version,
                           frontmatter={"name": slug.title(), "model": "catalyst/code", "_internal": "x", **(fm or {})},
                           system_prompt=prompt, source="db", created_by=None, created_at=NOW,
                           deprecated_at=NOW if deprecated else None)


def test_select_effective_agents_latest_version_finest_scope_sorted():
    rows = [
        _row("gallery", "lake-analyst", 2, prompt="g2"), _row("gallery", "lake-analyst", 1, prompt="g1"),
        _row("workspace", "lake-analyst", 1, prompt="w1"),            # workspace beats gallery for the same slug
        _row("personal", "lake-analyst", 3, prompt="p3"),             # personal beats both
        _row("workspace", "steward", 1, prompt="s1"), _row("workspace", "steward", 2, prompt="s2"),
        _row("gallery", "zzz", 1, deprecated=True, prompt="dead"),    # deprecated rows never materialize
        _row("workspace", "other-ws", 1, owner="other", prompt="o"),  # a different family with its own slug
    ]
    agents = am.select_effective_agents(rows)
    assert [(a.slug, a.scope, a.version) for a in agents] == [("lake-analyst", "personal", 3), ("other-ws", "workspace", 1), ("steward", "workspace", 2)]
    lake = agents[0]
    assert lake.content.startswith("---\nname: Lake-Analyst\nmodel: catalyst/code\n---\n") and lake.content.endswith("p3\n")
    assert "_internal" not in lake.content


def test_build_materialization_wire_and_keys_carry_no_values():
    rows = [_row("gallery", "lake-analyst", 1, prompt="SECRET PROMPT")]
    settings = AgentSettings(default_model="catalyst/code", approval_mode=ApprovalMode.ASK_ALL, enabled_skills=[uuid4()])
    m = am.build_materialization(rows, settings)
    wire = m.wire()
    assert [a["slug"] for a in wire["agents"]] == ["lake-analyst"] and "SECRET PROMPT" in wire["agents"][0]["content"]
    assert wire["settings"]["approval_mode"] == "ask-all" and isinstance(wire["settings"]["enabled_skills"][0], str)
    assert "default_agent_id" not in wire["settings"]  # unset fields are omitted, not written as null
    keys = m.keys()
    assert keys == {"agents": ["lake-analyst"], "settings_keys": ["approval_mode", "default_model", "enabled_skills"], "skills": [], "mcp": [], "memory": []}
    payload = am.event_payload(m, {"agents": {"written": ["lake-analyst"], "unchanged": [], "removed": ["old"]}, "settings": "written",
                                   "env": ["OPENAI_API_KEY", "CATALYST_API_KEY"]}, reason="wake", session_id="s1", session_file="rebuilt")
    assert payload == {"reason": "wake", "session_id": "s1", "session_file": "rebuilt", "agents": ["lake-analyst"], "skills": [],
                       "settings_keys": ["approval_mode", "default_model", "enabled_skills"], "env": ["OPENAI_API_KEY", "CATALYST_API_KEY"],
                       "mcp": [], "memory": [], "written": 1, "unchanged": 0, "removed": 1, "skills_written": 0, "skills_removed": 0, "skills_failed": 0, "mcp_written": 0,
                       "memory_written": 0, "settings": "written"}
    assert "SECRET PROMPT" not in repr(payload) and "catalyst/code" not in repr(payload)


def test_skill_bundles_ride_in_the_wire_body_but_only_slugs_in_keys():
    m = am.build_materialization([], AgentSettings(), skills=[am.MaterializedSkill(slug="zeta", files={"SKILL.md": "SECRET"}),
                                                              am.MaterializedSkill(slug="alpha", files={"SKILL.md": "a"})])
    assert [k["slug"] for k in m.wire()["skills"]] == ["alpha", "zeta"] and "SECRET" in str(m.wire())
    assert m.keys()["skills"] == ["alpha", "zeta"] and "SECRET" not in str(m.keys())


def test_event_payload_tolerates_a_malformed_pod_report():
    m = am.build_materialization([], AgentSettings())
    payload = am.event_payload(m, {"garbage": True}, reason="boot", session_id="s", session_file=None)
    assert payload["written"] == 0 and payload["env"] == [] and payload["settings"] == "unknown" and payload["agents"] == []


@pytest.mark.parametrize("name", am.AGENT_SYSTEM_ENV)
def test_agent_system_env_is_reserved_against_admin_tiers(name):
    """ac-2: every variable the agent pod relies on stays write-reserved (422 at the env API)
    and is surfaced by name in the effective view's system tier."""
    assert reserved_env.is_reserved(name), name
    assert reserved_env.reserved_reason(name)
    assert name in reserved_env.system_tier_names(), name


def test_materialized_is_a_known_runtime_verb(monkeypatch):
    from core import event_publishers as ep
    sent = []
    monkeypatch.setattr(ep, "_safe_publish", lambda stream, env: sent.append(env))
    ep.publish_agent_runtime_event("materialized", "agent1", uuid4(), data={"agents": ["a"], "reason": "wake"})
    assert sent[0].event_type == "agent.runtime.materialized" and sent[0].data["agents"] == ["a"]


def test_pod_settings_allowlist_and_slug_rule_match_the_control_plane():
    """The adapter ships inside the image, not on the platform path: load it by file and pin
    its allow-lists to the platform models so a new settings field or slug rule cannot make
    the pod reject every push (review finding on a82f489)."""
    import importlib.util
    import sys
    from pathlib import Path
    from core.compute import agent_definitions
    path = Path(__file__).resolve().parents[2] / "docker/compute-runtimes/catalyst-agent-pi/adapter/foundry_agent_adapter/materialize.py"
    spec = importlib.util.spec_from_file_location("pod_materialize", path)
    pod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = pod  # dataclasses resolve the defining module through sys.modules
    spec.loader.exec_module(pod)
    assert pod.SETTINGS_KEYS == set(AgentSettings.model_fields)
    assert pod.SLUG_RE.pattern == agent_definitions.SLUG_RE.pattern
    assert tuple(pod.SYSTEM_ENV_NAMES) == am.AGENT_SYSTEM_ENV


def test_mcp_entries_ride_in_the_wire_body_and_only_names_in_keys_and_events():
    entry = {"url": "https://mcp.example.com/mcp", "headers": {"Authorization": "Bearer ${CATALYST_MCP_TOKEN_AB12CD34}"},
             "exposure": "hidden", "toolExposure": {"echo_read": "direct"}, "enabled": True}
    m = am.build_materialization([], AgentSettings(), mcp={"notes": entry})
    assert m.wire()["mcp"] == {"notes": entry} and m.keys()["mcp"] == ["notes"]
    assert "mcp" not in am.build_materialization([], AgentSettings()).wire()  # None = pod's mcp.json untouched
    assert am.build_materialization([], AgentSettings(), mcp={}).wire()["mcp"] == {}  # {} = platform server only
    payload = am.event_payload(m, {"mcp": ["notes"]}, reason="wake", session_id="s", session_file=None)
    assert payload["mcp"] == ["notes"] and payload["mcp_written"] == 1 and "https://" not in repr(payload)


def test_memory_files_ride_in_the_wire_body_and_only_paths_in_keys():
    m = am.build_materialization([], AgentSettings(), memory=[am.MaterializedMemory("MEMORY.md", "SECRET NOTE"), am.MaterializedMemory("topics/a.md", "a")])
    assert m.wire()["memory"] == [{"path": "MEMORY.md", "content": "SECRET NOTE"}, {"path": "topics/a.md", "content": "a"}]
    assert m.keys()["memory"] == ["MEMORY.md", "topics/a.md"] and "SECRET" not in str(m.keys())
    payload = am.event_payload(m, {"memory": {"written": ["MEMORY.md"], "unchanged": ["topics/a.md"], "removed": []}}, reason="wake", session_id="s", session_file=None)
    assert payload["memory_written"] == 1 and "SECRET" not in repr(payload)


def test_memory_none_leaves_the_pods_memory_alone():
    m = am.build_materialization([], AgentSettings(), memory=None)
    assert "memory" not in m.wire() and m.keys()["memory"] == []
    assert am.build_materialization([], AgentSettings(), memory=[]).wire()["memory"] == []
