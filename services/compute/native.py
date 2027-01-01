"""Native compute-service API surface for the non-Runtime nouns:

    Container (definition) · Packages · Storage (volumes) ·
    Capacity (landing-page cluster tiles)

The Foundry **Runtime** surface (the provisioned instance) lives in
``services/compute/runtimes.py`` (canonical ``/runtimes`` + deprecated
``/instances`` alias). /capacity is CLUSTER-wide (visible to all authenticated
users), unlike the quota-scoped /workspaces/dashboard.
"""

import asyncio
import json
import logging
import os
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, WebSocket
from fastapi.concurrency import run_in_threadpool

from api.middleware.auth import get_current_user
from api.routes.workspaces import get_repository, require_workspaces_enabled
from core.compute.retained import is_deleted
from models.auth import CurrentUser
from services.compute.deployments import note_opened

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
    await note_opened(get_repository(), ws, user)
    org = (ws.project_ref or "").split("/", 1)[0] if ws.project_ref else None
    return {
        "subdomain": ws.subdomain,
        "access_tier": getattr(ws.access_tier, "value", ws.access_tier),
        "owner_id": str(ws.owner_id),
        "workspace": org,
        "status": _status_str(ws.status),
    }


@router.get("/dev-runtimes/access")
async def dev_runtime_access(slug: str,
                             user: CurrentUser = Depends(get_current_user),
                             _: None = Depends(require_workspaces_enabled)):
    """May the caller open the Runtime at ``ws-<slug>``? Asked by the BFF's
    /auth/forward-runtime for its Ingress (CAT-426). The same rule as
    ``GET /runtimes/{id}/open-url``, which hands out that address."""
    from api.routes import workspaces as ws_routes
    from models.compute import WorkspaceAccessLevel

    repo = get_repository()
    ws = await run_in_threadpool(repo.get_workspace_by_slug, slug)
    if ws is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    await ws_routes._require_action(
        user, ws, WorkspaceAccessLevel.READER, "inspect", repo)
    return {"slug": ws.slug}


