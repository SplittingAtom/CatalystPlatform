"""Deployment-scoped API keys + the public-mode double gate (spec fb278c86 D11).

Key custody: the raw ``csk_…`` value exists only in the mint/rotate response
(shown once); at rest only its SHA-256. Revocation tombstones the row and the
``serving.key.revoked`` event drops the router cache, so it takes effect
immediately. Rotation = create-then-revoke in one call: the new key is live
before the old one dies.

Public mode is double-gated: Helm ``serving.allow_public`` AND a
workspace-admin confirmation recorded on the deployment (badge + audit).
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from api.middleware.auth import get_current_user
from core.compute.forgejo_authz import forgejo_username_for
from models.auth import CurrentUser
from services.serving.events import publish_serving_event
from services.serving.keys_repository import (DEFAULT_RPS_LIMIT, hash_key,
                                              mint_raw_key)
from services.serving.registry_api import _model_or_404, _require_access

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/workspaces/{workspace}/projects/{project}/models/{slug}/deployment",
    tags=["serving-keys"])


class KeyCreate(BaseModel):
    name: str = Field(default="default", min_length=1, max_length=80)
    rps_limit: int = Field(default=DEFAULT_RPS_LIMIT, ge=1, le=1000)


class AuthModeChange(BaseModel):
    auth_mode: str
    confirm_public: bool = False


_PRIVATE_NOT_PUBLIC = ("This model is private. Change who can use it "
                       "(PUT .../deployment/access) before making it public.")


def _state(request: Request):
    return request.app.state


def _deployment_or_404(state, model: dict) -> dict:
    deployment = state.deployments.get_by_model(str(model["id"]))
    if deployment is None:
        raise HTTPException(status_code=404, detail="no deployment for this model")
    return deployment


def _key_event(event: str, key_row: dict, model: dict, user: CurrentUser,
               deployment: dict) -> None:
    publish_serving_event(
        event, str(key_row["id"]),
        {"workspace": model["workspace"], "project": model["project"],
         "model": model["slug"], "deployment_id": str(key_row["deployment_id"]),
         "key_prefix": key_row["prefix"], "key_name": key_row["name"]},
        actor_id=str(user.id), actor_name=user.email, deployment=deployment)


@router.get("/keys")
async def list_keys(
    request: Request, workspace: str, project: str, slug: str,
    user: CurrentUser = Depends(get_current_user),
):
    await _require_access(request, user, workspace, project, write=False)
    model = _model_or_404(request, workspace, project, slug)
    deployment = _deployment_or_404(_state(request), model)
    return {"keys": _state(request).keys.list_keys(str(deployment["id"]))}


@router.post("/keys", status_code=201)
async def mint_key(
    request: Request, workspace: str, project: str, slug: str, body: KeyCreate,
    user: CurrentUser = Depends(get_current_user),
):
    """Mint a key. The response's ``key`` field is the ONLY time the raw
    value is visible."""
    await _require_access(request, user, workspace, project, write=True)
    state = _state(request)
    model = _model_or_404(request, workspace, project, slug)
    deployment = _deployment_or_404(state, model)
    raw, prefix = mint_raw_key()
    row = state.keys.create_key(
        deployment_id=str(deployment["id"]), name=body.name,
        key_hash=hash_key(raw), prefix=prefix, rps_limit=body.rps_limit,
        created_by=str(user.id))
    _key_event("serving.key.created", row, model, user, deployment)
    public = {k: v for k, v in row.items() if k != "key_hash"}
    return {**public, "key": raw,
            "notice": "Store this key now — it is shown exactly once."}


@router.post("/keys/{key_id}/rotate", status_code=201)
async def rotate_key(
    request: Request, workspace: str, project: str, slug: str, key_id: str,
    user: CurrentUser = Depends(get_current_user),
):
    """Create-then-revoke: the replacement is live before the old key dies."""
    await _require_access(request, user, workspace, project, write=True)
    state = _state(request)
    model = _model_or_404(request, workspace, project, slug)
    deployment = _deployment_or_404(state, model)
    old = state.keys.get(key_id)
    if old is None or str(old["deployment_id"]) != str(deployment["id"]):
        raise HTTPException(status_code=404, detail="key not found")
    if old.get("revoked_at"):
        raise HTTPException(status_code=409, detail="key is already revoked")
    raw, prefix = mint_raw_key()
    new = state.keys.create_key(
        deployment_id=str(deployment["id"]), name=old["name"],
        key_hash=hash_key(raw), prefix=prefix,
        rps_limit=int(old["rps_limit"]), created_by=str(user.id))
    _key_event("serving.key.created", new, model, user, deployment)
    revoked = state.keys.revoke(key_id)
    if revoked is not None:
        _key_event("serving.key.revoked", revoked, model, user, deployment)
    public = {k: v for k, v in new.items() if k != "key_hash"}
    return {**public, "key": raw, "rotated_from": key_id,
            "notice": "Store this key now — it is shown exactly once."}


@router.delete("/keys/{key_id}", status_code=200)
async def revoke_key(
    request: Request, workspace: str, project: str, slug: str, key_id: str,
    user: CurrentUser = Depends(get_current_user),
):
    await _require_access(request, user, workspace, project, write=True)
    state = _state(request)
    model = _model_or_404(request, workspace, project, slug)
    deployment = _deployment_or_404(state, model)
    key = state.keys.get(key_id)
    if key is None or str(key["deployment_id"]) != str(deployment["id"]):
        raise HTTPException(status_code=404, detail="key not found")
    revoked = state.keys.revoke(key_id)
    if revoked is None:
        raise HTTPException(status_code=409, detail="key is already revoked")
    _key_event("serving.key.revoked", revoked, model, user, deployment)
    return {"revoked": True, "id": key_id}


@router.post("/auth-mode")
async def change_auth_mode(
    request: Request, workspace: str, project: str, slug: str,
    body: AuthModeChange,
    user: CurrentUser = Depends(get_current_user),
):
    """Switch api_key <-> public. Going public is DOUBLE-gated: the Helm
    ``serving.allow_public`` flag AND a workspace-admin confirmation
    (``confirm_public: true``) — both audited (D11)."""
    await _require_access(request, user, workspace, project, write=True)
    state = _state(request)
    model = _model_or_404(request, workspace, project, slug)
    deployment = _deployment_or_404(state, model)
    if body.auth_mode not in ("api_key", "public"):
        raise HTTPException(status_code=400, detail="auth_mode must be api_key or public")

    confirmed_by: Optional[str] = None
    if body.auth_mode == "public":
        if deployment.get("access", "workspace") != "workspace":
            raise HTTPException(status_code=409, detail=_PRIVATE_NOT_PUBLIC)
        if not state.config.allow_public:
            raise HTTPException(
                status_code=403,
                detail="Public model endpoints are not enabled on this "
                       "platform (serving.allow_public).")
        if not body.confirm_public:
            raise HTTPException(
                status_code=400,
                detail="Going public requires confirm_public: true from a "
                       "workspace admin.")
        is_ws_admin = getattr(user, "is_super_admin", False) or (
            await state.authz.is_org_owner(
                workspace, forgejo_username_for(user.email or "")))
        if not is_ws_admin:
            raise HTTPException(
                status_code=403,
                detail="Only a workspace admin can make a model endpoint public.")
        confirmed_by = str(user.id)

    updated = state.deployments.update_settings(
        str(deployment["id"]), auth_mode=body.auth_mode,
        public_confirmed_by=confirmed_by)
    if updated is None:
        # Made private between the check above and the write: the statement
        # itself refuses to make a private deployment public.
        raise HTTPException(status_code=409, detail=_PRIVATE_NOT_PUBLIC)
    publish_serving_event(
        "serving.deployment.auth_mode_changed", str(deployment["id"]),
        {"workspace": workspace, "project": project, "model": slug,
         "auth_mode": body.auth_mode, "confirmed_by": confirmed_by or ""},
        actor_id=str(user.id), actor_name=user.email, deployment=updated)
    return updated
