"""Internal service-to-service surface (SERVING_INTERNAL_TOKEN guarded,
models-adapter precedent — the path is public at the AuthMiddleware layer,
enforcement is the token check here).

Consumers:
  * catalyst-serving-router — config snapshot (deployments, keys, signatures)
    and batched last-used stamping
  * catalyst-mlserver pods  — artifact pull at startup (pods never hold S3
    credentials; the control plane is the only MinIO principal)
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/serving", tags=["serving-internal"])


def _require_internal(request: Request, token: "str | None") -> None:
    expected = request.app.state.config.internal_token
    if not expected:
        raise HTTPException(status_code=503, detail="internal token not configured")
    if token != expected:
        raise HTTPException(status_code=403, detail="invalid internal token")


@router.get("/router-config")
async def router_config(
    request: Request,
    x_internal_token: str = Header(default=None),
):
    """Full routing snapshot for the serving router's cache."""
    _require_internal(request, x_internal_token)
    state = request.app.state
    deployments = state.deployments.list_all_for_router()
    keys = state.keys.active_keys_for_deployments([str(d["id"]) for d in deployments])
    keys_by_deployment: dict[str, list[dict]] = {}
    for k in keys:
        keys_by_deployment.setdefault(str(k["deployment_id"]), []).append({
            "id": str(k["id"]), "prefix": k["prefix"],
            "key_hash": k["key_hash"], "rps_limit": k["rps_limit"],
            # Who made the key: a private deployment answers only its owner's.
            "created_by": str(k.get("created_by") or ""),
        })
    instance_tokens = state.keys.active_instance_tokens()
    return {
        "instance_tokens": [
            {"id": str(t["id"]), "token_hash": t["token_hash"],
             "workspace": t["workspace"], "instance_slug": t["instance_slug"],
             # The owner of the Runtime the token was made for (CAT-391).
             "owner_id": str(t.get("owner_id") or ""),
             "owner_name": t["owner_name"] or ""}
            for t in instance_tokens
        ],
        "deployments": [
            {
                "id": str(d["id"]),
                "path": f"{d['workspace']}/{d['project']}/{d['slug']}",
                "workspace": d["workspace"], "project": d["project"],
                "model": d["slug"], "model_id": str(d["model_id"]),
                "status": d["status"], "auth_mode": d["auth_mode"],
                # Sent on every deployment. A row without a value is sent as
                # private: the router then refuses, which is the safe error.
                "access": d.get("access") or "private",
                "owner_id": str(d.get("owner_id") or ""),
                "runtime_id": d["runtime_id"], "runtime_url": d["runtime_url"],
                "active_version": d["active_version"], "flavor": d["flavor"],
                "signature": d["signature"],
                "logging_enabled": d["logging_enabled"],
                "sampling_pct": d["sampling_pct"],
                "keys": keys_by_deployment.get(str(d["id"]), []),
            }
            for d in deployments
        ]
    }


class InstanceTokenMint(BaseModel):
    workspace: str
    instance_slug: str
    instance_id: "str | None" = None
    owner_id: "str | None" = None
    owner_name: "str | None" = None


@router.post("/instance-tokens", status_code=201)
async def mint_instance_token(
    request: Request, body: InstanceTokenMint,
    x_internal_token: str = Header(default=None),
):
    """Instance-bound serving token (phase 3, D13) — minted by compute at
    instance spin-up (Gateway-D7 lifecycle). Raw value appears ONLY here."""
    _require_internal(request, x_internal_token)
    from core.event_scope import event_scope
    from services.serving.events import publish_serving_event
    from services.serving.keys_repository import (INSTANCE_TOKEN_PREFIX,
                                                  hash_key, mint_raw_key)
    raw, prefix = mint_raw_key(INSTANCE_TOKEN_PREFIX)
    row = request.app.state.keys.create_instance_token(
        token_hash=hash_key(raw), prefix=prefix, workspace=body.workspace,
        instance_slug=body.instance_slug, instance_id=body.instance_id,
        owner_id=body.owner_id, owner_name=body.owner_name)
    publish_serving_event(
        "serving.key.created", str(row["id"]),
        {"workspace": body.workspace, "instance_slug": body.instance_slug,
         "kind": "instance_token"},
        actor_id=body.owner_id or "system",
        # An instance token belongs to one person's Runtime.
        scope=event_scope(body.workspace, body.owner_id, private=True))
    return {"id": str(row["id"]), "prefix": prefix, "token": raw}


