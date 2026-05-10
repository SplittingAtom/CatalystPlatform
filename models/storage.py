"""Storage bucket configuration models for multi-bucket S3 routing."""

from datetime import datetime
from enum import Enum
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class StorageTier(str, Enum):
    """Storage quality tier."""

    SANDBOX = "sandbox"
    BRONZE = "bronze"
    SILVER = "silver"
    GOLD = "gold"


class BucketStatus(str, Enum):
    """Bucket operational status."""

    ACTIVE = "active"
    READONLY = "readonly"
    DISABLED = "disabled"
    ARCHIVE = "archive"


class StorageCategory(str, Enum):
    """Storage category distinguishing bucket purpose."""

    ICEBERG = "iceberg"
    LOGS = "logs"
    UNSTRUCTURED = "unstructured"


# ============================================================================
# Storage Bucket Models
# ============================================================================


class StorageBucketBase(BaseModel):
    """Base model for storage bucket configuration."""

    name: str = Field(
        ..., min_length=1, max_length=100, description="Human-friendly bucket name"
    )
    bucket_name: str = Field(
        ..., min_length=1, max_length=255, description="Actual S3 bucket name"
    )
    endpoint: str = Field(..., description="S3 endpoint URL")
    region: str = Field(default="us-east-1", description="S3 region")
    tiers: list[StorageTier] = Field(
        default=[], description="Quality tiers this bucket serves (empty = no tier routing)"
    )
    priority: int = Field(
        default=100, ge=1, le=1000, description="Routing priority (lower = higher)"
    )
    warehouse_prefix: str = Field(
        default="warehouse", description="Path prefix within bucket"
    )
    description: Optional[str] = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("bucket_name")
    @classmethod
    def validate_bucket_name(cls, v: str) -> str:
        import re

        # Allow single char or standard bucket naming
        if not re.match(r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$", v):
            raise ValueError(
                "Bucket name must be lowercase, start/end with alphanumeric, "
                "contain only a-z, 0-9, ., -"
            )
        return v


class StorageBucketCreate(StorageBucketBase):
    """Model for creating a new storage bucket."""

    access_key_id: Optional[str] = Field(
        default=None, description="S3 access key (null = use default from environment)"
    )
    secret_access_key: Optional[str] = Field(
        default=None, description="S3 secret key (null = use default from environment)"
    )
    is_default: bool = Field(default=False, description="Set as default fallback bucket")
    category: StorageCategory = Field(
        default=StorageCategory.ICEBERG,
        description="Storage category (iceberg, logs, unstructured)",
    )


class StorageBucketUpdate(BaseModel):
    """Model for updating a storage bucket."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    tiers: Optional[list[StorageTier]] = None
    priority: Optional[int] = Field(default=None, ge=1, le=1000)
    status: Optional[BucketStatus] = None
    warehouse_prefix: Optional[str] = None
    is_default: Optional[bool] = None
    description: Optional[str] = None
    metadata: Optional[dict[str, Any]] = None
    change_reason: Optional[str] = None


class StorageBucket(StorageBucketBase):
    """Full storage bucket model with all fields."""

    id: UUID
    status: BucketStatus = BucketStatus.ACTIVE
    is_default: bool = False
    category: StorageCategory = StorageCategory.ICEBERG
    created_at: datetime
    updated_at: datetime

    # Credentials masked in responses
    has_custom_credentials: bool = False

    class Config:
        from_attributes = True


class StorageBucketWithCredentials(StorageBucket):
    """Storage bucket with decrypted credentials (internal use only)."""

    access_key_id: Optional[str] = None
    secret_access_key: Optional[str] = None


# ============================================================================
# Namespace Override Models
# ============================================================================


class NamespaceBucketOverrideCreate(BaseModel):
    """Create a namespace bucket override."""

    namespace_pattern: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Glob pattern like 'sales.*' or 'analytics.gold.*'",
    )
    bucket_id: UUID
    priority: int = Field(default=50, ge=1, le=100)
    description: Optional[str] = None

    @field_validator("namespace_pattern")
    @classmethod
    def validate_namespace_pattern(cls, v: str) -> str:
        import re

        # Only allow alphanumeric, dots, asterisks, underscores (safe for SQL LIKE)
        if not re.match(r"^[a-zA-Z0-9._*]+$", v):
            raise ValueError(
                "Namespace pattern can only contain letters, numbers, dots, "
                "underscores, and asterisks"
            )
        # Pattern must start with alphanumeric
        if not v[0].isalnum():
            raise ValueError("Namespace pattern must start with a letter or number")
        return v


class NamespaceBucketOverride(BaseModel):
    """Namespace-specific bucket assignment."""

    id: int
    namespace_pattern: str
    bucket_id: UUID
    bucket_name: Optional[str] = None  # Populated from join
    priority: int
    description: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Bucket Resolution Models
# ============================================================================


class BucketResolution(BaseModel):
    """Result of bucket resolution for a namespace/tier combination."""

    bucket_id: UUID
    bucket_name: str
    endpoint: str
    warehouse_prefix: str
    warehouse_path: str  # Computed: s3://{bucket_name}/{warehouse_prefix}
    region: str
    resolution_method: str  # "override", "tier", or "default"

    # Optional credentials (only populated internally)
    access_key_id: Optional[str] = None
    secret_access_key: Optional[str] = None


# ============================================================================
# History Models
# ============================================================================


class StorageBucketHistoryItem(BaseModel):
    """History entry for bucket configuration changes."""

    id: int
    bucket_id: UUID
    version: int
    change_type: str
    changed_by: str
    changed_at: datetime
    change_reason: Optional[str]
    previous_config: Optional[dict[str, Any]]
    new_config: Optional[dict[str, Any]]

    class Config:
        from_attributes = True


# ============================================================================
# Response Models
# ============================================================================


class StorageBucketListResponse(BaseModel):
    """Response model for listing storage buckets."""

    buckets: list[StorageBucket]
    total: int


class NamespaceOverrideListResponse(BaseModel):
    """Response model for listing namespace overrides."""

    overrides: list[NamespaceBucketOverride]
    total: int


class BucketConnectivityTestResult(BaseModel):
    """Result of testing bucket connectivity."""

    success: bool
    message: str
    latency_ms: Optional[float] = None
    bucket_exists: Optional[bool] = None
    can_read: Optional[bool] = None
    can_write: Optional[bool] = None


class ConnectionTestRequest(BaseModel):
    """Request model for testing S3 connection without creating a bucket."""

    bucket_name: str = Field(..., min_length=1, max_length=255, description="S3 bucket name")
    endpoint: str = Field(..., description="S3 endpoint URL")
    region: str = Field(default="us-east-1", description="S3 region")
    warehouse_prefix: str = Field(default="warehouse", description="Path prefix within bucket")
    access_key_id: Optional[str] = Field(
        default=None, description="S3 access key (null = use default from environment)"
    )
    secret_access_key: Optional[str] = Field(
        default=None, description="S3 secret key (null = use default from environment)"
    )


class StorageStatusResponse(BaseModel):
    """Storage system status response."""

    multi_bucket_enabled: bool
    bucket_count: int
    default_bucket: Optional[str] = None
    tier_coverage: dict[str, bool]  # Which tiers have buckets configured


VALID_LOG_SOURCES = {
    "scheduled_jobs",
    "reactor_workloads",
    "function_executions",
    "pipeline_runs",
}


class LogsStorageConfig(BaseModel):
    """Configuration for workload logs storage."""

    configured: bool = False
    bucket_id: Optional[UUID] = None
    bucket_name: Optional[str] = None
    retention_days: int = Field(default=90, ge=1, le=3650)
    log_format: Literal["jsonl", "json", "csv"] = "jsonl"
    compression: Literal["gzip", "zstd", "none"] = "gzip"
    partition_by: Literal["date", "hour", "month"] = "date"
    sources: dict[str, bool] = Field(
        default_factory=lambda: {
            "scheduled_jobs": True,
            "reactor_workloads": True,
            "function_executions": True,
            "pipeline_runs": False,
        }
    )


class LogsStorageConfigUpdate(BaseModel):
    """Update model for workload logs storage configuration."""

    retention_days: Optional[int] = Field(default=None, ge=1, le=3650)
    log_format: Optional[Literal["jsonl", "json", "csv"]] = None
    compression: Optional[Literal["gzip", "zstd", "none"]] = None
    partition_by: Optional[Literal["date", "hour", "month"]] = None
    sources: Optional[dict[str, bool]] = None

    @field_validator("sources")
    @classmethod
    def validate_sources(cls, v: Optional[dict[str, bool]]) -> Optional[dict[str, bool]]:
        if v is None:
            return v
        unknown = set(v.keys()) - VALID_LOG_SOURCES
        if unknown:
            raise ValueError(f"Unknown source keys: {unknown}")
        return v


class UnstructuredStorageConfig(BaseModel):
    """Configuration for unstructured data storage."""

    configured: bool = False
    bucket_id: Optional[UUID] = None
    bucket_name: Optional[str] = None
    max_file_size_mb: int = Field(default=500, ge=1, le=10240)
    allowed_extensions: list[str] = Field(
        default_factory=lambda: ["pdf", "csv", "json", "png", "jpg", "parquet", "zip"]
    )
    public_read: bool = False


class UnstructuredStorageConfigUpdate(BaseModel):
    """Update model for unstructured data storage configuration."""

    max_file_size_mb: Optional[int] = Field(default=None, ge=1, le=10240)
    allowed_extensions: Optional[list[str]] = None
    public_read: Optional[bool] = None

    @field_validator("allowed_extensions")
    @classmethod
    def validate_extensions(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        if v is None:
            return v
        import re

        if len(v) > 100:
            raise ValueError("Maximum 100 extensions allowed")
        for ext in v:
            if not re.match(r"^[a-zA-Z0-9]{1,20}$", ext):
                raise ValueError(
                    f"Invalid extension '{ext}': must be 1-20 alphanumeric characters"
                )
        return [e.lower() for e in v]


# ============================================================================
# S3 File Browser Models
# ============================================================================


class FormattedSize(BaseModel):
    """Human-readable size representation."""

    value: float
    unit: str  # B, KB, MB, GB, TB
    formatted: str  # e.g., "1.23 GB"


class BucketFolder(BaseModel):
    """Virtual folder in S3 (common prefix)."""

    name: str  # Display name (last segment)
    prefix: str  # Full prefix for navigation


class BucketObject(BaseModel):
    """S3 object metadata."""

    key: str  # Full object key
    name: str  # Display name (last segment)
    size: int  # Size in bytes
    size_formatted: FormattedSize
    last_modified: datetime
    etag: str  # Content hash
    storage_class: str  # STANDARD, GLACIER, etc.


class BucketMetrics(BaseModel):
    """Bucket-level metrics for browser display."""

    total_bytes: int
    total_objects: int
    size: FormattedSize
    tiers: list[StorageTier]
    status: BucketStatus


class BrowseBucketResponse(BaseModel):
    """Response for browsing S3 bucket contents."""

    bucket_id: str
    bucket_name: str  # S3 bucket name
    display_name: str  # Human-friendly name
    prefix: str  # Current prefix being viewed

    # Bucket-level metrics
    metrics: BucketMetrics

    # Directory contents
    folders: list[BucketFolder]  # Common prefixes (virtual folders)
    objects: list[BucketObject]  # Actual S3 objects

    # Pagination
    is_truncated: bool
    next_continuation_token: Optional[str] = None
    key_count: int  # Items in this response


# ============================================================================
# Iceberg Table Discovery (Scan & Adopt)
# ============================================================================


class DiscoveredIcebergTable(BaseModel):
    """A table discovered in a bucket via metadata.json scan."""

    namespace: str = Field(..., description="Dotted namespace derived from S3 path")
    table_name: str
    metadata_location: str = Field(..., description="s3://... URL of current metadata.json")
    size_bytes: int = 0
    last_modified: Optional[datetime] = None
    already_registered: bool = Field(
        default=False,
        description="True if this identifier is already present in the Iceberg catalog",
    )
    metadata_scan_partial: bool = Field(
        default=False,
        description=(
            "True if the metadata/ directory was not fully scanned before the "
            "per-table budget expired. The reported metadata_location is the "
            "latest version seen so far and may be older than the true current "
            "snapshot."
        ),
    )


class ScanIcebergTablesResponse(BaseModel):
    """Result of scanning a bucket for Iceberg tables."""

    bucket_id: UUID
    bucket_name: str
    warehouse_prefix: str
    total_discovered: int
    already_registered_count: int
    new_count: int
    tables: list[DiscoveredIcebergTable]


class AdoptIcebergTableItem(BaseModel):
    """Single table to adopt (register) into the catalog."""

    namespace: str = Field(..., description="Dotted namespace, e.g. 'baseball.mlb'")
    table_name: str
    metadata_location: str


class AdoptIcebergTablesRequest(BaseModel):
    """Request body for adopting multiple discovered tables."""

    tables: list[AdoptIcebergTableItem] = Field(..., min_length=1)


class AdoptIcebergTableResult(BaseModel):
    """Per-table outcome of an adopt operation."""

    identifier: str = Field(..., description="Fully-qualified identifier 'catalog.namespace.table'")
    success: bool
    error: Optional[str] = None


class AdoptIcebergTablesResponse(BaseModel):
    """Result of an adopt operation."""

    adopted_count: int
    failed_count: int
    results: list[AdoptIcebergTableResult]
