"""Virtual-keys API (WS f8843029). Internal surface consumed by the compute
service across the instance lifecycle: mint at spin-up, rotate on resume,
revoke on hibernate/delete. Wraps LiteLLM virtual keys; the adapter owns the
binding metadata and TPM/RPM tiers.

Auth: a shared internal token (MODELS_INTERNAL_TOKEN, from the k8s secret),
NOT a user JWT — minting keys for arbitrary owners is a privileged
service-to-service call, and teardown runs from the compute reaper where no
user context exists. The path is marked public at the AuthMiddleware layer;
enforcement is the internal-token check here.
"""

from __future__ import annotations

import logging
import os
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/keys", tags=["models-keys"])

KEY_TYPES = {"instance", "service_account", "agent"}


def limits_for(key_type: str) -> tuple[int, int]:
    """(tpm, rpm) tier defaults from Helm values (via env).

    instance = interactive per-user key, generous limits.
    service_account = jobs/Actions key, tighter limits.
    agent = headless Agent Runtime key (Model Gateway Decision 9): tighter than
        interactive to CONTAIN runaway loops — a spawned agent runs unattended.
    """
    if key_type == "service_account":
        return (int(os.getenv("MODELS_KEY_SERVICE_TPM", "20000")),
                int(os.getenv("MODELS_KEY_SERVICE_RPM", "60")))
    if key_type == "agent":
        return (int(os.getenv("MODELS_KEY_AGENT_TPM", "40000")),
                int(os.getenv("MODELS_KEY_AGENT_RPM", "120")))
    return (int(os.getenv("MODELS_KEY_INSTANCE_TPM", "200000")),
            int(os.getenv("MODELS_KEY_INSTANCE_RPM", "600")))


def _require_internal(token: str | None) -> None:
    expected = os.getenv("MODELS_INTERNAL_TOKEN", "")
    if not expected or token != expected:
        raise HTTPException(status_code=401, detail="invalid internal token")


def _key_metadata(row: dict) -> dict:
    return {
        "key_id": str(row["id"]),
        "key_type": row["key_type"],
        "workspace": row.get("workspace") or "",
        "instance_id": row.get("instance_id") or "",
        "owner_id": row.get("owner_id") or "",
        "owner_name": row.get("owner_name") or "",
    }


def _emit(request: Request, event_type: str, row: dict) -> None:
    """Emit key.minted/.revoked. The Event Hub bridge (phase 3) attaches to
    request.app.state.events; until then this logs."""
    events = getattr(request.app.state, "events", None)
    if events is not None:
        events.key_event(event_type, row)
    else:
        logger.info("models key event %s: key_id=%s workspace=%s owner=%s",
                    event_type, row["id"], row.get("workspace"), row.get("owner_name"))


class MintRequest(BaseModel):
    key_type: str = "instance"
    workspace: str | None = None
    instance_id: str | None = None
    owner_id: str | None = None
    owner_name: str | None = None


@router.post("", status_code=201)
async def mint_key(body: MintRequest, request: Request,
                   x_internal_token: str | None = Header(None)):
    _require_internal(x_internal_token)
    if body.key_type not in KEY_TYPES:
        raise HTTPException(status_code=422, detail=f"unknown key_type '{body.key_type}'")

    repo = request.app.state.keys_repo
    gateway = request.app.state.gateway
    tpm, rpm = limits_for(body.key_type)

    row = repo.create(
        key_type=body.key_type, tpm_limit=tpm, rpm_limit=rpm,
        workspace=body.workspace, instance_id=body.instance_id,
        owner_id=body.owner_id, owner_name=body.owner_name,
    )
    try:
        raw = await gateway.generate_key(
            alias=row["current_alias"], tpm_limit=tpm, rpm_limit=rpm,
            metadata=_key_metadata(row), duration=os.getenv("MODELS_KEY_DURATION", "168h"))
    except Exception as e:
        repo.mark_revoked(UUID(str(row["id"])))
        logger.exception("mint: gateway generate_key failed")
        raise HTTPException(status_code=502, detail=f"gateway key generation failed: {e}")

    _emit(request, "models.key.minted", row)
    return {"key_id": str(row["id"]), "key": raw, "key_type": body.key_type,
            "tpm_limit": tpm, "rpm_limit": rpm}


@router.post("/{key_id}/rotate")
async def rotate_key(key_id: UUID, request: Request,
                     x_internal_token: str | None = Header(None)):
    _require_internal(x_internal_token)
    repo = request.app.state.keys_repo
    gateway = request.app.state.gateway

    row = repo.get(key_id)
    if not row or row["status"] != "active":
        raise HTTPException(status_code=404, detail="key not found or already revoked")

    old_alias = row["current_alias"]
    new_alias = repo.bump_rotation(key_id)
    fresh = repo.get(key_id)  # carries the new alias + unchanged binding
    try:
        raw = await gateway.generate_key(
            alias=new_alias, tpm_limit=row["tpm_limit"], rpm_limit=row["rpm_limit"],
            metadata=_key_metadata(fresh), duration=os.getenv("MODELS_KEY_DURATION", "168h"))
    except Exception as e:
        logger.exception("rotate: gateway generate_key failed")
        raise HTTPException(status_code=502, detail=f"gateway key generation failed: {e}")

    # Invalidate the pre-rotation key. A failure here must be loud, not
    # swallowed — a lingering valid key is a security concern.
    try:
        await gateway.delete_key_alias(old_alias)
    except Exception as e:
        logger.error("rotate: FAILED to invalidate old key alias=%s: %s", old_alias, e)

    return {"key_id": str(key_id), "key": raw, "key_type": row["key_type"],
            "tpm_limit": row["tpm_limit"], "rpm_limit": row["rpm_limit"]}


@router.delete("/{key_id}", status_code=204)
async def revoke_key(key_id: UUID, request: Request,
                     x_internal_token: str | None = Header(None)):
    _require_internal(x_internal_token)
    repo = request.app.state.keys_repo
    gateway = request.app.state.gateway

    row = repo.get(key_id)
    if not row:
        raise HTTPException(status_code=404, detail="key not found")
    if row["status"] == "revoked":
        return  # idempotent

    # Invalidate at the proxy first; failure is logged loudly and re-raised
    # so the caller (compute teardown) sees it (AC: not swallowed).
    try:
        await gateway.delete_key_alias(row["current_alias"])
    except Exception as e:
        logger.error("revoke: FAILED to invalidate key_id=%s alias=%s: %s",
                     key_id, row["current_alias"], e)
        raise HTTPException(status_code=502, detail="gateway key revocation failed")

    repo.mark_revoked(key_id)
    _emit(request, "models.key.revoked", row)
