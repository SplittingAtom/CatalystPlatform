"""Models surface — thin proxy to the models adapter (services/models).

No business logic and no authorization decisions here (WS bbe15ebd): the
adapter owns all authz so MCP/CLI consumers inherit identical enforcement.
The user's Catalyst JWT is forwarded verbatim; this router only preserves
the single backend origin for the Workspaces app.
"""

import os

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/models")

MODELS_SERVICE_URL = os.getenv("MODELS_SERVICE_URL", "http://models:8000").rstrip("/")


async def _adapter(request: Request, path: str) -> JSONResponse:
    # Preserve the caller's query string (observability filters/window).
    if request.url.query:
        path = f"{path}?{request.url.query}"
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                f"{MODELS_SERVICE_URL}{path}",
                headers={"Authorization": request.headers.get("Authorization", "")},
            )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="models service unavailable")
    return JSONResponse(status_code=resp.status_code, content=resp.json())


@router.get("")
async def catalog(request: Request):
    """Model catalog: the catalyst/* aliases with backing model + health."""
    return await _adapter(request, "/models")


@router.get("/usage")
async def usage(request: Request):
    """Token usage rollups (phase-3 stub until the Event Hub bridge)."""
    return await _adapter(request, "/usage")


@router.get("/observe/summary")
async def observe_summary(request: Request):
    """Live Model-Hub traffic snapshot (admin-only; adapter enforces)."""
    return await _adapter(request, "/observe/summary")


@router.get("/observe/logs")
async def observe_logs(request: Request):
    """Recent per-request log entries / session drill-down (admin-only)."""
    return await _adapter(request, "/observe/logs")
