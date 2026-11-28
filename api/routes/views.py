"""Views module API routes.

Apache Iceberg Views provide a way to save and share SQL queries as named,
reusable objects within the catalog hierarchy.
"""

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.lake_read_gate import require_lake_read
from api.middleware.auth import get_current_user
from api.query_errors import query_http_error
from config.settings import get_app_db_uri, get_catalog_db_uri
from core.sql_guard import ForbiddenStatement
from core.view_access import ViewNameConflict
from core.views_repository import ViewsRepository
from models.auth import CurrentUser
from models.views import (
    View,
    ViewCreate,
    ViewListFilters,
    ViewListResponse,
    ViewSummary,
    ViewUpdate,
    ViewVersionHistory,
    ViewVisibility,
    ViewField,
    TagSuggestion,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/views", tags=["Views"])

# Repository instance (initialized on first use)
_repository: Optional[ViewsRepository] = None


def get_repository() -> ViewsRepository:
    """Get or create the Views repository instance.

    Note: Views are stored in the Iceberg Catalog DB (port 5432),
    not the Supabase App DB (port 5433).
    """
    global _repository
    if _repository is None:
        connection_string = get_catalog_db_uri()
        if not connection_string:
            raise HTTPException(
                status_code=500,
                detail="Catalog database not configured",
            )
        _repository = ViewsRepository(connection_string)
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


def require_views_enabled():
    """Dependency to check if views feature is enabled."""
    config_repo = get_config_repository()
    flag = config_repo.get_flag("views_enabled")
    if not flag or not flag.enabled:
        raise HTTPException(
            status_code=404,
            detail="Views feature is not enabled",
        )


def get_view_user_id(user: CurrentUser) -> UUID:
    """Get the correct user ID for views operations.

    The views table references public.users(id).
    CurrentUser.id is always the public.users.id, regardless of
    whether auth is enabled or disabled.
    """
    return user.id


# ============================================================================
# Health Check (must be before /{view_id} routes to avoid path conflicts)
# ============================================================================


@router.get("/health")
def views_health():
    """Check Views module health."""
    repo = get_repository()
    db_ok = repo.health_check()

    # Check feature flag
    config_repo = get_config_repository()
    flag = config_repo.get_flag("views_enabled")
    feature_enabled = flag.enabled if flag else False

    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
        "feature_enabled": feature_enabled,
    }


# ============================================================================
# Tag Endpoints (must be before /{view_id} routes to avoid path conflicts)
# ============================================================================


@router.get("/tags/suggestions", response_model=list[TagSuggestion])
def get_tag_suggestions(
    prefix: str = Query("", description="Tag prefix to search for"),
    limit: int = Query(10, ge=1, le=50, description="Maximum suggestions"),
    _: None = Depends(require_views_enabled),
):
    """Get tag suggestions based on prefix."""
    repo = get_repository()
    return repo.get_tag_suggestions(prefix, limit)


@router.get("/tags/popular", response_model=list[TagSuggestion])
def get_popular_tags(
    limit: int = Query(20, ge=1, le=50, description="Maximum tags to return"),
    _: None = Depends(require_views_enabled),
):
    """Get most popular tags."""
    repo = get_repository()
    return repo.get_popular_tags(limit)


# ============================================================================
# Namespace Listing (must be before /{view_id} routes to avoid path conflicts)
# ============================================================================


@router.get("/catalog/{catalog}/{namespace}", response_model=list[ViewSummary])
def list_views_in_namespace(
    catalog: str,
    namespace: str,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_views_enabled),
):
    """List views in a specific namespace."""
    repo = get_repository()
    return repo.list_views_in_namespace(catalog, namespace, get_view_user_id(user))


# ============================================================================
# View CRUD Endpoints
# ============================================================================