@router.delete("/instance-tokens/{token_id}")
async def revoke_instance_token(
    request: Request, token_id: str,
    x_internal_token: str = Header(default=None),
):
    _require_internal(request, x_internal_token)
    from core.event_scope import event_scope
    from services.serving.events import publish_serving_event
    row = request.app.state.keys.revoke_instance_token(token_id)
    if row is not None:
        publish_serving_event(
            "serving.key.revoked", token_id,
            {"workspace": row.get("workspace") or "",
             "instance_slug": row.get("instance_slug") or "",
             "kind": "instance_token"},
            scope=event_scope(row.get("workspace"), row.get("owner_id"), private=True))
    return {"revoked": row is not None}


class InferenceLogBatch(BaseModel):
    records: list[dict]


@router.post("/inference-log")
async def write_inference_log(
    request: Request, body: InferenceLogBatch,
    x_internal_token: str = Header(default=None),
):
    """Append a router batch to catalyst_serving.inference_log (D20).
    Failures surface as non-200 so the router counts the drop — logging
    must never block inference, so the router never retries."""
    _require_internal(request, x_internal_token)
    import asyncio

    store = getattr(request.app.state, "inference_log_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="inference log disabled")
    try:
        written = await asyncio.to_thread(store.append, body.records)
    except Exception as e:
        logger.error("inference-log append failed (%d records): %s",
                     len(body.records), e)
        raise HTTPException(status_code=502, detail="append failed")
    return {"written": written}


class LastUsedBatch(BaseModel):
    key_ids: list[str]


@router.post("/keys/last-used")
async def stamp_last_used(
    request: Request, body: LastUsedBatch,
    x_internal_token: str = Header(default=None),
):
    """Batched last-used stamping from the router (D11)."""
    _require_internal(request, x_internal_token)
    try:
        request.app.state.keys.touch_last_used(body.key_ids)
    except Exception as e:
        logger.error("last-used stamping failed: %s", e)
        raise HTTPException(status_code=500, detail="stamping failed")
    return {"stamped": len(body.key_ids)}


class UseReport(BaseModel):
    # Deployments called since the last report, and the serving tokens of the
    # Runtimes that called them. Sent when both are empty too: it says that
    # uses are being recorded.
    deployment_ids: list[str] = []
    instance_calls: list[tuple[str, str]] = []


@router.post("/use")
async def record_use(
    request: Request, body: UseReport,
    x_internal_token: str = Header(default=None),
):
    """What the router saw being called (CAT-400)."""
    _require_internal(request, x_internal_token)
    try:
        request.app.state.deployments.record_use(body.deployment_ids, body.instance_calls)
    except Exception as e:
        logger.error("recording use failed: %s", type(e).__name__)
        raise HTTPException(status_code=500, detail="recording failed")
    return {"recorded": len(body.deployment_ids)}


@router.get("/model-runtimes/{runtime_id}/artifact")
def model_runtime_artifact(
    request: Request, runtime_id: UUID,
    x_internal_token: str = Header(default=None),
):
    """What a stopped model container served, for compute to start it again
    (CAT-423)."""
    _require_internal(request, x_internal_token)
    state = request.app.state
    version = state.deployments.version_served_by(str(runtime_id))
    if version is None:
        raise HTTPException(status_code=404, detail="no deployment is served by this container")
    return state.orchestrator.artifact_env(version)


@router.get("/artifacts/{version_id}")
async def pull_artifact(
    request: Request, version_id: str,
    x_internal_token: str = Header(default=None),
    x_serving_pull_token: str = Header(default=None),
):
    """Stream a version's artifact tarball (MLServer pod startup pull).

    Accepts the internal token OR a version-scoped pull token — pods only
    ever hold the latter, which grants exactly this artifact.
    """
    from services.serving.pull_tokens import verify_pull_token

    expected = request.app.state.config.internal_token
    if x_internal_token != expected and not verify_pull_token(
            expected, version_id, x_serving_pull_token or ""):
        _require_internal(request, x_internal_token)
    state = request.app.state
    version = state.registry.get_version_by_id(version_id)
    if version is None:
        raise HTTPException(status_code=404, detail="version not found")
    try:
        stream = state.artifacts.stream(version["artifact_key"])
    except Exception as e:
        logger.error("artifact stream failed (%s): %s", version["artifact_key"], e)
        raise HTTPException(status_code=502, detail="artifact unavailable")
    return StreamingResponse(
        stream, media_type="application/gzip",
        headers={"Content-Disposition": "attachment; filename=model.tar.gz"},
    )
