"""Workspace & Project settings: member/role and collaborator management.

Workspace (= Forgejo org): membership by team — Owners (owner) / members
(write). Project (= repo): per-repo collaborators with read/write/admin.
The user picker resolves Catalyst users (identity source); adding a member
provisions their shadow forge user on first grant (sync.ensure_user).
"""

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..auth import CatalystUser, forgejo_username_for, require_git_user, require_user

router = APIRouter()


# ── user picker ─────────────────────────────────────────────────────────

@router.get("/users")
async def list_catalyst_users(request: Request, user: CatalystUser = Depends(require_user)):
    """Catalyst users for the member picker (email + derived forge username)."""
    users = await request.app.state.identity.list_users()
    return [
        {"email": u.email, "display_name": u.display_name,
         "forge_username": forgejo_username_for(u.email), "active": u.is_active}
        for u in users if u.is_active
    ]


# ── workspace (org) membership ──────────────────────────────────────────

async def _team_id(request: Request, org: str, name: str) -> int | None:
    for t in await request.app.state.forgejo.org_teams(org):
        if t.get("name") == name:
            return t.get("id")
    return None


# As services/compute/workspace_membership.py, in either case: anything else
# would change the path of the admin-token request it is put into.
_FORGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
_NO_WORKSPACE = "workspace not found"


async def _active_person(request: Request, email: str):
    """A deactivated person's git account must not be switched on again."""
    record = await request.app.state.identity.get_user_by_email(email)
    if record is None or not record.is_active:
        raise HTTPException(status_code=404, detail="no such Catalyst user")
    return record


def _check_username(username: str) -> None:
    """It becomes part of a forge path; ``..`` would name something else."""
    if not _FORGE_NAME.fullmatch(username):
        raise HTTPException(status_code=404, detail="no such member")


async def require_may_see(request: Request, org: str, user: CatalystUser) -> None:
    """Members and super-admins only (CAT-418). Everybody else gets the answer
    for a Workspace that does not exist."""
    missing = HTTPException(status_code=404, detail=_NO_WORKSPACE)
    if not _FORGE_NAME.fullmatch(org):
        raise missing
    fj = request.app.state.forgejo
    if (await fj.is_org_member(org, user.forgejo_username)
            and await fj.is_account_of(user.forgejo_username, user.email)):
        return
    record = await request.app.state.identity.get_user_by_email(user.email)
    if (record is None or not (record.is_active and record.is_super_admin)
            or not await fj.org_exists(org)):
        raise missing


@router.get("/workspaces/{org}/members")
async def list_members(org: str, request: Request, user: CatalystUser = Depends(require_user)):
    await require_may_see(request, org, user)
    fj = request.app.state.forgejo
    owners_id = await _team_id(request, org, "Owners")
    owner_logins = {m.get("login") for m in (await fj.team_members(owners_id) if owners_id else [])}
    members = await fj.org_members(org)
    return [
        {"username": m.get("login"), "full_name": m.get("full_name"),
         "role": "Owner" if m.get("login") in owner_logins else "Member"}
        for m in members
    ]


class MemberAdd(BaseModel):
    email: str = Field(..., min_length=3)
    role: str = Field(default="Member", pattern="^(Owner|Member)$")


@router.put("/workspaces/{org}/members", status_code=201)
async def add_member(org: str, payload: MemberAdd, request: Request,
                     user: CatalystUser = Depends(require_user)):
    fj = request.app.state.forgejo
    # caller must be an Owner of the org
    if not await _is_owner(request, org, user):
        raise HTTPException(status_code=403, detail="only workspace Owners can add members")
    record = await _active_person(request, payload.email)
    name = "Owners" if payload.role == "Owner" else "members"
    team = await _team_id(request, org, name)
    if team is None and name == "members":
        # An organization that was not made through Foundry has none (CAT-418).
        await request.app.state.sync.create_members_team(org, user.forgejo_username)
        team = await _team_id(request, org, name)
    if team is None:
        raise HTTPException(status_code=502, detail=(
            f"the {name} team of this workspace could not be read or created"))
    username = await request.app.state.sync.ensure_user(record.email, record.display_name, True)
    demoted_from = (await _owners_team_to_leave(request, org, username)
                    if payload.role == "Member" else None)
    resp = await fj.add_team_member(team, username)
    if resp.status_code not in (204, 200):
        raise HTTPException(status_code=502, detail=f"add member failed ({resp.status_code})")
    if demoted_from is not None:
        await _leave_team(request, demoted_from, username)
    return {"username": username, "role": payload.role}


async def _owners_team_to_leave(request: Request, org: str, username: str) -> int | None:
    """The Owners team when this person is in it. The last Owner has to stay."""
    fj = request.app.state.forgejo
    owners_id = await _team_id(request, org, "Owners")
    if owners_id is None or not await fj.is_team_member(owners_id, username):
        return None
    if len(await fj.team_members(owners_id)) < 2:
        raise HTTPException(status_code=409, detail=(
            "this is the last Owner of the workspace; make somebody else an Owner first"))
    return owners_id


