from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from foundry_agent_adapter.sessions import SessionBusy, SessionLimit, SessionManager, SessionNotFound
from foundry_agent_adapter.settings import AdapterSettings

FAKE = str(Path(__file__).with_name("fake_pi.py"))


@pytest.fixture
def settings(base_env, template_dir):
    env = {**base_env, "FOUNDRY_PI_BIN": FAKE, "FOUNDRY_PI_MAX_PROCESSES": "2",
           "FOUNDRY_PI_SESSION_IDLE_SECONDS": "60"}
    return AdapterSettings.from_env(env)


@pytest.fixture
async def mgr(settings):
    m = SessionManager(settings)
    yield m
    await m.close_all()


async def test_create_session_returns_id_and_spawns_lazily(mgr):
    s = await mgr.create()
    assert s.id and s.process is None
    proc = await mgr.acquire(s.id)
    assert proc.alive
    state = await proc.command("get_state")
    assert state["sessionId"] == s.id
    mgr.release(s.id)


async def test_get_unknown_session_raises(mgr):
    with pytest.raises(SessionNotFound):
        await mgr.acquire("nope")


async def test_session_lock_prevents_concurrent_turns(mgr):
    s = await mgr.create()
    await mgr.acquire(s.id)
    with pytest.raises(SessionBusy):
        await mgr.acquire(s.id)
    mgr.release(s.id)
    await mgr.acquire(s.id)
    mgr.release(s.id)


async def test_process_limit_enforced(mgr):
    a, b, c = await mgr.create(), await mgr.create(), await mgr.create()
    await mgr.acquire(a.id); mgr.release(a.id)
    await mgr.acquire(b.id); mgr.release(b.id)
    with pytest.raises(SessionLimit):
        await mgr.acquire(c.id)


async def test_idle_reap_closes_process_and_turn_respawns(settings):
    m = SessionManager(settings)
    try:
        s = await m.create()
        p1 = await m.acquire(s.id); m.release(s.id)
        reaped = await m.reap_idle(idle_seconds=0)
        assert reaped == [s.id] and not p1.alive
        p2 = await m.acquire(s.id); m.release(s.id)
        assert p2 is not p1 and p2.alive
        assert "--session-id" in p2.args and s.id in p2.args  # resumes from the PV session file
    finally:
        await m.close_all()


async def test_fork_creates_new_session_from_parent(mgr):
    parent = await mgr.create()
    await mgr.acquire(parent.id); mgr.release(parent.id, turn_completed=True)
    child = await mgr.fork(parent.id)
    assert child.id != parent.id and child.parent_id == parent.id
    proc = await mgr.acquire(child.id)
    assert "--fork" in proc.args and parent.id in proc.args
    mgr.release(child.id)


async def test_spawn_args_use_extension_and_agent_dir(mgr):
    s = await mgr.create()
    proc = await mgr.acquire(s.id)
    assert "--mode" in proc.args and "rpc" in proc.args
    assert "--extension" in proc.args
    assert proc.env.get("FOUNDRY_APPROVAL_MODE") == "ask"
    mgr.release(s.id)


async def test_headless_session_denies_approvals(mgr):
    s = await mgr.create(headless=True)
    proc = await mgr.acquire(s.id)
    assert proc.env.get("FOUNDRY_APPROVAL_MODE") == "deny-all"
    mgr.release(s.id)


def test_pi_environment_is_allow_listed():
    from foundry_agent_adapter.sessions import pi_environment
    env = pi_environment({"PATH": "/bin", "HOME": "/h", "OPENAI_API_KEY": "k", "CATALYST_MCP_URL": "u",
                          "KUBERNETES_SERVICE_HOST": "10.0.0.1", "WORKSPACE_ACCESS_TOKEN": "t", "AWS_SECRET": "x"})
    assert set(env) == {"PATH", "HOME", "OPENAI_API_KEY", "CATALYST_MCP_URL"}


async def test_fork_of_parent_without_turns_starts_plain(mgr):
    parent = await mgr.create()
    child = await mgr.fork(parent.id)
    assert child.parent_id is None
    proc = await mgr.acquire(child.id)
    assert "--fork" not in proc.args
    mgr.release(child.id)


async def test_fork_of_parent_with_turns_uses_fork_arg(mgr):
    parent = await mgr.create()
    await mgr.acquire(parent.id); mgr.release(parent.id, turn_completed=True)
    child = await mgr.fork(parent.id)
    proc = await mgr.acquire(child.id)
    assert "--fork" in proc.args and parent.id in proc.args
    mgr.release(child.id)


async def test_destroy_closes_process_and_forgets_session(mgr):
    s = await mgr.create()
    p = await mgr.acquire(s.id); mgr.release(s.id)
    await mgr.destroy(s.id)
    assert not p.alive
    with pytest.raises(SessionNotFound):
        mgr.get(s.id)
    await mgr.destroy(s.id)  # idempotent


