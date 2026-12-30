"""Test a deployed model with the caller's own credential (CAT-393).

    POST .../models/{slug}/test   {"records": [...], "proba": false}

The portal's test console reaches the router through the Foundry BFF, which
holds the platform test credential. A client that only has a person's
credential (the Foundry MCP server's ``test_model`` tool) had no such path,
and must not be given that credential. This route is the same relay, made by
the service that already owns it and every authorization decision of the
feature: it checks that the caller can read the project, then calls the router
as the test tool and states who is testing. The router applies the rule of a
private model itself: it answers only its owner.

The call is held for at most ``TEST_TIMEOUT_SECONDS``, well inside the 55
seconds after which Kaiju ends an MCP call.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from api.middleware.auth import get_current_user
from models.auth import CurrentUser
from services.serving.registry_api import _model_or_404, _require_access

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/workspaces/{workspace}/projects/{project}/models/{slug}",
    tags=["serving-test"])

TEST_TIMEOUT_SECONDS = 30.0
MAX_TEST_RECORDS = 100


class ModelTest(BaseModel):
    model_config = {"extra": "forbid"}

    # JSON records matched by column name, as POST /infer takes them.
    records: list[dict[str, Any]] = Field(min_length=1, max_length=MAX_TEST_RECORDS)
    proba: bool = False


@router.post("/test")
async def test_model(
    request: Request, workspace: str, project: str, slug: str, body: ModelTest,
    user: CurrentUser = Depends(get_current_user),
):
    """Send sample records to the model and return what it answers. The
    status and body are the router's own, so a wrong column or a model that
    is not serving reads here exactly as it does for a real caller."""
    await _require_access(request, user, workspace, project, write=False)
    state = request.app.state
    model = _model_or_404(request, workspace, project, slug)
    if state.deployments.get_by_model(str(model["id"])) is None:
        raise HTTPException(
            status_code=404,
            detail="this model is not deployed, so there is nothing to test")
    config = state.config
    if not config.internal_token:
        raise HTTPException(
            status_code=503, detail="model testing is not configured on this platform")
    try:
        async with httpx.AsyncClient(
                timeout=httpx.Timeout(TEST_TIMEOUT_SECONDS, connect=5.0)) as client:
            upstream = await client.post(
                f"{config.internal_base.rstrip('/')}/{workspace}/{project}/{slug}/infer",
                params={"proba": str(body.proba).lower()},
                json=body.records,
                headers={
                    "X-Internal-Token": config.internal_token,
                    "X-Serving-Source": "test",
                    "X-Serving-User": user.email or str(user.id),
                    # The id a deployment's owner is recorded with: a private
                    # model answers only its owner (CAT-391).
                    "X-Serving-User-Id": str(user.id),
                })
    except httpx.TimeoutException:
        raise HTTPException(
            status_code=504,
            detail=f"the model did not answer within {int(TEST_TIMEOUT_SECONDS)} seconds")
    except httpx.HTTPError as e:
        logger.error("model test of %s/%s/%s: router unreachable: %s",
                     workspace, project, slug, type(e).__name__)
        raise HTTPException(status_code=502, detail="the model router is unavailable")
    try:
        payload = upstream.json()
    except ValueError:
        payload = {"detail": "the model router returned an unreadable answer"}
    return JSONResponse(status_code=upstream.status_code, content=payload)
