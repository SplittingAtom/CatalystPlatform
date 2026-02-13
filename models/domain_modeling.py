"""Pydantic models for Domain Modeling module.

The Domain Modeling module provides a semantic layer for creating Business Entities
that abstract physical Iceberg tables into logical business concepts.
"""

import re
from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


# ============================================================================
# Enums
# ============================================================================


class DomainVisibility(str, Enum):
    """Domain visibility levels."""

    PRIVATE = "private"
    GROUP = "group"
    PUBLIC = "public"


class DomainStatus(str, Enum):
    """Domain publication status."""

    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class TableRole(str, Enum):
    """Role of a linked table within an entity."""

    PRIMARY = "primary"
    DIMENSION = "dimension"
    FACT = "fact"
    BRIDGE = "bridge"


class JoinType(str, Enum):
    """SQL join type for table relationships."""

    INNER = "inner"
    LEFT = "left"
    RIGHT = "right"
    FULL = "full"


class Cardinality(str, Enum):
    """Relationship cardinality."""

    ONE_TO_ONE = "one_to_one"
    ONE_TO_MANY = "one_to_many"
    MANY_TO_ONE = "many_to_one"
    MANY_TO_MANY = "many_to_many"


class MetricAggregation(str, Enum):
    """Metric aggregation type."""

    SUM = "sum"
    AVG = "avg"
    COUNT = "count"
    MIN = "min"
    MAX = "max"
    NONE = "none"


class ChangeType(str, Enum):
    """Types of changes for version history."""

    CREATE = "create"
    UPDATE = "update"
    PUBLISH = "publish"
    ROLLBACK = "rollback"


# ============================================================================
# Validation Patterns
# ============================================================================

# Identifier pattern: lowercase, starts with letter, alphanumeric + underscore
IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")

# Hex color pattern
HEX_COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")


def validate_identifier(v: str, field_name: str = "identifier") -> str:
    """Validate identifier format."""
    if not IDENTIFIER_PATTERN.match(v):
        raise ValueError(
            f"Invalid {field_name} '{v}': must be lowercase, "
            "start with a letter, and contain only letters, numbers, underscores"
        )
    return v


# ============================================================================
# Domain Models
# ============================================================================


class DomainCreate(BaseModel):
    """Request model for creating a domain."""

    name: str = Field(..., min_length=1, max_length=128, description="Domain name (internal identifier)")
    namespace: str = Field(..., min_length=1, max_length=128, description="Namespace for generated views")
    display_name: str = Field(..., min_length=1, max_length=256, description="Human-readable name")
    description: Optional[str] = Field(default=None, description="Domain description")
    catalog: str = Field(..., min_length=1, max_length=128, description="Parent catalog name")
    visibility: DomainVisibility = Field(default=DomainVisibility.PRIVATE, description="Visibility level")
    group_ids: Optional[list[UUID]] = Field(default=None, description="Group IDs for group visibility")

    @field_validator("name", "namespace", "catalog")
    @classmethod
    def validate_identifiers(cls, v: str) -> str:
        """Validate identifier format."""
        return validate_identifier(v)

    @field_validator("group_ids")
    @classmethod
    def validate_group_ids(cls, v: Optional[list[UUID]]) -> Optional[list[UUID]]:
        """Validate group_ids."""
        if v is not None and len(v) > 20:
            raise ValueError("Maximum 20 groups per domain")
        return v


class DomainUpdate(BaseModel):
    """Request model for updating a domain."""

    display_name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    description: Optional[str] = Field(default=None)
    visibility: Optional[DomainVisibility] = Field(default=None)
    group_ids: Optional[list[UUID]] = Field(default=None, description="Replace all group access")
    status: Optional[DomainStatus] = Field(default=None, description="Update status (e.g., archive)")

    @field_validator("group_ids")
    @classmethod
    def validate_group_ids(cls, v: Optional[list[UUID]]) -> Optional[list[UUID]]:
        """Validate group_ids."""
        if v is not None and len(v) > 20:
            raise ValueError("Maximum 20 groups per domain")
        return v


