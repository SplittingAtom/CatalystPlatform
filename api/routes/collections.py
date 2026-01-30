"""Dashboard Collections API routes."""

from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Header, Query

from config.settings import get_app_db_uri
from core.collections_repository import CollectionsRepository
from models.analytics import DashboardAccessLevel
from models.collections import (
    Collection,
    CollectionCreate,
    CollectionItem,
    CollectionItemAdd,
    CollectionPermission,
    CollectionPermissionsResponse,
    CollectionPermissionUpdate,
    CollectionSummary,
    CollectionTreeResponse,
    CollectionUpdate,
    MoveCollectionRequest,
    MoveDashboardRequest,
)

router = APIRouter(prefix="/collections", tags=["Collections"])

# Repository instance (initialized on first use)
_repository: Optional[CollectionsRepository] = None


def get_repository() -> CollectionsRepository:
    """Get or create the collections repository instance."""
    global _repository
    if _repository is None:
        connection_string = get_app_db_uri()
        if not connection_string:
            raise HTTPException(
                status_code=500,
                detail="Application database not configured",
            )
        _repository = CollectionsRepository(connection_string)
    return _repository


def get_user_id_from_session(x_session_id: Optional[str] = None) -> Optional[UUID]:
    """Extract user ID from session header."""
    if x_session_id and x_session_id.startswith("anon:"):
        # For anonymous sessions, use the session ID as a pseudo-user ID
        # In production, this would be replaced with actual JWT parsing
        return None
    return None


# ============================================================================
# Health Check (MUST be before /{collection_id} routes)
# ============================================================================


@router.get("/health")
def collections_health():
    """Check collections module health."""
    repo = get_repository()
    db_ok = repo.health_check()

    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
    }


# ============================================================================
# Collection Tree and List (MUST be before /{collection_id} routes)
# ============================================================================


