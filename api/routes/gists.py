"""Gists module API routes."""

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from api.middleware.auth import get_current_user
from config.settings import get_app_db_uri
from core.gists_repository import GistsRepository
from models.auth import CurrentUser
from models.gists import (
    Gist,
    GistCreate,
    GistListFilters,
    GistListResponse,
    GistUpdate,
    GistVersion,
    GistVisibility,
    TagSuggestion,
)

router = APIRouter(prefix="/gists", tags=["Gists"])

# Repository instance (initialized on first use)
_repository: Optional[GistsRepository] = None


def get_repository() -> GistsRepository:
    """Get or create the Gists repository instance."""
    global _repository
    if _repository is None:
        connection_string = get_app_db_uri()
        if not connection_string:
            raise HTTPException(
                status_code=500,
                detail="Application database not configured",
            )
        _repository = GistsRepository(connection_string)
    return _repository


def get_config_repository():
    """Get the config repository for feature flag checks."""
    from core.config_repository import ConfigRepository

    connection_string = get_app_db_uri()
    if not connection_string:
        raise HTTPException(
            status_code=500,
            detail="Application database not configured",
        )
    return ConfigRepository(connection_string)


def require_gists_enabled():
    """Dependency to check if gists feature is enabled."""
    config_repo = get_config_repository()
    flag = config_repo.get_flag("gists_enabled")
    if not flag or not flag.enabled:
        raise HTTPException(
            status_code=404,
            detail="Gists feature is not enabled",
        )


def get_gist_user_id(user: CurrentUser) -> UUID:
    """Get the correct user ID for gists operations.

    The gists table references auth.users(id) which uses Supabase auth IDs.
    For authenticated users, use supabase_id. For anonymous users (when auth
    is disabled), use the user.id which should be pre-created in auth.users.
    """
    if user.supabase_id:
        return user.supabase_id
    return user.id


# ============================================================================
# Tag Endpoints (must be before /{gist_id} routes to avoid path conflicts)
# ============================================================================


@router.get("/tags/suggestions", response_model=list[TagSuggestion])
def get_tag_suggestions(
    prefix: str = Query("", description="Tag prefix to search for"),
    limit: int = Query(10, ge=1, le=50, description="Maximum suggestions"),
    _: None = Depends(require_gists_enabled),
):
    """Get tag suggestions based on prefix."""
    repo = get_repository()
    return repo.get_tag_suggestions(prefix, limit)


@router.get("/tags/popular", response_model=list[TagSuggestion])
def get_popular_tags(
    limit: int = Query(20, ge=1, le=50, description="Maximum tags to return"),
    _: None = Depends(require_gists_enabled),
):
    """Get most popular tags."""
    repo = get_repository()
    return repo.get_popular_tags(limit)


# ============================================================================
# Health Check (must be before /{gist_id} routes to avoid path conflicts)
# ============================================================================


@router.get("/health")
def gists_health():
    """Check Gists module health."""
    repo = get_repository()
    db_ok = repo.health_check()

    # Check feature flag
    config_repo = get_config_repository()
    flag = config_repo.get_flag("gists_enabled")
    feature_enabled = flag.enabled if flag else False

    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
        "feature_enabled": feature_enabled,
    }


# ============================================================================
# Gist CRUD Endpoints
# ============================================================================


@router.get("", response_model=GistListResponse)
def list_gists(
    scope: str = Query("my", description="Scope: my, starred, group, public"),
    tags: Optional[str] = Query(None, description="Comma-separated tag names"),
    language: Optional[str] = Query(None, description="Filter by primary language"),
    search: Optional[str] = Query(None, description="Search in title, description, content"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(20, ge=1, le=100, description="Results per page"),
    sort_by: str = Query("updated", description="Sort by: updated, created, title, stars"),
    sort_order: str = Query("desc", description="Sort order: asc, desc"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_gists_enabled),
):
    """List gists with filters."""
    from models.gists import GistLanguage

    repo = get_repository()

    filters = GistListFilters(
        scope=scope,
        tags=tags.split(",") if tags else None,
        language=GistLanguage(language) if language else None,
        search=search,
        page=page,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
    )

    return repo.list_gists(filters, get_gist_user_id(user))


@router.post("", response_model=Gist, status_code=201)
def create_gist(
    gist: GistCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_gists_enabled),
):
    """Create a new gist."""
    repo = get_repository()

    # Validate group visibility
    if gist.visibility == GistVisibility.GROUP:
        if not gist.group_ids or len(gist.group_ids) == 0:
            raise HTTPException(
                status_code=400,
                detail="At least one group_id required when visibility is 'group'",
            )

    return repo.create_gist(gist, get_gist_user_id(user))


