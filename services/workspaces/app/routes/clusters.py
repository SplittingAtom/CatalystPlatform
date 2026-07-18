"""Cluster capacity for the Workspaces landing tiles.

Proxies the compute service's cluster-wide /capacity (CPU/RAM/node/PV) —
visible to ALL authenticated users, per the product decision — so the
Workspaces app has a single external surface (the BFF).
"""

import os

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from ..auth import CatalystUser, require_user

router = APIRouter()

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")


@router.get("/containers")
async def containers(request: Request, user: CatalystUser = Depends(require_user)):
    """Container definitions available to provision (proxy compute /containers)."""
    token = request.headers.get("Authorization", "")
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(f"{COMPUTE_SERVICE_URL}/containers",
                                    headers={"Authorization": token})
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="cannot list containers")
    return resp.json()


@router.get("/capacity")
async def capacity(request: Request, user: CatalystUser = Depends(require_user)):
    token = request.headers.get("Authorization", "")
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                f"{COMPUTE_SERVICE_URL}/capacity",
                headers={"Authorization": token},
            )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="capacity unavailable")
    return resp.json()