@router.get("/tree", response_model=CollectionTreeResponse)
def get_collection_tree(
    include_dashboards: bool = Query(True, description="Include dashboards in response"),
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Get hierarchical collection tree with dashboards."""
    repo = get_repository()
    owner_id = get_user_id_from_session(x_session_id)
    collections, uncategorized = repo.get_collection_tree(
        owner_id=owner_id,
        include_dashboards=include_dashboards,
    )
    return CollectionTreeResponse(
        collections=collections,
        uncategorized_dashboards=uncategorized,
    )


@router.post("/dashboards/move")
def move_dashboard(
    request: MoveDashboardRequest,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Move a dashboard from one collection to another."""
    repo = get_repository()
    moved_by = get_user_id_from_session(x_session_id)

    # Get current collections for the dashboard
    current_collections = repo.get_collections_for_dashboard(request.dashboard_id)

    # If there's exactly one current collection, use it as source
    source_collection_id = None
    if len(current_collections) == 1:
        source_collection_id = current_collections[0].id

    repo.move_dashboard(
        request.dashboard_id,
        source_collection_id,
        request.target_collection_id,
        request.position,
        moved_by,
    )

    return {"success": True, "message": "Dashboard moved successfully"}


# ============================================================================
# Collection CRUD Endpoints
# ============================================================================


@router.post("", response_model=Collection)
def create_collection(
    collection: CollectionCreate,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Create a new collection."""
    repo = get_repository()
    owner_id = get_user_id_from_session(x_session_id)
    return repo.create_collection(collection, owner_id)


@router.get("", response_model=list[CollectionSummary])
def list_collections(
    parent_id: Optional[UUID] = Query(None, description="Filter by parent collection"),
    limit: int = Query(100, ge=1, le=1000, description="Maximum results"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """List collections at the specified level."""
    repo = get_repository()
    owner_id = get_user_id_from_session(x_session_id)
    collections, _ = repo.list_collections(
        parent_id=parent_id,
        owner_id=owner_id,
        include_public=True,
        limit=limit,
        offset=offset,
    )
    return collections


@router.get("/{collection_id}", response_model=Collection)
def get_collection(collection_id: UUID):
    """Get a collection by ID."""
    repo = get_repository()
    collection = repo.get_collection(collection_id)
    if not collection:
        raise HTTPException(status_code=404, detail=f"Collection not found: {collection_id}")
    return collection


@router.put("/{collection_id}", response_model=Collection)
def update_collection(collection_id: UUID, update: CollectionUpdate):
    """Update a collection."""
    repo = get_repository()
    collection = repo.update_collection(collection_id, update)
    if not collection:
        raise HTTPException(status_code=404, detail=f"Collection not found: {collection_id}")
    return collection


@router.delete("/{collection_id}")
def delete_collection(collection_id: UUID):
    """Delete a collection (cascades to child collections and items)."""
    repo = get_repository()
    if not repo.delete_collection(collection_id):
        raise HTTPException(status_code=404, detail=f"Collection not found: {collection_id}")
    return {"success": True, "message": f"Collection {collection_id} deleted"}


@router.post("/{collection_id}/move", response_model=Collection)
def move_collection(
    collection_id: UUID,
    request: MoveCollectionRequest,
):
    """Move a collection to a different parent."""
    repo = get_repository()

    # Prevent circular reference
    if request.target_parent_id:
        ancestors = repo.get_collection_ancestors(request.target_parent_id)
        if any(str(a["id"]) == str(collection_id) for a in ancestors):
            raise HTTPException(
                status_code=400,
                detail="Cannot move collection to one of its descendants",
            )

    update = CollectionUpdate(
        parent_id=request.target_parent_id,
        position=request.position,
    )
    collection = repo.update_collection(collection_id, update)
    if not collection:
        raise HTTPException(status_code=404, detail=f"Collection not found: {collection_id}")
    return collection


@router.get("/{collection_id}/ancestors")
def get_collection_ancestors(collection_id: UUID):
    """Get all ancestor collections for breadcrumb navigation."""
    repo = get_repository()

    # Verify collection exists
    if not repo.get_collection(collection_id):
        raise HTTPException(status_code=404, detail=f"Collection not found: {collection_id}")

    ancestors = repo.get_collection_ancestors(collection_id)
    return {"ancestors": ancestors}


# ============================================================================
# Collection Item (Dashboard) Endpoints
# ============================================================================


@router.get("/{collection_id}/dashboards")
def get_collection_dashboards(collection_id: UUID):
    """Get all dashboards in a collection."""
    repo = get_repository()

    # Verify collection exists
    if not repo.get_collection(collection_id):
        raise HTTPException(status_code=404, detail=f"Collection not found: {collection_id}")

    dashboards = repo.get_dashboards_in_collection(collection_id)
    return {"dashboards": dashboards, "count": len(dashboards)}


@router.post("/{collection_id}/dashboards", response_model=CollectionItem)
def add_dashboard_to_collection(
    collection_id: UUID,
    request: CollectionItemAdd,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Add a dashboard to a collection."""
    repo = get_repository()

    # Verify collection exists
    if not repo.get_collection(collection_id):
        raise HTTPException(status_code=404, detail=f"Collection not found: {collection_id}")

    added_by = get_user_id_from_session(x_session_id)
    return repo.add_dashboard_to_collection(
        collection_id,
        request.dashboard_id,
        request.position,
        added_by,
    )


@router.delete("/{collection_id}/dashboards/{dashboard_id}")
def remove_dashboard_from_collection(
    collection_id: UUID,
    dashboard_id: UUID,
):
    """Remove a dashboard from a collection."""
    repo = get_repository()

    if not repo.remove_dashboard_from_collection(collection_id, dashboard_id):
        raise HTTPException(
            status_code=404,
            detail=f"Dashboard {dashboard_id} not found in collection {collection_id}",
        )

    return {"success": True, "message": f"Dashboard {dashboard_id} removed from collection"}


# ============================================================================
# Collection Permission Endpoints
# ============================================================================


@router.get("/{collection_id}/permissions", response_model=CollectionPermissionsResponse)
def get_collection_permissions(collection_id: UUID):
    """Get permissions for a collection."""
    repo = get_repository()
    collection = repo.get_collection(collection_id)

    if not collection:
        raise HTTPException(status_code=404, detail=f"Collection not found: {collection_id}")

    permissions = repo.get_collection_permissions(collection_id)
    return CollectionPermissionsResponse(
        collection_id=collection_id,
        is_public=collection.is_public,
        owner_id=collection.owner_id,
        permissions=permissions,
    )


@router.put("/{collection_id}/permissions", response_model=CollectionPermissionsResponse)
def update_collection_permissions(
    collection_id: UUID,
    update: CollectionPermissionUpdate,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Update permissions for a collection."""
    repo = get_repository()
    collection = repo.get_collection(collection_id)

    if not collection:
        raise HTTPException(status_code=404, detail=f"Collection not found: {collection_id}")

    granted_by = get_user_id_from_session(x_session_id)

    # Update is_public if specified
    if update.is_public is not None:
        repo.update_collection(collection_id, CollectionUpdate(is_public=update.is_public))

    # Update group permissions
    permissions = repo.set_collection_permissions(
        collection_id,
        update.permissions,
        granted_by,
    )

    # Get updated collection
    collection = repo.get_collection(collection_id)

    return CollectionPermissionsResponse(
        collection_id=collection_id,
        is_public=collection.is_public if collection else False,
        owner_id=collection.owner_id if collection else None,
        permissions=permissions,
    )
