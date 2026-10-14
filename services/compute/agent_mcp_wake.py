"""Wake-time MCP wiring for agent pods (spec fc2ee8af D7).

Two callers, one resolver (:mod:`core.compute.mcp_wake`):

* the provisioner asks :func:`mcp_env_for_pod` for the token env block it seals
  into the per-instance k8s Secret while (re)creating a conversational agent pod;
* the materializer asks :func:`mcp_servers_for_pod` for the secret-free
  ``mcpServers`` entries it ships to the pod's ``mcp.json``.

Both are fail-soft: any problem (no wrapping key, DB, refresh) logs and yields
nothing, so an MCP hiccup never blocks a wake.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

logger = logging.getLogger(__name__)


def _key() -> bytes:
    from services.compute.agent_mcp_routes import get_mcp_key
    return get_mcp_key()


async def _bundle(record, owner_id: UUID, workspace_ref: str, *, refresh: bool):
    from core.compute.mcp_wake import wake_bundle
    from services.compute.agent_mcp_routes import http_client
    from services.compute.agent_settings_routes import effective_settings_for

    settings = await effective_settings_for(record, owner_id, workspace_ref)
    ids = list(settings.enabled_connections or [])
    if not ids:
        return None
    return await wake_bundle(record, user_id=owner_id, workspace_ref=workspace_ref, connection_ids=ids, key=_key(),
                             http_factory=http_client, refresh=refresh)


async def mcp_env_for_pod(owner_id: UUID, workspace_ref: str) -> dict[str, str]:
    """``CATALYST_MCP_TOKEN_<id8> → plaintext`` for the pod Secret; {} when nothing is enabled or on any failure."""
    from services.compute.agents import get_agents_repository
    try:
        bundle = await _bundle(get_agents_repository(), owner_id, workspace_ref, refresh=True)
    except Exception as e:  # fail-soft: the pod boots without third-party MCP servers
        logger.warning("mcp tokens unavailable for %s/%s: %s", workspace_ref, owner_id, e)
        return {}
    if bundle is None:
        return {}
    if bundle.skipped:
        logger.warning("mcp connections skipped at wake for %s/%s: %s", workspace_ref, owner_id, ", ".join(bundle.skipped))
    for name, tools in bundle.changed.items():
        try:
            from core.event_publishers import publish_agent_mcp_event
            publish_agent_mcp_event("tools_changed", workspace_ref, user_id=str(owner_id), data={"name": name, "changed": tools, "detected": "wake"})
        except Exception as e:  # best-effort
            logger.warning("agent.mcp.tools_changed event not published: %s", e)
    return dict(bundle.env)


async def drop_pod_tokens(owner_id: UUID, workspace_ref: str, principal_tag: str) -> bool:
    """Revoke/delete: remove the owner's per-instance token Secret now (the running pod keeps its env
    until the next wake, which rebuilds the Secret from what is still enabled). Best-effort."""
    try:
        from core.compute import names
        from core.compute.agent_pods import find_agent_runtime
        from services.compute.agents import get_provisioner, get_repository
        ws = find_agent_runtime(get_repository(), owner_id, workspace_ref, principal_tag)
        if ws is None:
            return False
        await get_provisioner()._k8s.delete_secret(ws.namespace, names.workspace_mcp_secret_name(ws.slug))  # noqa: SLF001
        return True
    except Exception as e:
        logger.warning("mcp token Secret not dropped for %s/%s: %s", workspace_ref, owner_id, e)
        return False


async def mcp_servers_for_pod(record, owner_id: UUID, workspace_ref: str) -> dict[str, dict[str, Any]]:
    """Secret-free mcp.json entries for the materializer (tokens were injected at spin-up)."""
    try:
        bundle = await _bundle(record, owner_id, workspace_ref, refresh=False)
    except Exception as e:
        logger.warning("mcp servers unavailable for %s/%s: %s", workspace_ref, owner_id, e)
        return {}
    return dict(bundle.servers) if bundle else {}
