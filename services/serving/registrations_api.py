"""Registrations API (CAT-392): register a model file from a project commit,
validate it and deploy it, without holding the request open.

    POST .../models/{slug}/registrations        -> 202 and an id, at once
    GET  .../models/{slug}/registrations/{id}   -> the one status to poll

The request only checks access and resolves the commit; fetching the file,
the sandbox load-check and the deploy run in a task (registrations.py). The
synchronous routes (``versions``, ``versions/from-forge``, ``deployment``)
are unchanged and remain what the portal and AutoML Studio call.
"""

from __future__ import annotations

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from api.middleware.auth import get_current_user
from core.compute.deploy_origin import origin_of
from core.compute.forgejo_authz import forgejo_username_for
from models.auth import CurrentUser
from services.serving import registrations as work
from services.serving.authz import (ForgePathError, check_forge_ref,
                                    check_forge_segment)
from services.serving.deployments_api import (_compute_credential,
                                              _revoke_on_error, _spawn_watch,
                                              _then_revoke)
from services.serving.deployment_access import require_may_deploy, visible
from services.serving.events import publish_serving_event
from services.serving.orchestrator import (RESOURCE_PROFILES,
                                           QuotaExceededError)
from services.serving.registrations_repository import RegistrationInFlightError
from services.serving.registry_api import _SLUG_RE, _require_access
from services.serving.repository import ACCESS_LEVELS

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/workspaces/{workspace}/projects/{project}/models/{slug}/registrations",
    tags=["serving-registrations"])


class RegistrationCreate(BaseModel):
    # The file inside the project repository, e.g. models/churn/model.tar.gz
    path: str = Field(min_length=1, max_length=1024)
    # Branch, tag or sha. Omitted: the default branch. Resolved to a commit
    # sha when the request arrives; that sha is what gets registered.
    ref: Optional[str] = Field(default=None, max_length=128)
    # Sidecar signature, for a bare booster only.
    signature: Optional[str] = None
    deploy: bool = True
    # Used for a first deployment; an existing deployment keeps its own.
    resource_profile: str = "small"
    # Who may call the deployment (CAT-393): "private" or "workspace". A first
    # deployment is created with it, so a private one is never open for a
    # moment. An existing deployment must already have it, or nothing is
    # registered. Omitted: a first deployment is "workspace", an existing one
    # keeps what it has.
    access: Optional[str] = None
    # Used only when the model does not exist yet and is created here.
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)

    # The same refusals as versions/from-forge: an unsafe value never reaches
    # Forgejo (CAT-382).
    @field_validator("path", "ref")
    @classmethod
    def _inside_project(cls, v: Optional[str], info) -> Optional[str]:
        if not v:
            return v
        try:
            if info.field_name == "ref":
                return check_forge_ref(v)
            for segment in v.split("/"):
                check_forge_segment(segment)
        except ForgePathError as e:
            raise ValueError(str(e)) from e
        return v


def _registrations(request: Request):
    state = request.app.state
    if getattr(state, "registrations", None) is None:
        raise HTTPException(status_code=503, detail="model registry is not available")
    return state


def _may_see(state, registration: dict, model: dict, user: CurrentUser) -> bool:
    """A registration tells of the deployment it made or is about to update.
    Someone else's is not shown when that deployment, or the one the model has
    now, is private to its owner (CAT-399)."""
    if str(registration.get("created_by") or "") == str(user.id):
        return True
    made = registration.get("deployment_id")
    told_of = [state.deployments.get_by_model(str(model["id"])),
               state.deployments.get(str(made)) if made else None]
    return all(visible(d, user) for d in told_of if d is not None)


def _public(state, registration: dict, model: dict, user: CurrentUser) -> dict:
    """What a client polls. ``deployment`` is the model's live deployment row
    once the registration reached the deploy step."""
    out = {k: v for k, v in registration.items()
           if k not in ("commit_sha", "history_id", "created_by", "model_id")}
    out["commit"] = registration["commit_sha"]
    out["model"] = model["slug"]
    out["in_flight"] = registration["status"] in ("validating", "deploying")
    deployment_id = registration.get("deployment_id")
    deployment = state.deployments.get(str(deployment_id)) if deployment_id else None
    out["deployment"] = deployment if visible(deployment, user) else None
    return out


