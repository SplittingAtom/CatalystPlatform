"""Per-user stars for Foundry Projects and Workloads (spec e9523fa8 D15).

```
GET    /favorites                 # HYDRATED + GBAC-filtered — one call powers the home page
PUT    /favorites/{type}/{id}
DELETE /favorites/{type}/{id}
```

Two rules the whole module is built around:

* **Private.** A star is visible only to the user who made it. Nothing here
  returns counts or another user's rows.
* **Access loss hides, never deletes.** Someone removed from a Workspace stops
  seeing the card — and the response never leaks the name of an entity they can
  no longer reach — but the row survives, because access can come back.

Workload cards are hydrated here. Project cards are hydrated as far as compute
can see (workspace, running counts); the BFF adds the last commit and drops
repos the caller can no longer read, since Forgejo access lives there.
"""

from __future__ import annotations

import logging
import re
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool

from api.middleware.auth import get_current_user
from api.routes.workspaces import get_repository, require_workspaces_enabled
from config.settings import get_app_db_uri
from core.favorites.repository import ENTITY_TYPES, FavoritesRepository
from models.auth import CurrentUser
from services.compute.workspace_membership import get_forgejo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/favorites", tags=["favorites"])

# Each part goes into the path of an admin-token request.
_FORGE_NAME = re.compile(r"[A-Za-z0-9._-]{1,100}")

_repo: FavoritesRepository | None = None


def get_favorites_repo() -> FavoritesRepository:
    global _repo
    if _repo is None:
        uri = get_app_db_uri()
        if not uri:
            raise HTTPException(status_code=500, detail="Application database not configured")
        _repo = FavoritesRepository(uri)
    return _repo


def _validate_type(entity_type: str) -> str:
    if entity_type not in ENTITY_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"entity_type must be one of {', '.join(ENTITY_TYPES)}")
    return entity_type


def purge_favorites(entity_type: str, entity_id: str) -> None:
    """Drop every star pointing at a deleted entity. Fail-safe: a favorites
    problem must never block the deletion that triggered it."""
    try:
        removed = get_favorites_repo().purge_entity(entity_type, entity_id)
        if removed:
            logger.info("purged %d favorite(s) for %s %s", removed, entity_type, entity_id)
    except Exception as e:
        logger.warning("favorites purge for %s %s failed: %s", entity_type, entity_id, e)


def _hydrate(user: CurrentUser) -> dict:
    """Blocking body of GET /favorites — one DB read for the stars, one for the
    caller's visible Workloads, then a join in memory."""
    favorites = get_favorites_repo().list_for_user(user.id)
    if not favorites:
        return {"workloads": [], "projects": []}

    repo = get_repository()
    visible = repo.list_workspaces_for_user(
        user.id, is_super_admin=getattr(user, "is_super_admin", False),
        include_terminated=False)
    by_id = {str(w.id): w for w in visible}

    workloads = []
    for fav in favorites:
        if fav["entity_type"] != "workload":
            continue
        w = by_id.get(fav["entity_id"])
        if w is None:
            # Deleted, terminated, or no longer visible. The row stays; the
            # card does not appear, and we leak nothing about it.
            continue
        workloads.append({
            "id": str(w.id),
            "name": w.name,
            "slug": w.slug,
            "status": w.status,
            "status_message": w.status_message,
            "type": getattr(w.type, "value", w.type),
            "container": w.runtime_name,
            "subdomain": w.subdomain,
            "access_tier": getattr(w.access_tier, "value", w.access_tier),
            "cpus": float(w.cpus),
            "memory_mb": int(w.memory_mb),
            "storage_gb": int(w.storage_gb),
            "created_at": w.created_at.isoformat() if w.created_at else None,
            "owner_name": w.owner_name,
            "mine": w.owner_id == user.id,
            "project_ref": getattr(w, "project_ref", None),
            "starred_at": fav["created_at"].isoformat() if fav["created_at"] else None,
        })

    # Running Workloads per project, for the project cards' counts.
    running_states = {"pending", "provisioning", "starting", "ready", "paused"}
    running_by_project: dict[str, int] = {}
    total_by_project: dict[str, int] = {}
    for w in visible:
        ref = getattr(w, "project_ref", None)
        if not ref:
            continue
        total_by_project[ref] = total_by_project.get(ref, 0) + 1
        if w.status in running_states:
            running_by_project[ref] = running_by_project.get(ref, 0) + 1

    projects = []
    for fav in favorites:
        if fav["entity_type"] != "project":
            continue
        ref = fav["entity_id"]
        workspace, _, project = ref.partition("/")
        if not workspace or not project:
            continue
        projects.append({
            "ref": ref,
            "workspace": workspace,
            "project": project,
            "workload_count": total_by_project.get(ref, 0),
            "running_count": running_by_project.get(ref, 0),
            "starred_at": fav["created_at"].isoformat() if fav["created_at"] else None,
        })

    return {"workloads": workloads, "projects": projects}


