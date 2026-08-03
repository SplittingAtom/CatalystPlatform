"""Admin Git overview for the Foundry Settings "Git" section.

Aggregates the Forgejo fleet with the admin token: every Workspace (org),
the Projects (repos) under each, last-activity timestamps, and repo disk
usage. Platform-admin only — unlike the compute proxies there is no
downstream service to enforce the role, so this router checks it against
the Catalyst api /auth/me (GBAC) itself.
"""

import asyncio
import logging
import os

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from ..auth import CatalystUser, require_user

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/git")

CATALYST_API_URL = os.getenv("CATALYST_API_URL", "http://api:8000").rstrip("/")

# How many orgs to hit Forgejo for concurrently while building the overview.
_ORG_FANOUT = 5


async def require_admin(request: Request,
                        user: CatalystUser = Depends(require_user)) -> CatalystUser:
    """Platform super-admins only, resolved via the Catalyst api (GBAC)."""
    token = request.headers.get("Authorization", "")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"{CATALYST_API_URL}/auth/me",
                                    headers={"Authorization": token})
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="admin check unavailable")
    is_admin = False
    if resp.status_code == 200:
        data = resp.json()
        role_raw = data.get("role")
        role = str((role_raw.get("name") if isinstance(role_raw, dict)
                    else role_raw) or "user")
        is_admin = bool(data.get("is_super_admin")) or role in ("admin", "super_admin")
    if not is_admin:
        raise HTTPException(status_code=403, detail="platform admin required")
    return user


def _repo_row(repo: dict) -> dict:
    return {
        "name": repo.get("name"),
        "full_name": repo.get("full_name"),
        "private": bool(repo.get("private")),
        "empty": bool(repo.get("empty")),
        "default_branch": repo.get("default_branch"),
        # Forgejo reports repo disk usage in KiB.
        "size_kb": int(repo.get("size") or 0),
        # Last time the repo content changed (push / web edit).
        "updated_at": repo.get("updated_at"),
        "created_at": repo.get("created_at"),
        "html_url": repo.get("html_url"),
    }


@router.get("/overview")
async def git_overview(request: Request,
                       user: CatalystUser = Depends(require_admin)):
    """The whole forge: server info plus every Workspace with its Projects,
    each carrying last-activity and disk usage."""
    forgejo = request.app.state.forgejo
    settings = request.app.state.settings

    version = await forgejo.version()
    orgs = await forgejo.list_all_orgs()

    sem = asyncio.Semaphore(_ORG_FANOUT)

    async def one_org(org: dict) -> dict:
        name = org.get("name") or org.get("username") or ""
        async with sem:
            try:
                repos = await forgejo.list_all_org_repos(name)
            except HTTPException as e:
                logger.warning("git overview: repo list failed for org %s: %s",
                               name, e.detail)
                repos = []
        rows = [_repo_row(r) for r in repos]
        return {
            "name": name,
            "description": org.get("description") or "",
            "repo_count": len(rows),
            "total_size_kb": sum(r["size_kb"] for r in rows),
            "projects": sorted(rows, key=lambda r: r["name"] or ""),
        }

    workspaces = await asyncio.gather(*(one_org(o) for o in orgs))
    workspaces = sorted(workspaces, key=lambda w: w["name"].lower())
    return {
        "forgejo": {
            "url": settings.forgejo_url,
            "version": version,
            "org_count": len(workspaces),
            "repo_count": sum(w["repo_count"] for w in workspaces),
            "total_size_kb": sum(w["total_size_kb"] for w in workspaces),
        },
        "workspaces": workspaces,
    }
