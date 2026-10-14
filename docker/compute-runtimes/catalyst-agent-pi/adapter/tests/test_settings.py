from __future__ import annotations

import dataclasses

import pytest

from foundry_agent_adapter.settings import AdapterSettings, ConfigError


def test_from_env_reads_every_field(base_env):
    s = AdapterSettings.from_env(base_env)
    assert s.openai_base_url == base_env["OPENAI_BASE_URL"]
    assert s.anthropic_base_url == base_env["ANTHROPIC_BASE_URL"]
    assert s.mcp_url == base_env["CATALYST_MCP_URL"]
    assert str(s.agent_dir) == base_env["PI_CODING_AGENT_DIR"]
    assert str(s.session_dir) == base_env["PI_CODING_AGENT_SESSION_DIR"]
    assert str(s.template_dir) == base_env["FOUNDRY_PI_TEMPLATE_DIR"]
    assert s.pi_bin == "pi"
    assert s.default_model == "catalyst/code"
    assert s.min_pi_version == "0.99.1"


def test_settings_are_immutable(base_env):
    s = AdapterSettings.from_env(base_env)
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.pi_bin = "other"  # type: ignore[misc]


def test_secrets_never_stored_on_settings(base_env):
    """Keys stay in the process env for Pi's own $VAR interpolation; the
    adapter only records whether they are present."""
    s = AdapterSettings.from_env(base_env)
    assert s.has_model_key is True
    assert s.has_lake_key is True
    assert "sk-instance-key" not in repr(s)
    assert "pk_live_lake_key" not in repr(s)


def test_missing_key_is_reported_not_raised(base_env):
    env = {k: v for k, v in base_env.items() if k != "OPENAI_API_KEY"}
    s = AdapterSettings.from_env(env)
    assert s.has_model_key is False


def test_default_model_override(base_env):
    s = AdapterSettings.from_env({**base_env, "FOUNDRY_AGENT_MODEL": "catalyst/fast"})
    assert s.default_model == "catalyst/fast"


def test_missing_required_url_raises_config_error(base_env):
    env = {k: v for k, v in base_env.items() if k != "OPENAI_BASE_URL"}
    with pytest.raises(ConfigError) as ei:
        AdapterSettings.from_env(env).require_model_endpoints()
    assert "OPENAI_BASE_URL" in str(ei.value)


def test_blank_required_url_raises_config_error(base_env):
    with pytest.raises(ConfigError):
        AdapterSettings.from_env({**base_env, "CATALYST_MCP_URL": "  "}).require_mcp()