class DomainGroupAccess(BaseModel):
    """Response model for domain group access."""

    group_id: UUID
    group_name: Optional[str] = None
    granted_at: datetime
    granted_by: Optional[UUID] = None

    class Config:
        from_attributes = True


class DomainSummary(BaseModel):
    """Summary model for domain list display."""

    id: UUID
    name: str
    namespace: str
    display_name: str
    description: Optional[str] = None
    catalog: str
    owner_id: UUID
    owner_name: Optional[str] = None
    visibility: DomainVisibility
    status: DomainStatus
    version: int
    entity_count: int = 0
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class Domain(BaseModel):
    """Full response model for a domain."""

    id: UUID
    name: str
    namespace: str
    display_name: str
    description: Optional[str] = None
    catalog: str
    owner_id: UUID
    owner_name: Optional[str] = None
    visibility: DomainVisibility
    status: DomainStatus
    version: int
    groups: list[DomainGroupAccess] = []
    entity_count: int = 0
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class DomainListFilters(BaseModel):
    """Filters for listing domains."""

    catalog: Optional[str] = Field(default=None, description="Filter by catalog")
    status: Optional[DomainStatus] = Field(default=None, description="Filter by status")
    visibility: Optional[DomainVisibility] = Field(default=None, description="Filter by visibility")
    owner_id: Optional[UUID] = Field(default=None, description="Filter by owner")
    search: Optional[str] = Field(default=None, description="Search in name/description")
    scope: str = Field(default="all", description="Scope: all, my, public")
    page: int = Field(default=1, ge=1, description="Page number")
    limit: int = Field(default=20, ge=1, le=100, description="Results per page")
    sort_by: str = Field(default="updated", description="Sort by: updated, created, name")
    sort_order: str = Field(default="desc", description="Sort order: asc, desc")


class DomainListResponse(BaseModel):
    """Paginated domain list response."""

    domains: list[DomainSummary]
    total: int
    page: int
    limit: int
    has_more: bool


# ============================================================================
# Entity Models
# ============================================================================


class EntityCreate(BaseModel):
    """Request model for creating an entity."""

    name: str = Field(..., min_length=1, max_length=128, description="Entity name")
    display_name: str = Field(..., min_length=1, max_length=256, description="Human-readable name")
    description: Optional[str] = Field(default=None, description="Entity description")
    icon: Optional[str] = Field(default=None, max_length=50, description="Icon identifier")
    color: Optional[str] = Field(default=None, description="Hex color (e.g., #FF5733)")
    position_x: float = Field(default=0, description="Canvas X position")
    position_y: float = Field(default=0, description="Canvas Y position")

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        """Validate entity name format."""
        return validate_identifier(v, "entity name")

    @field_validator("color")
    @classmethod
    def validate_color(cls, v: Optional[str]) -> Optional[str]:
        """Validate hex color format."""
        if v is not None and not HEX_COLOR_PATTERN.match(v):
            raise ValueError(f"Invalid color format '{v}': must be hex color like #FF5733")
        return v


class EntityUpdate(BaseModel):
    """Request model for updating an entity."""

    display_name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    description: Optional[str] = Field(default=None)
    icon: Optional[str] = Field(default=None, max_length=50)
    color: Optional[str] = Field(default=None)
    primary_table_id: Optional[UUID] = Field(default=None, description="Set primary table")

    @field_validator("color")
    @classmethod
    def validate_color(cls, v: Optional[str]) -> Optional[str]:
        """Validate hex color format."""
        if v is not None and not HEX_COLOR_PATTERN.match(v):
            raise ValueError(f"Invalid color format '{v}': must be hex color like #FF5733")
        return v


class EntityPositionUpdate(BaseModel):
    """Request model for updating entity position."""

    position_x: float
    position_y: float


