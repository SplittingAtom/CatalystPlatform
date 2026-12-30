"""BFF proxy for the Event Hub Console (spec 0caa3c5e P3).

Browser → /bff/... (JWT) → this BFF → the right backend:
  * /reactions/*   → compute service (Reaction CRUD/arm/disarm/dry-run/usage)
  * /event-hub/*   → the Data Lake API (streams, live SSE firehose, catalog,
                     filter trial and test event)
  * /event-hub/cascade/{cid} → the durable Iceberg event log via /query/sql
"""

from __future__ import annotations

import json
import os
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from ..auth import CatalystUser, require_user
from ..http_client import get_client

router = APIRouter()

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")
CATALYST_API_URL = os.getenv("CATALYST_API_URL", "http://api:8000").rstrip("/")


async def _proxy(request: Request, base: str, path: str) -> httpx.Response:
    token = request.headers.get("Authorization", "")
    body = await request.body()
    try:
        return await get_client().request(
            request.method, f"{base}{path}",
            headers={"Authorization": token, "Content-Type": "application/json"},
            params=dict(request.query_params),
            content=body or None, timeout=90)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="upstream service unavailable")


def _relay(resp: httpx.Response):
    if resp.status_code == 204:
        return None
    try:
        data = resp.json()
    except Exception:
        raise HTTPException(status_code=resp.status_code, detail=resp.text[:300])
    if resp.status_code >= 400:
        detail = data.get("detail") if isinstance(data, dict) else data
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return data


# ── Reactions → compute ─────────────────────────────────────────────────────

@router.api_route("/reactions", methods=["GET", "POST"])
async def reactions_root(request: Request, user: CatalystUser = Depends(require_user)):
    return _relay(await _proxy(request, COMPUTE_SERVICE_URL, "/reactions"))


@router.api_route("/reactions/{path:path}",
                  methods=["GET", "POST", "PATCH", "DELETE"])
async def reactions_path(path: str, request: Request,
                         user: CatalystUser = Depends(require_user)):
    return _relay(await _proxy(request, COMPUTE_SERVICE_URL, f"/reactions/{path}"))


# ── Event Hub reads → Data Lake API ─────────────────────────────────────────

@router.get("/event-hub/streams")
async def event_hub_streams(request: Request, user: CatalystUser = Depends(require_user)):
    return _relay(await _proxy(request, CATALYST_API_URL, "/event-hub/streams"))


@router.get("/event-hub/events")
async def event_hub_events(request: Request, user: CatalystUser = Depends(require_user)):
    return _relay(await _proxy(request, CATALYST_API_URL, "/event-hub/events"))


@router.get("/event-hub/catalog")
async def event_hub_catalog(request: Request, user: CatalystUser = Depends(require_user)):
    return _relay(await _proxy(request, CATALYST_API_URL, "/event-hub/catalog"))


@router.post("/event-hub/filter-trial")
async def event_hub_filter_trial(request: Request, user: CatalystUser = Depends(require_user)):
    return _relay(await _proxy(request, CATALYST_API_URL, "/event-hub/filter-trial"))


@router.get("/event-hub/subscriptions")
async def event_hub_subscriptions(request: Request, user: CatalystUser = Depends(require_user)):
    return _relay(await _proxy(request, CATALYST_API_URL, "/event-hub/subscriptions"))


@router.post("/event-hub/subscriptions/{subscription_id}/test")
async def event_hub_test_subscription(subscription_id: UUID, request: Request,
                                      user: CatalystUser = Depends(require_user)):
    return _relay(await _proxy(
        request, CATALYST_API_URL, f"/event-hub/subscriptions/{subscription_id}/test"))


@router.get("/event-hub/sse")
async def event_hub_sse(request: Request, user: CatalystUser = Depends(require_user)):
    """Stream the live firehose (SSE) straight through from the API."""
    token = request.headers.get("Authorization", "")
    params = dict(request.query_params)

    async def _pump():
        try:
            async with get_client().stream(
                "GET", f"{CATALYST_API_URL}/event-hub/sse",
                headers={"Authorization": token}, params=params, timeout=None) as r:
                async for chunk in r.aiter_raw():
                    yield chunk
        except httpx.HTTPError:
            yield b"event: error\ndata: {\"detail\":\"event hub unavailable\"}\n\n"

    return StreamingResponse(_pump(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ── Correlation cascade → durable Iceberg event log via /query/sql ──────────

@router.get("/event-hub/cascade/{correlation_id}")
async def event_hub_cascade(correlation_id: str, request: Request,
                            user: CatalystUser = Depends(require_user)):
    """Reconstruct a correlation cascade as an ordered hop chain from
    catalyst.system.events (Iceberg durable log)."""
    token = request.headers.get("Authorization", "")
    cid = correlation_id.replace("'", "''")[:128]
    sql = ("SELECT ts AS event_timestamp, event_type, source, stream, actor_type, "
           "actor_name, subject_identifier FROM catalyst.system.events "
           f"WHERE correlation_id = '{cid}' ORDER BY ts ASC LIMIT 200")
    try:
        resp = await get_client().post(
            f"{CATALYST_API_URL}/query/sql",
            headers={"Authorization": token, "Content-Type": "application/json"},
            content=json.dumps({"sql": sql}), timeout=60)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="query service unavailable")
    if resp.status_code >= 400:
        # Fall back to an empty cascade rather than error the whole page.
        return {"correlation_id": correlation_id, "hops": [], "source": "unavailable"}
    return {"correlation_id": correlation_id, "query": sql, "result": resp.json()}