@router.get("/{gist_id}", response_model=Gist)
def get_gist(
    gist_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_gists_enabled),
):
    """Get a gist by ID."""
    repo = get_repository()
    gist = repo.get_gist(gist_id, get_gist_user_id(user), increment_view=True)

    if not gist:
        raise HTTPException(status_code=404, detail=f"Gist not found: {gist_id}")

    return gist


@router.put("/{gist_id}", response_model=Gist)
def update_gist(
    gist_id: UUID,
    update: GistUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_gists_enabled),
):
    """Update a gist (owner only)."""
    repo = get_repository()

    # Validate group visibility
    if update.visibility == GistVisibility.GROUP:
        if not update.group_ids or len(update.group_ids) == 0:
            raise HTTPException(
                status_code=400,
                detail="At least one group_id required when visibility is 'group'",
            )

    gist = repo.update_gist(gist_id, update, get_gist_user_id(user))
    if not gist:
        raise HTTPException(
            status_code=404,
            detail=f"Gist not found or you don't have permission: {gist_id}",
        )

    return gist


@router.delete("/{gist_id}")
def delete_gist(
    gist_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_gists_enabled),
):
    """Delete a gist (owner only)."""
    repo = get_repository()

    if not repo.delete_gist(gist_id, get_gist_user_id(user)):
        raise HTTPException(
            status_code=404,
            detail=f"Gist not found or you don't have permission: {gist_id}",
        )

    return {"success": True, "message": f"Gist {gist_id} deleted"}


# ============================================================================
# Star Endpoints
# ============================================================================


@router.post("/{gist_id}/star")
def star_gist(
    gist_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_gists_enabled),
):
    """Star a gist."""
    repo = get_repository()

    # Verify gist exists and user can view it
    gist = repo.get_gist(gist_id, get_gist_user_id(user))
    if not gist:
        raise HTTPException(status_code=404, detail=f"Gist not found: {gist_id}")

    repo.star_gist(gist_id, get_gist_user_id(user))
    return {"success": True, "message": f"Starred gist {gist_id}"}


@router.delete("/{gist_id}/star")
def unstar_gist(
    gist_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_gists_enabled),
):
    """Unstar a gist."""
    repo = get_repository()

    if not repo.unstar_gist(gist_id, get_gist_user_id(user)):
        raise HTTPException(
            status_code=404,
            detail=f"Gist not starred or not found: {gist_id}",
        )

    return {"success": True, "message": f"Unstarred gist {gist_id}"}


# ============================================================================
# Version History Endpoints
# ============================================================================


@router.get("/{gist_id}/versions", response_model=list[GistVersion])
def get_gist_versions(
    gist_id: UUID,
    limit: int = Query(50, ge=1, le=100, description="Maximum versions to return"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_gists_enabled),
):
    """Get version history for a gist."""
    repo = get_repository()

    # Verify gist exists and user can view it
    gist = repo.get_gist(gist_id, get_gist_user_id(user))
    if not gist:
        raise HTTPException(status_code=404, detail=f"Gist not found: {gist_id}")

    return repo.get_versions(gist_id, limit)


@router.post("/{gist_id}/versions/{version}/restore", response_model=Gist)
def restore_gist_version(
    gist_id: UUID,
    version: int,
    reason: Optional[str] = Query(None, description="Reason for restore"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_gists_enabled),
):
    """Restore a gist to a specific version (owner only)."""
    repo = get_repository()

    gist = repo.restore_version(gist_id, version, get_gist_user_id(user), reason)
    if not gist:
        raise HTTPException(
            status_code=404,
            detail=f"Gist {gist_id} or version {version} not found, or you don't have permission",
        )

    return gist
