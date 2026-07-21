"""Id-addressed Runtime actions for the global Runtimes overview page.

Unlike the project-scoped routes in instances.py, these act on a Runtime by its
id alone (no owner/repo), so the top-level Runtimes page can Connect, view Logs,
Hibernate/Resume, and Delete any of the user's Runtimes. Each proxies the
compute service, which enforces the same identity + ownership.
"""

import os

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from ..auth import CatalystUser, require_user

router = APIRouter(prefix="/runtimes")

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")


async def _compute(request: Request, method: str, path: str):
    token = request.headers.get("Authorization", "")
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            return await client.request(method, f"{COMPUTE_SERVICE_URL}{path}",
                                        headers={"Authorization": token})
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")


@router.post("/{runtime_id}/hibernate")
async def hibernate(runtime_id: str, request: Request,
                    user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "POST", f"/runtimes/{runtime_id}/hibernate")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="hibernate failed")
    return resp.json()


@router.post("/{runtime_id}/resume")
async def resume(runtime_id: str, request: Request,
                 user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "POST", f"/runtimes/{runtime_id}/start")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="resume failed")
    return resp.json()


@router.delete("/{runtime_id}", status_code=204)
async def delete(runtime_id: str, request: Request,
                 user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "DELETE", f"/runtimes/{runtime_id}")
    if resp.status_code not in (200, 204):
        raise HTTPException(status_code=resp.status_code, detail="delete failed")


@router.post("/{runtime_id}/commit")
async def commit(runtime_id: str, request: Request,
                 user: CatalystUser = Depends(require_user)):
    body = await request.json()
    token = request.headers.get("Authorization", "")
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(f"{COMPUTE_SERVICE_URL}/runtimes/{runtime_id}/commit",
                                     headers={"Authorization": token}, json=body)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")
    if resp.status_code != 200:
        detail = "commit failed"
        try: detail = resp.json().get("detail", detail)
        except Exception: pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.get("/{runtime_id}/git")
async def git_status(runtime_id: str, request: Request, files: bool = False,
                     user: CatalystUser = Depends(require_user)):
    """Git bar data for the wrapper page and row badges (proxy compute)."""
    resp = await _compute(request, "GET",
                          f"/runtimes/{runtime_id}/git?files={str(files).lower()}")
    if resp.status_code != 200:
        detail = "git status unavailable"
        try:
            detail = resp.json().get("detail", detail)
        except Exception:
            pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.get("/{runtime_id}/connect")
async def connect(runtime_id: str, request: Request,
                  user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/open-url")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="no connect url")
    return resp.json()


@router.get("/{runtime_id}/logs")
async def logs(runtime_id: str, request: Request, tail: int = 200,
               user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/logs?tail={tail}")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="logs unavailable")
    return resp.json()


@router.get("/{runtime_id}/metrics")
async def metrics(runtime_id: str, request: Request,
                  user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "GET", f"/runtimes/{runtime_id}/metrics")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="no metrics")
    return resp.json()
