"""Internal endpoint the LiteLLM proxy posts success/failure callbacks to
(WS 3a9ef509). Guarded by the same internal token as the keys API. The
adapter (not the LiteLLM container) owns attribution + Event Hub emission.
"""

from __future__ import annotations

import logging
import os

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal", tags=["models-internal"])


def _require_internal(token: str | None) -> None:
    expected = os.getenv("MODELS_INTERNAL_TOKEN", "")
    if not expected or token != expected:
        raise HTTPException(status_code=401, detail="invalid internal token")


class Callback(BaseModel):
    kind: str  # "success" | "failure"
    alias: str | None = None          # LiteLLM key_alias == our key id-rN
    model: str | None = None          # requested model group, e.g. catalyst/fast
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    status_code: int | None = None
    error_class: str | None = None
    # AI-debug enrichment (WS c3839763) — all optional so an old gateway
    # callback that omits them still works.
    resolved_model: str | None = None   # actual backing model the group routed to
    latency_ms: float | None = None
    cache_hit: bool | None = None
    empty_completion: bool | None = None  # tokens counted but content empty
    retry_after: int | None = None
    error_detail: str | None = None       # short provider message (truncated)
    body_preview: dict | None = None      # redacted preview; only when opt-in on


@router.post("/litellm/callback", status_code=202)
async def litellm_callback(body: Callback, request: Request,
                           x_internal_token: str | None = Header(None)):
    _require_internal(x_internal_token)
    bridge = getattr(request.app.state, "events", None)
    if bridge is None:
        return {"ok": False, "reason": "event bridge unavailable"}
    if body.kind == "success":
        bridge.record_success(alias=body.alias, model=body.model,
                              prompt_tokens=body.prompt_tokens,
                              completion_tokens=body.completion_tokens,
                              resolved_model=body.resolved_model,
                              latency_ms=body.latency_ms, cache_hit=body.cache_hit,
                              empty_completion=body.empty_completion,
                              body_preview=body.body_preview)
    else:
        bridge.record_failure(alias=body.alias, model=body.model,
                              status_code=body.status_code, error_class=body.error_class,
                              resolved_model=body.resolved_model,
                              latency_ms=body.latency_ms, retry_after=body.retry_after,
                              error_detail=body.error_detail)
    return {"ok": True}
