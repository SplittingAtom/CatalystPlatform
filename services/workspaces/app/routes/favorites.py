"""BFF for per-user Foundry stars (spec e9523fa8 D15).

Proxies the compute favorites API and finishes hydrating the PROJECT cards:
compute knows the Workload counts, but repo access and the last commit live in
Forgejo, which only this service talks to.

A starred project the caller can no longer read is dropped here — silently, and
without echoing its name — while the underlying row survives, because access
can come back.
"""

import asyncio
import os

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from ..auth import CatalystUser, require_user
from ..http_client import get_client

router = APIRouter(prefix="/favorites")

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")


async def _compute(request: Request, method: str, path: str):
    token = request.headers.get("Authorization", "")
    try:
        return await get_client().request(method, f"{COMPUTE_SERVICE_URL}{path}",
                                          headers={"Authorization": token}, timeout=30)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="compute service unavailable")


async def _enrich_project(request: Request, card: dict, sudo: str) -> dict | None:
    """Attach the last commit, or return None when the repo is unreadable."""
    forgejo = request.app.state.forgejo
    try:
        commits = await forgejo.list_commits(card["workspace"], card["project"], sudo, limit=1)
    except Exception:
        return None
    if not isinstance(commits, list):
        # 403/404 from Forgejo: access is gone (or the repo is). Hide the card,
        # keep the row, and say nothing about what it pointed at.
        return None
    head = commits[0] if commits else None
    return {
        **card,
        "last_commit": (head or {}).get("commit", {}).get("message", "").split("\n")[0] or None,
        "last_commit_at": (head or {}).get("commit", {}).get("author", {}).get("date"),
    }


async def _has_own_account(request: Request, user: CatalystUser) -> bool:
    """Fail-safe: without an answer the cards are left out, not the whole page."""
    try:
        return await request.app.state.forgejo.is_account_of(user.forgejo_username, user.email)
    except Exception:
        return False


@router.get("")
async def list_favorites(request: Request, user: CatalystUser = Depends(require_user)):
    """One call renders the home page's Starred section."""
    resp = await _compute(request, "GET", "/favorites")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail="favorites unavailable")
    data = resp.json()
    projects = data.get("projects") or []
    if projects and not await _has_own_account(request, user):
        data["projects"] = []
    elif projects:
        enriched = await asyncio.gather(
            *(_enrich_project(request, p, user.forgejo_username) for p in projects))
        data["projects"] = [p for p in enriched if p is not None]
    return data


@router.put("/{entity_type}/{entity_id:path}", status_code=204)
async def add_favorite(entity_type: str, entity_id: str, request: Request,
                       user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "PUT", f"/favorites/{entity_type}/{entity_id}")
    if resp.status_code not in (200, 204):
        raise HTTPException(status_code=resp.status_code, detail=_detail(resp, "could not star"))


@router.delete("/{entity_type}/{entity_id:path}", status_code=204)
async def remove_favorite(entity_type: str, entity_id: str, request: Request,
                          user: CatalystUser = Depends(require_user)):
    resp = await _compute(request, "DELETE", f"/favorites/{entity_type}/{entity_id}")
    if resp.status_code not in (200, 204):
        raise HTTPException(status_code=resp.status_code, detail=_detail(resp, "could not unstar"))


async def purge_project_favorites(request: Request, owner: str, repo: str) -> None:
    """Drop every user's star for a deleted project. Fail-safe — the repo is
    already gone, and a leftover row would only be filtered at read time."""
    try:
        await _compute(request, "DELETE", f"/favorites/purge/project/{owner}/{repo}")
    except Exception:
        pass


def _detail(resp, fallback: str) -> str:
    try:
        return resp.json().get("detail", fallback)
    except Exception:
        return fallback
