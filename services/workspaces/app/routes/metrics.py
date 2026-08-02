"""BFF proxy for the compute named-query metrics proxy (spec 1f94d8b3 D18).

Relays the browser's metric requests to the compute service, forwarding the
Catalyst JWT so compute enforces the GBAC scope. SSE streams are proxied with
back-pressure via httpx streaming. The browser only ever calls /bff — never
Prometheus directly.
"""

import os

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from ..auth import CatalystUser, require_user
from ..http_client import get_client

router = APIRouter()

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")


async def _get(request: Request, path: str):
    token = request.headers.get("Authorization", "")
    try:
        r = await get_client().get(f"{COMPUTE_SERVICE_URL}{path}",
                                   headers={"Authorization": token},
                                   params=dict(request.query_params), timeout=15)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")
    if r.status_code != 200:
        detail = "metrics unavailable"
        try:
            detail = r.json().get("detail", detail)
        except Exception:
            pass
        raise HTTPException(status_code=r.status_code, detail=detail)
    return r.json()


def _sse_proxy(request: Request, path: str) -> StreamingResponse:
    """Stream an upstream text/event-stream response through to the browser."""
    token = request.headers.get("Authorization", "")
    params = dict(request.query_params)

    async def gen():
        try:
            async with get_client().stream("GET", f"{COMPUTE_SERVICE_URL}{path}",
                                           headers={"Authorization": token},
                                           params=params, timeout=None) as r:
                if r.status_code != 200:
                    body = (await r.aread()).decode("utf-8", "ignore")[:200]
                    yield f"event: error\ndata: {body}\n\n"
                    return
                async for chunk in r.aiter_raw():
                    if await request.is_disconnected():
                        break
                    yield chunk
        except Exception as e:
            yield f"event: error\ndata: {str(e)[:200]}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no",
    })


# ── per-Runtime ─────────────────────────────────────────────────────────────

@router.get("/runtimes/{runtime_id}/metrics/series")
async def runtime_series(runtime_id: str, request: Request,
                         user: CatalystUser = Depends(require_user)):
    return await _get(request, f"/runtimes/{runtime_id}/metrics/series")


@router.get("/runtimes/{runtime_id}/metrics/stream")
async def runtime_stream(runtime_id: str, request: Request,
                         user: CatalystUser = Depends(require_user)):
    return _sse_proxy(request, f"/runtimes/{runtime_id}/metrics/stream")


# ── scope-level (workspace rollup + cluster capacity) ──────────────────────

@router.get("/metrics/query")
async def scope_query(request: Request, user: CatalystUser = Depends(require_user)):
    return await _get(request, "/metrics/query")


@router.get("/metrics/stream")
async def scope_stream(request: Request, user: CatalystUser = Depends(require_user)):
    return _sse_proxy(request, "/metrics/stream")


# ── Model Serving (spec fb278c86 D21) ───────────────────────────────────────

@router.get("/metrics/models/{workspace}/{project}/{model}/series")
async def model_series(workspace: str, project: str, model: str, request: Request,
                       user: CatalystUser = Depends(require_user)):
    return await _get(request, f"/metrics/models/{workspace}/{project}/{model}/series")


@router.get("/metrics/models/{workspace}/{project}/{model}/stream")
async def model_stream(workspace: str, project: str, model: str, request: Request,
                       user: CatalystUser = Depends(require_user)):
    return _sse_proxy(request, f"/metrics/models/{workspace}/{project}/{model}/stream")
