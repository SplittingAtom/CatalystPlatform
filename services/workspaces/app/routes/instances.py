"""Project-scoped compute instances for the Project page.

Bridges the Workspaces portal to the compute service (services/compute):
provision / list / hibernate / resume / delete running containers and get
their connect URLs. The user's Catalyst JWT is forwarded so the compute
service enforces the same identity + quota + per-user lake credentials.

Instances are associated with a Project by a name convention
(``<owner>--<repo>--<label>``) until the compute schema carries an explicit
project_id; the panel filters the user's instances by that prefix.
"""

import os
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..auth import CatalystUser, require_user

router = APIRouter(prefix="/projects/{owner}/{repo}")

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")


def _project_tag(owner: str, repo: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", f"{owner}--{repo}".lower()).strip("-")


async def _compute(request: Request, method: str, path: str, **kwargs):
    token = request.headers.get("Authorization", "")
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.request(
                method, f"{COMPUTE_SERVICE_URL}{path}",
                headers={"Authorization": token}, **kwargs,
            )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")
    return resp


@router.delete("", status_code=204)
async def delete_project(owner: str, repo: str, request: Request,
                         user: CatalystUser = Depends(require_user)):
    """Delete a Project (repo) and tear down its running instances."""
    # Tear down instances tagged to this project first.
    listed = await _compute(request, "GET", "/instances")
    if listed.status_code == 200:
        tag = _project_tag(owner, repo)
        for inst in listed.json():
            if str(inst.get("name", "")).startswith(tag):
                await _compute(request, "DELETE", f"/workspaces/{inst['id']}")
    resp = await request.app.state.forgejo.delete_repo(owner, repo, user.forgejo_username)
    if resp.status_code == 403:
        raise HTTPException(status_code=403, detail="you lack admin on this project")
    if resp.status_code not in (204, 404):
        raise HTTPException(status_code=502, detail=f"delete failed ({resp.status_code})")


class ProjectRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=60, pattern=r"^[a-zA-Z0-9._-]+$")


@router.patch("")
async def rename_project(owner: str, repo: str, payload: ProjectRename, request: Request,
                         user: CatalystUser = Depends(require_user)):
    resp = await request.app.state.forgejo.rename_repo(
        owner, repo, payload.name, user.forgejo_username)
    if resp.status_code == 403:
        raise HTTPException(status_code=403, detail="you lack admin on this project")
    if resp.status_code not in (200, 201):
        raise HTTPException(status_code=502, detail=f"rename failed ({resp.status_code})")
    return {"name": payload.name}


@router.get("/instances")
async def list_instances(owner: str, repo: str, request: Request,
                         user: CatalystUser = Depends(require_user)):
    """Running containers for this Project — ALL members' instances (shared
    visibility), each labeled with its owner and a `mine` flag. Reaching this
    route already required project read access; lifecycle actions stay
    owner-only in compute."""
    resp = await _compute(request, "GET", "/instances?all=true")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="cannot list instances")
    tag = _project_tag(owner, repo)
    return [i for i in resp.json() if str(i.get("name", "")).startswith(tag)]