class Entity(BaseModel):
    """Response model for an entity."""

    id: UUID
    domain_id: UUID
    name: str
    display_name: str
    description: Optional[str] = None
    icon: Optional[str] = None
    color: Optional[str] = None
    primary_table_id: Optional[UUID] = None
    position_x: float
    position_y: float
    field_count: int = 0
    metric_count: int = 0
    table_link_count: int = 0
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Table Link Models
# ============================================================================


class TableLinkCreate(BaseModel):
    """Request model for linking a table to an entity."""

    table_identifier: str = Field(..., description="Full table path (catalog.namespace.table)")
    alias: str = Field(..., min_length=1, max_length=64, description="Short name for formulas")
    role: TableRole = Field(default=TableRole.DIMENSION, description="Table role")
    primary_key: list[str] = Field(default_factory=list, description="Primary key columns")
    position_x: float = Field(default=0, description="Canvas X position")
    position_y: float = Field(default=0, description="Canvas Y position")

    @field_validator("alias")
    @classmethod
    def validate_alias(cls, v: str) -> str:
        """Validate alias format."""
        return validate_identifier(v, "alias")

    @field_validator("table_identifier")
    @classmethod
    def validate_table_identifier(cls, v: str) -> str:
        """Validate table identifier format.

        Format: catalog.namespace.table where namespace can contain dots
        (e.g., 'test.baseball.mlb.batting' = catalog='test', namespace='baseball.mlb', table='batting')
        """
        parts = v.split(".")
        if len(parts) < 3:
            raise ValueError(
                f"Invalid table identifier '{v}': must be catalog.namespace.table format"
            )
        # First part is catalog, last part is table, middle parts form the namespace
        catalog = parts[0]
        table = parts[-1]
        namespace_parts = parts[1:-1]

        validate_identifier(catalog, "catalog")
        validate_identifier(table, "table")
        for part in namespace_parts:
            validate_identifier(part, "namespace part")
        return v


class TableLinkUpdate(BaseModel):
    """Request model for updating a table link."""

    role: Optional[TableRole] = Field(default=None)
    primary_key: Optional[list[str]] = Field(default=None)
    position_x: Optional[float] = Field(default=None)
    position_y: Optional[float] = Field(default=None)


class TableLink(BaseModel):
    """Response model for a table link."""

    id: UUID
    entity_id: UUID
    table_identifier: str
    alias: str
    role: TableRole
    primary_key: list[str]
    position_x: float
    position_y: float
    created_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Relationship Models
# ============================================================================


class RelationshipCreate(BaseModel):
    """Request model for creating a relationship."""

    source_table_id: UUID = Field(..., description="Source table link ID")
    target_table_id: UUID = Field(..., description="Target table link ID")
    source_columns: list[str] = Field(..., min_length=1, description="Join columns from source")
    target_columns: list[str] = Field(..., min_length=1, description="Join columns from target")
    join_type: JoinType = Field(default=JoinType.LEFT, description="SQL join type")
    cardinality: Cardinality = Field(default=Cardinality.MANY_TO_ONE, description="Relationship cardinality")

    @field_validator("source_columns", "target_columns")
    @classmethod
    def validate_column_count_match(cls, v: list[str]) -> list[str]:
        """Validate columns are not empty."""
        if len(v) == 0:
            raise ValueError("At least one column required")
        return v


class RelationshipUpdate(BaseModel):
    """Request model for updating a relationship."""

    source_columns: Optional[list[str]] = Field(default=None)
    target_columns: Optional[list[str]] = Field(default=None)
    join_type: Optional[JoinType] = Field(default=None)
    cardinality: Optional[Cardinality] = Field(default=None)


class Relationship(BaseModel):
    """Response model for a relationship."""

    id: UUID
    entity_id: UUID
    source_table_id: UUID
    target_table_id: UUID
    source_columns: list[str]
    target_columns: list[str]
    join_type: JoinType
    cardinality: Cardinality
    created_at: datetime

    class Config:
        from_attributes = True


