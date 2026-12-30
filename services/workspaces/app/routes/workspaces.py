from fastapi import APIRouter, Depends, Request

from ..auth import CatalystUser, require_git_user
from .settings import require_may_see

router = APIRouter()


@router.get("/workspaces")
async def list_workspaces(request: Request, user: CatalystUser = Depends(require_git_user)):
    orgs = await request.app.state.forgejo.list_orgs(sudo=user.forgejo_username)
    return [{"name": org.get("name") or org.get("username")} for org in orgs]


@router.get("/workspaces/{org}/projects")
async def list_projects(org: str, request: Request, user: CatalystUser = Depends(require_git_user)):
    await require_may_see(request, org, user)
    repos = await request.app.state.forgejo.list_repos(org, sudo=user.forgejo_username)
    return [
        {"name": repo["name"], "full_name": repo.get("full_name"), "private": repo.get("private")}
        for repo in repos
    ]