@router.post("/instances", status_code=201)
async def provision_instance(owner: str, repo: str, request: Request,
                             user: CatalystUser = Depends(require_user)):
    """Provision a container for this Project. Body: {container_id, label?,
    cpus?, memory_mb?, storage_gb?}. The Project repo clone URL is passed so
    the container can clone it at spin-up."""
    body = await request.json()
    container_id = body.get("container_id")
    if not container_id:
        raise HTTPException(status_code=400, detail="container_id is required")
    label = re.sub(r"[^a-z0-9-]+", "-", str(body.get("label", "dev")).lower()).strip("-") or "dev"
    name = f"{_project_tag(owner, repo)}--{label}"
    clone_url = f"https://git.atom.splittingatom.io/{owner}/{repo}.git"
    # Mint a managed per-user Forgejo token so the container can clone the
    # (possibly private) Project repo at spin-up as the user.
    git_token = ""
    try:
        await request.app.state.sync.ensure_user(user.email, user.email.split("@")[0], True)
        minted = await request.app.state.sync.mint_managed_pat(user.forgejo_username)
        git_token = minted.get("token", "")
    except Exception:
        git_token = ""
    payload = {
        "name": name,
        "runtime_id": container_id,
        "package_id": body.get("package_id"),
        "cpus": body.get("cpus"),
        "memory_mb": body.get("memory_mb"),
        "storage_gb": body.get("storage_gb", 5),
        "project_clone_url": clone_url,
        "project_git_token": git_token or None,
    }
    payload = {k: v for k, v in payload.items() if v is not None}
    resp = await _compute(request, "POST", "/workspaces", json=payload)
    if resp.status_code not in (200, 201):
        raise HTTPException(status_code=resp.status_code,
                            detail=_detail(resp, "provision failed"))
    return resp.json()


@router.post("/instances/{instance_id}/hibernate")
async def hibernate_instance(owner: str, repo: str, instance_id: str, request: Request,
                             user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "POST", f"/workspaces/{instance_id}/stop")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=_detail(resp, "hibernate failed"))
    return resp.json()


@router.post("/instances/{instance_id}/resume")
async def resume_instance(owner: str, repo: str, instance_id: str, request: Request,
                          user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "POST", f"/workspaces/{instance_id}/start")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=_detail(resp, "resume failed"))
    return resp.json()


@router.delete("/instances/{instance_id}", status_code=204)
async def delete_instance(owner: str, repo: str, instance_id: str, request: Request,
                          user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "DELETE", f"/workspaces/{instance_id}")
    if resp.status_code not in (200, 204):
        raise HTTPException(status_code=resp.status_code, detail=_detail(resp, "delete failed"))


@router.get("/instances/{instance_id}/metrics")
async def instance_metrics(owner: str, repo: str, instance_id: str, request: Request,
                           user: CatalystUser = Depends(require_user)):
    """Per-instance CPU/Memory for the running-container sparkline."""
    resp = await _compute(request, "GET", f"/instances/{instance_id}/metrics")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="no metrics")
    return resp.json()


@router.post("/instances/{instance_id}/commit")
async def commit_instance(owner: str, repo: str, instance_id: str, request: Request,
                          user: CatalystUser = Depends(require_user)):
    """Commit & push the container's project files back to the repo."""
    body = await request.json()
    resp = await _compute(request, "POST", f"/instances/{instance_id}/commit", json=body)
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code,
                            detail=_detail(resp, "commit failed"))
    return resp.json()


@router.get("/instances/{instance_id}/logs")
async def instance_logs(owner: str, repo: str, instance_id: str, request: Request,
                        tail: int = 200, user: CatalystUser = Depends(require_user)):
    """Recent container logs for the in-UI logs viewer (proxy compute)."""
    resp = await _compute(request, "GET", f"/workspaces/{instance_id}/logs?tail={tail}")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="logs unavailable")
    return resp.json()


@router.get("/instances/{instance_id}/connect")
async def connect_url(owner: str, repo: str, instance_id: str, request: Request,
                      user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "GET", f"/workspaces/{instance_id}/open-url")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="no connect url")
    return resp.json()


@router.get("/instances/{instance_id}/injected-env")
async def instance_injected_env(owner: str, repo: str, instance_id: str, request: Request,
                                user: CatalystUser = Depends(require_user)):
    """The env vars injected into this running instance (proxy compute)."""
    resp = await _compute(request, "GET", f"/workspaces/{instance_id}/injected-env")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code,
                            detail=_detail(resp, "injected env unavailable"))
    return resp.json()


def _detail(resp, fallback: str) -> str:
    try:
        return resp.json().get("detail", fallback)
    except Exception:
        return fallback
