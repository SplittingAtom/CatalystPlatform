"""What a Workspace member may see of a teammate's Runtime (Foundry MCP F3).

The ``/foundry`` routes show every owner's Runtimes inside a Workspace. The
caller's own rows (and every row, for a super-admin) keep the full ``/runtimes``
shapes; anyone else's row is cut down to this allowlist. Infrastructure detail
(namespace, ssh_nodeport, ingress_host), credentials (lake/model/serving key ids,
headless service account), the owner's id and user-written commands or output
(app_command, agent_output) never reach a non-owner.
"""

from __future__ import annotations

from typing import Any

from models.compute import Workspace
from services.compute.runtime_rows import serialize_runtime_row

# List-row allowlist for non-owners (values formatted exactly as /runtimes).
REDUCED_ROW_KEYS = frozenset({
    "id", "slug", "name", "type", "status", "status_message", "project_ref",
    "workspace_ref", "container_id", "container", "package", "cpus", "memory_mb",
    "storage_gb", "access_tier", "subdomain", "created_at", "paused_at", "mine",
    "owner_name",
})

# Extra detail fields a non-owner may see on top of the reduced row.
DETAIL_EXTRA_KEYS = frozenset({
    "description", "provision_phase", "init_progress", "effective_access",
    "always_on", "idle_timeout_minutes", "updated_at", "ready_at",
    "last_started_at", "last_stopped_at",
})


def sees_full_row(w: Any, user: Any) -> bool:
    """Owners and super-admins see the full shapes; everyone else is reduced."""
    return bool(getattr(user, "is_super_admin", False)) or w.owner_id == user.id


def reduced_runtime_row(w: Any, user: Any) -> dict[str, Any]:
    row = serialize_runtime_row(w, user)
    return {k: v for k, v in row.items() if k in REDUCED_ROW_KEYS} | {"mine": False}


def project_list_row(w: Any, user: Any) -> dict[str, Any]:
    return serialize_runtime_row(w, user) if sees_full_row(w, user) else reduced_runtime_row(w, user)


def project_detail(ws: Workspace, user: Any) -> dict[str, Any]:
    """``ws`` must already carry ``effective_access`` (hydrated)."""
    full = ws.model_dump(mode="json")
    if sees_full_row(ws, user):
        return full
    extras = {k: full.get(k) for k in DETAIL_EXTRA_KEYS}
    return reduced_runtime_row(ws, user) | extras
