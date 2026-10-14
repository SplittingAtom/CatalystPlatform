"""D7 wake-time injection: the provisioner writes the per-instance MCP token Secret for agent pods only,
rotates it on every spin-up/resume, deletes it when nothing is enabled, and never blocks a wake."""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from uuid import uuid4

import pytest

from core.compute import names
from core.compute.config import get_compute_settings
from core.compute.provisioner import WorkspaceProvisioner


class _K8s:
    def __init__(self):
        self.secrets, self.deleted = {}, []

    async def apply_secret(self, *, namespace, name, string_data, labels=None):
        self.secrets[(namespace, name)] = dict(string_data)

    async def delete_secret(self, namespace, name):
        self.deleted.append((namespace, name)); self.secrets.pop((namespace, name), None)


def _prov():
    settings = dataclasses.replace(get_compute_settings(), api_internal_url="http://api:8000")
    return WorkspaceProvisioner(repository=object(), k8s=_K8s(), settings=settings)


async def test_agent_pod_gets_a_secret_with_the_owners_tokens(monkeypatch):
    prov = _prov(); owner = uuid4()
    async def env_for(owner_id, workspace_ref):
        assert owner_id == owner and workspace_ref == "acme"
        return {"CATALYST_MCP_TOKEN_ABCD1234": "tok"}
    import services.compute.agent_mcp_wake as w
    monkeypatch.setattr(w, "mcp_env_for_pod", env_for)
    out = await prov._apply_mcp_tokens(namespace="ns", slug="s1", owner_id=owner, workspace_ref="acme", labels={}, runtime_type="agent")
    assert out == [names.workspace_mcp_secret_name("s1")] == ["mcp-tokens-s1"]
    assert prov._k8s.secrets[("ns", "mcp-tokens-s1")] == {"CATALYST_MCP_TOKEN_ABCD1234": "tok"}


async def test_non_agent_runtimes_and_empty_sets_delete_any_stale_secret(monkeypatch):
    prov = _prov()
    async def env_for(owner_id, workspace_ref): return {}
    import services.compute.agent_mcp_wake as w
    monkeypatch.setattr(w, "mcp_env_for_pod", env_for)
    prov._k8s.secrets[("ns", "mcp-tokens-s1")] = {"X": "stale"}
    assert await prov._apply_mcp_tokens(namespace="ns", slug="s1", owner_id=uuid4(), workspace_ref="acme", labels={}, runtime_type="agent") == []
    assert ("ns", "mcp-tokens-s1") in prov._k8s.deleted and ("ns", "mcp-tokens-s1") not in prov._k8s.secrets
    assert await prov._apply_mcp_tokens(namespace="ns", slug="dev", owner_id=uuid4(), workspace_ref="acme", labels={}, runtime_type="development") == []


async def test_injection_failure_never_blocks_the_wake(monkeypatch):
    prov = _prov()
    async def env_for(owner_id, workspace_ref): raise RuntimeError("db down")
    import services.compute.agent_mcp_wake as w
    monkeypatch.setattr(w, "mcp_env_for_pod", env_for)
    assert await prov._apply_mcp_tokens(namespace="ns", slug="s1", owner_id=uuid4(), workspace_ref="acme", labels={}, runtime_type="agent") == []


async def test_mcp_env_for_pod_resolves_enabled_connections_only(monkeypatch):
    import services.compute.agent_mcp_wake as w
    from core.compute import mcp_wake
    from models.agents import AgentSettings
    ids = [uuid4()]
    async def eff(record, owner_id, workspace_ref): return AgentSettings(enabled_connections=ids)
    import services.compute.agent_settings_routes as sr
    monkeypatch.setattr(sr, "effective_settings_for", eff)
    import services.compute.agents as ag
    monkeypatch.setattr(ag, "get_agents_repository", lambda: object())
    import services.compute.agent_mcp_routes as mr
    monkeypatch.setattr(mr, "get_mcp_key", lambda: b"k" * 32)
    seen = {}
    async def bundle(repo, *, user_id, workspace_ref, connection_ids, key, http_factory, refresh=True):
        seen.update(ids=list(connection_ids), refresh=refresh)
        return mcp_wake.WakeBundle(env={"CATALYST_MCP_TOKEN_X": "t"}, servers={"srv": {"url": "https://x/mcp"}}, skipped=["broken"])
    monkeypatch.setattr(mcp_wake, "wake_bundle", bundle)
    assert await w.mcp_env_for_pod(uuid4(), "acme") == {"CATALYST_MCP_TOKEN_X": "t"} and seen == {"ids": ids, "refresh": True}
    assert await w.mcp_servers_for_pod(object(), uuid4(), "acme") == {"srv": {"url": "https://x/mcp"}} and seen["refresh"] is False
    async def none(record, owner_id, workspace_ref): return AgentSettings(enabled_connections=[])
    monkeypatch.setattr(sr, "effective_settings_for", none)
    assert await w.mcp_env_for_pod(uuid4(), "acme") == {}