@router.get("", response_model=ViewListResponse)
def list_views(
    scope: str = Query("all", description="Scope: all, my, starred, public"),
    catalog: Optional[str] = Query(None, description="Filter by catalog"),
    namespace: Optional[str] = Query(None, description="Filter by namespace"),
    visibility: Optional[str] = Query(None, description="Filter by visibility"),
    tags: Optional[str] = Query(None, description="Comma-separated tag names"),
    search: Optional[str] = Query(None, description="Search in name, description"),
    starred_only: bool = Query(False, description="Only show starred views"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(20, ge=1, le=1000, description="Results per page"),
    sort_by: str = Query("updated", description="Sort by: updated, created, name, stars, executions"),
    sort_order: str = Query("desc", description="Sort order: asc, desc"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_views_enabled),
):
    """List views with filters."""
    repo = get_repository()

    filters = ViewListFilters(
        scope=scope,
        catalog=catalog,
        namespace=namespace,
        visibility=ViewVisibility(visibility) if visibility else None,
        tags=tags.split(",") if tags else None,
        search=search,
        starred_only=starred_only,
        page=page,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
    )

    return repo.list_views(filters, get_view_user_id(user))


def _invalidate_view_metadata_cache() -> None:
    """Best-effort: drop the query hot path's cached view list so a create/update/
    delete is visible in this worker immediately (the short metadata-cache TTL
    bounds visibility across the other uvicorn workers). Never fail the request on
    cache housekeeping.
    """
    try:
        from core.query import invalidate_metadata_caches

        invalidate_metadata_caches()
    except Exception as cache_err:  # pragma: no cover - defensive only
        logger.debug(f"view metadata cache invalidation skipped: {cache_err}")


@router.post("", response_model=View, status_code=201)
def create_view(
    view: ViewCreate,
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_views_enabled),
):
    """Create a new view.

    Schema inference reads lake data, so it is gated like a query (CAT-253)
    and runs with the caller's Shield policies applied (H2).
    """
    from core.data_policies.principal import resolver_for_user

    require_lake_read(request)
    repo = get_repository()

    # Validate group visibility
    if view.visibility == ViewVisibility.GROUP:
        if not view.group_ids or len(view.group_ids) == 0:
            raise HTTPException(
                status_code=400,
                detail="At least one group_id required when visibility is 'group'",
            )

    try:
        created = repo.create_view(
            view, get_view_user_id(user), policy_resolver=resolver_for_user(user),
        )
        _invalidate_view_metadata_cache()
        return created
    except ViewNameConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ForbiddenStatement as e:
        raise query_http_error(e, "view create") from e
    except Exception as e:
        # Handle duplicate view name
        if "unique_view_identifier" in str(e).lower() or "duplicate" in str(e).lower():
            raise HTTPException(
                status_code=409,
                detail=f"View '{view.catalog}.{view.namespace}.{view.name}' already exists",
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{view_id}", response_model=View)
def get_view(
    view_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_views_enabled),
):
    """Get a view by ID."""
    repo = get_repository()
    view = repo.get_view(view_id, get_view_user_id(user))

    if not view:
        raise HTTPException(status_code=404, detail=f"View not found: {view_id}")

    return view


@router.put("/{view_id}", response_model=View)
def update_view(
    view_id: UUID,
    update: ViewUpdate,
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_views_enabled),
):
    """Update a view (owner only). Creates a new version if SQL changed.

    Changed SQL is re-inferred as the caller, behind the lake gate (H2).
    """
    from core.data_policies.principal import resolver_for_user

    repo = get_repository()
    if update.sql is not None:
        require_lake_read(request)

    # Validate group visibility
    if update.visibility == ViewVisibility.GROUP:
        if not update.group_ids or len(update.group_ids) == 0:
            raise HTTPException(
                status_code=400,
                detail="At least one group_id required when visibility is 'group'",
            )

    try:
        view = repo.update_view(
            view_id, update, get_view_user_id(user), policy_resolver=resolver_for_user(user),
        )
    except ForbiddenStatement as e:
        raise query_http_error(e, "view update") from e
    if not view:
        raise HTTPException(
            status_code=404,
            detail=f"View not found or you don't have permission: {view_id}",
        )

    # A redefined view (esp. changed SQL) must not keep resolving to its old
    # definition on the query hot path — drop the cached view list.
    _invalidate_view_metadata_cache()
    return view