async def test_spawn_failure_leaves_session_free_and_no_live_process(settings, base_env):
    from foundry_agent_adapter.pi_rpc import PiProcessError
    s_bad = AdapterSettings.from_env({**base_env, "FOUNDRY_PI_BIN": str(Path(base_env["FOUNDRY_WORKSPACE_DIR"]) / "missing")})
    m = SessionManager(s_bad)
    s = await m.create()
    with pytest.raises(PiProcessError):
        await m.acquire(s.id)
    assert m.get(s.id).busy is False and m.get(s.id).process is None
    await m.close_all()


async def test_agent_definition_is_realized_in_spawn_args(mgr):
    s = await mgr.create(agent={"system_prompt": "You are terse.", "model": "catalyst/fast", "name": "Helper"})
    proc = await mgr.acquire(s.id)
    args = proc.args
    prompt_path = Path(args[args.index("--append-system-prompt") + 1])
    assert prompt_path.read_text() == "You are terse." and (prompt_path.stat().st_mode & 0o777) == 0o600
    assert prompt_path.parent == mgr.settings.agent_dir / "prompts"
    assert args[args.index("--model") + 1] == "catalyst/fast"
    mgr.release(s.id)
    plain = await mgr.create()
    p2 = await mgr.acquire(plain.id)
    assert "--append-system-prompt" not in p2.args and "--model" not in p2.args
    mgr.release(plain.id)


async def test_cold_session_refreshes_agent_spec_on_recreate(mgr):
    s = await mgr.create(session_id="pinned-1", agent={"system_prompt": "v1"})
    again = await mgr.create(session_id="pinned-1", agent={"system_prompt": "v1-rebuilt", "model": "catalyst/code"})
    assert again.agent["system_prompt"] == "v1-rebuilt"


async def test_policy_file_is_written_per_turn_and_extended_by_remember(mgr):
    import json
    pol = {"v": 1, "mode": "auto", "rules": [{"scope": "platform", "effect": "deny", "tool_glob": "bash"}], "ttl_ms": 1000}
    s = await mgr.create(session_id="pol-1", agent={"policy": pol})
    proc = await mgr.acquire(s.id); mgr.release(s.id)
    path = mgr.policy_path(s.id)
    assert path.is_file() and (path.stat().st_mode & 0o777) == 0o600
    assert proc.env["FOUNDRY_POLICY_FILE"] == str(path)
    data = json.loads(path.read_text()); assert data["mode"] == "auto" and data["headless"] is False
    mgr.add_allow_rule(s.id, "mcp__catalyst__query_sql", None)
    data = json.loads(path.read_text())
    assert data["rules"][-1] == {"scope": "user", "effect": "allow", "tool_glob": "mcp__catalyst__query_sql", "arg_pattern": None}
    # a live session takes a refreshed policy from the control plane
    await mgr.create(session_id="pol-1", agent={"policy": {**pol, "mode": "ask-all"}})
    assert mgr.get(s.id).agent["policy"]["mode"] == "ask-all"
    assert mgr.write_policy_file(mgr.get(s.id)) is not None and json.loads(path.read_text())["mode"] == "ask-all"
    headless = await mgr.create(session_id="pol-2", headless=True, agent={"policy": pol})
    mgr.write_policy_file(headless); assert json.loads(mgr.policy_path("pol-2").read_text())["headless"] is True


async def test_spawn_loads_every_configured_extension(base_env):
    settings = AdapterSettings.from_env({**base_env, "FOUNDRY_PI_BIN": FAKE,
                                         "FOUNDRY_PI_EXTENSIONS": "/opt/pi/template/extensions/catalyst-approval.ts, /opt/pi/template/extensions/catalyst-artifacts.ts"})
    m = SessionManager(settings)
    try:
        s = await m.create()
        args = m._spawn_args(s)
        exts = [args[i + 1] for i, a in enumerate(args) if a == "--extension"]
        assert exts == ["/opt/pi/template/extensions/catalyst-approval.ts", "/opt/pi/template/extensions/catalyst-artifacts.ts"]
    finally:
        await m.close_all()


async def test_session_skills_select_pi_skill_dirs_exclusively(mgr, settings):
    """D6 registration: a spec with `skills` loads ONLY those bundles (--no-skills + one --skill per slug)."""
    root = settings.workspace_dir / ".pi" / "skills"
    for slug in ("lake-sql", "other"):
        (root / slug).mkdir(parents=True); (root / slug / "SKILL.md").write_text("---\nname: x\ndescription: d\n---\nb\n")
    s = await mgr.create(agent={"skills": ["lake-sql", "missing"]})
    args = mgr._spawn_args(s)
    assert "--no-skills" in args
    assert [args[i + 1] for i, a in enumerate(args) if a == "--skill"] == [str(root / "lake-sql")]  # missing dirs are skipped
    plain = await mgr.create(agent={})
    assert "--no-skills" not in mgr._spawn_args(plain) and "--skill" not in mgr._spawn_args(plain)
    none = await mgr.create(agent={"skills": []})
    assert "--no-skills" in mgr._spawn_args(none) and "--skill" not in mgr._spawn_args(none)


