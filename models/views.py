"""Pydantic models for Views module.

Apache Iceberg Views provide a way to save and share SQL queries as named,
reusable objects within the catalog hierarchy.
"""

import re
from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


# ============================================================================
# Enums
# ============================================================================


class ViewVisibility(str, Enum):
    """View visibility levels."""

    PRIVATE = "private"
    GROUP = "group"
    PUBLIC = "public"


class ChangeType(str, Enum):
    """Types of changes for version history."""

    CREATE = "create"
    UPDATE = "update"
    RESTORE = "restore"


# ============================================================================
# Schema Models (Iceberg format)
# ============================================================================


class ViewField(BaseModel):
    """Schema field in Iceberg format."""

    id: int
    name: str
    type: str
    required: bool = True
    doc: Optional[str] = None


class ViewSchema(BaseModel):
    """Iceberg schema struct."""

    schema_id: int
    type: str = "struct"
    fields: list[ViewField]


class SQLRepresentation(BaseModel):
    """SQL representation per Iceberg spec."""

    type: str = "sql"
    sql: str
    dialect: str = "duckdb"


# ============================================================================
# Group Access Models
# ============================================================================


class ViewGroupAccess(BaseModel):
    """Response model for view group access."""

    group_id: UUID
    group_name: str
    granted_at: datetime
    granted_by: Optional[UUID] = None

    class Config:
        from_attributes = True


# ============================================================================
# Tag Models
# ============================================================================


class ViewTag(BaseModel):
    """Response model for a view tag."""

    id: UUID
    name: str
    usage_count: int

    class Config:
        from_attributes = True


class TagSuggestion(BaseModel):
    """Response model for tag suggestions."""

    name: str
    usage_count: int


# ============================================================================
# Version Models
# ============================================================================


class ViewVersionDetail(BaseModel):
    """Version history entry."""

    version_id: int
    sql: str
    schema_id: int
    change_type: ChangeType
    created_by: UUID
    created_by_name: Optional[str] = None
    created_at: datetime
    change_reason: Optional[str] = None

    class Config:
        from_attributes = True


class ViewVersionHistory(BaseModel):
    """Version history response."""

    view_id: UUID
    current_version: int
    versions: list[ViewVersionDetail]


# ============================================================================
# Request Models
# ============================================================================


# Identifier validation pattern (Iceberg naming rules)
IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


class ViewCreate(BaseModel):
    """Request model for creating a view."""

    name: str = Field(..., min_length=1, max_length=128, description="View name")
    catalog: str = Field(..., min_length=1, max_length=128, description="Catalog name")
    namespace: str = Field(..., min_length=1, max_length=128, description="Namespace name")
    sql: str = Field(..., min_length=1, description="SQL query for the view")
    description: Optional[str] = Field(default=None, description="View description")
    visibility: ViewVisibility = Field(default=ViewVisibility.PRIVATE, description="Visibility level")
    group_ids: Optional[list[UUID]] = Field(default=None, description="Group IDs for group visibility")
    tags: list[str] = Field(default_factory=list, description="Tag names")

    @field_validator("name", "catalog", "namespace")
    @classmethod
    def validate_identifier(cls, v: str) -> str:
        """Validate identifier format (Iceberg naming rules)."""
        if not IDENTIFIER_PATTERN.match(v):
            raise ValueError(
                f"Invalid identifier '{v}': must be lowercase, "
                "start with a letter, and contain only letters, numbers, underscores"
            )
        return v

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v: list[str]) -> list[str]:
        """Validate tags list."""
        if len(v) > 10:
            raise ValueError("Maximum 10 tags per view")
        tag_pattern = re.compile(r"^[a-z0-9][a-z0-9-]*$")
        for tag in v:
            if not tag_pattern.match(tag):
                raise ValueError(f"Invalid tag format: {tag}. Tags must be lowercase alphanumeric with hyphens.")
            if len(tag) > 50:
                raise ValueError(f"Tag '{tag}' exceeds 50 character limit")
        return v

    @field_validator("group_ids")
    @classmethod
    def validate_group_ids(cls, v: Optional[list[UUID]]) -> Optional[list[UUID]]:
        """Validate group_ids."""
        if v is not None and len(v) > 20:
            raise ValueError("Maximum 20 groups per view")
        return v