class RelationshipSuggestion(BaseModel):
    """Auto-detected relationship suggestion."""

    source_table_id: UUID
    target_table_id: UUID
    source_column: str
    target_column: str
    confidence: float = Field(ge=0, le=1, description="Confidence score 0-1")
    reason: str = Field(description="Why this relationship was suggested")


# ============================================================================
# Field Models
# ============================================================================


class FieldCreate(BaseModel):
    """Request model for creating a field."""

    name: str = Field(..., min_length=1, max_length=128, description="Field name")
    display_name: str = Field(..., min_length=1, max_length=256, description="Human-readable name")
    description: Optional[str] = Field(default=None)
    source_table_id: Optional[UUID] = Field(default=None, description="Source table link ID (required for column fields)")
    source_column: Optional[str] = Field(default=None, max_length=128, description="Physical column name (required for column fields)")
    expression: Optional[str] = Field(default=None, description="SQL expression for computed fields (e.g., CONCAT(alias.col1, ' ', alias.col2))")
    data_type: str = Field(..., description="Iceberg data type")
    is_dimension: bool = Field(default=False, description="Groupable field")
    is_visible: bool = Field(default=True, description="Visible in UI")
    format: Optional[str] = Field(default=None, max_length=50, description="Display format")
    sort_order: int = Field(default=0, description="Display order")

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        """Validate field name format."""
        return validate_identifier(v, "field name")

    @model_validator(mode="after")
    def validate_source_or_expression(self) -> "FieldCreate":
        """Ensure either source_column or expression is provided."""
        has_source = self.source_table_id is not None and self.source_column is not None
        has_expression = self.expression is not None
        if not has_source and not has_expression:
            raise ValueError("Either (source_table_id + source_column) or expression must be provided")
        return self


class FieldUpdate(BaseModel):
    """Request model for updating a field."""

    display_name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    description: Optional[str] = Field(default=None)
    expression: Optional[str] = Field(default=None, description="SQL expression for computed fields")
    is_dimension: Optional[bool] = Field(default=None)
    is_visible: Optional[bool] = Field(default=None)
    format: Optional[str] = Field(default=None, max_length=50)
    sort_order: Optional[int] = Field(default=None)


class FieldReorder(BaseModel):
    """Request model for reordering fields."""

    field_ids: list[UUID] = Field(..., description="Field IDs in desired order")


class FieldModel(BaseModel):
    """Response model for a field."""

    id: UUID
    entity_id: UUID
    name: str
    display_name: str
    description: Optional[str] = None
    source_table_id: Optional[UUID] = None
    source_column: Optional[str] = None
    expression: Optional[str] = None
    data_type: str
    is_dimension: bool
    is_visible: bool
    format: Optional[str] = None
    sort_order: int
    created_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Metric Models
# ============================================================================


class MetricCreate(BaseModel):
    """Request model for creating a metric."""

    name: str = Field(..., min_length=1, max_length=128, description="Metric name")
    display_name: str = Field(..., min_length=1, max_length=256, description="Human-readable name")
    description: Optional[str] = Field(default=None)
    expression: str = Field(..., min_length=1, description="Metric expression")
    data_type: str = Field(default="double", description="Result data type")
    format: Optional[str] = Field(default=None, max_length=50, description="Display format")
    aggregation: MetricAggregation = Field(default=MetricAggregation.SUM)
    is_additive: bool = Field(default=True, description="Can be summed across dimensions")
    filters: Optional[dict] = Field(default=None, description="Default filters")
    sort_order: int = Field(default=0, description="Display order")

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        """Validate metric name format."""
        return validate_identifier(v, "metric name")


class MetricUpdate(BaseModel):
    """Request model for updating a metric."""

    display_name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    description: Optional[str] = Field(default=None)
    expression: Optional[str] = Field(default=None, min_length=1)
    data_type: Optional[str] = Field(default=None)
    format: Optional[str] = Field(default=None, max_length=50)
    aggregation: Optional[MetricAggregation] = Field(default=None)
    is_additive: Optional[bool] = Field(default=None)
    filters: Optional[dict] = Field(default=None)
    sort_order: Optional[int] = Field(default=None)


