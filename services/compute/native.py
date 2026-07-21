"""Native compute-service API surface, per the Workspaces terminology:

    Container (definition) · running container (instance) · Packages ·
    Storage (volumes) · Capacity (landing-page cluster tiles)

Read-only v1 scaffold delegating to the shared compute repositories; the
legacy /compute/* + /workspaces/* routes remain the mutation surface during
the deprecation window. /capacity is CLUSTER-wide (visible to all
authenticated users), unlike the quota-scoped /workspaces/dashboard.
"""

import asyncio
import logging
import shlex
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
    """Cluster-wide CPU / RAM / node-health / PV rollup for landing tiles."""
    from core.compute.k8s_client import get_k8s_client

    k8s = get_k8s_client()
    # Cluster tiles need CPU/RAM/nodes only — skip the slow cluster-wide pod
    # scan so this stays well under the BFF timeout.
    raw = await asyncio.shield(k8s.cluster_metrics(include_pod_counts=False))

    repo = get_repository()
    all_workspaces = repo.list_workspaces_for_user(
        user.id, is_super_admin=True, include_terminated=False,
    )
    cpu_total = float(raw.get("total_cpu_cores", 0.0) or 0.0)
    cpu_used = float(raw.get("used_cpu_cores", 0.0) or 0.0)
    mem_total = float(raw.get("total_memory_gib", 0.0) or 0.0)
    mem_used = float(raw.get("used_memory_gib", 0.0) or 0.0)
    return {
        "nodes": {"ready": int(raw.get("nodes_ready", 0)), "total": int(raw.get("nodes_total", 0))},
        "cpu": {
            "used": round(cpu_used, 2), "total": round(cpu_total, 2), "unit": "cores",
            "percent": round(cpu_used / cpu_total * 100.0, 1) if cpu_total else 0.0,
        },
        "memory": {
            "used": round(mem_used, 1), "total": round(mem_total, 1), "unit": "GiB",
            "percent": round(mem_used / mem_total * 100.0, 1) if mem_total else 0.0,
        },
        "volumes": {
            "count": len(all_workspaces),
            "provisioned_gib": round(sum(float(w.storage_gb or 0) for w in all_workspaces), 1),
        },
    }