async def _leave_team(request: Request, team_id: int, username: str) -> None:
    resp = await request.app.state.forgejo.remove_team_member(team_id, username)
    if resp.status_code not in (204, 404):
        raise HTTPException(status_code=502, detail=f"remove member failed ({resp.status_code})")


@router.delete("/workspaces/{org}", status_code=204)
async def delete_workspace(org: str, request: Request, cascade: bool = False,
                           user: CatalystUser = Depends(require_user)):
    """Delete a Workspace (org). Blocked if it still has projects unless
    cascade=true (then repos + their instances are torn down first)."""
    if not await _is_owner(request, org, user):
        raise HTTPException(status_code=403, detail="only workspace Owners can delete it")
    fj = request.app.state.forgejo
    repos = await fj.list_org_repos(org, user.forgejo_username)
    if repos and not cascade:
        raise HTTPException(status_code=409,
                            detail=f"workspace has {len(repos)} project(s); confirm to delete all")
    for r in repos:
        # tear down Runtimes for each repo, then delete it
        from .instances import _compute, _project_tag
        listed = await _compute(request, "GET", "/runtimes")
        if listed.status_code == 200:
            tag = _project_tag(org, r["name"])
            for rt in listed.json():
                if str(rt.get("name", "")).startswith(tag):
                    await _compute(request, "DELETE", f"/runtimes/{rt['id']}")
        await fj.delete_repo(org, r["name"], user.forgejo_username)
    resp = await fj.delete_org(org, user.forgejo_username)
    if resp.status_code not in (204, 404):
        raise HTTPException(status_code=502, detail=f"delete failed ({resp.status_code})")


@router.delete("/workspaces/{org}/members/{username}", status_code=204)
async def remove_member(org: str, username: str, request: Request,
                        user: CatalystUser = Depends(require_user)):
    if not await _is_owner(request, org, user):
        raise HTTPException(status_code=403, detail="only workspace Owners can remove members")
    _check_username(username)
    for tid in (await _owners_team_to_leave(request, org, username),
                await _team_id(request, org, "members")):
        if tid is not None:
            await _leave_team(request, tid, username)


async def _is_owner(request: Request, org: str, user: CatalystUser) -> bool:
    """An Owner by the caller's own git account. Two people can derive the same
    username, and the look-alike must not manage somebody else's Workspace."""
    fj, username = request.app.state.forgejo, user.forgejo_username
    if not _FORGE_NAME.fullmatch(org):
        return False
    owners_id = await _team_id(request, org, "Owners")
    if owners_id is None:
        return False
    return (any(m.get("login") == username for m in await fj.team_members(owners_id))
            and await fj.is_account_of(username, user.email))


# ── project (repo) collaborators ────────────────────────────────────────

@router.get("/projects/{owner}/{repo}/collaborators")
async def list_collaborators(owner: str, repo: str, request: Request,
                             user: CatalystUser = Depends(require_git_user)):
    cols = await request.app.state.forgejo.list_collaborators(owner, repo, user.forgejo_username)

    def perm(c: dict) -> str:
        # Forgejo returns a permissions object {admin, push, pull}.
        p = c.get("permissions") or {}
        if p.get("admin"):
            return "admin"
        if p.get("push"):
            return "write"
        if p.get("pull"):
            return "read"
        return c.get("permission") or "read"

    return [
        {"username": c.get("login"), "full_name": c.get("full_name"), "permission": perm(c)}
        for c in cols
    ]


class CollaboratorAdd(BaseModel):
    email: str = Field(..., min_length=3)
    permission: str = Field(default="write", pattern="^(read|write|admin)$")


@router.put("/projects/{owner}/{repo}/collaborators", status_code=201)
async def add_collaborator(owner: str, repo: str, payload: CollaboratorAdd, request: Request,
                           user: CatalystUser = Depends(require_git_user)):
    # The caller's right first: a refused request must not create an account.
    if not await request.app.state.forgejo.is_repo_admin(owner, repo, user.forgejo_username):
        raise HTTPException(status_code=403, detail="you lack admin on this project")
    record = await _active_person(request, payload.email)
    username = await request.app.state.sync.ensure_user(record.email, record.display_name, True)
    resp = await request.app.state.forgejo.add_collaborator(
        owner, repo, username, payload.permission, user.forgejo_username)
    if resp.status_code == 403:
        raise HTTPException(status_code=403, detail="you lack admin on this project")
    if resp.status_code not in (204, 201, 200):
        raise HTTPException(status_code=502, detail=f"add collaborator failed ({resp.status_code})")
    return {"username": username, "permission": payload.permission}


@router.delete("/projects/{owner}/{repo}/collaborators/{username}", status_code=204)
async def remove_collaborator(owner: str, repo: str, username: str, request: Request,
                              user: CatalystUser = Depends(require_git_user)):
    _check_username(username)
    resp = await request.app.state.forgejo.remove_collaborator(
        owner, repo, username, user.forgejo_username)
    if resp.status_code == 403:
        raise HTTPException(status_code=403, detail="you lack admin on this project")
