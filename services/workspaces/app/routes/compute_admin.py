"""Compute admin surface for the Workspaces top-level pages.

Proxies the compute service (services/compute) for Containers (images),
Packages, and Storage — forwarding the user's Catalyst JWT so compute
enforces the `compute` module permission. Container images can be created by
importing from a registry or by building from an inline Dockerfile (Kaniko
-> Forgejo registry).
"""

import os

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from ..auth import CatalystUser, require_user
from ..http_client import get_client

router = APIRouter()

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")


async def _proxy(request: Request, method: str, path: str, json=None):
    token = request.headers.get("Authorization", "")
    try:
        resp = await get_client().request(method, f"{COMPUTE_SERVICE_URL}{path}",
                                          headers={"Authorization": token}, json=json,
                                          timeout=60)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")
    if resp.status_code >= 400:
        detail = "compute error"
        try:
            detail = resp.json().get("detail", detail)
        except Exception:
            pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    if resp.status_code == 204 or not resp.content:
        return {}
    return resp.json()


# ── read: native nouns ──────────────────────────────────────────────────

@router.get("/packages")
async def packages(request: Request, user: CatalystUser = Depends(require_user)):
    return await _proxy(request, "GET", "/packages")


@router.post("/packages", status_code=201)
async def create_package(request: Request, user: CatalystUser = Depends(require_user)):
    """Create a package bundle. Body: {name, description?, requirements:[{name,version?}]}."""
    body = await request.json()
    return await _proxy(request, "POST", "/compute/packages", json=body)


@router.patch("/packages/{package_id}")
async def update_package(package_id: str, request: Request,
                         user: CatalystUser = Depends(require_user)):
    body = await request.json()
    return await _proxy(request, "PATCH", f"/compute/packages/{package_id}", json=body)


@router.delete("/packages/{package_id}", status_code=204)
async def delete_package(package_id: str, request: Request,
                         user: CatalystUser = Depends(require_user)):
    await _proxy(request, "DELETE", f"/compute/packages/{package_id}")


@router.get("/volumes")
async def volumes(request: Request, user: CatalystUser = Depends(require_user)):
    return await _proxy(request, "GET", "/volumes")


@router.delete("/volumes/{namespace}", status_code=204)
async def delete_volume(namespace: str, request: Request,
                        user: CatalystUser = Depends(require_user)):
    """Delete an orphaned volume (compute enforces orphan + ownership)."""
    await _proxy(request, "DELETE", f"/volumes/{namespace}")


@router.get("/volumes/longhorn")
async def longhorn(request: Request, user: CatalystUser = Depends(require_user)):
    return await _proxy(request, "GET", "/volumes/longhorn")


@router.get("/volumes/summary")
async def volumes_summary(request: Request, user: CatalystUser = Depends(require_user)):
    return await _proxy(request, "GET", "/volumes/summary")


@router.post("/volumes/purge-orphaned")
async def purge_orphaned(request: Request, user: CatalystUser = Depends(require_user)):
    return await _proxy(request, "POST", "/volumes/purge-orphaned")


@router.post("/volumes/{namespace}/pin")
async def pin_volume(namespace: str, request: Request,
                     user: CatalystUser = Depends(require_user)):
    body = await request.json()
    return await _proxy(request, "POST", f"/volumes/{namespace}/pin", json=body)


@router.post("/volumes/{namespace}/inspect")
async def start_inspect(namespace: str, request: Request,
                        user: CatalystUser = Depends(require_user)):
    return await _proxy(request, "POST", f"/volumes/{namespace}/inspect")


@router.get("/volumes/{namespace}/inspect")
async def inspect_status(namespace: str, request: Request,
                         user: CatalystUser = Depends(require_user)):
    return await _proxy(request, "GET", f"/volumes/{namespace}/inspect")


@router.delete("/volumes/{namespace}/inspect", status_code=204)
async def stop_inspect(namespace: str, request: Request,
                       user: CatalystUser = Depends(require_user)):
    await _proxy(request, "DELETE", f"/volumes/{namespace}/inspect")


@router.get("/admin/reaper")
async def get_reaper(request: Request, user: CatalystUser = Depends(require_user)):
    return await _proxy(request, "GET", "/admin/reaper")


@router.put("/admin/reaper")
async def put_reaper(request: Request, user: CatalystUser = Depends(require_user)):
    body = await request.json()
    token = request.headers.get("Authorization", "")
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.put(f"{COMPUTE_SERVICE_URL}/admin/reaper",
                                    headers={"Authorization": token}, json=body)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail="reaper update failed")
    return resp.json()


@router.get("/admin/reaper/preview")
async def reaper_preview(request: Request, user: CatalystUser = Depends(require_user)):
    return await _proxy(request, "GET", "/admin/reaper/preview")


@router.get("/runtimes")
async def all_runtimes(request: Request, user: CatalystUser = Depends(require_user)):
    """All Runtimes (every member, owner-labeled) for the landing-page
    Workspace cards and the global Runtimes page."""
    return await _proxy(request, "GET", "/runtimes?all=true")


# ── lake browsing (for the Lake access panel) ───────────────────────────

CATALYST_API_URL = os.getenv("CATALYST_API_URL", "http://api:8000").rstrip("/")


async def _lake(request: Request, path: str):
    token = request.headers.get("Authorization", "")
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.get(f"{CATALYST_API_URL}{path}",
                                    headers={"Authorization": token})
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="catalyst api unavailable")
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail="lake request failed")
    return resp.json()


@router.get("/lake/tables")
async def lake_tables(request: Request, user: CatalystUser = Depends(require_user)):
    """Table identifiers visible to the caller (catalog.namespace.table)."""
    return await _lake(request, "/tables")