class Metric(BaseModel):
    """Response model for a metric."""

    id: UUID
    entity_id: UUID
    name: str
    display_name: str
    description: Optional[str] = None
    expression: str
    data_type: str
    format: Optional[str] = None
    aggregation: MetricAggregation
    is_additive: bool
    filters: Optional[dict] = None
    depends_on: list[UUID] = []
    sort_order: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class MetricValidationResult(BaseModel):
    """Result of metric expression validation."""

    valid: bool
    sql: Optional[str] = None
    errors: list[str] = []
    warnings: list[str] = []
    referenced_columns: list[str] = []
    referenced_metrics: list[str] = []


class MetricPreviewResult(BaseModel):
    """Result of metric preview execution."""

    value: Optional[float] = None
    formatted_value: Optional[str] = None
    sample_size: int
    error: Optional[str] = None


# ============================================================================
# Generated View Models
# ============================================================================


class GeneratedView(BaseModel):
    """Response model for a generated view."""

    id: UUID
    domain_id: UUID
    entity_id: UUID
    view_identifier: str
    generated_sql: str
    schema_: list[dict] = Field(default_factory=list, serialization_alias="schema")
    version: int
    generated_at: datetime

    class Config:
        from_attributes = True
        populate_by_name = True


class GeneratedSql(BaseModel):
    """Generated SQL preview response."""

    entity_id: UUID
    entity_name: str
    view_identifier: str
    sql: str
    schema_: list[dict] = Field(default_factory=list, serialization_alias="schema")

    class Config:
        populate_by_name = True


# ============================================================================
# Version Models
# ============================================================================


class DomainVersion(BaseModel):
    """Response model for a domain version."""

    id: UUID
    domain_id: UUID
    version: int
    change_type: ChangeType
    change_reason: Optional[str] = None
    created_by: UUID
    created_by_name: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class DomainVersionHistory(BaseModel):
    """Version history response."""

    domain_id: UUID
    current_version: int
    versions: list[DomainVersion]


# ============================================================================
# Publishing Models
# ============================================================================


class PublishRequest(BaseModel):
    """Request model for publishing a domain."""

    change_reason: Optional[str] = Field(default=None, description="Reason for publishing")


class PublishResult(BaseModel):
    """Result of domain publish operation."""

    success: bool
    domain_id: UUID
    version: int
    views_created: list[str]
    views_updated: list[str]
    errors: list[str] = []


class RollbackRequest(BaseModel):
    """Request model for rolling back a domain."""

    reason: Optional[str] = Field(default=None, description="Reason for rollback")


# ============================================================================
# Export/Import Models
# ============================================================================


class EntityExport(BaseModel):
    """Entity data for export."""

    name: str
    display_name: str
    description: Optional[str] = None
    icon: Optional[str] = None
    color: Optional[str] = None
    position_x: float
    position_y: float
    table_links: list[dict]
    relationships: list[dict]
    fields: list[dict]
    metrics: list[dict]


class DomainExport(BaseModel):
    """Full domain export data."""

    name: str
    namespace: str
    display_name: str
    description: Optional[str] = None
    catalog: str
    visibility: DomainVisibility
    entities: list[EntityExport]
    version: int
    exported_at: datetime


class DomainImport(BaseModel):
    """Request model for importing a domain."""

    data: DomainExport
    target_catalog: Optional[str] = Field(default=None, description="Override catalog")
    target_namespace: Optional[str] = Field(default=None, description="Override namespace")


# ============================================================================
# Available Tables (for UI sidebar)
# ============================================================================


class TableInfo(BaseModel):
    """Information about an available table for linking."""

    identifier: str = Field(description="Full table path (catalog.namespace.table)")
    catalog: str
    namespace: str
    name: str
    column_count: int = 0
    row_count: Optional[int] = None


class AvailableTablesResponse(BaseModel):
    """Response for available tables in a catalog."""

    catalog: str
    tables: list[TableInfo]
