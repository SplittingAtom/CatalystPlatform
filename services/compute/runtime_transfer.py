"""``POST /runtimes/{runtime_id}/transfer``: give an application to another
member of its Workspace (CAT-399, spec MGT-3 and MGT-4).

A Workspace admin may transfer a shared application; its owner and a
super-admin may transfer any. The container works with its owner's data
permissions, so the application is stopped, everything it held of the former
owner's is revoked, and it stays stopped: the new owner starts it, which is
when credentials of theirs are made. That start is their consent. Nobody's
permissions are spent because somebody else pressed a button.
(``WorkspaceProvisioner.transfer_workspace`` has the order of the steps.)

Waiting for the container to go can take minutes, so the work runs after the
response: 202 with a ``transfer_id``, to follow at
``GET /runtimes/{runtime_id}/transfers/{transfer_id}``. Its record is on the
Runtime's row (``ComputeRepository.claim_transfer``), so any replica answers,
and when the one doing the work goes away the reconciler has another finish it
(:func:`resume_interrupted`).
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any, Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from api.routes.workspaces import require_workspaces_enabled
from core.compute.provisioner import TransferFailed
from models.auth import CurrentUser
from models.compute import WorkspaceStatus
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
CONFLICT = ("the application is busy, locked, being deployed to, or was changed "
            "meanwhile; nothing was transferred")
NOT_DONE = ("The application was not transferred: {reason}. It still belongs to its former "
            "owner and may be stopped; try again.")
HEARTBEAT_SECONDS = 10
# No heartbeat for this long means the compute pod doing the transfer is gone.
STALE_SECONDS = 60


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


def transfer_view(ws: Any, transfer: dict) -> dict:
    """A transfer as the API returns it."""
    status = transfer.get("status")
    view = {
        "transfer_id": transfer["id"], "runtime_id": str(ws.id), "name": ws.name,
        "status": status, "done": status != "running", "transferred": status == "succeeded",
        "new_owner_id": transfer["to"], "owner_name": transfer["to_name"],
        "previous_owner_id": transfer["from"],
        "started_at": transfer.get("started_at"), "finished_at": transfer.get("finished_at"),
        "reason": None, "next": None,
    }
    if status == "failed":
        view["reason"] = NOT_DONE.format(reason=transfer.get("reason") or "an internal error")
    elif status == "succeeded":
        view["next"] = NEXT_STEP.format(who=transfer["to_name"])
    return view


@router.post("/{runtime_id}/transfer", status_code=202)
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
        transfer = {
            "id": str(uuid4()), "from": str(ws.owner_id), "to": str(person["id"]),
            "to_name": person.get("display_name") or person["email"],
            "by": str(user.id), "by_email": getattr(user, "email", "") or "",
            "role": access.role,
        }
        tier = str(getattr(ws.access_tier, "value", ws.access_tier))
        if not repo.claim_transfer(ws.id, ws.owner_id, tier, transfer):
            raise HTTPException(status_code=409, detail=CONFLICT)
        # From here on somebody finishes it, whatever happens to this request.
        app_deploys.spawn(run_transfer(repo, ws_routes.get_provisioner(), ws, transfer))
        found.update(outcome="accepted", transfer_id=transfer["id"])

    return JSONResponse(status_code=202, content={
        **transfer_view(ws, {**transfer, "status": "running"}),
        "status_url": f"/runtimes/{ws.id}/transfers/{transfer['id']}"})


@router.get("/{runtime_id}/transfers/{transfer_id}")
async def transfer_status(runtime_id: UUID, transfer_id: UUID,
                          user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    """How a transfer is going or ended; the latest one of an application is
    kept. Whoever asked for it may follow it to its end, also when the
    application is private and no longer theirs to see."""
    repo = ws_routes.get_repository()
    ws = await run_in_threadpool(repo.get_workspace, runtime_id)
    if ws is None or str(getattr(ws.type, "value", ws.type)) != "application":
        raise HTTPException(status_code=404, detail=da.NOT_FOUND)
    transfer = await run_in_threadpool(repo.get_transfer, ws.id)
    if transfer is None or transfer["id"] != str(transfer_id):
        transfer = None
    if transfer is None or transfer["by"] != str(user.id):
        await da.authorize(ws, user, Action.VIEW, repo)
    if transfer is None:
        raise HTTPException(status_code=404, detail="transfer not found")
    return transfer_view(ws, transfer)


# ── The worker ──────────────────────────────────────────────────────────────

async def _heartbeat(repo, runtime_id, transfer_id: str) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            repo.touch_transfer(runtime_id, transfer_id)
        except Exception as e:  # a missed beat is not a failed transfer
            logger.warning("transfer %s heartbeat failed: %s", transfer_id, type(e).__name__)


async def run_transfer(repo, provisioner, ws, transfer: dict) -> None:
    """Do a claimed transfer to its end and record how it ended. ``ws`` is the
    application as it was before."""
    id_ = transfer["id"]
    beat = asyncio.get_running_loop().create_task(_heartbeat(repo, ws.id, id_))
    try:
        try:
            after = await provisioner.transfer_workspace(ws.id, transfer)
        except TransferFailed as e:
            _not_done(repo, ws, transfer, e.status, str(e))
        except Exception:
            logger.exception("transfer of %s failed", ws.slug)
            _not_done(repo, ws, transfer, WorkspaceStatus.ERROR, "an internal error")
        else:
            _record(repo, ws, transfer, "succeeded")
            _publish(ws, after, transfer)
    except asyncio.CancelledError:
        # The compute process is stopping. The container may be gone already, so
        # there is nothing to go back to: another replica goes on from here.
        try:
            repo.release_transfer(ws.id, id_)
        except Exception as e:  # then it is taken over once its heartbeat is old
            logger.warning("transfer %s not released: %s", id_, type(e).__name__)
        raise
    except Exception:  # the database is away; the next sweep tries again
        logger.exception("transfer of %s could not be ended", ws.slug)
    finally:
        beat.cancel()


async def resume_interrupted(repo, provisioner) -> int:
    """Go on with the transfers whose compute pod is gone. Called by the
    reconciler."""
    taken = repo.take_over_transfers(STALE_SECONDS)
    for runtime_id, transfer in taken:
        ws = repo.get_workspace(runtime_id)
        if ws is not None:
            logger.info("transfer %s of %s was interrupted; going on", transfer["id"], ws.slug)
            app_deploys.spawn(_resume(repo, provisioner, ws, transfer))
    return len(taken)


async def _resume(repo, provisioner, ws, transfer: dict) -> None:
    # Time has passed: the new owner may have left meanwhile.
    try:
        person = await eligible_owner(
            repo.find_active_person(user_id=transfer["to"]), attributed_ref(ws), get_forgejo())
    except Exception as e:  # Forgejo is away; the next sweep tries again
        logger.warning("transfer %s: new owner not checked: %s", transfer["id"], type(e).__name__)
        return
    if person is None:
        # What the interrupted worker had got to is not known here.
        _not_done(repo, ws, transfer, WorkspaceStatus.ERROR, NOT_ELIGIBLE)
        return
    await run_transfer(repo, provisioner, ws, transfer)


def _not_done(repo, ws, transfer: dict, status: WorkspaceStatus, reason: str) -> None:
    if repo.abandon_transfer(ws.id, transfer["id"], status.value, reason):
        _record(repo, ws, transfer, "failed", reason)


def _record(repo, ws, transfer: dict, outcome: str, reason: str = "") -> None:
    actor = SimpleNamespace(id=transfer["by"], email=transfer["by_email"])
    da.record(repo, ws, actor, da.Access(transfer["role"]), Action.TRANSFER, outcome, reason,
              previous_owner_id=transfer["from"], new_owner_id=transfer["to"],
              transfer_id=transfer["id"])


def _publish(ws, after, transfer: dict) -> None:
    try:
        ws_routes.publish_runtime_event(
            "updated", ws.slug, str(ws.id), runtime=after, runtime_type="application",
            user_id=transfer["by"], user_email=transfer["by_email"],
            data={"fields": ["owner_id"], "owner_id": transfer["to"],
                  "previous_owner_id": transfer["from"]})
    except Exception as e:  # never fail the transfer on an event
        logger.warning("publish compute.runtime.updated failed: %s", e)
