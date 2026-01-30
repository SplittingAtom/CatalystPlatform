"""Pydantic models for BI (Business Intelligence) module."""

from datetime import datetime
from enum import Enum
from typing import Any, Optional, Union
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


# ============================================================================
# Enums
# ============================================================================


class ChartType(str, Enum):
    """Supported chart types."""

    # Basic charts
    BAR = "bar"
    LINE = "line"
    AREA = "area"
    PIE = "pie"
    DONUT = "donut"
    SCATTER = "scatter"
    GAUGE = "gauge"
    KPI = "kpi"
    TREEMAP = "treemap"
    TABLE = "table"
    # Statistical charts
    HEATMAP = "heatmap"
    FUNNEL = "funnel"
    RADAR = "radar"
    WATERFALL = "waterfall"
    BOXPLOT = "boxplot"
    # Advanced charts
    SANKEY = "sankey"
    SUNBURST = "sunburst"
    CANDLESTICK = "candlestick"
    PARALLEL = "parallel"
    CALENDAR = "calendar"


class DataSourceType(str, Enum):
    """Data source types for charts."""

    SQL = "sql"
    VISUAL = "visual"
    GIST = "gist"  # SQL from a saved gist


class ChangeType(str, Enum):
    """Types of changes for version history."""

    CREATE = "create"
    UPDATE = "update"
    RESTORE = "restore"


class DrillTargetType(str, Enum):
    """Target types for drill-through navigation."""

    FILTER = "filter"  # Apply filter to current dashboard
    DASHBOARD = "dashboard"  # Navigate to another dashboard
    URL = "url"  # Open external URL with parameters


# ============================================================================
# Layout & Configuration Models
# ============================================================================


class LayoutConfig(BaseModel):
    """Grid layout position for a chart."""

    x: int = Field(default=0, ge=0, description="X position on grid")
    y: int = Field(default=0, ge=0, description="Y position on grid")
    w: int = Field(default=6, ge=1, le=12, description="Width in grid units")
    h: int = Field(default=4, ge=1, description="Height in grid units")


class AxisConfig(BaseModel):
    """Axis configuration for charts."""

    field: str = Field(..., description="Column name for this axis")
    label: Optional[str] = Field(default=None, description="Display label")
    format: Optional[str] = Field(default=None, description="Value format (e.g., 'currency', 'percent')")
    aggregate: Optional[str] = Field(default=None, description="Aggregation function (sum, avg, count, etc.)")


class ChartConfig(BaseModel):
    """Chart configuration options."""

    title: Optional[str] = Field(default=None, description="Chart title")
    subtitle: Optional[str] = Field(default=None, description="Chart subtitle")
    x_axis: Optional[AxisConfig] = Field(default=None, description="X-axis configuration")
    y_axis: Optional[AxisConfig] = Field(default=None, description="Y-axis configuration")
    series: Optional[list[AxisConfig]] = Field(default=None, description="Data series configurations")
    colors: Optional[list[str]] = Field(default=None, description="Custom color palette")
    show_legend: bool = Field(default=True, description="Whether to show legend")
    legend_position: str = Field(default="bottom", description="Legend position")
    show_labels: bool = Field(default=False, description="Whether to show data labels")
    stacked: bool = Field(default=False, description="Whether to stack bars/areas")
    smooth: bool = Field(default=False, description="Whether to smooth lines")
    # KPI-specific
    value_field: Optional[str] = Field(default=None, description="Field for KPI value")
    comparison_field: Optional[str] = Field(default=None, description="Field for comparison value")
    trend_direction: Optional[str] = Field(default=None, description="up, down, or neutral")
    # Gauge-specific
    min_value: Optional[float] = Field(default=None, description="Minimum gauge value")
    max_value: Optional[float] = Field(default=None, description="Maximum gauge value")
    thresholds: Optional[list[dict[str, Any]]] = Field(default=None, description="Gauge color thresholds")


class SqlDataSource(BaseModel):
    """SQL-based data source."""

    type: DataSourceType = Field(default=DataSourceType.SQL)
    sql: str = Field(..., description="SQL query to execute")
    parameters: Optional[dict[str, Any]] = Field(default=None, description="Query parameters")