class ViewUpdate(BaseModel):
    """Request model for updating a view."""

    sql: Optional[str] = Field(default=None, min_length=1, description="SQL query for the view")
    description: Optional[str] = Field(default=None, description="View description")
    visibility: Optional[ViewVisibility] = Field(default=None, description="Visibility level")
    group_ids: Optional[list[UUID]] = Field(default=None, description="Replace all group access")
    tags: Optional[list[str]] = Field(default=None, description="Replace all tags")
    change_reason: Optional[str] = Field(default=None, description="Reason for the change")

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        """Validate tags list."""
        if v is None:
            return v
        if len(v) > 10:
            raise ValueError("Maximum 10 tags per view")
        tag_pattern = re.compile(r"^[a-z0-9][a-z0-9-]*$")
        for tag in v:
            if not tag_pattern.match(tag):
                raise ValueError(f"Invalid tag format: {tag}")
            if len(tag) > 50:
                raise ValueError(f"Tag '{tag}' exceeds 50 character limit")
        return v

    @field_validator("group_ids")
    @classmethod
    def validate_group_ids(cls, v: Optional[list[UUID]]) -> Optional[list[UUID]]:
        """Validate group_ids."""
        if v is not None and len(v) > 20:
            raise ValueError("Maximum 20 groups per view")
        return v


# ============================================================================
# Response Models
# ============================================================================


class ViewSummary(BaseModel):
    """Summary model for view list display (without SQL content)."""

    id: UUID
    view_uuid: UUID
    name: str
    catalog: str
    namespace: str
    identifier: str  # catalog.namespace.name
    description: Optional[str] = None
    owner_id: UUID
    owner_name: Optional[str] = None
    visibility: ViewVisibility
    is_starred: bool = False
    star_count: int = 0
    execution_count: int = 0
    version: int
    tags: list[ViewTag]
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class View(BaseModel):
    """Full response model for a view."""

    id: UUID
    view_uuid: UUID
    name: str
    catalog: str
    namespace: str
    identifier: str  # catalog.namespace.name
    sql: str
    description: Optional[str] = None
    schema_: list[ViewField] = Field(default_factory=list, serialization_alias="schema")
    version: int
    owner_id: UUID
    owner_name: Optional[str] = None
    visibility: ViewVisibility
    groups: list[ViewGroupAccess] = []
    is_starred: bool = False
    star_count: int = 0
    execution_count: int = 0
    tags: list[ViewTag]
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True
        populate_by_name = True


# ============================================================================
# List/Filter Models
# ============================================================================


class ViewListFilters(BaseModel):
    """Filters for listing views."""

    catalog: Optional[str] = Field(default=None, description="Filter by catalog")
    namespace: Optional[str] = Field(default=None, description="Filter by namespace")
    visibility: Optional[ViewVisibility] = Field(default=None, description="Filter by visibility")
    owner_id: Optional[UUID] = Field(default=None, description="Filter by owner")
    tags: Optional[list[str]] = Field(default=None, description="Filter by tags")
    search: Optional[str] = Field(default=None, description="Full-text search in name/description")
    starred_only: bool = Field(default=False, description="Only show starred views")
    scope: str = Field(default="all", description="Scope: all, my, starred, public")
    page: int = Field(default=1, ge=1, description="Page number")
    limit: int = Field(default=20, ge=1, le=1000, description="Results per page")
    sort_by: str = Field(default="updated", description="Sort by: updated, created, name, stars, executions")
    sort_order: str = Field(default="desc", description="Sort order: asc, desc")


class ViewListResponse(BaseModel):
    """Paginated view list response."""

    views: list[ViewSummary]
    total: int
    page: int
    limit: int
    has_more: bool


# ============================================================================
# Data Preview Models
# ============================================================================


class ViewDataRequest(BaseModel):
    """Request model for view data preview."""

    limit: int = Field(default=1000, ge=1, le=10000, description="Row limit for preview")


class ViewDataResponse(BaseModel):
    """Response model for view data preview (columnar format)."""

    schema_: list[dict] = Field(serialization_alias="schema")
    data: dict[str, list]
    row_count: int
    total_count: Optional[int] = None
    truncated: bool = False

    class Config:
        populate_by_name = True
