"""Pydantic models for Dashboard Collections module."""

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from models.analytics import DashboardAccessLevel


# ============================================================================
# Collection Models
# ============================================================================


class CollectionCreate(BaseModel):
    """Request model for creating a collection."""

    name: str = Field(..., min_length=1, max_length=255, description="Collection name")
    description: Optional[str] = Field(default=None, description="Collection description")
    icon: str = Field(default="folder", description="Lucide icon name")
    parent_id: Optional[UUID] = Field(default=None, description="Parent collection ID for nesting")
    is_public: bool = Field(default=False, description="Whether collection is publicly visible")
    position: int = Field(default=0, ge=0, description="Sort order within parent")


class CollectionUpdate(BaseModel):
    """Request model for updating a collection."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=255, description="Collection name")
    description: Optional[str] = Field(default=None, description="Collection description")
    icon: Optional[str] = Field(default=None, description="Lucide icon name")
    parent_id: Optional[UUID] = Field(default=None, description="Parent collection ID for nesting")
    is_public: Optional[bool] = Field(default=None, description="Whether collection is publicly visible")
    position: Optional[int] = Field(default=None, ge=0, description="Sort order within parent")


class Collection(BaseModel):
    """Response model for a collection."""

    id: UUID
    name: str
    description: Optional[str] = None
    icon: str = "folder"
    parent_id: Optional[UUID] = None
    owner_id: Optional[UUID] = None
    is_public: bool = False
    position: int = 0
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class CollectionSummary(BaseModel):
    """Summary model for collection list views."""

    id: UUID
    name: str
    description: Optional[str] = None
    icon: str = "folder"
    parent_id: Optional[UUID] = None
    is_public: bool = False
    dashboard_count: int = Field(default=0, description="Number of dashboards in collection")
    child_count: int = Field(default=0, description="Number of child collections")
    position: int = 0

    class Config:
        from_attributes = True


class CollectionWithDashboards(Collection):
    """Collection with its dashboards included."""

    dashboards: list[dict[str, Any]] = Field(default_factory=list, description="Dashboard summaries")
    children: list["CollectionWithDashboards"] = Field(default_factory=list, description="Child collections")


# ============================================================================
# Collection Item Models
# ============================================================================


class CollectionItemAdd(BaseModel):
    """Request model for adding a dashboard to a collection."""

    dashboard_id: UUID = Field(..., description="Dashboard to add")
    position: Optional[int] = Field(default=None, ge=0, description="Position within collection")


class CollectionItem(BaseModel):
    """Response model for a collection item."""

    collection_id: UUID
    dashboard_id: UUID
    position: int = 0
    added_at: datetime
    added_by: Optional[UUID] = None
    dashboard_name: Optional[str] = None
    dashboard_description: Optional[str] = None

    class Config:
        from_attributes = True


# ============================================================================
# Collection Permission Models
# ============================================================================


class CollectionPermission(BaseModel):
    """Collection group access permission."""

    collection_id: UUID
    group_id: UUID
    group_name: Optional[str] = None
    access_level: DashboardAccessLevel
    granted_by: Optional[UUID] = None
    granted_at: datetime

    class Config:
        from_attributes = True


class CollectionPermissionsResponse(BaseModel):
    """Response with collection permissions."""

    collection_id: UUID
    is_public: bool
    owner_id: Optional[UUID] = None
    permissions: list[CollectionPermission]


class CollectionPermissionUpdate(BaseModel):
    """Request to update collection permissions."""

    is_public: Optional[bool] = Field(default=None, description="Make collection public")
    permissions: list[dict[str, Any]] = Field(
        default_factory=list,
        description="List of {group_id, access_level} objects"
    )


# ============================================================================
# Tree Response Models
# ============================================================================


class CollectionTreeNode(BaseModel):
    """Node in collection tree structure."""

    id: UUID
    name: str
    description: Optional[str] = None
    icon: str = "folder"
    is_public: bool = False
    dashboard_count: int = 0
    children: list["CollectionTreeNode"] = Field(default_factory=list)
    dashboards: list[dict[str, Any]] = Field(default_factory=list)


class CollectionTreeResponse(BaseModel):
    """Response model for collection tree."""

    collections: list[CollectionTreeNode] = Field(default_factory=list, description="Root-level collections")
    uncategorized_dashboards: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Dashboards not in any collection"
    )


# ============================================================================
# Move Request Models
# ============================================================================


class MoveDashboardRequest(BaseModel):
    """Request to move a dashboard to a different collection."""

    dashboard_id: UUID = Field(..., description="Dashboard to move")
    target_collection_id: Optional[UUID] = Field(
        default=None,
        description="Target collection (null to remove from collection)"
    )
    position: Optional[int] = Field(default=None, ge=0, description="Position in target collection")


class MoveCollectionRequest(BaseModel):
    """Request to move a collection to a different parent."""

    target_parent_id: Optional[UUID] = Field(
        default=None,
        description="Target parent collection (null to make root-level)"
    )
    position: Optional[int] = Field(default=None, ge=0, description="Position within parent")


# Allow forward references
CollectionWithDashboards.model_rebuild()
CollectionTreeNode.model_rebuild()
