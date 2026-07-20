"""Thin ``/env/*`` proxy to the compute service (WS spec 2e20b90c).

Control-plane only: NO business logic and NO authorization here. The compute
service owns the store, the resolver, and ALL authz (platform/workspace/
project admin with downward reach). This module just forwards the caller's
request — method, path, query, body, and bearer token — to the compute API's
``/api/v1/env`` surface and relays the response verbatim. ``require_user``
is authentication only (fail fast on a missing token); compute re-validates
and authorizes.
"""

from __future__ import annotations

import os

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ..auth import CatalystUser, require_user

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")

router = APIRouter(prefix="/env", tags=["env-vars-proxy"])


async def _forward(request: Request, method: str, subpath: str) -> Response:
    token = request.headers.get("Authorization", "")
    url = f"{COMPUTE_SERVICE_URL}/api/v1/env{subpath}"
    content = await request.body() if method in ("POST", "PATCH", "PUT") else None
    headers = {"Authorization": token}
    ctype = request.headers.get("content-type")
    if ctype:
        headers["Content-Type"] = ctype
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.request(
                method,
                url,
                headers=headers,
                params=dict(request.query_params),
                content=content,
            )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")
    return Response(
        content=resp.content,
        status_code=resp.status_code,
        media_type=resp.headers.get("content-type"),
    )


@router.get("")
async def list_env(request: Request, user: CatalystUser = Depends(require_user)) -> Response:
    return await _forward(request, "GET", "")


@router.post("")
async def create_env(request: Request, user: CatalystUser = Depends(require_user)) -> Response:
    return await _forward(request, "POST", "")


@router.get("/effective")
async def effective_env(request: Request, user: CatalystUser = Depends(require_user)) -> Response:
    return await _forward(request, "GET", "/effective")


@router.patch("/{env_id}")
async def update_env(env_id: str, request: Request, user: CatalystUser = Depends(require_user)) -> Response:
    return await _forward(request, "PATCH", f"/{env_id}")


@router.delete("/{env_id}")
async def delete_env(env_id: str, request: Request, user: CatalystUser = Depends(require_user)) -> Response:
    return await _forward(request, "DELETE", f"/{env_id}")