@router.delete("/{view_id}")
def delete_view(
    view_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_views_enabled),
):
    """Delete a view (owner only)."""
    repo = get_repository()

    if not repo.delete_view(view_id, get_view_user_id(user)):
        raise HTTPException(
            status_code=404,
            detail=f"View not found or you don't have permission: {view_id}",
        )

    # A deleted view must stop resolving on the query hot path immediately.
    _invalidate_view_metadata_cache()
    return {"success": True, "message": f"View {view_id} deleted"}


# ============================================================================
# Version History Endpoints
# ============================================================================


@router.get("/{view_id}/versions", response_model=ViewVersionHistory)
def get_view_versions(
    view_id: UUID,
    limit: int = Query(50, ge=1, le=100, description="Maximum versions to return"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_views_enabled),
):
    """Get version history for a view."""
    repo = get_repository()

    # Verify view exists and user can view it
    view = repo.get_view(view_id, get_view_user_id(user))
    if not view:
        raise HTTPException(status_code=404, detail=f"View not found: {view_id}")

    return repo.get_version_history(view_id, limit)


@router.post("/{view_id}/restore/{version_id}", response_model=View)
def restore_view_version(
    view_id: UUID,
    version_id: int,
    reason: Optional[str] = Query(None, description="Reason for restore"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_views_enabled),
):
    """Restore a view to a specific version (owner only). Creates a new version."""
    repo = get_repository()

    view = repo.restore_version(view_id, version_id, get_view_user_id(user), reason)
    if not view:
        raise HTTPException(
            status_code=404,
            detail=f"View {view_id} or version {version_id} not found, or you don't have permission",
        )

    return view


# ============================================================================
# Schema and Data Endpoints
# ============================================================================


@router.get("/{view_id}/schema", response_model=list[ViewField])
def get_view_schema(
    view_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_views_enabled),
):
    """Get the current schema of a view."""
    repo = get_repository()

    # Verify view exists and user can view it
    view = repo.get_view(view_id, get_view_user_id(user))
    if not view:
        raise HTTPException(status_code=404, detail=f"View not found: {view_id}")

    return repo.get_view_schema(view_id, get_view_user_id(user))


@router.get("/{view_id}/data")
def get_view_data(
    view_id: UUID,
    request: Request,
    limit: int = Query(1000, ge=1, le=10000, description="Row limit for preview"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_views_enabled),
):
    """Execute view and return data preview.

    Same enforcement as /query/sql (H2): the CAT-253 lake-read gate, then the
    view SQL runs with the CALLER's Shield denials, row filters and masks
    applied at table registration. Errors use the query error envelope.
    """
    from core.data_policies.principal import resolver_for_user

    require_lake_read(request)
    repo = get_repository()

    try:
        return repo.execute_view(
            view_id, get_view_user_id(user), limit,
            policy_resolver=resolver_for_user(user),
        )
    except ValueError as e:
        if "not found or access denied" in str(e):
            raise HTTPException(status_code=404, detail=str(e))
        raise query_http_error(e, "view execution") from e
    except Exception as e:
        raise query_http_error(e, "view execution") from e


# ============================================================================
# Star Endpoints
# ============================================================================


@router.post("/{view_id}/star")
def star_view(
    view_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_views_enabled),
):
    """Star a view."""
    repo = get_repository()

    # Verify view exists and user can view it
    view = repo.get_view(view_id, get_view_user_id(user))
    if not view:
        raise HTTPException(status_code=404, detail=f"View not found: {view_id}")

    repo.star_view(view_id, get_view_user_id(user))
    return {"success": True, "message": f"Starred view {view_id}"}


@router.delete("/{view_id}/star")
def unstar_view(
    view_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_views_enabled),
):
    """Unstar a view."""
    repo = get_repository()

    if not repo.unstar_view(view_id, get_view_user_id(user)):
        raise HTTPException(
            status_code=404,
            detail=f"View not starred or not found: {view_id}",
        )

    return {"success": True, "message": f"Unstarred view {view_id}"}
