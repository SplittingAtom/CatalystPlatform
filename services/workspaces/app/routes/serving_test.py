"""Model test console relay (spec fb278c86 D19).

browser -> BFF (this route) -> serving router, under the PLATFORM test
credential — keyless for the user in both auth modes. The router logs these
requests with source:test attributed to the testing user (X-Serving-User).
Everything else about the call is the real inference path, so what the
console shows is what production callers get.
"""

import os

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from ..auth import CatalystUser, require_user
from ..http_client import get_client

router = APIRouter(prefix="/serving-test")

SERVING_ROUTER_URL = os.getenv(
    "SERVING_ROUTER_URL", "http://catalyst-serving").rstrip("/")
SERVING_INTERNAL_TOKEN = os.getenv("SERVING_INTERNAL_TOKEN", "")


@router.post("/{workspace}/{project}/{model}/infer")
async def test_infer(
    request: Request, workspace: str, project: str, model: str,
    proba: bool = False,
    user: CatalystUser = Depends(require_user),
) -> JSONResponse:
    if not SERVING_INTERNAL_TOKEN:
        raise HTTPException(
            status_code=503, detail="test console is not configured "
                                    "(SERVING_INTERNAL_TOKEN missing)")
    body = await request.body()
    try:
        upstream = await get_client().post(
            f"{SERVING_ROUTER_URL}/{workspace}/{project}/{model}/infer",
            params={"proba": str(proba).lower()},
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Internal-Token": SERVING_INTERNAL_TOKEN,
                "X-Serving-Source": "test",
                "X-Serving-User": user.email or user.sub,
                # Who is testing, as the id the deployment's owner is recorded
                # with. A private model answers only its owner (CAT-391).
                "X-Serving-User-Id": user.sub,
            },
            timeout=httpx.Timeout(60.0, connect=5.0),
        )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="serving router unavailable")
    try:
        payload = upstream.json()
    except ValueError:
        payload = {"detail": upstream.text[:300]}
    return JSONResponse(status_code=upstream.status_code, content=payload)
