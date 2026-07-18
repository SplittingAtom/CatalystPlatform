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

from fastapi import APIRouter, Depends

from api.middleware.auth import get_current_user
from api.routes.workspaces import get_repository, require_workspaces_enabled
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(tags=["compute-native"])


@router.get("/capacity")
async def capacity(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Cluster-wide CPU / RAM / node-health / PV rollup for landing tiles."""
    from core.compute.k8s_client import get_k8s_client

    k8s = get_k8s_client()
    raw = await asyncio.shield(k8s.cluster_metrics())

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
    return [{"id": str(p.id), "name": p.name} for p in packages]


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
            "orphaned": str(w.status) in ("terminated", "error"),
        }
        for w in workspaces
    ]
