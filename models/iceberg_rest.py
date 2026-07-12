"""Pydantic models for Iceberg REST Catalog API.

These models implement the Apache Iceberg REST Catalog specification.
Reference: https://iceberg.apache.org/spec/#rest-catalog
"""

from datetime import datetime
from enum import Enum
from typing import Any, Optional, Union

from pydantic import BaseModel, Field


# ============================================================================
# Enums
# ============================================================================


class IcebergType(str, Enum):
    """Iceberg primitive types."""

    BOOLEAN = "boolean"
    INT = "int"
    LONG = "long"
    FLOAT = "float"
    DOUBLE = "double"
    DECIMAL = "decimal"
    DATE = "date"
    TIME = "time"
    TIMESTAMP = "timestamp"
    TIMESTAMPTZ = "timestamptz"
    STRING = "string"
    UUID = "uuid"
    FIXED = "fixed"
    BINARY = "binary"


class SortDirection(str, Enum):
    """Sort order direction."""

    ASC = "asc"
    DESC = "desc"


class NullOrder(str, Enum):
    """Null value sort order."""

    NULLS_FIRST = "nulls-first"
    NULLS_LAST = "nulls-last"


class SnapshotOperation(str, Enum):
    """Snapshot operation type."""

    APPEND = "append"
    REPLACE = "replace"
    OVERWRITE = "overwrite"
    DELETE = "delete"


# ============================================================================
# Schema Models
# ============================================================================


class IcebergFieldType(BaseModel):
    """Represents an Iceberg type (primitive or complex)."""

    # For primitives, this is the type name
    type: str

    # For struct types
    fields: Optional[list["IcebergNestedField"]] = None

    # For list types. Per the spec, element/key/value types are either a
    # primitive type string ("string") or a nested type object.
    element_id: Optional[int] = Field(default=None, alias="element-id")
    element: Optional[Union[str, "IcebergFieldType"]] = None
    element_required: Optional[bool] = Field(default=None, alias="element-required")

    # For map types
    key_id: Optional[int] = Field(default=None, alias="key-id")
    key: Optional[Union[str, "IcebergFieldType"]] = None
    value_id: Optional[int] = Field(default=None, alias="value-id")
    value: Optional[Union[str, "IcebergFieldType"]] = None
    value_required: Optional[bool] = Field(default=None, alias="value-required")

    class Config:
        populate_by_name = True


class IcebergNestedField(BaseModel):
    """Represents a field in an Iceberg schema."""

    id: int
    name: str
    required: bool
    type: Union[str, IcebergFieldType]
    doc: Optional[str] = None

    class Config:
        populate_by_name = True


class IcebergSchema(BaseModel):
    """Iceberg table schema."""

    type: str = "struct"
    schema_id: int = Field(alias="schema-id")
    identifier_field_ids: Optional[list[int]] = Field(
        default=None, alias="identifier-field-ids"
    )
    fields: list[IcebergNestedField]

    class Config:
        populate_by_name = True


# ============================================================================
# Partition Spec Models
# ============================================================================


class IcebergPartitionField(BaseModel):
    """Represents a field in a partition spec."""

    field_id: int = Field(alias="field-id")
    source_id: int = Field(alias="source-id")
    name: str
    transform: str  # identity, bucket[N], truncate[N], year, month, day, hour, void

    class Config:
        populate_by_name = True


class IcebergPartitionSpec(BaseModel):
    """Iceberg partition specification."""

    spec_id: int = Field(alias="spec-id")
    fields: list[IcebergPartitionField]

    class Config:
        populate_by_name = True


# ============================================================================
# Sort Order Models
# ============================================================================


class IcebergSortField(BaseModel):
    """Represents a field in a sort order."""

    source_id: int = Field(alias="source-id")
    transform: str
    direction: SortDirection
    null_order: NullOrder = Field(alias="null-order")

    class Config:
        populate_by_name = True


class IcebergSortOrder(BaseModel):
    """Iceberg sort order specification."""

    order_id: int = Field(alias="order-id")
    fields: list[IcebergSortField]

    class Config:
        populate_by_name = True


# ============================================================================
# Snapshot Models
# ============================================================================


class IcebergSnapshotSummary(BaseModel):
    """Snapshot summary with operation details."""

    operation: str
    added_data_files: Optional[str] = Field(default=None, alias="added-data-files")
    deleted_data_files: Optional[str] = Field(default=None, alias="deleted-data-files")
    added_records: Optional[str] = Field(default=None, alias="added-records")
    deleted_records: Optional[str] = Field(default=None, alias="deleted-records")

    model_config = {"extra": "allow", "populate_by_name": True}