@router.get("/lake/schema")
async def lake_schema(ns: str, table: str, request: Request,
                      user: CatalystUser = Depends(require_user)):
    """Real column names + types for one table, derived from a 1-row sample
    (the dedicated schema endpoint currently returns empty fields)."""
    data = await _lake(request, f"/query/{ns}/{table}?limit=1")
    return {"columns": data.get("schema", [])}


# ── container images: list + import + build ─────────────────────────────

@router.get("/admin/containers")
async def list_containers(request: Request, user: CatalystUser = Depends(require_user)):
    return await _proxy(request, "GET", "/compute/runtimes")


@router.post("/admin/containers/import", status_code=202)
async def import_container(request: Request, user: CatalystUser = Depends(require_user)):
    """Create a Container by importing an existing image from a registry.
    Body: {name, source_image, app_port?, slug?, description?}."""
    body = await request.json()
    return await _proxy(request, "POST", "/compute/runtimes/import", json=body)


@router.post("/admin/containers/build", status_code=202)
async def build_container(request: Request, user: CatalystUser = Depends(require_user)):
    """Create a Container by building an inline Dockerfile (Kaniko ->
    Forgejo registry). Body: {name, dockerfile, app_port?, slug?, description?}."""
    body = await request.json()
    return await _proxy(request, "POST", "/compute/runtimes/build", json=body)


@router.post("/admin/containers/{container_id}/fork", status_code=202)
async def fork_container(container_id: str, request: Request,
                         user: CatalystUser = Depends(require_user)):
    """Fork a Container into a new one (copies Dockerfile + metadata, builds
    v1 of the copy). Body: {name, slug?, description?, app_port?}."""
    body = await request.json()
    return await _proxy(request, "POST",
                        f"/compute/runtimes/{container_id}/fork", json=body)


@router.get("/admin/containers/{container_id}/build")
async def build_status(container_id: str, request: Request,
                       user: CatalystUser = Depends(require_user)):
    """Latest build status/logs for a Container (for the build progress view)."""
    return await _proxy(request, "GET", f"/compute/runtimes/{container_id}/builds/latest")


# ── container detail: versions, dockerfile, lifecycle (WS spec bff58c60) ──
# Thin pass-throughs; compute enforces the `compute` module permission and
# owns every guard (active-version protection, deprecation rules, builtin
# immutability). 400 details are forwarded so the UI can show them.


@router.patch("/admin/containers/{container_id}")
async def update_container(container_id: str, request: Request,
                           user: CatalystUser = Depends(require_user)):
    """Update name/description/app_port/status (builtins: status only)."""
    body = await request.json()
    return await _proxy(request, "PATCH", f"/compute/runtimes/{container_id}", json=body)


@router.delete("/admin/containers/{container_id}", status_code=204)
async def delete_container(container_id: str, request: Request,
                           user: CatalystUser = Depends(require_user)):
    await _proxy(request, "DELETE", f"/compute/runtimes/{container_id}")


@router.get("/admin/containers/{container_id}/versions")
async def container_versions(container_id: str, request: Request,
                             user: CatalystUser = Depends(require_user)):
    """Every build/version of a Container, newest first, with is_active and
    deprecated_at flags."""
    return await _proxy(request, "GET", f"/compute/runtimes/{container_id}/versions")


@router.post("/admin/containers/{container_id}/versions/{build_id}/activate")
async def activate_container_version(container_id: str, build_id: str, request: Request,
                                     user: CatalystUser = Depends(require_user)):
    return await _proxy(
        request, "POST",
        f"/compute/runtimes/{container_id}/versions/{build_id}/activate")


@router.post("/admin/containers/{container_id}/versions/{build_id}/rebuild", status_code=202)
async def rebuild_container_version(container_id: str, build_id: str, request: Request,
                                    user: CatalystUser = Depends(require_user)):
    return await _proxy(
        request, "POST",
        f"/compute/runtimes/{container_id}/versions/{build_id}/rebuild")


@router.post("/admin/containers/{container_id}/versions/{build_id}/deprecate")
async def deprecate_container_version(container_id: str, build_id: str, request: Request,
                                      user: CatalystUser = Depends(require_user)):
    return await _proxy(
        request, "POST",
        f"/compute/runtimes/{container_id}/versions/{build_id}/deprecate")


@router.post("/admin/containers/{container_id}/versions/{build_id}/restore")
async def restore_container_version(container_id: str, build_id: str, request: Request,
                                    user: CatalystUser = Depends(require_user)):
    return await _proxy(
        request, "POST",
        f"/compute/runtimes/{container_id}/versions/{build_id}/restore")


@router.get("/admin/containers/{container_id}/dockerfile")
async def get_container_dockerfile(container_id: str, request: Request,
                                   user: CatalystUser = Depends(require_user)):
    return await _proxy(request, "GET", f"/compute/runtimes/{container_id}/dockerfile")


@router.put("/admin/containers/{container_id}/dockerfile")
async def put_container_dockerfile(container_id: str, request: Request,
                                   user: CatalystUser = Depends(require_user)):
    """Save (and optionally build) an edited Dockerfile.
    Body: {dockerfile, rebuild?, note?}."""
    body = await request.json()
    return await _proxy(request, "PUT",
                        f"/compute/runtimes/{container_id}/dockerfile", json=body)


@router.get("/admin/containers/{container_id}/logs")
async def container_build_logs(container_id: str, request: Request,
                               user: CatalystUser = Depends(require_user)):
    """Latest build's persisted or live Kaniko logs."""
    return await _proxy(request, "GET", f"/compute/runtimes/{container_id}/logs")
