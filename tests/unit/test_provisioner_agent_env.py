"""WS opencode-p12-t4: provisioner agent API-awareness env + runtime selector.

Covers the CATALYST_* system vars the compute service injects so an opencode
instance is lake-aware with zero setup:
  * _agent_env() → CATALYST_MCP_URL (+ derivation) and CATALYST_FOUNDRY_API_URL
  * _build_pod_spec() → CATALYST_RUNTIME + CATALYST_EDITOR_PORT selector, plus
    the agent env, all as explicit `env` (higher precedence than envFrom).
"""

import dataclasses
from uuid import uuid4

from core.compute.config import get_compute_settings
from core.compute.provisioner import ResolvedWorkspaceConfig, WorkspaceProvisioner


def _provisioner(**overrides):
    base = get_compute_settings()
    settings = dataclasses.replace(
        base,
        api_internal_url=overrides.get(
            "api_internal_url", "http://api.catalyst.svc.cluster.local:8000"),
        mcp_url=overrides.get("mcp_url", ""),
        foundry_api_url=overrides.get(
            "foundry_api_url", "http://compute.catalyst.svc.cluster.local:8000"),
    )
    return WorkspaceProvisioner(repository=object(), k8s=object(), settings=settings)


def _cfg(slug="opencode-tui", app_port=7681):
    return ResolvedWorkspaceConfig(
        slug="inst-1", name="n", description=None,
        runtime_id=uuid4(), runtime_slug=slug,
        runtime_image="git.atom.splittingatom.io/catalyst-containers/workspace-opencode:latest",
        runtime_app_port=app_port,
        package_id=None, package_name=None, package_requirements=[],
        template_id=None, cpus=1.0, memory_mb=1024, storage_gb=5,
    )


def test_agent_env_has_mcp_and_foundry():
    env = _provisioner()._agent_env()
    assert set(env) == {"CATALYST_MCP_URL", "CATALYST_FOUNDRY_API_URL"}
    # No credential in the awareness vars — the key is injected separately.
    assert "KEY" not in "".join(env.values()).upper()


def test_mcp_url_derives_from_api_when_unset():
    env = _provisioner()._agent_env()
    assert env["CATALYST_MCP_URL"] == "http://api.catalyst.svc.cluster.local:8000/mcp"


def test_mcp_url_honors_explicit_override():
    env = _provisioner(mcp_url="https://mcp.example/mcp/")._agent_env()
    # explicit value used as-is (no /mcp re-append)
    assert env["CATALYST_MCP_URL"] == "https://mcp.example/mcp/"


def test_foundry_url_trailing_slash_stripped():
    env = _provisioner(foundry_api_url="http://compute:8000/")._agent_env()
    assert env["CATALYST_FOUNDRY_API_URL"] == "http://compute:8000"


def test_pod_spec_injects_runtime_selector_and_port():
    p = _provisioner()
    spec = p._build_pod_spec(_cfg(slug="opencode-tui", app_port=7681), slug="inst-1", token="t")
    assert spec.env_vars["CATALYST_RUNTIME"] == "opencode-tui"
    assert spec.env_vars["CATALYST_EDITOR_PORT"] == "7681"


def test_pod_spec_web_variant_carries_serve_port():
    p = _provisioner()
    spec = p._build_pod_spec(_cfg(slug="opencode-web", app_port=4096), slug="inst-1", token="t")
    assert spec.env_vars["CATALYST_RUNTIME"] == "opencode-web"
    assert spec.env_vars["CATALYST_EDITOR_PORT"] == "4096"


def test_pod_spec_includes_agent_awareness_env():
    p = _provisioner()
    spec = p._build_pod_spec(_cfg(), slug="inst-1", token="t")
    assert spec.env_vars["CATALYST_MCP_URL"].endswith("/mcp")
    assert spec.env_vars["CATALYST_FOUNDRY_API_URL"].startswith("http")
    # WORKSPACE_SLUG stays present (existing contract preserved)
    assert spec.env_vars["WORKSPACE_SLUG"] == "inst-1"
