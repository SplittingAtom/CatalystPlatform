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
from ..catalyst_identity import bearer_token, catalyst_user_id
from ..http_client import get_client

router = APIRouter(prefix="/serving-test")

SERVING_ROUTER_URL = os.getenv(
    "SERVING_ROUTER_URL", "http://catalyst-serving").rstrip("/")
SERVING_INTERNAL_TOKEN = os.getenv("SERVING_INTERNAL_TOKEN", "")


async def router_headers(request: Request, user: CatalystUser) -> dict:
    """What the router is told about the person testing.

    ``X-Serving-User-Id`` is the tester's CATALYST USER ID, the id a
    deployment's owner is recorded with (``created_by`` is ``str(user.id)`` in
    the serving control plane). It is not ``user.sub``: the sign-in subject is
    a different value, and sending it made a private model refuse its own
    owner (CAT-391). The id comes from the api's answer for the validated
    session token. If that cannot be had the header is left out, and the
    router then refuses a private model: nobody is taken for its owner.
    """
    headers = {
        "Content-Type": "application/json",
        "X-Internal-Token": SERVING_INTERNAL_TOKEN,
        "X-Serving-Source": "test",
        "X-Serving-User": user.email or user.sub,
    }
    user_id = await catalyst_user_id(
        bearer_token(request.headers.get("Authorization", "")), user.sub)
    if user_id:
        headers["X-Serving-User-Id"] = user_id
    return headers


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
    headers = await router_headers(request, user)
    try:
        upstream = await get_client().post(
            f"{SERVING_ROUTER_URL}/{workspace}/{project}/{model}/infer",
            params={"proba": str(proba).lower()},
            content=body,
            headers=headers,
            timeout=httpx.Timeout(60.0, connect=5.0),
        )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="serving router unavailable")
    try:
        payload = upstream.json()
    except ValueError:
        payload = {"detail": upstream.text[:300]}
    return JSONResponse(status_code=upstream.status_code, content=payload)
