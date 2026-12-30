"""Who can call a deployment, and changing it after creation (CAT-391).

Two settings:

  * ``workspace``: what every deployment was before this setting existed.
    A deployment key of this deployment, or the serving token of any Runtime
    in the Workspace, can call it.
  * ``private``: only the owner. The router (``router/main.py``) accepts the
    test tool when the owner is the one using it, the serving token of a
    Runtime the owner owns, and a deployment key the owner made.

The owner is the person who created the deployment, or the one it was
transferred to (``POST .../deployment/transfer``, CAT-399). Changing the
setting in either direction is theirs alone (and a platform super-admin's): opening a
private model is sharing it, and closing a shared one takes it away from
everyone else. The router reads the setting from its configuration snapshot,
which the event published here refreshes at once.
"""

from __future__ import annotations

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, model_validator

from api.middleware.auth import get_current_user
from core.compute.forgejo_authz import forgejo_username_for
from models.auth import CurrentUser
from services.compute.workspace_membership import NOT_ELIGIBLE, eligible_owner
from services.serving import deployment_access as da
from services.serving.deployment_access import Action, is_owner, owner_of
from services.serving.events import publish_serving_event
from services.serving.repository import ACCESS_LEVELS, ACCESS_WORKSPACE

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/workspaces/{workspace}/projects/{project}/models/{slug}/deployment",
    tags=["serving-access"])


class AccessChange(BaseModel):
    model_config = {"extra": "forbid"}

    access: str


def _view(deployment: dict, user: CurrentUser) -> dict:
    return {
        "access": deployment.get("access") or "private",
        "owner_id": owner_of(deployment),
        "auth_mode": deployment.get("auth_mode"),
        "is_owner": is_owner(deployment, user),
    }


@router.get("/access")
async def get_access(
    request: Request, workspace: str, project: str, slug: str,
    user: CurrentUser = Depends(get_current_user),
):
    return _view((await da.authorize(
        request, user, workspace, project, slug, Action.VIEW)).deployment, user)


@router.put("/access")
async def change_access(
    request: Request, workspace: str, project: str, slug: str,
    body: AccessChange,
    user: CurrentUser = Depends(get_current_user),
):
    """Make a deployment private, or open it to its Workspace again."""
    target = await da.authorize(request, user, workspace, project, slug, Action.SHARE)
    model, deployment = target.model, target.deployment
    if body.access not in ACCESS_LEVELS:
        raise HTTPException(
            status_code=400, detail=f"access must be one of {sorted(ACCESS_LEVELS)}")
    public_refusal = HTTPException(
        status_code=409,
        detail="This model is public. Switch it to API keys "
               "(POST .../deployment/auth-mode) before making it private.")
    if body.access != ACCESS_WORKSPACE and deployment.get("auth_mode") == "public":
        raise public_refusal
    previous = deployment.get("access") or "private"
    async with da.audited(request.app.state, target, user, Action.SHARE,
                          previous_access=previous, new_access=body.access):
        updated = request.app.state.deployments.set_access(
            str(deployment["id"]), body.access)
        if updated is None:
            # Deleted, or made public, since it was read above.
            if request.app.state.deployments.get_by_model(str(model["id"])) is None:
                raise HTTPException(status_code=404, detail=da.NO_DEPLOYMENT)
            raise public_refusal
    publish_serving_event(
        "serving.deployment.access_changed", str(deployment["id"]),
        {"workspace": workspace, "project": project, "model": slug,
         "access": body.access, "previous": previous},
        actor_id=str(user.id), actor_name=user.email, deployment=updated)
    return _view(updated, user)


class TransferRequest(BaseModel):
    """The new owner, by email or by Catalyst user id (``users.id``)."""
    model_config = {"extra": "forbid"}

    new_owner_email: Optional[str] = Field(default=None, min_length=3, max_length=255)
    new_owner_id: Optional[UUID] = None

    @model_validator(mode="after")
    def _exactly_one(self):
        if (self.new_owner_email is None) == (self.new_owner_id is None):
            raise ValueError("give new_owner_email or new_owner_id, not both")
        return self


@router.post("/transfer")
async def transfer_deployment(
    request: Request, workspace: str, project: str, slug: str,
    body: TransferRequest,
    user: CurrentUser = Depends(get_current_user),
):
    """Give a deployment to another member of the Workspace (CAT-399).

    A Workspace admin may transfer a shared deployment; its owner and a
    super-admin any. It keeps serving: a model's container is a frozen
    artifact with no credential of anyone's in it, so nothing is revoked or
    restarted and nobody's permissions are spent. What moves is who manages
    the deployment, who can call it once it is private, and whose container it
    counts as. Deployment keys stay valid, the former owner's included, because
    other systems call the model with them; the answer says how many there are
    so that the new owner can rotate them."""
    state = request.app.state
    target = await da.authorize(request, user, workspace, project, slug, Action.TRANSFER)
    deployment, former = target.deployment, owner_of(target.deployment)
    async with da.audited(state, target, user, Action.TRANSFER,
                          previous_owner_id=former) as found:
        person = await run_in_threadpool(
            lambda: state.deployments.find_active_person(
                user_id=body.new_owner_id, email=body.new_owner_email))
        person = await eligible_owner(person, workspace, state.authz)
        if person is None:
            raise HTTPException(status_code=422, detail=NOT_ELIGIBLE)
        new_owner = str(person["id"])
        found["new_owner_id"] = new_owner
        if new_owner == former:
            raise HTTPException(status_code=409, detail="this person already owns it")
        # The owner manages it with write access to the project (deploying).
        if not await state.authz.can_deploy(
                workspace, project, forgejo_username_for(person["email"])):
            raise HTTPException(
                status_code=422, detail="the new owner needs write access to this project")
        updated = state.deployments.transfer_owner(
            str(deployment["id"]), old_owner_id=former, new_owner_id=new_owner,
            access=deployment.get("access") or "")
        if updated is None:
            raise HTTPException(
                status_code=409,
                detail="the deployment was changed meanwhile or a deploy is in progress; "
                       "nothing was transferred")
        # Afterwards, and not undone when it fails: the container holds nothing
        # of the former owner's, and the next deploy replaces it.
        if updated.get("runtime_id"):
            found["container_moved"] = await state.orchestrator._assign_runtime(
                updated["runtime_id"], new_owner)
    publish_serving_event(
        "serving.deployment.access_changed", str(deployment["id"]),
        {"workspace": workspace, "project": project, "model": slug,
         "access": updated["access"], "previous": updated["access"],
         "owner_id": new_owner, "previous_owner_id": former},
        actor_id=str(user.id), actor_name=user.email, deployment=updated)
    keys = [k for k in state.keys.list_keys(str(deployment["id"]))
            if not k.get("revoked_at") and str(k.get("created_by") or "") == former]
    return {**_view(updated, user), "transferred": True, "previous_owner_id": former,
            "owner_name": person.get("display_name") or person["email"],
            "former_owner_keys": len(keys)}