class IcebergSnapshot(BaseModel):
    """Iceberg table snapshot."""

    snapshot_id: int = Field(alias="snapshot-id")
    parent_snapshot_id: Optional[int] = Field(default=None, alias="parent-snapshot-id")
    sequence_number: Optional[int] = Field(default=None, alias="sequence-number")
    timestamp_ms: int = Field(alias="timestamp-ms")
    manifest_list: Optional[str] = Field(default=None, alias="manifest-list")
    summary: Optional[IcebergSnapshotSummary] = None
    schema_id: Optional[int] = Field(default=None, alias="schema-id")

    class Config:
        populate_by_name = True


class IcebergSnapshotRef(BaseModel):
    """Reference to a snapshot (branch or tag)."""

    snapshot_id: int = Field(alias="snapshot-id")
    type: str  # "branch" or "tag"
    max_ref_age_ms: Optional[int] = Field(default=None, alias="max-ref-age-ms")
    max_snapshot_age_ms: Optional[int] = Field(default=None, alias="max-snapshot-age-ms")
    min_snapshots_to_keep: Optional[int] = Field(
        default=None, alias="min-snapshots-to-keep"
    )

    class Config:
        populate_by_name = True


# ============================================================================
# Table Metadata Models
# ============================================================================


class IcebergTableMetadata(BaseModel):
    """Full Iceberg table metadata."""

    format_version: int = Field(alias="format-version")
    table_uuid: str = Field(alias="table-uuid")
    location: str
    last_sequence_number: Optional[int] = Field(
        default=None, alias="last-sequence-number"
    )
    last_updated_ms: int = Field(alias="last-updated-ms")
    last_column_id: int = Field(alias="last-column-id")
    current_schema_id: int = Field(alias="current-schema-id")
    schemas: list[IcebergSchema]
    default_spec_id: int = Field(alias="default-spec-id")
    partition_specs: list[IcebergPartitionSpec] = Field(alias="partition-specs")
    last_partition_id: int = Field(alias="last-partition-id")
    default_sort_order_id: int = Field(alias="default-sort-order-id")
    sort_orders: list[IcebergSortOrder] = Field(alias="sort-orders")
    properties: dict[str, str] = Field(default_factory=dict)
    current_snapshot_id: Optional[int] = Field(
        default=None, alias="current-snapshot-id"
    )
    snapshots: Optional[list[IcebergSnapshot]] = None
    snapshot_log: Optional[list[dict[str, Any]]] = Field(
        default=None, alias="snapshot-log"
    )
    metadata_log: Optional[list[dict[str, Any]]] = Field(
        default=None, alias="metadata-log"
    )
    refs: Optional[dict[str, IcebergSnapshotRef]] = None

    class Config:
        populate_by_name = True


# ============================================================================
# API Request/Response Models
# ============================================================================


class CatalogConfigResponse(BaseModel):
    """Response for GET /v1/config."""

    defaults: dict[str, str] = Field(default_factory=dict)
    overrides: dict[str, str] = Field(default_factory=dict)
    endpoints: list[str] | None = Field(
        default=None,
        description="List of supported Iceberg REST Catalog endpoints",
    )


class ListNamespacesResponse(BaseModel):
    """Response for GET /v1/{prefix}/namespaces."""

    namespaces: list[list[str]]
    next_page_token: Optional[str] = Field(default=None, alias="next-page-token")

    class Config:
        populate_by_name = True


class CreateNamespaceRequest(BaseModel):
    """Request for POST /v1/{prefix}/namespaces."""

    namespace: list[str]
    properties: dict[str, str] = Field(default_factory=dict)


class NamespaceResponse(BaseModel):
    """Response for GET /v1/{prefix}/namespaces/{namespace}."""

    namespace: list[str]
    properties: dict[str, str] = Field(default_factory=dict)


class UpdateNamespacePropertiesRequest(BaseModel):
    """Request for POST /v1/{prefix}/namespaces/{namespace}/properties."""

    removals: list[str] = Field(default_factory=list)
    updates: dict[str, str] = Field(default_factory=dict)


class UpdateNamespacePropertiesResponse(BaseModel):
    """Response for POST /v1/{prefix}/namespaces/{namespace}/properties."""

    updated: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)


class ListTablesResponse(BaseModel):
    """Response for GET /v1/{prefix}/namespaces/{namespace}/tables."""

    identifiers: list[dict[str, Any]]  # [{namespace: [...], name: "..."}]
    next_page_token: Optional[str] = Field(default=None, alias="next-page-token")

    class Config:
        populate_by_name = True


