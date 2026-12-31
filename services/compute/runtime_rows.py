"""The Runtime list row — one serializer for every Runtime list.

``GET /runtimes`` and ``GET /foundry/workspaces/{ref}/runtimes`` both build
rows here so the two shapes cannot drift (Foundry MCP F3). Also the bounded,
fail-soft reconcile of transitional rows that a list poll performs.
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable

# Cap on how many transitional rows one list request will reconcile against
# k8s — enough for any realistic "spinning up" set without letting a large
# fleet turn the grid poll into a k8s fan-out.
LIST_REFRESH_MAX_ROWS = 5

TRANSITIONAL_STATUSES = ("pending", "provisioning", "starting", "stopping")


def _value(v: Any) -> Any:
    return getattr(v, "value", v)


def attributed_ref(w: Any) -> str:
    """The Workspace (Forgejo org) a Runtime row is attributed to, lower-cased.

    A non-empty ``workspace_ref`` alone decides; only without one does the org
    part of ``project_ref`` (``<org>/<repo>``). ``""`` means unattributed. The
    one attribution rule: ``foundry_read`` and ``GET /runtimes?all=true`` share it.
    """
    row_ref = (getattr(w, "workspace_ref", None) or "").strip().lower()
    if row_ref:
        return row_ref
    return (getattr(w, "project_ref", None) or "").split("/", 1)[0].strip().lower()


# The access tiers that open an application to someone besides its owner.
SHARED_TIERS = frozenset({"workspace", "authenticated", "public"})


def hidden_from_members(w: Any) -> bool:
    """Is this Runtime one that only its owner and super-admins may know about
    (CAT-399)? A private application, where any unknown tier is private, and
    the container of a model deployment, whose access the serving service
    keeps. ``ComputeRepository`` applies the same rule in SQL (_OWNER_ONLY)."""
    rtype = str(_value(getattr(w, "type", None)) or "")
    if rtype == "application":
        return str(_value(getattr(w, "access_tier", None)) or "") not in SHARED_TIERS
    return rtype == "model"


def visible_to_member(rows: list, user_id: Any, member_refs: frozenset[str]) -> list:
    """Rows the caller owns, or attributed to a Workspace in ``member_refs``
    and not private to their owner. Unattributed rows are visible only to their
    owner. Returns a new list."""
    return [w for w in rows
            if w.owner_id == user_id or (
                attributed_ref(w) and attributed_ref(w) in member_refs
                and not hidden_from_members(w))]


def serialize_runtime_row(w: Any, user: Any) -> dict[str, Any]:
    """The list-view dict of one Runtime row, relative to ``user`` (``mine``)."""
    paused_at = getattr(w, "paused_at", None)
    return {
        "id": str(w.id), "slug": w.slug, "name": w.name, "status": w.status,
        "type": _value(w.type),
        "subdomain": w.subdomain,
        "access_tier": _value(w.access_tier),
        "project_ref": getattr(w, "project_ref", None),
        "workspace_ref": getattr(w, "workspace_ref", None),
        "container_id": str(w.runtime_id), "container": w.runtime_name,
        "cpus": float(w.cpus), "memory_mb": int(w.memory_mb),
        "storage_gb": int(w.storage_gb), "namespace": w.namespace,
        "created_at": w.created_at.isoformat() if w.created_at else None,
        "owner_id": str(w.owner_id),
        "owner_name": w.owner_name,
        "mine": w.owner_id == user.id,
        "package": w.package_name,
        "status_message": w.status_message,
        "paused_at": paused_at.isoformat() if paused_at else None,
        "app_command": w.app_command,
        "app_port": w.app_port,
        "app_health_path": w.app_health_path,
        "config_source": w.config_source,
        "secret_names": list(getattr(w, "secret_names", None) or []),
        "ssh_nodeport": getattr(w, "ssh_nodeport", None),
    }


async def refresh_transitional_rows(workspaces: list, provisioner_factory: Callable[[], Any]) -> list:
    """Reconcile up to ``LIST_REFRESH_MAX_ROWS`` transitional rows against k8s.

    The portal grid polls a list every 5s while a Runtime spins up; without
    this, a transition only lands on the 60s reconciler tick. Bounded and
    fail-soft (a k8s hiccup keeps the stored row) so listing never breaks.
    """
    transitional = [
        w for w in workspaces if str(_value(w.status)) in TRANSITIONAL_STATUSES
    ][:LIST_REFRESH_MAX_ROWS]
    if not transitional:
        return workspaces
    provisioner = provisioner_factory()
    refreshed = await asyncio.gather(
        *(provisioner.refresh_workspace_runtime_status(w.id) for w in transitional),
        return_exceptions=True,
    )
    fresh_by_id = {r.id: r for r in refreshed if not isinstance(r, BaseException)}
    return [fresh_by_id.get(w.id, w) for w in workspaces]
