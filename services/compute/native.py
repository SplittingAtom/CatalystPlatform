"""Native compute-service API surface for the non-Runtime nouns:

    Container (definition) · Packages · Storage (volumes) ·
    Capacity (landing-page cluster tiles)

The Foundry **Runtime** surface (the provisioned instance) lives in
``services/compute/runtimes.py`` (canonical ``/runtimes`` + deprecated
``/instances`` alias). /capacity is CLUSTER-wide (visible to all authenticated
users), unlike the quota-scoped /workspaces/dashboard.
"""

import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, Depends, HTTPException

from api.middleware.auth import get_current_user
from api.routes.workspaces import get_repository, require_workspaces_enabled
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(tags=["compute-native"])


def _status_str(status) -> str:
    """Enum-safe status string: WorkspaceStatus.READY -> 'ready'."""
    return getattr(status, "value", None) or str(status)


def _require_admin(user: CurrentUser) -> None:
    if not getattr(user, "is_super_admin", False):
        raise HTTPException(status_code=403, detail="admin required")


@router.get("/capacity")
async def capacity(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Cluster-wide CPU / RAM / node-health / volume rollup for the landing
    tiles. Converged on the ``cluster_capacity`` named query (spec D18) — the
    single source of truth; the bespoke k8s computation is retired.
    """
    from services.compute.metrics_proxy import cluster_capacity

    return await cluster_capacity()


@router.get("/apps/access")
async def app_access(subdomain: str,
                     user: CurrentUser = Depends(get_current_user),
                     _: None = Depends(require_workspaces_enabled)):
    """App access metadata by subdomain, for the BFF forward-auth (v1.3 D9).
    Returns the tier + owner + workspace so the caller's tier eligibility can be
    decided; not ownership-gated (it is auth-decision metadata, not app data)."""
    ws = get_repository().get_workspace_by_subdomain(subdomain)
    if ws is None:
        raise HTTPException(status_code=404, detail="app not found")
    org = (ws.project_ref or "").split("/", 1)[0] if ws.project_ref else None
    return {
        "subdomain": ws.subdomain,
        "access_tier": getattr(ws.access_tier, "value", ws.access_tier),
        "owner_id": str(ws.owner_id),
        "workspace": org,
        "status": _status_str(ws.status),
    }


@router.get("/containers")
async def list_containers(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Container definitions (formerly runtimes)."""
    runtimes = get_repository().list_runtimes()
    return [
        {
            "id": str(r.id), "slug": r.slug, "name": r.name, "image": r.image,
            "status": r.status, "app_port": int(r.app_port),
            "supported_types": [getattr(t, "value", t) for t in r.supported_types],
        }
        for r in runtimes
    ]


@router.get("/packages")
async def list_packages(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    from config.settings import get_app_db_uri
    from core.compute.admin_repository import ComputeAdminRepository

    packages = ComputeAdminRepository(get_app_db_uri()).list_packages()
    return [
        {
            "id": str(p.id), "name": p.name, "description": p.description,
            "requirements": [
                {"name": r.name, **({"version": r.version} if r.version else {})}
                for r in (p.requirements or [])
            ],
        }
        for p in packages
    ]


@router.get("/volumes")
async def list_volumes(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Persistent volumes backing instances (Storage page)."""
    workspaces = get_repository().list_workspaces_for_user(
        user.id,
        is_super_admin=getattr(user, "is_super_admin", False),
        include_terminated=True,
    )
    return [
        {
            "instance": w.slug, "status": w.status, "namespace": w.namespace,
            "storage_gb": int(w.storage_gb),
            "orphaned": _status_str(w.status) in ("terminated", "error"),
            "owner_name": w.owner_name,
            "mine": w.owner_id == user.id,
            "id": str(w.id),
        }
        for w in workspaces
    ]


@router.delete("/volumes/{namespace}", status_code=204)
async def delete_volume(namespace: str,
                        user: CurrentUser = Depends(get_current_user),
                        _: None = Depends(require_workspaces_enabled)):
    """Delete an ORPHANED volume (namespace of a terminated/errored
    instance). Attached volumes are protected. Owner or admin only."""
    from core.compute.k8s_client import get_k8s_client

    repo = get_repository()
    all_ws = repo.list_workspaces_for_user(user.id, is_super_admin=True,
                                           include_terminated=True)
    ws = next((w for w in all_ws if w.namespace == namespace), None)
    if ws is None:
        raise HTTPException(status_code=404, detail="volume not found")
    if not (getattr(user, "is_super_admin", False) or ws.owner_id == user.id):
        raise HTTPException(status_code=403, detail="not your volume")
    if _status_str(ws.status) not in ("terminated", "error"):
        raise HTTPException(status_code=409,
                            detail="volume is attached to a live instance")
    # Tear down the namespace (idempotent: delete_namespace tolerates 404 for
    # rows whose namespace was already reclaimed) THEN hard-delete the tombstone
    # row, so the volume actually disappears from the Storage page instead of
    # lingering as an un-clearable orphaned record.
    await get_k8s_client().delete_namespace(namespace)
    repo.delete_workspace_row(ws.id)
    logger.info("orphaned volume %s (workspace %s) purged by %s",
                namespace, ws.id, user.id)


@router.get("/volumes/longhorn")
async def longhorn_metrics(user: CurrentUser = Depends(get_current_user),
                           _: None = Depends(require_workspaces_enabled)):
    """Longhorn system rollup for the Storage page tiles. Defensive: any
    failure returns available=False rather than an error."""
    import httpx

    base = "http://longhorn-backend.longhorn-system:9500/v1"
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            nodes = (await client.get(f"{base}/nodes")).json().get("data", [])
            vols = (await client.get(f"{base}/volumes")).json().get("data", [])
    except Exception as e:
        logger.debug("longhorn metrics unavailable: %s", e)
        return {"available": False}
    cap = sum(int(d.get("storageMaximum", 0))
              for n in nodes for d in (n.get("disks") or {}).values())
    avail = sum(int(d.get("storageAvailable", 0))
                for n in nodes for d in (n.get("disks") or {}).values())
    sched = sum(int(d.get("storageScheduled", 0))
                for n in nodes for d in (n.get("disks") or {}).values())
    degraded = sum(1 for v in vols if v.get("robustness") not in ("healthy", "unknown"))
    return {
        "available": True,
        "capacity_gib": round(cap / 2**30, 1),
        "available_gib": round(avail / 2**30, 1),
        "used_gib": round((cap - avail) / 2**30, 1),
        "scheduled_gib": round(sched / 2**30, 1),
        "volume_count": len(vols),
        "degraded_count": degraded,
        "node_count": len(nodes),
    }


# ── Admin: reaper (idle reclamation) ────────────────────────────────────

@router.get("/admin/reaper")
async def get_reaper(user: CurrentUser = Depends(get_current_user),
                     _: None = Depends(require_workspaces_enabled)):
    _require_admin(user)
    return get_repository().get_reaper_config()


@router.put("/admin/reaper")
async def put_reaper(body: dict = Body(...),
                     user: CurrentUser = Depends(get_current_user),
                     _: None = Depends(require_workspaces_enabled)):
    _require_admin(user)
    return get_repository().set_reaper_config(body)


@router.get("/admin/reaper/preview")
async def reaper_preview(user: CurrentUser = Depends(get_current_user),
                         _: None = Depends(require_workspaces_enabled)):
    """Dry run: what the current rules WOULD hibernate or delete."""
    from core.compute.k8s_client import get_k8s_client
    from core.compute.reconciler import _is_idle

    _require_admin(user)
    repo = get_repository()
    cfg = repo.get_reaper_config()
    k8s = get_k8s_client()
    now = datetime.now(timezone.utc)
    would_hibernate, would_delete = [], []
    idle_secs = int(cfg["idle_hibernate_hours"] * 3600)
    delete_cutoff = now - timedelta(days=cfg["delete_after_hibernated_days"])
    for w in repo.list_workspaces_for_user(user.id, is_super_admin=True,
                                           include_terminated=False):
        st = _status_str(w.status)
        if st == "ready" and cfg["hibernate_enabled"]:
            try:
                if await _is_idle(k8s, w, idle_secs):
                    would_hibernate.append({"id": str(w.id), "name": w.name,
                                            "owner": w.owner_name})
            except Exception:
                pass
        elif st == "stopped" and cfg["delete_enabled"]:
            stopped_at = w.last_stopped_at or w.updated_at
            if stopped_at and stopped_at < delete_cutoff:
                would_delete.append({"id": str(w.id), "name": w.name,
                                     "owner": w.owner_name})
    return {"rules": cfg, "would_hibernate": would_hibernate,
            "would_delete": would_delete}
