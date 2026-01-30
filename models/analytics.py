"""Pydantic models for Analytics module."""

from datetime import datetime
from enum import Enum
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field


# ============================================================================
# Enums
# ============================================================================


class ShareAccessType(str, Enum):
    """Access type for share links."""

    VIEW = "view"
    INTERACT = "interact"
    EMBED = "embed"


class DashboardAccessLevel(str, Enum):
    """Access level for dashboard permissions."""

    READER = "reader"
    CONTRIBUTOR = "contributor"


class AnalyticsEventType(str, Enum):
    """Event types for usage logging."""

    VIEW_DASHBOARD = "view_dashboard"
    VIEW_CHART = "view_chart"
    EXECUTE_QUERY = "execute_query"
    EXPORT_CSV = "export_csv"
    EXPORT_EXCEL = "export_excel"
    SHARE_CREATE = "share_create"
    SHARE_VIEW = "share_view"
    FILTER_APPLY = "filter_apply"
    CACHE_HIT = "cache_hit"
    CACHE_MISS = "cache_miss"


class ExportFormat(str, Enum):
    """Export file formats."""

    CSV = "csv"
    EXCEL = "excel"


# ============================================================================
# Cache Models
# ============================================================================


class CacheEntry(BaseModel):
    """Cache entry metadata."""

    id: UUID
    query_hash: str
    dashboard_id: Optional[UUID] = None
    chart_id: Optional[UUID] = None
    table_identifiers: list[str] = Field(default_factory=list)
    created_at: datetime
    expires_at: datetime
    hit_count: int = 0
    last_hit_at: Optional[datetime] = None
    data_size_bytes: Optional[int] = None

    class Config:
        from_attributes = True


class CacheStats(BaseModel):
    """Cache statistics response."""

    total_entries: int
    total_size_bytes: int
    total_hits: int
    entries_by_dashboard: dict[str, int] = Field(default_factory=dict)
    entries_by_chart: dict[str, int] = Field(default_factory=dict)
    valkey_available: bool
    valkey_memory_used: Optional[str] = None


class CacheInvalidateRequest(BaseModel):
    """Request to invalidate cache entries."""

    tables: Optional[list[str]] = Field(default=None, description="Table identifiers to invalidate")
    dashboard_id: Optional[UUID] = Field(default=None, description="Dashboard ID to invalidate")
    chart_id: Optional[UUID] = Field(default=None, description="Chart ID to invalidate")


class CacheInvalidateResponse(BaseModel):
    """Response from cache invalidation."""

    invalidated_count: int
    message: str


# ============================================================================
# Share Link Models
# ============================================================================


class ShareLinkCreate(BaseModel):
    """Request to create a share link."""

    dashboard_id: Optional[UUID] = Field(default=None, description="Dashboard to share")
    chart_id: Optional[UUID] = Field(default=None, description="Chart to share")
    access_type: ShareAccessType = Field(default=ShareAccessType.VIEW, description="Access level")
    password: Optional[str] = Field(default=None, description="Optional password protection")
    expires_at: Optional[datetime] = Field(default=None, description="Expiration date")
    allowed_filters: list[str] = Field(default_factory=list, description="Filter IDs user can modify")


class ShareLink(BaseModel):
    """Share link response."""

    id: UUID
    dashboard_id: Optional[UUID] = None
    chart_id: Optional[UUID] = None
    token: str
    access_type: ShareAccessType
    has_password: bool = False
    expires_at: Optional[datetime] = None
    allowed_filters: list[str] = Field(default_factory=list)
    view_count: int = 0
    created_by: Optional[str] = None
    created_at: datetime
    url: str = Field(default="", description="Full share URL")

    class Config:
        from_attributes = True


class ShareLinkVerifyRequest(BaseModel):
    """Request to verify share link password."""

    password: str


class ShareLinkVerifyResponse(BaseModel):
    """Response from share link verification."""

    valid: bool
    access_type: Optional[ShareAccessType] = None
    dashboard_id: Optional[UUID] = None
    chart_id: Optional[UUID] = None
    allowed_filters: list[str] = Field(default_factory=list)


class SharedContent(BaseModel):
    """Content returned for a valid share link."""

    dashboard: Optional[dict[str, Any]] = None
    chart: Optional[dict[str, Any]] = None
    charts: list[dict[str, Any]] = Field(default_factory=list)
    access_type: ShareAccessType
    allowed_filters: list[str] = Field(default_factory=list)


# ============================================================================
# Dashboard Permission Models
# ============================================================================


class DashboardPermission(BaseModel):
    """Dashboard group access permission."""

    dashboard_id: UUID
    group_id: UUID
    group_name: Optional[str] = None
    access_level: DashboardAccessLevel
    granted_by: Optional[str] = None
    granted_at: datetime

    class Config:
        from_attributes = True


class DashboardPermissionsResponse(BaseModel):
    """Response with dashboard permissions."""

    dashboard_id: UUID
    is_public: bool
    owner_id: str
    permissions: list[DashboardPermission]


class DashboardPermissionUpdate(BaseModel):
    """Request to update dashboard permissions."""

    is_public: Optional[bool] = Field(default=None, description="Make dashboard public")
    permissions: list[dict[str, Any]] = Field(
        default_factory=list,
        description="List of {group_id, access_level} objects"
    )


# ============================================================================
# Export Models
# ============================================================================


class ExportRequest(BaseModel):
    """Request to export dashboard/chart data."""

    dashboard_id: Optional[UUID] = Field(default=None, description="Dashboard to export")
    chart_id: Optional[UUID] = Field(default=None, description="Chart to export")
    format: ExportFormat = Field(default=ExportFormat.CSV, description="Export format")
    include_filters: bool = Field(default=True, description="Include filter values in filename")
    filter_values: Optional[dict[str, Any]] = Field(default=None, description="Filter values to apply")


class ExportResponse(BaseModel):
    """Response from export request."""

    export_id: UUID
    filename: str
    format: ExportFormat
    size_bytes: int
    download_url: str
    expires_at: datetime


# ============================================================================
# Usage Log Models
# ============================================================================


class UsageLogEntry(BaseModel):
    """Usage log entry."""

    id: UUID
    event_type: AnalyticsEventType
    dashboard_id: Optional[UUID] = None
    chart_id: Optional[UUID] = None
    user_id: Optional[str] = None
    session_id: Optional[str] = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    class Config:
        from_attributes = True


class UsageLogCreate(BaseModel):
    """Request to create usage log entry."""

    event_type: AnalyticsEventType
    dashboard_id: Optional[UUID] = None
    chart_id: Optional[UUID] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class UsageStats(BaseModel):
    """Usage statistics summary."""

    total_events: int
    events_by_type: dict[str, int] = Field(default_factory=dict)
    top_dashboards: list[dict[str, Any]] = Field(default_factory=list)
    top_charts: list[dict[str, Any]] = Field(default_factory=list)
    period_start: datetime
    period_end: datetime


# ============================================================================
# Global Filter Models
# ============================================================================


class GlobalFilterValue(BaseModel):
    """Value for a global filter."""

    filter_id: str
    value: Any


class ApplyFiltersRequest(BaseModel):
    """Request to apply global filters."""

    dashboard_id: UUID
    filter_values: list[GlobalFilterValue]
