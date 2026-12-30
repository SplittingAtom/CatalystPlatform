"""Deployment API: create / promote / rollback / delete + history
(spec fb278c86, D14-D16).

Mutations return immediately with the deployment in Deploying/Promoting; the
orchestrator's watch task lands the outcome (Healthy | Failed, or aborted
promote with the old version still serving). Clients poll GET.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from api.middleware.auth import get_current_user
from core.compute.deploy_origin import origin_of
from models.auth import CurrentUser
from services.serving import deployment_access as da
from services.serving.deployment_access import Action
from services.serving.events import publish_serving_event
from services.serving.orchestrator import (RESOURCE_PROFILES,
                                           QuotaExceededError)
from services.serving.registry_api import _model_or_404, _require_access
from services.serving.repository import ACCESS_LEVELS

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/workspaces/{workspace}/projects/{project}/models/{slug}/deployment",
    tags=["serving-deployments"])


class DeploymentCreate(BaseModel):
    version: Optional[int] = None          # default: latest valid version
    auth_mode: str = "api_key"
    resource_profile: str = "small"
    # Who can call it (CAT-391): "workspace" (as before) or "private".
    access: str = "workspace"


class PromoteRequest(BaseModel):
    version: int


class RollbackRequest(BaseModel):
    version: Optional[int] = None          # default: previous served version


def _state(request: Request):
    return request.app.state


def _auth_header(request: Request) -> str:
    """The caller's credential, forwarded to compute for the pod lifecycle.

    Browser sessions arrive as an Authorization bearer JWT; programmatic
    callers (workspace pods, agents) authenticate with X-API-Key — both are
    valid principals for AuthMiddleware, so accept either. The orchestrator
    routes each form to the header compute reads (see _compute_auth_headers).
    """
    jwt = request.headers.get("Authorization", "")
    if jwt:
        return jwt
    api_key = request.headers.get("X-API-Key", "")
    if api_key:
        return api_key
    raise HTTPException(status_code=401, detail="missing Authorization")


# Longer than any deployment takes; the key is revoked when the deployment ends.
_DEPLOY_CREDENTIAL_HOURS = 2
# Credentials that compute refuses, or that end before a deployment does.
_SHORT_LIVED = ("app_key", "mcp_internal")


async def _compute_credential(request: Request, user: CurrentUser) -> "tuple[str, Optional[UUID]]":
    """The credential for compute, and the key to revoke afterwards, if any.

    AutoML Studio's key (CAT-384) may start a deployment but is refused by
    compute, so this service makes a short-lived key of the owner's for its own
    calls. The studio never sees it.

    An MCP sign-in connection (CAT-393) gets the same: the token an MCP server
    forwards for it lasts about five minutes, and a deployment that outlived
    it would be judged failed and its new pod left behind. The connected
    application never sees the key either, and a read-only connection is
    refused before it reaches this function."""
    if getattr(request.state, "authenticated_via", None) not in _SHORT_LIVED:
        return _auth_header(request), None
    from config.settings import get_app_db_uri
    from core.user_api_keys_repository import UserApiKeysRepository

    return await asyncio.to_thread(
        lambda: UserApiKeysRepository(get_app_db_uri()).create_instance_key(
            user.id, name=f"model-deploy-{secrets.token_hex(6)}",
            expires_in_hours=_DEPLOY_CREDENTIAL_HOURS))


async def _revoke(key_id: Optional[UUID]) -> None:
    if key_id is None:
        return
    from config.settings import get_app_db_uri
    from core.user_api_keys_repository import UserApiKeysRepository

    try:
        await asyncio.to_thread(
            lambda: UserApiKeysRepository(get_app_db_uri()).deactivate_key_by_id(key_id))
    except Exception as e:  # it still expires by itself
        logger.error("could not revoke deploy key %s: %s", key_id, type(e).__name__)


@asynccontextmanager
async def _revoke_on_error(key_id: Optional[UUID]):
    """Covers the steps between making the temporary key and handing it to the
    deployment, which revokes it itself. The key is made before those steps so
    that failing to make it never leaves a deployment recorded but not started."""
    try:
        yield
    except BaseException:
        await _revoke(key_id)
        raise


async def _then_revoke(coro, key_id: Optional[UUID]) -> None:
    try:
        await coro
    finally:
        await _revoke(key_id)


def _resolve_version(state, model: dict, version_number: Optional[int]) -> dict:
    versions = state.registry.list_versions(str(model["id"]))
    valid = [v for v in versions if v["validation_status"] == "valid"]
    if version_number is None:
        if not valid:
            raise HTTPException(
                status_code=400,
                detail="this model has no valid version to deploy")
        return valid[0]  # list is version DESC
    match = next((v for v in versions if v["version"] == version_number), None)
    if match is None:
        raise HTTPException(
            status_code=404, detail=f"version v{version_number} not found")
    if match["validation_status"] != "valid":
        raise HTTPException(
            status_code=400,
            detail=f"version v{version_number} is not deployable "
                   f"(validation: {match['validation_status']})")
    return match


def _spawn_watch(state, coro) -> None:
    task = asyncio.create_task(coro)
    # Keep a reference so the task isn't garbage-collected mid-flight.
    watches = getattr(state, "_deploy_watches", None)
    if watches is None:
        watches = state._deploy_watches = set()
    watches.add(task)
    task.add_done_callback(watches.discard)


@router.get("")
async def get_deployment(
    request: Request, workspace: str, project: str, slug: str,
    user: CurrentUser = Depends(get_current_user),
):
    return (await da.authorize(
        request, user, workspace, project, slug, Action.VIEW)).deployment


@router.post("", status_code=202)
async def create_deployment(
    request: Request, workspace: str, project: str, slug: str,
    body: DeploymentCreate,
    user: CurrentUser = Depends(get_current_user),
):
    await _require_access(request, user, workspace, project, write=True)
    state = _state(request)
    model = _model_or_404(request, workspace, project, slug)
    if body.auth_mode not in ("api_key", "public"):
        raise HTTPException(status_code=400, detail="auth_mode must be api_key or public")
    if body.access not in ACCESS_LEVELS:
        raise HTTPException(
            status_code=400, detail=f"access must be one of {sorted(ACCESS_LEVELS)}")
    if body.access != "workspace" and body.auth_mode == "public":
        raise HTTPException(
            status_code=400, detail="a private model cannot be public")
    if body.resource_profile not in RESOURCE_PROFILES:
        raise HTTPException(
            status_code=400,
            detail=f"resource_profile must be one of {sorted(RESOURCE_PROFILES)}")
    if body.auth_mode == "public":
        # Half 1 of the double gate (D11); half 2 (workspace-admin confirm)
        # is a separate explicit call in the keys ticket.
        if not state.config.allow_public:
            raise HTTPException(
                status_code=403,
                detail="Public model endpoints are not enabled on this "
                       "platform (serving.allow_public).")
    existing = state.deployments.get_by_model(str(model["id"]))
    if existing is not None:
        da.require_may_deploy(state, model, existing, user)
        raise HTTPException(
            status_code=409, detail="this model already has a deployment")
    version = _resolve_version(state, model, body.version)
    try:
        state.orchestrator.check_quota(workspace)
    except QuotaExceededError as e:
        raise HTTPException(status_code=429, detail=str(e))

    credential, temporary_key = await _compute_credential(request, user)
    async with _revoke_on_error(temporary_key):
        deployment = state.deployments.create_deployment(
            model_id=str(model["id"]), auth_mode=body.auth_mode,
            resource_profile=body.resource_profile, created_by=str(user.id),
            access=body.access)
        history = state.deployments.history_start(
            deployment_id=str(deployment["id"]), version_id=str(version["id"]),
            version=version["version"], action="deploy", actor=str(user.id),
            origin=origin_of(request))
        publish_serving_event(
            "serving.deployment.created", str(deployment["id"]),
            {"workspace": workspace, "project": project, "model": slug,
             "version": version["version"], "auth_mode": body.auth_mode},
            actor_id=str(user.id), actor_name=user.email, deployment=deployment)
        _spawn_watch(state, _then_revoke(state.orchestrator.run_deploy(
            model=model, version=version, deployment=deployment, history=history,
            jwt=credential, actor=str(user.id)), temporary_key))
    return deployment


@router.post("/promote", status_code=202)
async def promote(
    request: Request, workspace: str, project: str, slug: str,
    body: PromoteRequest,
    user: CurrentUser = Depends(get_current_user),
):
    return await _promote_impl(request, workspace, project, slug,
                               body.version, user, action="promote")


@router.post("/rollback", status_code=202)
async def rollback(
    request: Request, workspace: str, project: str, slug: str,
    body: RollbackRequest,
    user: CurrentUser = Depends(get_current_user),
):
    """One-click rollback = promote-to-prior (or an explicit version)."""
    state = _state(request)
    found = await da.authorize(request, user, workspace, project, slug, Action.ROLLBACK)
    model, deployment, target = found.model, found.deployment, body.version
    if target is None:
        current = state.registry.get_version_by_id(
            str(deployment["active_version_id"])) if deployment.get("active_version_id") else None
        history = state.deployments.list_history(str(deployment["id"]))
        served = [h for h in history
                  if h["status"] == "succeeded" and h.get("version")
                  and (current is None or h["version"] != current["version"])]
        if not served:
            raise HTTPException(
                status_code=400, detail="no prior served version to roll back to")
        target = served[0]["version"]
    return await _promote_impl(request, workspace, project, slug,
                               target, user, action="rollback")


async def _promote_impl(request, workspace, project, slug, version_number,
                        user, *, action):
    state = _state(request)
    act = Action.ROLLBACK if action == "rollback" else Action.DEPLOY
    target = await da.authorize(request, user, workspace, project, slug, act)
    model, deployment = target.model, target.deployment
    async with da.audited(state, target, user, act, version=version_number) as audit:
        if deployment["status"] in ("deploying", "promoting"):
            raise HTTPException(
                status_code=409,
                detail=f"a {deployment['status']} operation is already in flight")
        version = _resolve_version(state, model, version_number)
        if not target.full and not state.deployments.was_served(
                str(deployment["id"]), str(version["id"])):
            # An admin goes back; deploying something new is the owner's.
            raise HTTPException(
                status_code=403,
                detail=f"v{version['version']} was never served by this deployment; only "
                       "its owner can deploy it")
        credential, temporary_key = await _compute_credential(request, user)
        async with _revoke_on_error(temporary_key):
            previous_runtime = deployment.get("runtime_id")
            updated = state.deployments.set_status(
                str(deployment["id"]), status="promoting",
                status_message=f"{action} to v{version['version']} in progress")
            history = state.deployments.history_start(
                deployment_id=str(deployment["id"]), version_id=str(version["id"]),
                version=version["version"], action=action, actor=str(user.id),
                origin=origin_of(request))
            audit.update(outcome="accepted", history_id=str(history["id"]))
            _spawn_watch(state, _then_revoke(_then_record(
                state, target, user, act, history, state.orchestrator.run_deploy(
                    model=model, version=version, deployment=deployment, history=history,
                    jwt=credential, actor=str(user.id), action=action,
                    previous_runtime_id=previous_runtime)), temporary_key))
    return updated


async def _then_record(state, target, user, action, history, deploy) -> None:
    """Audit how a promote or rollback ended."""
    try:
        await deploy
    finally:
        try:
            ended = state.deployments.history_outcome(str(history["id"])) or {}
        except Exception as e:
            ended = {"message": f"outcome not read ({type(e).__name__})"}
        da.record(state, target, user, action,
                  "succeeded" if ended.get("status") == "succeeded" else "failed",
                  ended.get("message") or "", history_id=str(history["id"]),
                  version=history.get("version"))


class DeploymentSettings(BaseModel):
    logging_enabled: Optional[bool] = None
    sampling_pct: Optional[int] = None


@router.patch("/settings")
async def update_settings(
    request: Request, workspace: str, project: str, slug: str,
    body: DeploymentSettings,
    user: CurrentUser = Depends(get_current_user),
):
    """Inference-log knobs (D20): per-deployment sampling percentage and the
    off switch. The router picks changes up via its event-invalidated cache."""
    state = _state(request)
    deployment = (await da.authorize(
        request, user, workspace, project, slug, Action.CHANGE)).deployment
    if body.sampling_pct is not None and not (0 <= body.sampling_pct <= 100):
        raise HTTPException(status_code=400, detail="sampling_pct must be 0-100")
    updated = state.deployments.update_settings(
        str(deployment["id"]), logging_enabled=body.logging_enabled,
        sampling_pct=body.sampling_pct)
    publish_serving_event(
        "serving.deployment.settings_changed", str(deployment["id"]),
        {"workspace": workspace, "project": project, "model": slug,
         "logging_enabled": updated["logging_enabled"],
         "sampling_pct": updated["sampling_pct"]},
        actor_id=str(user.id), actor_name=user.email, deployment=deployment)
    return updated


@router.delete("", status_code=202)
async def delete_deployment(
    request: Request, workspace: str, project: str, slug: str,
    user: CurrentUser = Depends(get_current_user),
):
    """Tear down the pod and tombstone the deployment (history retained)."""
    state = _state(request)
    target = await da.authorize(request, user, workspace, project, slug, Action.DELETE)
    deployment = target.deployment
    # The active pod plus any pod provisioned by a still-in-flight deploy —
    # deleting mid-deploy must not orphan the surge pod.
    runtime_ids = {deployment.get("runtime_id"),
                   *state.deployments.inflight_runtime_ids(str(deployment["id"])),
                   *state.deployments.leftover_runtime_ids(str(deployment["id"]))}
    async with da.audited(state, target, user, Action.DELETE):
        removed = [await state.orchestrator._delete_runtime(runtime_id, str(user.id))
                   for runtime_id in filter(None, runtime_ids)]
        if not all(removed):
            raise HTTPException(
                status_code=502,
                detail="the model's container could not be removed, so the deployment "
                       "was not deleted; delete it again")
        state.deployments.soft_delete(str(deployment["id"]))
    publish_serving_event(
        "serving.deployment.deleted", str(deployment["id"]),
        {"workspace": workspace, "project": project, "model": slug},
        actor_id=str(user.id), actor_name=user.email, deployment=deployment)
    return {"deleted": True}


@router.get("/history")
async def deployment_history(
    request: Request, workspace: str, project: str, slug: str,
    user: CurrentUser = Depends(get_current_user),
):
    state = _state(request)
    deployment = (await da.authorize(
        request, user, workspace, project, slug, Action.VIEW)).deployment
    return {"history": state.deployments.list_history(str(deployment["id"]))}