class CreateTableRequest(BaseModel):
    """Request for POST /v1/{prefix}/namespaces/{namespace}/tables."""

    name: str
    location: Optional[str] = None
    schema_: IcebergSchema = Field(alias="schema")
    partition_spec: Optional[IcebergPartitionSpec] = Field(
        default=None, alias="partition-spec"
    )
    write_order: Optional[IcebergSortOrder] = Field(default=None, alias="write-order")
    stage_create: bool = Field(default=False, alias="stage-create")
    format_version: Optional[int] = Field(default=None, alias="format-version")
    properties: dict[str, str] = Field(default_factory=dict)

    class Config:
        populate_by_name = True


class LoadTableResponse(BaseModel):
    """Response for GET /v1/{prefix}/namespaces/{namespace}/tables/{table}.

    This is the CRITICAL response that must include S3 credentials for Rust
    to read Parquet files directly from S3.
    """

    metadata_location: str = Field(alias="metadata-location")
    metadata: IcebergTableMetadata
    config: dict[str, str] = Field(default_factory=dict)  # S3 credentials go here

    class Config:
        populate_by_name = True


class TableExistsResponse(BaseModel):
    """Response for HEAD /v1/{prefix}/namespaces/{namespace}/tables/{table}."""

    exists: bool


class UpdateTableRequest(BaseModel):
    """Request for POST /v1/{prefix}/namespaces/{namespace}/tables/{table}."""

    identifier: Optional[dict[str, Any]] = None  # Table identifier
    requirements: list[dict[str, Any]] = Field(default_factory=list)  # Preconditions
    updates: list[dict[str, Any]] = Field(default_factory=list)  # Schema/spec changes


class UpdateTableResponse(BaseModel):
    """Response for POST /v1/{prefix}/namespaces/{namespace}/tables/{table}."""

    metadata_location: str = Field(alias="metadata-location")
    metadata: IcebergTableMetadata

    class Config:
        populate_by_name = True


class RenameTableRequest(BaseModel):
    """Request for POST /v1/{prefix}/tables/rename."""

    source: dict[str, Any]  # {namespace: [...], name: "..."}
    destination: dict[str, Any]  # {namespace: [...], name: "..."}


class RegisterTableRequest(BaseModel):
    """Request for POST /v1/{prefix}/namespaces/{namespace}/register."""

    name: str
    metadata_location: str = Field(alias="metadata-location")

    class Config:
        populate_by_name = True


# ============================================================================
# Error Models
# ============================================================================


class IcebergErrorResponse(BaseModel):
    """Standard error response format."""

    error: dict[str, Any]  # {message: "...", type: "...", code: 400}


class IcebergError(BaseModel):
    """Error detail."""

    message: str
    type: str
    code: int


# ============================================================================
# Report Metrics Models (optional endpoints)
# ============================================================================


class ReportMetricsRequest(BaseModel):
    """Request for POST /v1/{prefix}/namespaces/{namespace}/tables/{table}/metrics."""

    report_type: str = Field(alias="report-type")
    table_name: str = Field(alias="table-name")
    snapshot_id: int = Field(alias="snapshot-id")
    filter: Optional[dict[str, Any]] = None
    schema_id: int = Field(alias="schema-id")
    projected_field_ids: list[int] = Field(
        default_factory=list, alias="projected-field-ids"
    )
    projected_field_names: list[str] = Field(
        default_factory=list, alias="projected-field-names"
    )
    metrics: dict[str, Any] = Field(default_factory=dict)
    metadata: Optional[dict[str, Any]] = None

    class Config:
        populate_by_name = True


# ============================================================================
# Iceberg REST View Models (Iceberg View Spec)
# ============================================================================


class SQLViewRepresentation(BaseModel):
    """SQL view representation per Iceberg View spec."""

    type: str = "sql"
    sql: str
    dialect: str = "duckdb"


class IcebergViewVersion(BaseModel):
    """Iceberg view version."""

    version_id: int = Field(alias="version-id")
    timestamp_ms: int = Field(alias="timestamp-ms")
    schema_id: int = Field(alias="schema-id")
    summary: dict[str, str] = Field(default_factory=dict)
    representations: list[SQLViewRepresentation]
    default_catalog: Optional[str] = Field(default=None, alias="default-catalog")
    default_namespace: Optional[list[str]] = Field(
        default=None, alias="default-namespace"
    )

    class Config:
        populate_by_name = True


class ViewVersionLogEntry(BaseModel):
    """Version log entry for a view."""

    version_id: int = Field(alias="version-id")
    timestamp_ms: int = Field(alias="timestamp-ms")

    class Config:
        populate_by_name = True


