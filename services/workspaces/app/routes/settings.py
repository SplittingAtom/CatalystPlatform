"""Workspace & Project settings: member/role and collaborator management.

Workspace (= Forgejo org): membership by team — Owners (owner) / members
(write). Project (= repo): per-repo collaborators with read/write/admin.
The user picker resolves Catalyst users (identity source); adding a member
provisions their shadow forge user on first grant (sync.ensure_user).
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..auth import CatalystUser, forgejo_username_for, require_user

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


@router.get("/workspaces/{org}/members")
async def list_members(org: str, request: Request, user: CatalystUser = Depends(require_user)):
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
    if not await _is_owner(request, org, user.forgejo_username):
        raise HTTPException(status_code=403, detail="only workspace Owners can add members")
    record = await request.app.state.identity.get_user_by_email(payload.email)
    if record is None:
        raise HTTPException(status_code=404, detail="no such Catalyst user")
    username = await request.app.state.sync.ensure_user(record.email, record.display_name, True)
    team = await _team_id(request, org, "Owners" if payload.role == "Owner" else "members")
    if team is None:
        raise HTTPException(status_code=500, detail="workspace team not found")
    resp = await fj.add_team_member(team, username)
    if resp.status_code not in (204, 200):
        raise HTTPException(status_code=502, detail=f"add member failed ({resp.status_code})")
    return {"username": username, "role": payload.role}


@router.delete("/workspaces/{org}", status_code=204)
async def delete_workspace(org: str, request: Request, cascade: bool = False,
                           user: CatalystUser = Depends(require_user)):
    """Delete a Workspace (org). Blocked if it still has projects unless
    cascade=true (then repos + their instances are torn down first)."""
    if not await _is_owner(request, org, user.forgejo_username):
        raise HTTPException(status_code=403, detail="only workspace Owners can delete it")
    fj = request.app.state.forgejo
    repos = await fj.list_org_repos(org, user.forgejo_username)
    if repos and not cascade:
        raise HTTPException(status_code=409,
                            detail=f"workspace has {len(repos)} project(s); confirm to delete all")
    for r in repos:
        # tear down instances for each repo, then delete it
        from .instances import _compute, _project_tag
        listed = await _compute(request, "GET", "/instances")
        if listed.status_code == 200:
            tag = _project_tag(org, r["name"])
            for inst in listed.json():
                if str(inst.get("name", "")).startswith(tag):
                    await _compute(request, "DELETE", f"/workspaces/{inst['id']}")
        await fj.delete_repo(org, r["name"], user.forgejo_username)
    resp = await fj.delete_org(org, user.forgejo_username)
    if resp.status_code not in (204, 404):
        raise HTTPException(status_code=502, detail=f"delete failed ({resp.status_code})")


@router.delete("/workspaces/{org}/members/{username}", status_code=204)
async def remove_member(org: str, username: str, request: Request,
                        user: CatalystUser = Depends(require_user)):
    if not await _is_owner(request, org, user.forgejo_username):
        raise HTTPException(status_code=403, detail="only workspace Owners can remove members")
    fj = request.app.state.forgejo
    for name in ("Owners", "members"):
        tid = await _team_id(request, org, name)
        if tid:
            await fj.remove_team_member(tid, username)


async def _is_owner(request: Request, org: str, username: str) -> bool:
    owners_id = await _team_id(request, org, "Owners")
    if owners_id is None:
        return False
    return any(m.get("login") == username
               for m in await request.app.state.forgejo.team_members(owners_id))


# ── project (repo) collaborators ────────────────────────────────────────

@router.get("/projects/{owner}/{repo}/collaborators")
async def list_collaborators(owner: str, repo: str, request: Request,
                             user: CatalystUser = Depends(require_user)):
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
                           user: CatalystUser = Depends(require_user)):
    record = await request.app.state.identity.get_user_by_email(payload.email)
    if record is None:
        raise HTTPException(status_code=404, detail="no such Catalyst user")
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
                              user: CatalystUser = Depends(require_user)):
    resp = await request.app.state.forgejo.remove_collaborator(
        owner, repo, username, user.forgejo_username)
    if resp.status_code == 403:
        raise HTTPException(status_code=403, detail="you lack admin on this project")
