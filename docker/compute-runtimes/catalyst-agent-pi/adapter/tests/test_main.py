from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from foundry_agent_adapter.main import create_app


def _fake_pi(tmp_path: Path, version: str = "0.99.2") -> str:
    fake = tmp_path / "pi"
    fake.write_text(f"#!/bin/sh\necho {version}\n")
    fake.chmod(0o755)
    return str(fake)


def test_healthz_ok_reports_pi_version_and_config(base_env, tmp_path):
    env = {**base_env, "FOUNDRY_PI_BIN": _fake_pi(tmp_path)}
    with TestClient(create_app(env)) as c:
        r = c.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["agent"] == "catalyst-agent-pi"
    assert body["pi"] == {"version": "0.99.2", "ok": True, "error": None}
    assert body["config"]["ok"] is True
    assert sorted(body["config"]["files"]) == ["AGENTS.md", "mcp.json", "models.json", "settings.json"]
    assert body["lake"] is True
    assert body["model"] is True


def test_healthz_degraded_when_pi_too_old(base_env, tmp_path):
    env = {**base_env, "FOUNDRY_PI_BIN": _fake_pi(tmp_path, "0.87.1")}
    with TestClient(create_app(env)) as c:
        body = c.get("/healthz").json()
    assert body["status"] == "degraded"
    assert body["pi"]["ok"] is False


def test_healthz_degraded_when_config_fails(base_env, tmp_path):
    env = {k: v for k, v in base_env.items() if k != "CATALYST_MCP_URL"}
    env["FOUNDRY_PI_BIN"] = _fake_pi(tmp_path)
    with TestClient(create_app(env)) as c:
        body = c.get("/healthz").json()
    assert body["status"] == "degraded"
    assert body["config"]["ok"] is False
    assert "CATALYST_MCP_URL" in body["config"]["error"]


def test_healthz_never_leaks_secrets(base_env, tmp_path):
    env = {**base_env, "FOUNDRY_PI_BIN": _fake_pi(tmp_path)}
    with TestClient(create_app(env)) as c:
        text = c.get("/healthz").text
    assert "sk-instance-key" not in text
    assert "pk_live_lake_key" not in text


def test_healthz_reports_missing_keys(base_env, tmp_path):
    env = {k: v for k, v in base_env.items() if k not in ("OPENAI_API_KEY", "CATALYST_API_KEY")}
    env["FOUNDRY_PI_BIN"] = _fake_pi(tmp_path)
    with TestClient(create_app(env)) as c:
        body = c.get("/healthz").json()
    assert body["lake"] is False
    assert body["model"] is False
