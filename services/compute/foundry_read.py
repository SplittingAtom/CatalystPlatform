"""Membership-enforced Foundry reads — ``/foundry`` (Foundry MCP F3, ledger G1).

The canonical ``GET /runtimes`` is ownership-scoped (owner + group grants), and
the BFF's ``GET /workspaces`` accepts GoTrue JWTs only. These routes answer the
two Workspace-shaped questions for ANY credential compute authenticates, with
Forgejo org membership as the authorization rule:

* ``GET /foundry/workspaces`` — the caller's Workspaces + their identity;
* ``GET /foundry/workspaces/{ref}/runtimes[/{id}]`` — every owner's Runtimes
  attributed to one Workspace the caller is a member of (shared visibility).

The Runtime routes are the ONLY place that widens the repository fetch, and the
result is filtered to the Workspace before anything is returned. Attribution:
``row.workspace_ref`` or the org part of ``row.project_ref`` (case-insensitive).
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from api.routes.workspaces import require_workspaces_enabled
from core.compute.forgejo_authz import ForgejoUnavailable, forgejo_username_for
from models.auth import CurrentUser
from models.compute import Workspace
from services.compute.runtime_rows import refresh_transitional_rows, serialize_runtime_row
from services.compute.workspace_membership import (get_forgejo, is_service_account, is_workspace_member,
                                                   normalise_workspace_ref)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/foundry", tags=["foundry"])

REASON_SERVICE_ACCOUNT = "service accounts have no Workspace identity"
REASON_FEATURE_OFF = "Workspaces feature is not enabled"
REASON_NO_IDENTITY = "this account has no Workspace identity"
NOT_A_MEMBER = "not a member of this Workspace"
RUNTIME_NOT_FOUND = "Runtime not found"
DIRECTORY_UNAVAILABLE = "Workspace directory is unavailable"
_MAX_NAME_CHARS = 200


def workspaces_feature_enabled() -> bool:
    """The ``workspaces_enabled`` flag as a bool (the 404 becomes ``False``)."""
    try:
        require_workspaces_enabled()
    except HTTPException as e:
        if e.status_code == 404:
            return False
        raise
    return True


def _none(reason: str) -> dict[str, Any]:
    return {"workspaces": [], "identity": "none", "reason": reason}


def _public_orgs(orgs: list[dict]) -> list[dict[str, str]]:
    """Forgejo org objects → ``[{ref, name}]``: valid refs only, deduped, sorted.
    Everything else Forgejo returns (ids, avatars, emails) is dropped."""
    by_ref: dict[str, str] = {}
    for org in orgs:
        ref = normalise_workspace_ref(str(org.get("username") or org.get("name") or ""))
        if ref and ref not in by_ref:
            name = str(org.get("full_name") or "").strip()[:_MAX_NAME_CHARS]
            by_ref[ref] = name or ref
    return [{"ref": ref, "name": by_ref[ref]} for ref in sorted(by_ref)]


@router.get("/workspaces")
async def list_foundry_workspaces(user: CurrentUser = Depends(get_current_user),
                                  feature_on: bool = Depends(workspaces_feature_enabled)):
    if is_service_account(user):
        return _none(REASON_SERVICE_ACCOUNT)
    forgejo = get_forgejo()
    if not (feature_on and forgejo.enabled):
        return _none(REASON_FEATURE_OFF)
    super_admin = bool(getattr(user, "is_super_admin", False))
    username = "" if super_admin else forgejo_username_for(getattr(user, "email", "") or "")
    if not (super_admin or username):
        return _none(REASON_NO_IDENTITY)
    try:
        orgs = await (forgejo.list_all_orgs() if super_admin else forgejo.list_user_orgs(username))
    except ForgejoUnavailable as e:
        logger.warning("foundry workspace listing failed (user %s): %s", user.id, e)
        raise HTTPException(status_code=502, detail=DIRECTORY_UNAVAILABLE)
    return {"workspaces": _public_orgs(orgs),
            "identity": "super_admin" if super_admin else "member"}


def _attributed(w: Any, ref: str) -> bool:
    """Is Runtime row ``w`` attributed to Workspace ``ref``?"""
    if (getattr(w, "workspace_ref", None) or "").strip().lower() == ref:
        return True
    project_org = (getattr(w, "project_ref", None) or "").split("/", 1)[0].strip().lower()
    return bool(project_org) and project_org == ref


async def _member_workspace_ref(workspace_ref: str, user: CurrentUser) -> str:
    """Validated, normalised ref the caller is a member of; else 422 / 403."""
    ref = normalise_workspace_ref(workspace_ref)
    if ref is None:
        raise HTTPException(status_code=422, detail="invalid workspace_ref")
    # Service-account keys have no Forgejo identity; their derived username
    # could collide with a human member's, so they never pass membership here.
    if is_service_account(user) or not await is_workspace_member(ref, user, get_forgejo):
        raise HTTPException(status_code=403, detail=NOT_A_MEMBER)
    return ref


@router.get("/workspaces/{workspace_ref}/runtimes")
async def list_workspace_runtimes(workspace_ref: str,
                                  user: CurrentUser = Depends(get_current_user),
                                  _: None = Depends(require_workspaces_enabled)):
    ref = await _member_workspace_ref(workspace_ref, user)
    rows = await run_in_threadpool(
        ws_routes.get_repository().list_workspaces_for_user,
        user.id, is_super_admin=True, include_terminated=False,
    )
    rows = [w for w in rows if _attributed(w, ref)]
    rows = await refresh_transitional_rows(rows, ws_routes.get_provisioner)
    return [serialize_runtime_row(w, user) for w in rows]


@router.get("/workspaces/{workspace_ref}/runtimes/{runtime_id}", response_model=Workspace)
async def get_workspace_runtime(workspace_ref: str, runtime_id: UUID,
                                user: CurrentUser = Depends(get_current_user),
                                _: None = Depends(require_workspaces_enabled)):
    ref = await _member_workspace_ref(workspace_ref, user)
    ws = await run_in_threadpool(ws_routes.get_repository().get_workspace, runtime_id)
    status = str(getattr(getattr(ws, "status", None), "value", getattr(ws, "status", "")))
    if ws is None or status == "terminated" or not _attributed(ws, ref):
        raise HTTPException(status_code=404, detail=RUNTIME_NOT_FOUND)
    try:  # same opportunistic reconcile as GET /runtimes/{id}
        ws = await ws_routes.get_provisioner().refresh_workspace_runtime_status(runtime_id)
    except Exception as e:
        logger.warning("refresh_workspace_runtime_status failed: %s", e)
    return await run_in_threadpool(ws_routes._hydrate_workspace_effective, user, ws)
