"""Membership-enforced Foundry writes — ``/foundry`` (Foundry MCP Phase 3).

External agents reach these through the Foundry MCP with the caller's own
credential (JWT or ``pk_live`` key); compute makes every decision (D-12):

* ``POST /foundry/workspaces`` — create a Workspace (= Forgejo org). Any human
  caller with a Workspace identity may; the org is created impersonating their
  shadow user (ensured first) so they land in ``Owners``;
* ``POST /foundry/workspaces/{ref}/projects`` — create a Project (= repo) in a
  Workspace the caller is a member of, impersonated via ``Sudo``;
* ``POST /foundry/workspaces/{ref}/projects/{project}/files`` — commit several
  file writes/deletes as ONE commit, impersonated via ``Sudo``.

Every Forgejo write is impersonated, so Forgejo's own permission model is the
second gate (super-admins included — never the raw admin token). Service
accounts have no Workspace identity and are refused before Forgejo is touched.
Responses are allowlisted: no Forgejo ids, tokens, team ids, URLs other than
``clone_url``, or raw error bodies. Semantics are PAIRED with the portal BFF
(services/workspaces/app/sync.py, routes/identity.py, routes/projects.py).
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from api.middleware.auth import get_current_user
from api.routes.workspaces import require_workspaces_enabled
from core.compute.forgejo_authz import ForgejoAuthz, ForgejoUnavailable, forgejo_username_for
from models.auth import CurrentUser
from services.compute.foundry_files import FilesWrite, ProjectCreate, WorkspaceCreate, commit_files
from services.compute.foundry_read import (DIRECTORY_UNAVAILABLE, REASON_NO_IDENTITY,
                                           REASON_SERVICE_ACCOUNT, _member_workspace_ref)
from services.compute.workspace_membership import get_forgejo, is_service_account

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/foundry", tags=["foundry"])

WORKSPACE_TAKEN = "workspace name already taken"
PROJECT_TAKEN = "project name already taken"
NO_CREATE_PERMISSION = "no permission to create projects in this Workspace"


def _identity(user: CurrentUser) -> str:
    """The caller's shadow username; 403 for service accounts / no identity."""
    if is_service_account(user):
        raise HTTPException(status_code=403, detail=REASON_SERVICE_ACCOUNT)
    username = forgejo_username_for(getattr(user, "email", "") or "")
    if not username:
        raise HTTPException(status_code=403, detail=REASON_NO_IDENTITY)
    return username


async def _own_identity(user: CurrentUser) -> str:
    """:func:`_identity`, refused when the git account is somebody else's. Asked
    here because a super-admin passes the membership check without one."""
    username = _identity(user)
    if not await _forgejo().is_same_person(username, user.email):
        raise HTTPException(status_code=403, detail=REASON_NO_IDENTITY)
    return username


def _forgejo() -> ForgejoAuthz:
    forgejo = get_forgejo()
    if not forgejo.enabled:
        raise HTTPException(status_code=502, detail=DIRECTORY_UNAVAILABLE)
    return forgejo


def _unavailable(what: str, user: CurrentUser, e: Exception) -> HTTPException:
    logger.warning("foundry %s failed (user %s): %s", what, user.id, e)
    return HTTPException(status_code=502, detail=DIRECTORY_UNAVAILABLE)


async def _create_org(forgejo: ForgejoAuthz, name: str, username: str, email: str) -> None:
    if await forgejo.name_taken(name):
        raise HTTPException(status_code=409, detail=WORKSPACE_TAKEN)
    if not await forgejo.ensure_user(username, email):
        raise HTTPException(status_code=403, detail=REASON_NO_IDENTITY)
    status = await forgejo.create_org(name, username)
    if status == 422:
        raise HTTPException(status_code=409, detail=WORKSPACE_TAKEN)
    if status != 201:
        raise ForgejoUnavailable(f"POST /orgs returned HTTP {status}")
    try:  # like the BFF: a missing members team is logged, not fatal
        team = await forgejo.create_members_team(name, username)
    except ForgejoUnavailable as e:
        team = str(e)
    if team != 201:
        logger.warning("members team create for %s -> %s", name, team)


@router.post("/workspaces", status_code=201)
async def create_foundry_workspace(body: WorkspaceCreate,
                                   user: CurrentUser = Depends(get_current_user),
                                   _: None = Depends(require_workspaces_enabled)):
    # Super-admins take the same path: they need a shadow user to own the org.
    username = _identity(user)
    try:
        await _create_org(_forgejo(), body.name, username, user.email)
    except ForgejoUnavailable as e:
        raise _unavailable("workspace create", user, e)
    return {"ref": body.name, "name": body.name, "owner": username}


def _project_row(ref: str, body: ProjectCreate, repo: Any) -> dict[str, Any]:
    repo = repo if isinstance(repo, dict) else {}
    return {"ref": body.name, "project_ref": f"{ref}/{body.name}", "name": body.name,
            "description": body.description, "private": bool(repo.get("private", body.private)),
            "clone_url": str(repo.get("clone_url") or "") or None}


@router.post("/workspaces/{workspace_ref}/projects", status_code=201)
async def create_foundry_project(workspace_ref: str, body: ProjectCreate,
                                 user: CurrentUser = Depends(get_current_user),
                                 _: None = Depends(require_workspaces_enabled)):
    if is_service_account(user):
        raise HTTPException(status_code=403, detail=REASON_SERVICE_ACCOUNT)
    ref = await _member_workspace_ref(workspace_ref, user)
    username = await _own_identity(user)  # never the raw admin, super-admins included
    try:
        status, repo = await _forgejo().create_org_repo(
            ref, username, name=body.name, private=body.private, description=body.description)
    except ForgejoUnavailable as e:
        raise _unavailable("project create", user, e)
    if status in (409, 422):
        raise HTTPException(status_code=409, detail=PROJECT_TAKEN)
    if status in (403, 404):
        raise HTTPException(status_code=403, detail=NO_CREATE_PERMISSION)
    if status != 201:
        raise _unavailable("project create", user, ForgejoUnavailable(f"HTTP {status}"))
    return _project_row(ref, body, repo)


@router.post("/workspaces/{workspace_ref}/projects/{project}/files")
async def write_foundry_files(workspace_ref: str, project: str, body: FilesWrite,
                              user: CurrentUser = Depends(get_current_user),
                              _: None = Depends(require_workspaces_enabled)):
    if is_service_account(user):
        raise HTTPException(status_code=403, detail=REASON_SERVICE_ACCOUNT)
    ref = await _member_workspace_ref(workspace_ref, user)
    try:
        repo = ProjectCreate(name=project).name
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid project name")
    username = await _own_identity(user)
    try:
        commit_sha, files = await commit_files(_forgejo(), ref, repo, username, body)
    except ForgejoUnavailable as e:
        raise _unavailable("file commit", user, e)
    return {"workspace_ref": ref, "project_ref": f"{ref}/{repo}", "branch": body.branch,
            "commit_sha": commit_sha, "files": files}
