"""Who can call a deployment, and changing it after creation (CAT-391).

Two settings:

  * ``workspace``: what every deployment was before this setting existed.
    A deployment key of this deployment, or the serving token of any Runtime
    in the Workspace, can call it.
  * ``private``: only the owner. The router (``router/main.py``) accepts the
    test tool when the owner is the one using it, the serving token of a
    Runtime the owner owns, and a deployment key the owner made.

The owner is the person who created the deployment. Changing the setting in
either direction is theirs alone (and a platform super-admin's): opening a
private model is sharing it, and closing a shared one takes it away from
everyone else. The router reads the setting from its configuration snapshot,
which the event published here refreshes at once.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from api.middleware.auth import get_current_user
from models.auth import CurrentUser
from services.serving.events import publish_serving_event
from services.serving.registry_api import _model_or_404, _require_access
from services.serving.repository import ACCESS_LEVELS, ACCESS_WORKSPACE

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/workspaces/{workspace}/projects/{project}/models/{slug}/deployment",
    tags=["serving-access"])


class AccessChange(BaseModel):
    model_config = {"extra": "forbid"}

    access: str


def owner_of(deployment: dict) -> str:
    """Rows written before the owner column have only ``created_by``."""
    return str(deployment.get("owner_id") or deployment.get("created_by") or "")


def _is_owner(deployment: dict, user: CurrentUser) -> bool:
    owner = owner_of(deployment)
    return bool(owner) and owner == str(user.id)


def _deployment_or_404(request: Request, model: dict) -> dict:
    deployment = request.app.state.deployments.get_by_model(str(model["id"]))
    if deployment is None:
        raise HTTPException(status_code=404, detail="no deployment for this model")
    return deployment


def _view(deployment: dict, user: CurrentUser) -> dict:
    return {
        "access": deployment.get("access") or "private",
        "owner_id": owner_of(deployment),
        "auth_mode": deployment.get("auth_mode"),
        "is_owner": _is_owner(deployment, user),
    }


@router.get("/access")
async def get_access(
    request: Request, workspace: str, project: str, slug: str,
    user: CurrentUser = Depends(get_current_user),
):
    await _require_access(request, user, workspace, project, write=False)
    model = _model_or_404(request, workspace, project, slug)
    return _view(_deployment_or_404(request, model), user)


@router.put("/access")
async def change_access(
    request: Request, workspace: str, project: str, slug: str,
    body: AccessChange,
    user: CurrentUser = Depends(get_current_user),
):
    """Make a deployment private, or open it to its Workspace again."""
    await _require_access(request, user, workspace, project, write=True)
    model = _model_or_404(request, workspace, project, slug)
    deployment = _deployment_or_404(request, model)
    if body.access not in ACCESS_LEVELS:
        raise HTTPException(
            status_code=400, detail=f"access must be one of {sorted(ACCESS_LEVELS)}")
    if not (getattr(user, "is_super_admin", False) or _is_owner(deployment, user)):
        raise HTTPException(
            status_code=403,
            detail="Only the owner of this deployment can change who can use it.")
    public_refusal = HTTPException(
        status_code=409,
        detail="This model is public. Switch it to API keys "
               "(POST .../deployment/auth-mode) before making it private.")
    if body.access != ACCESS_WORKSPACE and deployment.get("auth_mode") == "public":
        raise public_refusal
    previous = deployment.get("access") or "private"
    updated = request.app.state.deployments.set_access(
        str(deployment["id"]), body.access)
    if updated is None:
        # Deleted, or made public, since it was read above.
        if request.app.state.deployments.get_by_model(str(model["id"])) is None:
            raise HTTPException(status_code=404, detail="no deployment for this model")
        raise public_refusal
    publish_serving_event(
        "serving.deployment.access_changed", str(deployment["id"]),
        {"workspace": workspace, "project": project, "model": slug,
         "access": body.access, "previous": previous},
        actor_id=str(user.id), actor_name=user.email, deployment=updated)
    return _view(updated, user)