class IcebergViewMetadata(BaseModel):
    """Full Iceberg view metadata per View spec."""

    view_uuid: str = Field(alias="view-uuid")
    format_version: int = Field(default=1, alias="format-version")
    location: str
    current_version_id: int = Field(alias="current-version-id")
    versions: list[IcebergViewVersion]
    version_log: list[ViewVersionLogEntry] = Field(
        default_factory=list, alias="version-log"
    )
    schemas: list[IcebergSchema]
    properties: dict[str, str] = Field(default_factory=dict)

    class Config:
        populate_by_name = True


class LoadViewResponse(BaseModel):
    """Response for GET /v1/{prefix}/namespaces/{namespace}/views/{view}."""

    metadata_location: str = Field(alias="metadata-location")
    metadata: IcebergViewMetadata
    config: dict[str, str] = Field(default_factory=dict)

    class Config:
        populate_by_name = True


class CreateViewRequest(BaseModel):
    """Request for POST /v1/{prefix}/namespaces/{namespace}/views."""

    name: str
    location: Optional[str] = None
    schema_: IcebergSchema = Field(alias="schema")
    view_version: IcebergViewVersion = Field(alias="view-version")
    properties: dict[str, str] = Field(default_factory=dict)

    class Config:
        populate_by_name = True


# ============================================================================
# Scan Planning Models (Iceberg REST Catalog v1.6+)
# ============================================================================


class PlanStatus(str, Enum):
    """Status of a scan plan."""

    COMPLETED = "completed"
    SUBMITTED = "submitted"
    CANCELLED = "cancelled"
    FAILED = "failed"


class PlanTableScanRequest(BaseModel):
    """Request body for POST /v1/{prefix}/namespaces/{ns}/tables/{table}/plan."""

    snapshot_id: Optional[int] = Field(default=None, alias="snapshot-id")
    start_snapshot_id: Optional[int] = Field(default=None, alias="start-snapshot-id")
    end_snapshot_id: Optional[int] = Field(default=None, alias="end-snapshot-id")
    select: Optional[list[str]] = None
    filter: Optional[dict[str, Any]] = None
    case_sensitive: bool = Field(default=True, alias="case-sensitive")
    use_snapshot_schema: bool = Field(default=False, alias="use-snapshot-schema")
    stats_fields: Optional[list[str]] = Field(default=None, alias="stats-fields")

    class Config:
        populate_by_name = True


class DataFileInfo(BaseModel):
    """Serialized DataFile metadata from an Iceberg manifest."""

    content: str = "data"
    file_path: str = Field(alias="file-path")
    file_format: str = Field(alias="file-format")
    spec_id: int = Field(alias="spec-id")
    record_count: int = Field(alias="record-count")
    file_size_in_bytes: int = Field(alias="file-size-in-bytes")
    partition: Optional[dict[str, Any]] = None
    column_sizes: Optional[dict[str, int]] = Field(default=None, alias="column-sizes")
    value_counts: Optional[dict[str, int]] = Field(
        default=None, alias="value-counts"
    )
    null_value_counts: Optional[dict[str, int]] = Field(
        default=None, alias="null-value-counts"
    )
    lower_bounds: Optional[dict[str, str]] = Field(
        default=None, alias="lower-bounds"
    )
    upper_bounds: Optional[dict[str, str]] = Field(
        default=None, alias="upper-bounds"
    )
    split_offsets: Optional[list[int]] = Field(
        default=None, alias="split-offsets"
    )

    class Config:
        populate_by_name = True


class FileScanTaskResponse(BaseModel):
    """A single file scan task in a plan response."""

    data_file: DataFileInfo = Field(alias="data-file")
    delete_file_references: Optional[list[int]] = Field(
        default=None, alias="delete-file-references"
    )
    residual_filter: Optional[dict] = Field(
        default=None, alias="residual-filter"
    )

    class Config:
        populate_by_name = True


class PlanTableScanResponse(BaseModel):
    """Response for POST /v1/{prefix}/namespaces/{ns}/tables/{table}/plan."""

    status: str = "completed"
    file_scan_tasks: list[FileScanTaskResponse] = Field(alias="file-scan-tasks")
    delete_files: list[DataFileInfo] = Field(
        default_factory=list, alias="delete-files"
    )
    plan_tasks: list[str] = Field(default_factory=list, alias="plan-tasks")
    storage_credentials: Optional[list[dict]] = Field(
        default=None, alias="storage-credentials"
    )

    class Config:
        populate_by_name = True


class FetchScanTasksRequest(BaseModel):
    """Request body for POST /v1/{prefix}/namespaces/{ns}/tables/{table}/tasks."""

    plan_task: str = Field(alias="plan-task")

    class Config:
        populate_by_name = True


# Rebuild models to handle forward references
IcebergFieldType.model_rebuild()