class VisualDataSource(BaseModel):
    """Visual builder-based data source."""

    type: DataSourceType = Field(default=DataSourceType.VISUAL)
    table: str = Field(..., description="Table identifier (catalog.namespace.table)")
    columns: list[str] = Field(default_factory=list, description="Selected columns")
    joins: Optional[list[dict[str, Any]]] = Field(default=None, description="Join configurations")
    filters: Optional[list[dict[str, Any]]] = Field(default=None, description="Filter conditions")
    group_by: Optional[list[str]] = Field(default=None, description="Group by columns")
    order_by: Optional[list[dict[str, Any]]] = Field(default=None, description="Sort configuration")
    limit: Optional[int] = Field(default=1000, description="Row limit")


class GistDataSource(BaseModel):
    """Gist-based data source - SQL from a saved gist."""

    type: DataSourceType = Field(default=DataSourceType.GIST)
    gist_id: str = Field(..., description="UUID of the gist containing SQL")
    gist_version: Optional[int] = Field(default=None, description="Pin to specific version (null = latest)")
    resolved_sql: Optional[str] = Field(default=None, description="Cached SQL from gist (populated on resolve)")
    parameters: Optional[dict[str, Any]] = Field(default=None, description="Query parameters")


DataSource = Union[SqlDataSource, VisualDataSource, GistDataSource]


class FilterConfig(BaseModel):
    """Filter configuration for global or chart-specific filters."""

    id: str = Field(..., description="Unique filter ID")
    field: str = Field(..., description="Column name to filter")
    label: Optional[str] = Field(default=None, description="Display label")
    filter_type: str = Field(default="select", description="Filter type: select, multi-select, range, date")
    default_value: Optional[Any] = Field(default=None, description="Default filter value")
    options: Optional[list[Any]] = Field(default=None, description="Available options for select filters")


class DrillThroughConfig(BaseModel):
    """Configuration for drill-through navigation on chart elements."""

    enabled: bool = Field(default=False, description="Whether drill-through is enabled")
    target_type: DrillTargetType = Field(
        default=DrillTargetType.FILTER, description="Type of drill action"
    )
    filter_field: Optional[str] = Field(
        default=None, description="Filter field to apply (for filter target)"
    )
    target_dashboard_id: Optional[UUID] = Field(
        default=None, description="Dashboard to navigate to (for dashboard target)"
    )
    parameter_mapping: Optional[dict[str, str]] = Field(
        default=None, description="Mapping from source dimension to target filter"
    )
    url_template: Optional[str] = Field(
        default=None, description="URL template with {value} placeholder (for URL target)"
    )
    open_in_new_tab: bool = Field(default=True, description="Open URL in new tab")

    @field_validator("url_template")
    @classmethod
    def validate_url_template(cls, v: Optional[str]) -> Optional[str]:
        """Validate URL template doesn't contain unsafe schemes."""
        if v is None:
            return v
        v_lower = v.lower().strip()
        unsafe_schemes = ("javascript:", "data:", "vbscript:")
        if v_lower.startswith(unsafe_schemes):
            raise ValueError("URL template contains unsafe scheme")
        return v


class DashboardSettings(BaseModel):
    """Dashboard settings."""

    refresh_interval: int = Field(default=0, ge=0, description="Auto-refresh interval in seconds (0 = disabled)")
    theme: str = Field(default="system", description="Theme: system, light, dark, tokyo-night")
    columns: int = Field(default=12, ge=1, le=24, description="Grid columns")
    row_height: int = Field(default=80, ge=40, le=200, description="Grid row height in pixels")
    compact_type: Optional[str] = Field(default="vertical", description="Compact type: vertical, horizontal, or null")


# ============================================================================
# Dashboard Models
# ============================================================================


class DashboardCreate(BaseModel):
    """Request model for creating a dashboard."""

    name: str = Field(..., min_length=1, max_length=255, description="Dashboard name")
    description: Optional[str] = Field(default=None, description="Dashboard description")
    settings: Optional[DashboardSettings] = Field(default=None, description="Dashboard settings")
    template_id: Optional[UUID] = Field(default=None, description="Template to clone from")
    is_public: bool = Field(default=False, description="Whether visible to all users")