@router.post("", status_code=202)
async def start_registration(
    request: Request, workspace: str, project: str, slug: str,
    body: RegistrationCreate,
    user: CurrentUser = Depends(get_current_user),
):
    """Register ``path`` at a commit of the project and (by default) deploy
    it. Returns at once with an id; poll the registration for the outcome.

    The file is read with the CALLER's Forgejo rights. A model that does not
    exist yet is created. One registration per model can be in flight."""
    await _require_access(request, user, workspace, project, write=True)
    state = _registrations(request)
    if body.resource_profile not in RESOURCE_PROFILES:
        raise HTTPException(
            status_code=400,
            detail=f"resource_profile must be one of {sorted(RESOURCE_PROFILES)}")
    if not _SLUG_RE.match(slug):
        raise HTTPException(
            status_code=400,
            detail="Model slug must be lowercase letters, numbers, and hyphens, "
                   "starting with a letter (max 63 chars)")

    if body.deploy:
        # First, so that no other refusal tells of a deployment the caller may
        # not know about.
        existing = state.registry.get_model(workspace, project, slug)
        if existing is not None:
            require_may_deploy(
                state, existing, state.deployments.get_by_model(str(existing["id"])), user)
    if body.access is not None:
        if body.access not in ACCESS_LEVELS:
            raise HTTPException(
                status_code=400,
                detail=f"access must be one of {sorted(ACCESS_LEVELS)}")
        if not body.deploy:
            raise HTTPException(
                status_code=400,
                detail="access applies to a deployment; leave it out with deploy=false")
        # Before anything is created or fetched: a wrong target changes nothing.
        existing = state.registry.get_model(workspace, project, slug)
        if existing is not None:
            mismatch = work.access_mismatch(
                state.deployments.get_by_model(str(existing["id"])), body.access)
            if mismatch:
                raise HTTPException(
                    status_code=409, detail=f"{mismatch} Nothing was registered.")

    try:
        commit = await state.authz.resolve_commit(
            workspace, project, ref=body.ref or "",
            username=forgejo_username_for(user.email or ""))
    except ForgePathError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError:
        raise HTTPException(
            status_code=404,
            detail=f"'{body.ref or 'the default branch'}' was not found in "
                   f"{workspace}/{project}")
    except Exception as e:
        logger.error("commit lookup failed (%s/%s): %s", workspace, project,
                     type(e).__name__)
        raise HTTPException(status_code=502, detail="could not reach Forgejo")

    model = state.registry.get_model(workspace, project, slug)
    if model is not None:
        # An interrupted registration must not block the next one.
        work.refresh(state, state.registrations.in_flight_for_model(str(model["id"])))
        if body.deploy:
            _refuse_undeployable(state, model)
    elif body.deploy:
        _check_quota(state, workspace)

    if model is None:
        model = state.registry.create_model(
            workspace=workspace, project=project, name=body.name or slug, slug=slug,
            description=body.description, created_by=str(user.id),
            created_by_email=user.email)
        publish_serving_event(
            "serving.model.registered", model["id"],
            {"workspace": workspace, "project": project, "slug": slug,
             "name": model["name"]},
            actor_id=str(user.id), actor_name=user.email)

    credential, temporary_key = (
        await _compute_credential(request, user) if body.deploy else ("", None))
    async with _revoke_on_error(temporary_key):
        try:
            registration = state.registrations.create(
                model_id=str(model["id"]), path=body.path, ref=body.ref or "",
                commit_sha=commit, deploy=body.deploy,
                resource_profile=body.resource_profile, created_by=str(user.id),
                created_by_email=user.email or "")
        except RegistrationInFlightError:
            current = state.registrations.in_flight_for_model(str(model["id"]))
            raise HTTPException(
                status_code=409,
                detail="a registration for this model is already in flight"
                       + (f" (id {current['id']}); poll it, or try again when it "
                          "has finished" if current else ""))
        _spawn_watch(state, _then_revoke(work.run(
            state, registration=registration, model=model, user=user,
            signature=body.signature, credential=credential,
            access=body.access, origin=origin_of(request)), temporary_key))
    return _public(state, registration, model, user)


def _check_quota(state, workspace: str) -> None:
    try:
        state.orchestrator.check_quota(workspace)
    except QuotaExceededError as e:
        raise HTTPException(status_code=429, detail=str(e))


def _refuse_undeployable(state, model: dict) -> None:
    """Fail now, not after the validation, when the deploy cannot happen."""
    deployment = state.deployments.get_by_model(str(model["id"]))
    if deployment is None:
        _check_quota(state, model["workspace"])
    elif deployment["status"] in ("deploying", "promoting"):
        raise HTTPException(
            status_code=409,
            detail=f"a {deployment['status']} operation is already in flight")


def _model_or_404(state, workspace: str, project: str, slug: str) -> dict:
    model = state.registry.get_model(workspace, project, slug)
    if model is None:
        raise HTTPException(status_code=404, detail=f"model '{slug}' not found")
    return model


@router.get("")
async def list_registrations(
    request: Request, workspace: str, project: str, slug: str,
    user: CurrentUser = Depends(get_current_user),
):
    """The model's most recent registrations, newest first."""
    await _require_access(request, user, workspace, project, write=False)
    state = _registrations(request)
    model = _model_or_404(state, workspace, project, slug)
    return {"registrations": [
        _public(state, work.refresh(state, r), model, user)
        for r in state.registrations.list_for_model(str(model["id"]))
        if _may_see(state, r, model, user)]}


@router.get("/{registration_id}")
async def get_registration(
    request: Request, workspace: str, project: str, slug: str,
    registration_id: UUID,
    user: CurrentUser = Depends(get_current_user),
):
    """The status to poll: validating -> deploying -> healthy, or failed with
    the reason in ``message`` and the step in ``failed_step`` (registered when
    no deploy was asked for)."""
    await _require_access(request, user, workspace, project, write=False)
    state = _registrations(request)
    model = _model_or_404(state, workspace, project, slug)
    registration = state.registrations.get(str(registration_id))
    if (registration is None or str(registration["model_id"]) != str(model["id"])
            or not _may_see(state, registration, model, user)):
        raise HTTPException(status_code=404, detail="registration not found")
    return _public(state, work.refresh(state, registration), model, user)