@router.get("/containers")
async def list_containers(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Container definitions (formerly runtimes).

    Disabled Containers are hidden here — this list feeds provisioning
    pickers; the admin surface (/compute/runtimes) still returns them.
    Retired Containers (CAT-403) are hidden by slug whatever their status.
    """
    from core.compute.retired import is_retired_container

    runtimes = get_repository().list_runtimes()
    return [
        {
            "id": str(r.id), "slug": r.slug, "name": r.name, "image": r.image,
            "status": r.status, "app_port": int(r.app_port),
            "supported_types": [getattr(t, "value", t) for t in r.supported_types],
            "supports_pause": bool(getattr(r, "supports_pause", True)),
        }
        for r in runtimes
        if getattr(r.status, "value", r.status) != "disabled"
        and not is_retired_container(r.slug)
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


def _require_volume_owner(user: CurrentUser, ws) -> None:
    """Owner or super-admin. The volume of a private deployment does not exist
    for anyone else (CAT-399)."""
    from services.compute.runtime_rows import hidden_from_members

    if getattr(user, "is_super_admin", False) or ws.owner_id == user.id:
        return
    if hidden_from_members(ws):
        raise HTTPException(status_code=404, detail="volume not found")
    raise HTTPException(status_code=403, detail="not your volume")


@router.get("/volumes")
async def list_volumes(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Persistent volumes backing instances (Storage page).

    Each row carries provisioning provenance (``provisioned_at`` +
    ``provisioned_by``), size, and — for orphaned volumes (a destroyed runtime
    whose volume is retained) — ``terminated_at`` and the projected ``reap_at``
    so the UI can show a "time until reap" countdown.
    """
    repo = get_repository()
    workspaces = repo.list_workspaces_for_user(
        user.id,
        is_super_admin=getattr(user, "is_super_admin", False),
        include_terminated=True,
    )
    try:
        retention_h = float(repo.get_reaper_config().get("orphan_retention_hours", 48) or 0)
    except Exception:
        retention_h = 48.0

    def _iso(dt):
        return dt.isoformat() if dt else None

    rows = []
    for w in workspaces:
        orphaned = is_deleted(w)
        reap_at = None
        if orphaned and retention_h > 0 and getattr(w, "terminated_at", None):
            reap_at = _iso(w.terminated_at + timedelta(hours=retention_h))
        rows.append({
            "instance": w.slug, "status": w.status, "namespace": w.namespace,
            "project_ref": getattr(w, "project_ref", None),
            "storage_gb": int(w.storage_gb),
            "orphaned": orphaned,
            "owner_name": w.owner_name,
            "provisioned_by": w.owner_name,
            "provisioned_at": _iso(getattr(w, "created_at", None)),
            "terminated_at": _iso(getattr(w, "terminated_at", None)),
            "reap_at": reap_at,
            "locked": bool(getattr(w, "locked", False)),
            "mine": w.owner_id == user.id,
            "id": str(w.id),
        })
    return rows


@router.get("/volumes/summary")
async def volumes_summary(user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    """Aggregate storage rollup for the Storage page: total count + storage,
    orphaned totals, and per-status / per-owner breakdowns. Scoped to the
    caller's visible volumes (all volumes for admins)."""
    workspaces = get_repository().list_workspaces_for_user(
        user.id, is_super_admin=getattr(user, "is_super_admin", False),
        include_terminated=True)
    total_gb = 0
    orphaned_gb = 0
    orphaned_count = 0
    by_status: dict = {}
    by_owner: dict = {}
    for w in workspaces:
        gb = int(w.storage_gb or 0)
        st = _status_str(w.status)
        total_gb += gb
        bs = by_status.setdefault(st, {"count": 0, "storage_gb": 0})
        bs["count"] += 1
        bs["storage_gb"] += gb
        owner = w.owner_name or "unknown"
        bo = by_owner.setdefault(owner, {"count": 0, "storage_gb": 0})
        bo["count"] += 1
        bo["storage_gb"] += gb
        if is_deleted(w):
            orphaned_count += 1
            orphaned_gb += gb
    return {
        "volume_count": len(workspaces),
        "total_storage_gb": total_gb,
        "orphaned_count": orphaned_count,
        "orphaned_storage_gb": orphaned_gb,
        "by_status": by_status,
        "by_owner": by_owner,
    }


@router.post("/volumes/purge-orphaned")
async def purge_orphaned_volumes(user: CurrentUser = Depends(get_current_user),
                                 _: None = Depends(require_workspaces_enabled)):
    """Bulk 'clear all orphaned volumes' — hard-delete (namespace + PVC/Longhorn
    volume + row) every orphaned volume the caller owns (all, for admins).
    Locked (pinned) volumes are skipped."""
    from core.compute.k8s_client import get_k8s_client

    repo = get_repository()
    is_admin = getattr(user, "is_super_admin", False)
    all_ws = repo.list_workspaces_for_user(user.id, is_super_admin=True,
                                           include_terminated=True)
    k8s = get_k8s_client()
    purged, skipped_locked = 0, 0
    for w in all_ws:
        if not is_deleted(w):
            continue
        if not (is_admin or w.owner_id == user.id):
            continue
        if getattr(w, "locked", False):
            skipped_locked += 1
            continue
        try:
            await k8s.delete_namespace(w.namespace)
            repo.delete_workspace_row(w.id)
            purged += 1
        except Exception as e:
            logger.warning("bulk purge failed for %s: %s", w.namespace, e)
    logger.info("bulk-purged %d orphaned volumes by %s", purged, user.id)
    return {"purged": purged, "skipped_locked": skipped_locked}


@router.post("/volumes/{namespace}/pin")
async def pin_volume(namespace: str, body: dict = Body(default={}),
                     user: CurrentUser = Depends(get_current_user),
                     _: None = Depends(require_workspaces_enabled)):
    """Pin/keep an orphaned volume: exempt it from the 48h reaper (or re-arm it).
    Body ``{"locked": true|false}`` (default true). Owner or admin."""
    repo = get_repository()
    all_ws = repo.list_workspaces_for_user(user.id, is_super_admin=True,
                                           include_terminated=True)
    ws = next((w for w in all_ws if w.namespace == namespace), None)
    if ws is None:
        raise HTTPException(status_code=404, detail="volume not found")
    _require_volume_owner(user, ws)
    locked = bool(body.get("locked", True))
    repo.set_workspace_locked(ws.id, locked)
    logger.info("volume %s locked=%s by %s", namespace, locked, user.id)
    return {"id": str(ws.id), "namespace": namespace, "locked": locked}


# ── Volume inspector (WS 3477a6f7 Phase 2) ──────────────────────────────
# An "Inspect" action spins up an ephemeral container mounting the retained
# volume, so the user can browse/recover files and git commit/push through a
# browser terminal (portal xterm -> BFF WS proxy -> this WS -> pod exec).

_INSPECTOR_TTL_SECONDS = int(os.getenv("COMPUTE_INSPECTOR_TTL_SECONDS", "3600"))


def _inspector_image() -> str:
    """Image for the inspector pod — a lightweight runtime with git + a shell.
    Configurable; defaults to the code-server runtime (has git, sh)."""
    explicit = os.getenv("COMPUTE_INSPECTOR_IMAGE")
    if explicit:
        return explicit
    registry = os.getenv(
        "COMPUTE_IMAGE_REGISTRY",
        "git.atom.splittingatom.io/catalyst-containers").rstrip("/")
    runtime = os.getenv("COMPUTE_INSPECTOR_RUNTIME", "code-server")
    return f"{registry}/workspace-{runtime}:latest"


def _resolve_volume_ws(user: CurrentUser, namespace: str):
    """Resolve a volume's workspace row by namespace + authorize owner/admin."""
    repo = get_repository()
    ws = next((w for w in repo.list_workspaces_for_user(
        user.id, is_super_admin=True, include_terminated=True)
        if w.namespace == namespace), None)
    if ws is None:
        raise HTTPException(status_code=404, detail="volume not found")
    _require_volume_owner(user, ws)
    return ws


@router.post("/volumes/{namespace}/inspect")
async def start_inspector(namespace: str,
                          user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    """Provision the inspector pod on the retained volume. Owner or admin."""
    from core.compute import names
    from core.compute.k8s_client import get_k8s_client

    ws = _resolve_volume_ws(user, namespace)
    k8s = get_k8s_client()
    if not await k8s.namespace_exists(namespace):
        raise HTTPException(status_code=409, detail="volume storage no longer exists")
    await k8s.create_inspector_pod(
        namespace, ws.slug, names.workspace_app_name(ws.slug),
        _inspector_image(), ttl_seconds=_INSPECTOR_TTL_SECONDS)
    phase = await k8s.get_inspector_pod_phase(namespace, ws.slug)
    logger.info("inspector started for %s (slug=%s) by %s", namespace, ws.slug, user.id)
    return {"namespace": namespace, "slug": ws.slug,
            "phase": phase or "Pending", "ttl_seconds": _INSPECTOR_TTL_SECONDS}


@router.get("/volumes/{namespace}/inspect")
async def inspector_status(namespace: str,
                           user: CurrentUser = Depends(get_current_user),
                           _: None = Depends(require_workspaces_enabled)):
    """Poll the inspector pod phase; ``ready`` once it can accept a terminal."""
    from core.compute.k8s_client import get_k8s_client

    ws = _resolve_volume_ws(user, namespace)
    phase = await get_k8s_client().get_inspector_pod_phase(namespace, ws.slug)
    return {"namespace": namespace, "phase": phase, "ready": phase == "Running"}


@router.delete("/volumes/{namespace}/inspect", status_code=204)
async def stop_inspector(namespace: str,
                         user: CurrentUser = Depends(get_current_user),
                         _: None = Depends(require_workspaces_enabled)):
    """Tear down the inspector pod (the PVC/volume is untouched)."""
    from core.compute.k8s_client import get_k8s_client

    ws = _resolve_volume_ws(user, namespace)
    await get_k8s_client().delete_inspector_pod(namespace, ws.slug)
    logger.info("inspector stopped for %s by %s", namespace, user.id)


@router.websocket("/volumes/{namespace}/inspect/ws/terminal")
async def inspector_terminal_ws(websocket: WebSocket, namespace: str):
    """Browser terminal into the inspector pod (same wire protocol as the
    workspace terminal: JSON ``{token}`` handshake, then binary stdin / text
    resize). Reuses the pod-exec relay. Owner/admin (Editor+) only."""
    from api.routes.compute_ws import (
        AUTH_TIMEOUT_SECONDS, _relay_session, _resolve_workspace_session,
    )
    from core.compute.k8s_client import get_k8s_client
    from models.compute import WorkspaceAccessLevel

    await websocket.accept()
    try:
        raw = await asyncio.wait_for(websocket.receive_text(),
                                     timeout=AUTH_TIMEOUT_SECONDS)
        token = json.loads(raw).get("token", "")
    except Exception:
        await websocket.close(code=4401, reason="Invalid auth message")
        return

    # System lookup by namespace -> workspace id (access is checked next).
    repo = get_repository()
    try:
        with repo._get_cursor() as cur:  # noqa: SLF001
            cur.execute(
                "SELECT id, slug FROM compute_workspaces WHERE namespace = %s",
                (namespace,))
            row = cur.fetchone()
    except Exception as e:
        await websocket.close(code=4500, reason=f"lookup error: {e}")
        return
    if not row:
        await websocket.close(code=4404, reason="volume not found")
        return

    from uuid import UUID
    session = _resolve_workspace_session(token, UUID(str(row["id"])))
    if session is None:
        await websocket.close(code=4401, reason="Not authorized for this volume")
        return
    _uid, access_level, slug = session
    rank = {WorkspaceAccessLevel.READER: 1, WorkspaceAccessLevel.EDITOR: 2,
            WorkspaceAccessLevel.ADMIN: 3}
    if rank.get(access_level, 0) < rank[WorkspaceAccessLevel.EDITOR]:
        await websocket.close(code=4403, reason="Editor access required")
        return

    k8s = get_k8s_client()
    phase = await k8s.get_inspector_pod_phase(namespace, slug)
    if phase != "Running":
        await websocket.send_text(
            f"\r\nInspector container not ready (phase={phase}). "
            f"Wait a moment and reopen.\r\n")
        await websocket.close(code=4409, reason="inspector not running")
        return

    shell_cmd = [
        "/bin/sh", "-c",
        "cd /home/workspace 2>/dev/null; "
        "if command -v bash > /dev/null 2>&1; then exec bash; else exec sh; fi",
    ]
    try:
        stream_cm = k8s.open_pod_exec_stream(
            namespace, slug, command=shell_cmd, container="workspace", tty=True)
        async with stream_cm as k8s_ws:
            await _relay_session(websocket, k8s_ws)
    except Exception as e:
        logger.info("inspector terminal ended: %s", e)
        try:
            await websocket.close()
        except Exception:
            pass


@router.delete("/volumes/{namespace}", status_code=204)
async def delete_volume(namespace: str,
                        user: CurrentUser = Depends(get_current_user),
                        _: None = Depends(require_workspaces_enabled)):
    """Delete an ORPHANED volume (namespace of a deleted Runtime).
    The volume of any other Runtime is protected, a failing one included. Owner or admin only."""
    from core.compute.k8s_client import get_k8s_client

    repo = get_repository()
    all_ws = repo.list_workspaces_for_user(user.id, is_super_admin=True,
                                           include_terminated=True)
    ws = next((w for w in all_ws if w.namespace == namespace), None)
    if ws is None:
        raise HTTPException(status_code=404, detail="volume not found")
    _require_volume_owner(user, ws)
    if not is_deleted(ws):
        raise HTTPException(status_code=409, detail="volume belongs to a Runtime that was not "
                                                    "deleted; delete the Runtime first")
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
