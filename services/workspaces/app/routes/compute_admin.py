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

router = APIRouter()

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")


async def _proxy(request: Request, method: str, path: str, json=None):
    token = request.headers.get("Authorization", "")
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.request(method, f"{COMPUTE_SERVICE_URL}{path}",
                                        headers={"Authorization": token}, json=json)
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


@router.get("/volumes")
async def volumes(request: Request, user: CatalystUser = Depends(require_user)):
    return await _proxy(request, "GET", "/volumes")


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


@router.get("/admin/containers/{container_id}/build")
async def build_status(container_id: str, request: Request,
                       user: CatalystUser = Depends(require_user)):
    """Latest build status/logs for a Container (for the build progress view)."""
    return await _proxy(request, "GET", f"/compute/runtimes/{container_id}/builds/latest")
