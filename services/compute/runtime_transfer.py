"""``POST /runtimes/{runtime_id}/transfer``: give an application to another
member of its Workspace (CAT-399, spec MGT-3 and MGT-4).

A Workspace admin may transfer a shared application; its owner and a
super-admin may transfer any. The container works with its owner's data
permissions, so the application is stopped, everything it held of the former
owner's is revoked, and it stays stopped: the new owner starts it, which is
when credentials of theirs are made. That start is their consent. Nobody's
permissions are spent because somebody else pressed a button.
(``WorkspaceProvisioner.transfer_workspace`` has the order of the steps.)
"""

from __future__ import annotations

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, model_validator

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from api.routes.workspaces import require_workspaces_enabled
from core.compute.provisioner import TransferConflict, TransferFailed
from models.auth import CurrentUser
from services.compute import app_deploys
from services.compute import deployment_access as da
from services.compute.deployment_access import Action
from services.compute.runtime_rows import attributed_ref
from services.compute.workspace_membership import (NOT_ELIGIBLE, eligible_owner,
                                                   get_forgejo)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/runtimes", tags=["runtimes"])

NEXT_STEP = ("The application is stopped. {who} has to start it; from then on it "
             "works with their data permissions.")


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


@router.post("/{runtime_id}/transfer")
async def transfer_runtime(runtime_id: UUID, body: TransferRequest,
                           user: CurrentUser = Depends(get_current_user),
                           _: None = Depends(require_workspaces_enabled)):
    repo = ws_routes.get_repository()
    ws = await run_in_threadpool(repo.get_workspace, runtime_id)
    if ws is None:
        raise HTTPException(status_code=404, detail=da.NOT_FOUND)
    rtype = str(getattr(ws.type, "value", ws.type))
    if rtype != "application":
        # A model's container follows its deployment; other types have no
        # transfer. Only who may know the Runtime learns its type.
        if getattr(user, "is_super_admin", False) or ws.owner_id == user.id:
            raise HTTPException(
                status_code=409, detail="only an application can be transferred here")
        raise HTTPException(status_code=404, detail=da.NOT_FOUND)
    access = await da.authorize(ws, user, Action.TRANSFER, repo)
    if ws.locked:
        raise HTTPException(status_code=409, detail="runtime is locked")

    async with da.audited(repo, ws, user, access, Action.TRANSFER,
                          previous_owner_id=str(ws.owner_id)) as found:
        person = await run_in_threadpool(
            lambda: repo.find_active_person(user_id=body.new_owner_id,
                                            email=body.new_owner_email))
        person = await eligible_owner(person, attributed_ref(ws), get_forgejo())
        if person is None:
            raise HTTPException(status_code=422, detail=NOT_ELIGIBLE)
        found["new_owner_id"] = str(person["id"])
        if str(person["id"]) == str(ws.owner_id):
            raise HTTPException(status_code=409, detail="this person already owns it")
        repo.fail_stale_app_deploys(ws.id, app_deploys.STALE_SECONDS, app_deploys.STALE_REASON)
        try:
            after = await ws_routes.get_provisioner().transfer_workspace(
                ws, UUID(str(person["id"])))
        except TransferConflict as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        except TransferFailed as e:
            raise HTTPException(
                status_code=502,
                detail=f"The application was not transferred: {e}. It still belongs to "
                       "its former owner and may be stopped; try again.") from e

    try:
        ws_routes.publish_runtime_event(
            "updated", ws.slug, str(ws.id), runtime=after, runtime_type="application",
            user_id=str(user.id), user_email=getattr(user, "email", "") or "",
            data={"fields": ["owner_id"], "owner_id": str(person["id"]),
                  "previous_owner_id": str(ws.owner_id)})
    except Exception as e:  # never fail the request on an event
        logger.warning("publish compute.runtime.updated failed: %s", e)
    who = person.get("display_name") or person["email"]
    return {
        "transferred": True, "id": str(ws.id), "name": ws.name,
        "status": str(getattr(after.status, "value", after.status)),
        "access_tier": str(getattr(after.access_tier, "value", after.access_tier)),
        "owner_id": str(person["id"]), "owner_name": who,
        "previous_owner_id": str(ws.owner_id),
        "next": NEXT_STEP.format(who=who),
    }