@router.get("/instances")
async def list_instances(
    all: bool = False,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Running containers (instances) visible to the caller.

    With ``all=true`` every user's instances are returned (with owner labels)
    so shared-project members get visibility; lifecycle routes still enforce
    per-instance ownership, and the portal checks project access first.
    """
    workspaces = get_repository().list_workspaces_for_user(
        user.id,
        is_super_admin=all or getattr(user, "is_super_admin", False),
        include_terminated=False,
    )
    return [
        {
            "id": str(w.id), "slug": w.slug, "name": w.name, "status": w.status,
            "container_id": str(w.runtime_id), "container": w.runtime_name,
            "cpus": float(w.cpus), "memory_mb": int(w.memory_mb),
            "storage_gb": int(w.storage_gb), "namespace": w.namespace,
            "created_at": w.created_at.isoformat() if w.created_at else None,
            "owner_id": str(w.owner_id),
            "owner_name": w.owner_name,
            "mine": w.owner_id == user.id,
            "package": w.package_name,
            "status_message": w.status_message,
        }
        for w in workspaces
    ]


@router.get("/instances/{instance_id}/metrics")
async def instance_metrics(instance_id: str,
                           user: CurrentUser = Depends(get_current_user),
                           _: None = Depends(require_workspaces_enabled)):
    """Instantaneous CPU (millicores) + memory (MiB) for one instance, from
    metrics-server. The portal accumulates a rolling sparkline client-side."""
    from uuid import UUID
    from core.compute.k8s_client import get_k8s_client

    ws = get_repository().get_workspace(UUID(instance_id))
    if ws is None:
        return {"cpu_millicores": 0.0, "memory_mib": 0.0}
    metrics = await get_k8s_client().workspace_pod_metrics(ws.namespace)
    usage = metrics.get(ws.slug) or {}
    return {
        "cpu_millicores": usage.get("cpu_millicores", 0.0),
        "memory_mib": usage.get("memory_mib", 0.0),
        "cpus": float(ws.cpus),
        "memory_mb": int(ws.memory_mb),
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
    await get_k8s_client().delete_namespace(namespace)
    logger.info("volume namespace %s deleted by %s", namespace, user.id)


@router.post("/instances/{instance_id}/commit")
async def commit_instance(instance_id: str,
                          body: dict = Body(default={}),
                          user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    """Commit & push the project files inside a RUNNING container back to
    its repo (rescues uncommitted work). Owner only; the clone remote
    already embeds the instance's managed token."""
    from uuid import UUID

    from core.compute.k8s_client import get_k8s_client

    ws = get_repository().get_workspace(UUID(instance_id))
    if ws is None:
        raise HTTPException(status_code=404, detail="instance not found")
    if not (getattr(user, "is_super_admin", False) or ws.owner_id == user.id):
        raise HTTPException(status_code=403, detail="not your instance")
    message = str(body.get("message") or "checkpoint from Catalyst Foundry")[:200]
    email = getattr(user, "email", "") or "workspaces@catalyst.local"
    script = (
        "cd /home/workspace && "
        # exec may run as root while the repo is owned by uid 1000
        "git config --global --add safe.directory /home/workspace && "
        "git config user.email " + shlex.quote(email) + " && "
        "git config user.name " + shlex.quote(email.split("@")[0]) + " && "
        "git add -A && "
        "if git diff --cached --quiet; then echo NOTHING_TO_COMMIT; else "
        "git commit -q -m " + shlex.quote(message) + " && git push -q origin HEAD && "
        "echo COMMITTED:$(git rev-parse --short HEAD); fi"
    )
    try:
        out = await get_k8s_client().exec_in_workspace(
            ws.namespace, ws.slug, ["sh", "-c", script])
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    out = (out or "").strip()
    if "NOTHING_TO_COMMIT" in out:
        return {"committed": False, "detail": "nothing to commit"}
    if "COMMITTED:" in out:
        sha = out.rsplit("COMMITTED:", 1)[1].strip().splitlines()[0]
        return {"committed": True, "commit_sha": sha}
    raise HTTPException(status_code=502, detail=f"git failed: {out[-300:]}")


@router.get("/instances/{instance_id}/git")
async def instance_git_status(instance_id: str,
                              files: bool = False,
                              user: CurrentUser = Depends(get_current_user),
                              _: None = Depends(require_workspaces_enabled)):
    """Git status of the container working tree, for the wrapper-page bar
    and instance-row badges: branch, dirty file count, commits ahead of
    upstream, last commit — plus the changed-file list when ``files=true``."""
    from uuid import UUID

    from core.compute.k8s_client import get_k8s_client

    ws = get_repository().get_workspace(UUID(instance_id))
    if ws is None:
        raise HTTPException(status_code=404, detail="instance not found")
    if not (getattr(user, "is_super_admin", False) or ws.owner_id == user.id):
        raise HTTPException(status_code=403, detail="not your instance")
    script = (
        "cd /home/workspace 2>/dev/null && "
        "git config --global --add safe.directory /home/workspace >/dev/null 2>&1; "
        "if [ ! -d .git ]; then echo NOGIT; exit 0; fi; "
        "echo BRANCH:$(git rev-parse --abbrev-ref HEAD 2>/dev/null); "
        "echo DIRTY:$(git status --porcelain 2>/dev/null | wc -l); "
        "echo AHEAD:$(git rev-list --count @{u}..HEAD 2>/dev/null || echo 0); "
        "echo LAST:$(git log -1 --format='%h|%s|%cr' 2>/dev/null)"
    )
    if files:
        script += "; echo FILES; git status --porcelain 2>/dev/null | head -200"
    try:
        out = await get_k8s_client().exec_in_workspace(
            ws.namespace, ws.slug, ["sh", "-c", script])
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    result: dict = {"branch": "", "dirty": 0, "ahead": 0,
                    "last_sha": "", "last_message": "", "last_when": "",
                    "repo": ws.name}
    if "NOGIT" in (out or ""):
        raise HTTPException(status_code=404, detail="no git repo in this container")
    lines = (out or "").splitlines()
    in_files = False
    file_rows: list[dict] = []
    for line in lines:
        if line.strip() == "FILES":
            in_files = True
            continue
        if in_files:
            # porcelain: XY <path> (XY = staged/unstaged codes)
            if len(line) > 3:
                file_rows.append({"status": line[:2].strip() or "??",
                                  "path": line[3:].strip()})
            continue
        line = line.strip()
        if line.startswith("BRANCH:"):
            result["branch"] = line[7:].strip()
        elif line.startswith("DIRTY:"):
            result["dirty"] = int(line[6:].strip() or 0)
        elif line.startswith("AHEAD:"):
            result["ahead"] = int(line[6:].strip() or 0)
        elif line.startswith("LAST:"):
            parts = line[5:].split("|", 2)
            if len(parts) == 3:
                result["last_sha"], result["last_message"], result["last_when"] = parts
    if files:
        result["files"] = file_rows
    return result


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