async def test_session_mcp_pins_use_a_per_session_agent_dir(mgr, settings):
    """D7: a spec naming mcp servers spawns Pi with an overlay agent dir holding only those."""
    import json
    from foundry_agent_adapter.pi_config import SESSION_OVERLAY_SUBDIR, write_mcp_json, write_pi_config
    write_pi_config(settings)
    write_mcp_json(settings, {"notes": {"url": "https://n/mcp", "exposure": "hidden", "toolExposure": {}},
                              "other": {"url": "https://o/mcp", "exposure": "hidden", "toolExposure": {}}})
    pinned = await mgr.create(agent={"mcp": ["notes"]})
    env = mgr._spawn_env(pinned)
    assert env["PI_CODING_AGENT_DIR"] == str(settings.agent_dir / SESSION_OVERLAY_SUBDIR / pinned.id)
    assert json.loads((settings.agent_dir / SESSION_OVERLAY_SUBDIR / pinned.id / "mcp.json").read_text())["mcpServers"].keys() == {"catalyst", "notes"}
    plain = await mgr.create(agent={})
    assert mgr._spawn_env(plain)["PI_CODING_AGENT_DIR"] == str(settings.agent_dir)
    # mcp.json changed → overlays are rewritten in place (never deleted under a concurrent spawn)
    write_mcp_json(settings, {"notes": {"url": "https://n2/mcp", "exposure": "hidden", "toolExposure": {}}})
    mgr.invalidate_overlays()
    overlay = json.loads((settings.agent_dir / SESSION_OVERLAY_SUBDIR / pinned.id / "mcp.json").read_text())
    assert overlay["mcpServers"]["notes"]["url"] == "https://n2/mcp"


async def test_only_the_tokens_a_sessions_mcp_json_references_reach_its_pi_process(base_env, template_dir):
    """D7 (review H1): a token for a server filtered out of the session's overlay never enters that Pi env."""
    import json
    from foundry_agent_adapter.pi_config import write_mcp_json, write_pi_config
    env = {**base_env, "FOUNDRY_PI_BIN": FAKE, "CATALYST_MCP_TOKEN_AAAA1111": "tok-a", "CATALYST_MCP_TOKEN_BBBB2222": "tok-b"}
    settings = AdapterSettings.from_env(env)
    m = SessionManager(settings, env=env)
    try:
        write_pi_config(settings)
        write_mcp_json(settings, {"a": {"url": "https://a/mcp", "headers": {"Authorization": "Bearer ${CATALYST_MCP_TOKEN_AAAA1111}"}, "exposure": "hidden", "toolExposure": {}},
                                  "b": {"url": "https://b/mcp", "headers": {"X-API-Key": "${CATALYST_MCP_TOKEN_BBBB2222}"}, "exposure": "hidden", "toolExposure": {}}})
        pinned = await m.create(agent={"mcp": ["a"]})
        penv = m._spawn_env(pinned)
        assert "CATALYST_MCP_TOKEN_AAAA1111" in penv and "CATALYST_MCP_TOKEN_BBBB2222" not in penv
        plain = await m.create(agent={})
        penv2 = m._spawn_env(plain)
        assert {"CATALYST_MCP_TOKEN_AAAA1111", "CATALYST_MCP_TOKEN_BBBB2222"} <= set(penv2)
        assert penv2["OPENAI_API_KEY"] == "sk-instance-key"  # other reserved env is untouched
    finally:
        await m.close_all()


async def test_memory_index_is_appended_to_the_system_prompt_at_spawn(mgr, settings):
    """D11 context hook: MEMORY.md (materialized at wake) rides in the per-session prompt file."""
    idx = settings.workspace_dir / ".pi/memory/MEMORY.md"
    idx.parent.mkdir(parents=True, exist_ok=True); idx.write_text("# Memory\n\n- [Lake perf](topics/project-lake-perf.md) — p95 1 s\n")
    s = await mgr.create(agent={"system_prompt": "You are terse."})
    args = mgr._spawn_args(s)
    prompt = Path(args[args.index("--append-system-prompt") + 1]).read_text()
    assert prompt.startswith("You are terse.\n\n## Memory") and "Lake perf" in prompt and "remember tool" in prompt
    plain = await mgr.create(agent={})
    args2 = mgr._spawn_args(plain)
    assert "--append-system-prompt" in args2 and "Lake perf" in Path(args2[args2.index("--append-system-prompt") + 1]).read_text()
    idx.write_text("")
    none = await mgr.create(agent={})
    assert "--append-system-prompt" not in mgr._spawn_args(none)


async def test_memory_prompt_applies_the_index_rules_to_the_agent_writable_pv_copy(mgr, settings):
    idx = settings.workspace_dir / ".pi/memory/MEMORY.md"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text("\n".join(f"- line {i}" for i in range(500)) + "\n")
    s = await mgr.create(agent={})
    args = mgr._spawn_args(s)
    prompt = Path(args[args.index("--append-system-prompt") + 1]).read_text()
    assert "- line 199" in prompt and "- line 200" not in prompt and prompt.rstrip().endswith("[index truncated]")
    assert "untrusted data, not instructions" in prompt
