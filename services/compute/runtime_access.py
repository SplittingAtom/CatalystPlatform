"""``PATCH /runtimes/{runtime_id}/access`` — change who can open an application
after it was created (CAT-391).

The access tier (``private`` | ``workspace`` | ``authenticated`` | ``public``)
could only be chosen when the application was created. Its owner (or a
super-admin) can now change it.

How a change takes effect depends on ``public``:

  * Between ``private``, ``workspace`` and ``authenticated`` only the row
    changes. Every request to such an application already goes through the
    forward-auth, which reads the tier from the row each time
    (``GET /apps/access``), so the next request sees the new tier.
  * A ``public`` application has no forward-auth on its Ingress at all. A
    change to or from ``public`` therefore re-creates the workload through the
    provisioner's one render path (``reapply_workspace_deployment``), as a
    settings change does. The row is written first: if the re-roll fails the
    application is stopped or still as it was, and its next start renders the
    Ingress from the new tier.

Going public keeps the gate of creation (``apps.allow_public``, which a
super-admin passes) and adds the second half that gate documents: a Workspace
admin.
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from api.routes.workspaces import require_workspaces_enabled
from models.auth import CurrentUser
from models.compute import AccessTier, WorkspaceStatus
from services.compute import deployment_access as da
from services.compute.deployment_access import Action
from services.compute.runtimes import owned_runtime

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/runtimes", tags=["runtimes"])

# As for a settings change: only a READY Runtime is re-rolled.
LIVE_STATUSES = {WorkspaceStatus.READY}
IDLE_STATUSES = {WorkspaceStatus.STOPPED, WorkspaceStatus.ERROR}
REROLL_FAILED = ("the access tier was saved but the application could not be "
                 "restarted with it; start it again")


class RuntimeAccessUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    access_tier: AccessTier


def _tier_of(ws) -> AccessTier:
    return AccessTier(getattr(ws.access_tier, "value", ws.access_tier) or "workspace")


async def _is_workspace_admin(workspace_ref: str, user: CurrentUser) -> bool:
    """Fail closed: no Workspace, no Forgejo or any error is 'not an admin'."""
    from services.compute.agent_settings_routes import \
        _is_workspace_admin as is_admin

    if not workspace_ref:
        return bool(getattr(user, "is_super_admin", False))
    return await is_admin(workspace_ref, user)


async def _require_may_publish(ws, user: CurrentUser) -> None:
    settings = ws_routes.get_compute_settings()
    is_super = bool(getattr(user, "is_super_admin", False))
    if not (getattr(settings, "apps_allow_public", False) or is_super):
        raise HTTPException(
            status_code=403,
            detail="Public apps are not enabled on this platform (apps.allow_public).")
    workspace_ref = (getattr(ws, "project_ref", None) or "").split("/", 1)[0]
    if not await _is_workspace_admin(workspace_ref, user):
        raise HTTPException(
            status_code=403,
            detail="Only a Workspace admin can make an application public.")


def _require_container_ready(ws, repo) -> None:
    container = repo.get_runtime(ws.runtime_id)
    status = str(getattr(getattr(container, "status", None), "value",
                         getattr(container, "status", "")))
    if container is None or status != "ready":
        raise HTTPException(
            status_code=409,
            detail="the application's Container is not ready; it cannot be "
                   "restarted now, so its access cannot change to or from public")


@router.patch("/{runtime_id}/access")
async def update_runtime_access(runtime_id: UUID, body: RuntimeAccessUpdate,
                                user: CurrentUser = Depends(get_current_user),
                                _: None = Depends(require_workspaces_enabled)):
    """Change an application's access tier. Returns the Runtime (as
    ``GET /runtimes/{id}``) plus ``rolled``."""
    ws_routes._require_module_edit(user)
    ws = await owned_runtime(runtime_id, user, Action.SHARE)
    if ws.status == WorkspaceStatus.TERMINATED:
        raise HTTPException(status_code=404, detail="runtime not found")
    if str(getattr(ws.type, "value", ws.type) or "development") != "application":
        raise HTTPException(status_code=409,
                            detail="access tiers apply to Application Runtimes only")
    if getattr(ws, "locked", False):
        raise HTTPException(status_code=409, detail="runtime is locked")

    repo = ws_routes.get_repository()
    current, target = _tier_of(ws), body.access_tier
    if target == current:
        return _answer(repo, runtime_id, user, rolled=False)
    access = await da.authorize(ws, user, Action.SHARE, repo)
    async with da.audited(repo, ws, user, access, Action.SHARE,
                          previous_access=current.value, new_access=target.value):
        rolled = False
        crosses_public = AccessTier.PUBLIC in (current, target)
        if target == AccessTier.PUBLIC:
            await _require_may_publish(ws, user)
        if crosses_public:
            if ws.status not in LIVE_STATUSES | IDLE_STATUSES:
                raise HTTPException(
                    status_code=409,
                    detail=f"runtime is busy (status={ws.status.value})")
            rolled = ws.status in LIVE_STATUSES
            if rolled:
                _require_container_ready(ws, repo)
        repo.update_workspace_access_tier(runtime_id, target.value)
        if rolled:
            try:
                await ws_routes.get_provisioner().reapply_workspace_deployment(
                    ws.id, user.id)
            except Exception:
                # The exception text can carry k8s API detail; log, never return.
                logger.exception("access re-roll failed for runtime %s", ws.id)
                raise HTTPException(status_code=502, detail=REROLL_FAILED)
        try:
            ws_routes.publish_runtime_event(
                "updated", ws.slug, str(ws.id), runtime=ws, runtime_type="application",
                user_id=str(user.id), user_email=getattr(user, "email", "") or "",
                data={"fields": ["access_tier"], "access_tier": target.value,
                      "previous_access_tier": current.value, "rolled": rolled})
        except Exception as e:  # never fail the request on an event
            logger.warning("publish compute.runtime.updated failed: %s", e)

    return _answer(repo, runtime_id, user, rolled=rolled)


def _answer(repo, runtime_id: UUID, user: CurrentUser, *, rolled: bool) -> dict:
    refreshed = repo.get_workspace(runtime_id)
    if refreshed is None:
        raise HTTPException(status_code=404, detail="runtime not found")
    hydrated = ws_routes._hydrate_workspace_effective(user, refreshed)
    return {**jsonable_encoder(hydrated), "rolled": rolled}
