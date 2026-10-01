from __future__ import annotations

import json
from pathlib import Path

import pytest

from foundry_agent_adapter.pi_config import (
    PiConfigReport,
    render_mcp_json,
    render_models_json,
    render_settings_json,
    write_pi_config,
)
from foundry_agent_adapter.settings import AdapterSettings, ConfigError


@pytest.fixture
def settings(base_env):
    return AdapterSettings.from_env(base_env)


def test_models_json_declares_catalyst_aliases_over_injected_urls(settings):
    cfg = render_models_json(settings)
    providers = cfg["providers"]
    oa = providers["catalyst"]
    assert oa["api"] == "openai-completions"
    assert oa["baseUrl"] == settings.openai_base_url
    # The key is referenced by env name so Pi interpolates it at request time —
    # the plaintext key is never written to disk.
    assert oa["apiKey"] == "$OPENAI_API_KEY"
    ids = [m["id"] for m in oa["models"]]
    assert ids == ["catalyst/code", "catalyst/fast", "catalyst/reasoning"]
    an = providers["catalyst-anthropic"]
    assert an["api"] == "anthropic-messages"
    assert an["baseUrl"] == settings.anthropic_base_url
    assert an["apiKey"] == "$ANTHROPIC_AUTH_TOKEN"


def test_models_json_never_contains_plaintext_secrets(settings):
    text = json.dumps(render_models_json(settings))
    assert "sk-instance-key" not in text


def test_models_json_is_strict_json_without_comment_keys(settings):
    cfg = render_models_json(settings)
    assert not any(k.startswith(("//", "#", "$schema")) for k in cfg)
    for p in cfg["providers"].values():
        for m in p["models"]:
            assert not any(k.startswith(("//", "#")) for k in m)


def test_models_json_does_not_mutate_template(settings):
    first = render_models_json(settings)
    second = render_models_json(settings)
    assert first == second
    assert first is not second


def test_models_json_requires_endpoints(base_env):
    env = {k: v for k, v in base_env.items() if k != "ANTHROPIC_BASE_URL"}
    with pytest.raises(ConfigError):
        render_models_json(AdapterSettings.from_env(env))


def test_mcp_json_attaches_platform_server_with_api_key_header(settings):
    cfg = render_mcp_json(settings)
    srv = cfg["mcpServers"]["catalyst"]
    assert srv["url"] == settings.mcp_url
    assert srv["headers"] == {"X-API-Key": "${CATALYST_API_KEY}"}
    assert srv["exposure"] == "direct"
    assert "pk_live_lake_key" not in json.dumps(cfg)


def test_mcp_json_requires_url(base_env):
    env = {k: v for k, v in base_env.items() if k != "CATALYST_MCP_URL"}
    with pytest.raises(ConfigError):
        render_mcp_json(AdapterSettings.from_env(env))


def test_settings_json_pins_default_model_and_trust(settings):
    cfg = render_settings_json(settings)
    assert cfg["defaultProvider"] == "catalyst"
    assert cfg["defaultModel"] == "catalyst/code"
    # RPC mode cannot prompt for project trust; the control plane materializes
    # skills/memory under <workspace>/.pi so trust must be granted non-interactively.
    assert cfg["defaultProjectTrust"] == "always"
    assert cfg["sessionDir"] == str(settings.session_dir)


def test_write_pi_config_writes_all_files_atomically(settings):
    report = write_pi_config(settings)
    assert isinstance(report, PiConfigReport)
    assert report.ok is True
    assert report.error is None
    names = sorted(p.name for p in report.files)
    assert names == ["AGENTS.md", "mcp.json", "models.json", "settings.json"]
    for p in report.files:
        assert p.is_file()
        assert not list(p.parent.glob("*.tmp"))
    assert json.loads((settings.agent_dir / "models.json").read_text())["providers"]
    assert (settings.session_dir).is_dir()


def test_write_pi_config_is_idempotent(settings):
    a = write_pi_config(settings)
    b = write_pi_config(settings)
    assert [p.name for p in a.files] == [p.name for p in b.files]
    assert b.ok


def test_write_pi_config_reports_config_error_instead_of_raising(base_env):
    env = {k: v for k, v in base_env.items() if k != "OPENAI_BASE_URL"}
    report = write_pi_config(AdapterSettings.from_env(env))
    assert report.ok is False
    assert report.error and "OPENAI_BASE_URL" in report.error
    assert report.files == ()


def test_write_pi_config_reports_unwritable_dir(base_env, tmp_path: Path):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a dir")
    env = {**base_env, "PI_CODING_AGENT_DIR": str(blocker / "agent")}
    report = write_pi_config(AdapterSettings.from_env(env))
    assert report.ok is False
    assert report.error


def test_write_pi_config_missing_template_dir_is_reported(base_env, tmp_path: Path):
    env = {**base_env, "FOUNDRY_PI_TEMPLATE_DIR": str(tmp_path / "nope")}
    report = write_pi_config(AdapterSettings.from_env(env))
    assert report.ok is False
    assert "template" in report.error.lower()