class DashboardUpdate(BaseModel):
    """Request model for updating a dashboard."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=255, description="Dashboard name")
    description: Optional[str] = Field(default=None, description="Dashboard description")
    layout: Optional[list[dict[str, Any]]] = Field(default=None, description="Grid layout")
    settings: Optional[DashboardSettings] = Field(default=None, description="Dashboard settings")
    global_filters: Optional[list[FilterConfig]] = Field(default=None, description="Global filters")
    is_public: Optional[bool] = Field(default=None, description="Whether visible to all users")


class Dashboard(BaseModel):
    """Response model for a dashboard."""

    id: UUID
    name: str
    description: Optional[str]
    owner_id: str
    layout: list[dict[str, Any]]
    settings: DashboardSettings
    global_filters: list[FilterConfig]
    is_template: bool
    is_public: bool
    template_id: Optional[UUID]
    version: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class DashboardSummary(BaseModel):
    """Summary model for dashboard list views."""

    id: UUID
    name: str
    description: Optional[str]
    owner_id: str
    chart_count: int = Field(default=0, description="Number of charts")
    is_template: bool
    is_public: bool
    version: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class DashboardListResponse(BaseModel):
    """Response model for listing dashboards."""

    dashboards: list[DashboardSummary]
    total: int


# ============================================================================
# Dashboard Version Models
# ============================================================================


class DashboardVersion(BaseModel):
    """Response model for a dashboard version."""

    id: int
    dashboard_id: UUID
    version: int
    name: str
    description: Optional[str]
    layout: list[dict[str, Any]]
    settings: dict[str, Any]
    global_filters: list[dict[str, Any]]
    change_type: ChangeType
    changed_by: str
    changed_at: datetime
    change_reason: Optional[str]
    previous_layout: Optional[list[dict[str, Any]]]
    previous_settings: Optional[dict[str, Any]]

    class Config:
        from_attributes = True


class RestoreVersionRequest(BaseModel):
    """Request model for restoring a dashboard version."""

    version: int = Field(..., ge=1, description="Version number to restore")
    reason: Optional[str] = Field(default=None, description="Reason for restore")


# ============================================================================
# Chart Models
# ============================================================================


class ChartCreate(BaseModel):
    """Request model for creating a chart."""

    name: str = Field(..., min_length=1, max_length=255, description="Chart name")
    description: Optional[str] = Field(default=None, description="Chart description")
    chart_type: ChartType = Field(..., description="Type of chart")
    data_source: DataSource = Field(..., description="Data source configuration")
    chart_config: Optional[ChartConfig] = Field(default=None, description="Chart configuration")
    layout_config: Optional[LayoutConfig] = Field(default=None, description="Grid position")
    filters: Optional[list[FilterConfig]] = Field(default=None, description="Chart-specific filters")
    cache_ttl: int = Field(default=60, ge=0, description="Cache TTL in seconds")


class ChartUpdate(BaseModel):
    """Request model for updating a chart."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=255, description="Chart name")
    description: Optional[str] = Field(default=None, description="Chart description")
    chart_type: Optional[ChartType] = Field(default=None, description="Type of chart")
    data_source: Optional[DataSource] = Field(default=None, description="Data source configuration")
    chart_config: Optional[ChartConfig] = Field(default=None, description="Chart configuration")
    layout_config: Optional[LayoutConfig] = Field(default=None, description="Grid position")
    filters: Optional[list[FilterConfig]] = Field(default=None, description="Chart-specific filters")
    drill_down: Optional[DrillThroughConfig] = Field(default=None, description="Drill-through configuration")
    cache_ttl: Optional[int] = Field(default=None, ge=0, description="Cache TTL in seconds")


class Chart(BaseModel):
    """Response model for a chart."""

    id: UUID
    dashboard_id: UUID
    name: str
    description: Optional[str]
    chart_type: ChartType
    data_source: dict[str, Any]  # Union doesn't serialize well, use dict
    chart_config: dict[str, Any]
    layout_config: LayoutConfig
    filters: list[FilterConfig]
    drill_down: Optional[dict[str, Any]]
    cache_ttl: int
    version: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Chart Execution Models
# ============================================================================


class ChartExecuteRequest(BaseModel):
    """Request model for executing a chart query."""

    filter_values: Optional[dict[str, Any]] = Field(default=None, description="Applied filter values")
    limit: int = Field(default=10000, ge=1, le=100000, description="Row limit")