@router.get("")
async def list_favorites(user: CurrentUser = Depends(get_current_user),
                         _: None = Depends(require_workspaces_enabled)):
    """Hydrated cards, not bare ids — the home page renders in one request."""
    return await run_in_threadpool(_hydrate, user)


@router.put("/{entity_type}/{entity_id:path}", status_code=204)
async def add_favorite(entity_type: str, entity_id: str,
                       user: CurrentUser = Depends(get_current_user),
                       _: None = Depends(require_workspaces_enabled)):
    """Idempotent, scoped to the calling user.

    A workload id must resolve to something the caller can currently see;
    project refs are validated by shape only, because repo access lives in the
    BFF and an unreadable ref is filtered at read time anyway.
    """
    _validate_type(entity_type)
    if entity_type == "workload":
        try:
            UUID(entity_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="workload id must be a UUID")
        visible = await run_in_threadpool(
            lambda: get_repository().list_workspaces_for_user(
                user.id, is_super_admin=getattr(user, "is_super_admin", False),
                include_terminated=False))
        if entity_id not in {str(w.id) for w in visible}:
            raise HTTPException(status_code=404, detail="workload not found")
    elif "/" not in entity_id:
        raise HTTPException(status_code=400, detail="project ref must be '{workspace}/{project}'")

    await run_in_threadpool(get_favorites_repo().add, user.id, entity_type, entity_id)


@router.delete("/purge/{entity_type}/{entity_id:path}", status_code=204)
async def purge_entity_favorites(entity_type: str, entity_id: str,
                                 user: CurrentUser = Depends(get_current_user),
                                 _: None = Depends(require_workspaces_enabled)):
    """Drop EVERY user's star for one entity, after that entity is deleted.

    Only projects are accepted: Workload stars are purged inside
    ``provisioner.delete_workspace``, at the single choke point every deletion
    path already goes through. Refused while the project exists (CAT-422): only
    somebody who may delete it can make it go, and any signed-in person can
    call this.
    """
    if entity_type != "project":
        raise HTTPException(
            status_code=400,
            detail="only project favorites are purged this way; workload purge is automatic")
    names = entity_id.split("/")
    if len(names) != 2 or not all(_FORGE_NAME.fullmatch(n) and n.strip(".") for n in names):
        raise HTTPException(status_code=400, detail="project ref must be '{workspace}/{project}'")
    if not await get_forgejo().repo_is_gone(*names):
        raise HTTPException(status_code=403, detail="stars are cleared only once the project is deleted")
    await run_in_threadpool(purge_favorites, entity_type, entity_id)


@router.delete("/{entity_type}/{entity_id:path}", status_code=204)
async def remove_favorite(entity_type: str, entity_id: str,
                          user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    """Idempotent, scoped to the calling user."""
    _validate_type(entity_type)
    await run_in_threadpool(get_favorites_repo().remove, user.id, entity_type, entity_id)
