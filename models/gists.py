"""Pydantic models for Gists module."""

from datetime import datetime
from enum import Enum
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


# ============================================================================
# Enums
# ============================================================================


class GistVisibility(str, Enum):
    """Gist visibility levels."""

    PRIVATE = "private"
    GROUP = "group"
    PUBLIC = "public"


class GistLanguage(str, Enum):
    """Supported languages for syntax highlighting."""

    SQL = "sql"
    PYTHON = "python"
    JSON = "json"
    YAML = "yaml"
    JAVASCRIPT = "javascript"
    TYPESCRIPT = "typescript"
    MARKDOWN = "markdown"
    TEXT = "text"
    BASH = "bash"
    TOML = "toml"
    XML = "xml"
    CSV = "csv"


class ChangeType(str, Enum):
    """Types of changes for version history."""

    CREATE = "create"
    UPDATE = "update"
    RESTORE = "restore"


# ============================================================================
# Group Access Models
# ============================================================================


class GistGroupAccess(BaseModel):
    """Response model for gist group access."""

    group_id: UUID
    group_name: str
    granted_at: datetime
    granted_by: Optional[UUID] = None

    class Config:
        from_attributes = True


# ============================================================================
# Tag Models
# ============================================================================


class GistTag(BaseModel):
    """Response model for a gist tag."""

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


class GistVersion(BaseModel):
    """Response model for gist version history."""

    id: UUID
    gist_id: UUID
    version: int
    title: str
    description: Optional[str]
    language: GistLanguage
    content: str
    change_type: ChangeType
    changed_by: Optional[UUID]
    changed_by_name: Optional[str] = None
    changed_at: datetime
    change_reason: Optional[str]

    class Config:
        from_attributes = True


# ============================================================================
# Gist Request Models
# ============================================================================


class GistCreate(BaseModel):
    """Request model for creating a gist."""

    title: str = Field(..., min_length=1, max_length=255, description="Gist title")
    description: Optional[str] = Field(default=None, description="Gist description")
    language: GistLanguage = Field(default=GistLanguage.SQL, description="Syntax highlighting language")
    content: str = Field(default="", description="Gist content")
    visibility: GistVisibility = Field(default=GistVisibility.PRIVATE, description="Visibility level")
    group_ids: Optional[list[UUID]] = Field(default=None, description="Group IDs for group visibility")
    tags: list[str] = Field(default_factory=list, description="Tag names")

    @field_validator("content")
    @classmethod
    def validate_content_size(cls, v: str) -> str:
        """Validate content size (max 1MB)."""
        if len(v.encode("utf-8")) > 1024 * 1024:
            raise ValueError("Content exceeds 1MB limit")
        return v

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v: list[str]) -> list[str]:
        """Validate tags list."""
        if len(v) > 10:
            raise ValueError("Maximum 10 tags per gist")
        # Validate tag format
        import re
        for tag in v:
            if not re.match(r"^[a-z0-9][a-z0-9-]*$", tag):
                raise ValueError(f"Invalid tag format: {tag}. Tags must be lowercase alphanumeric with hyphens.")
            if len(tag) > 50:
                raise ValueError(f"Tag '{tag}' exceeds 50 character limit")
        return v

    @field_validator("group_ids")
    @classmethod
    def validate_group_ids(cls, v: Optional[list[UUID]], info) -> Optional[list[UUID]]:
        """Validate group_ids based on visibility."""
        # Note: Visibility validation is done at runtime in the API layer
        if v is not None and len(v) > 20:
            raise ValueError("Maximum 20 groups per gist")
        return v


class GistUpdate(BaseModel):
    """Request model for updating a gist."""

    title: Optional[str] = Field(default=None, min_length=1, max_length=255, description="Gist title")
    description: Optional[str] = Field(default=None, description="Gist description")
    language: Optional[GistLanguage] = Field(default=None, description="Syntax highlighting language")
    content: Optional[str] = Field(default=None, description="Gist content")
    visibility: Optional[GistVisibility] = Field(default=None, description="Visibility level")
    group_ids: Optional[list[UUID]] = Field(default=None, description="Replace all group access")
    tags: Optional[list[str]] = Field(default=None, description="Replace all tags")
    change_reason: Optional[str] = Field(default=None, description="Reason for the change")

    @field_validator("content")
    @classmethod
    def validate_content_size(cls, v: Optional[str]) -> Optional[str]:
        """Validate content size (max 1MB)."""
        if v is not None and len(v.encode("utf-8")) > 1024 * 1024:
            raise ValueError("Content exceeds 1MB limit")
        return v

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        """Validate tags list."""
        if v is None:
            return v
        if len(v) > 10:
            raise ValueError("Maximum 10 tags per gist")
        import re
        for tag in v:
            if not re.match(r"^[a-z0-9][a-z0-9-]*$", tag):
                raise ValueError(f"Invalid tag format: {tag}")
            if len(tag) > 50:
                raise ValueError(f"Tag '{tag}' exceeds 50 character limit")
        return v

    @field_validator("group_ids")
    @classmethod
    def validate_group_ids(cls, v: Optional[list[UUID]]) -> Optional[list[UUID]]:
        """Validate group_ids."""
        if v is not None and len(v) > 20:
            raise ValueError("Maximum 20 groups per gist")
        return v


# ============================================================================
# Gist Response Models
# ============================================================================


class GistSummary(BaseModel):
    """Summary model for gist list views."""

    id: UUID
    title: str
    description: Optional[str]
    language: GistLanguage
    owner_id: UUID
    owner_name: Optional[str] = None
    owner_email: Optional[str] = None
    visibility: GistVisibility
    is_starred: bool = False  # Whether current user has starred
    star_count: int = 0
    fork_of: Optional[UUID] = None
    version: int
    view_count: int
    tags: list[GistTag]
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class Gist(BaseModel):
    """Full response model for a gist."""

    id: UUID
    title: str
    description: Optional[str]
    language: GistLanguage
    content: str
    owner_id: UUID
    owner_name: Optional[str] = None
    owner_email: Optional[str] = None
    visibility: GistVisibility
    groups: list[GistGroupAccess] = []  # Groups with access
    is_starred: bool = False  # Whether current user has starred
    star_count: int = 0
    fork_of: Optional[UUID] = None
    version: int
    view_count: int
    tags: list[GistTag]
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# List/Filter Models
# ============================================================================


class GistListFilters(BaseModel):
    """Filters for listing gists."""

    scope: str = Field(default="my", description="Scope: my, starred, group, public")
    group_ids: Optional[list[UUID]] = Field(default=None, description="Filter by specific groups")
    tags: Optional[list[str]] = Field(default=None, description="Filter by tags")
    language: Optional[GistLanguage] = Field(default=None, description="Filter by language")
    search: Optional[str] = Field(default=None, description="Full-text search")
    page: int = Field(default=1, ge=1, description="Page number")
    limit: int = Field(default=20, ge=1, le=100, description="Results per page")
    sort_by: str = Field(default="updated", description="Sort by: updated, created, title, stars")
    sort_order: str = Field(default="desc", description="Sort order: asc, desc")


class GistListResponse(BaseModel):
    """Response model for listing gists."""

    gists: list[GistSummary]
    total: int
    page: int
    limit: int
    has_more: bool


# ============================================================================
# Star Models
# ============================================================================


class GistStar(BaseModel):
    """Response model for a gist star."""

    user_id: UUID
    gist_id: UUID
    created_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Fork Request Model
# ============================================================================


class GistForkRequest(BaseModel):
    """Request model for forking a gist."""

    title: Optional[str] = Field(default=None, description="New title (defaults to original)")