class ChartExecuteResponse(BaseModel):
    """Response model for chart execution."""

    chart_id: UUID
    schema_: list[dict[str, str]] = Field(serialization_alias="schema", description="Column schema")
    data: dict[str, list[Any]] = Field(..., description="Column-oriented data")
    row_count: int
    cached: bool = Field(default=False, description="Whether result was cached")
    executed_at: datetime


class ChartPreviewRequest(BaseModel):
    """Request model for previewing a chart query without saving."""

    data_source: DataSource = Field(..., description="Data source configuration")
    filter_values: Optional[dict[str, Any]] = Field(default=None, description="Applied filter values")
    limit: int = Field(default=1000, ge=1, le=10000, description="Row limit")


class ChartPreviewResponse(BaseModel):
    """Response model for chart preview."""

    schema_: list[dict[str, str]] = Field(serialization_alias="schema", description="Column schema")
    data: dict[str, list[Any]] = Field(..., description="Column-oriented data")
    row_count: int
    sql: str = Field(..., description="Generated SQL query")


class ExecuteAllResponse(BaseModel):
    """Response model for executing all charts in a dashboard."""

    dashboard_id: UUID
    results: dict[str, ChartExecuteResponse] = Field(..., description="Results keyed by chart ID")
    executed_at: datetime


# ============================================================================
# Template Models
# ============================================================================


class Template(BaseModel):
    """Response model for a template."""

    id: UUID
    name: str
    description: Optional[str]
    category: str
    thumbnail_url: Optional[str]
    dashboard_config: dict[str, Any]
    tags: list[str]
    is_active: bool
    usage_count: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class TemplateListResponse(BaseModel):
    """Response model for listing templates."""

    templates: list[Template]
    total: int


# ============================================================================
# Duplicate Request Model
# ============================================================================


class DuplicateDashboardRequest(BaseModel):
    """Request model for duplicating a dashboard."""

    name: Optional[str] = Field(default=None, description="New dashboard name (defaults to 'Copy of X')")


# ============================================================================
# Gist Integration Models
# ============================================================================


class AttachGistRequest(BaseModel):
    """Request model for attaching a gist to a chart."""

    gist_id: str = Field(..., description="UUID of the gist to attach")
    version: Optional[int] = Field(default=None, description="Pin to specific version (null = latest)")


class AttachGistResponse(BaseModel):
    """Response model for attaching a gist to a chart."""

    chart_id: str
    gist_id: str
    gist_title: str
    gist_version: int
    schema_: list[dict[str, str]] = Field(serialization_alias="schema", description="Column schema")
    sample_data: dict[str, list[Any]] = Field(default_factory=dict, description="Sample rows for preview")
    row_count: int = Field(default=0, description="Total rows from sample query")


class ChartSchemaResponse(BaseModel):
    """Response model for chart schema (columns available for mapping)."""

    chart_id: str
    schema_: list[dict[str, str]] = Field(serialization_alias="schema", description="Column schema")
    numeric_columns: list[str] = Field(default_factory=list, description="Columns suitable for Y-axis")
    category_columns: list[str] = Field(default_factory=list, description="Columns suitable for X-axis")
    date_columns: list[str] = Field(default_factory=list, description="Date/timestamp columns")


# ============================================================================
# Quick Chart Creation (for drag-drop)
# ============================================================================


class QuickChartCreate(BaseModel):
    """Request model for quick chart creation from drag-drop."""

    chart_type: ChartType = Field(..., description="Type of chart")
    position: Optional[LayoutConfig] = Field(default=None, description="Grid position")


# ============================================================================
# Filter Options Models
# ============================================================================


class FilterOptionsRequest(BaseModel):
    """Request model for fetching filter options."""

    field: str = Field(
        ...,
        min_length=1,
        max_length=128,
        pattern=r'^[a-zA-Z_][a-zA-Z0-9_]*$',
        description="Field name to get distinct values for (alphanumeric and underscores only)",
    )
    data_source: Optional[dict[str, Any]] = Field(default=None, description="Data source to query")
    limit: int = Field(default=100, ge=1, le=1000, description="Maximum options to return")


class FilterOptionsResponse(BaseModel):
    """Response model for filter options."""

    field: str
    options: list[Any]
    total_count: int
