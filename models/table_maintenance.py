"""Pydantic models for Iceberg table maintenance operations."""

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


def _utc_now() -> datetime:
    """Get current UTC time. Helper for Pydantic default_factory."""
    return datetime.now(timezone.utc)


class MaintenanceOperationType(str, Enum):
    """Types of maintenance operations that can be run."""

    SNAPSHOT_EXPIRATION = "snapshot_expiration"
    HEALTH_ANALYSIS = "health_analysis"
    COMPACTION = "compaction"  # Future: when PyIceberg supports
    ORPHAN_CLEANUP = "orphan_cleanup"  # Future: when PyIceberg supports
    MANIFEST_REWRITE = "manifest_rewrite"  # Future: when PyIceberg supports
    FULL_MAINTENANCE = "full_maintenance"


class MaintenanceStatus(str, Enum):
    """Status of a maintenance operation."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class MaintenanceTriggerType(str, Enum):
    """How a maintenance operation was triggered."""

    API = "api"
    SCHEDULED = "scheduled"
    MANUAL = "manual"
    AUTO = "auto"


class ImprovementTagType(str, Enum):
    """Types of improvement recommendations."""

    NEEDS_SNAPSHOT_EXPIRATION = "needs_snapshot_expiration"
    SNAPSHOT_COUNT_WARNING = "snapshot_count_warning"
    SNAPSHOT_COUNT_CRITICAL = "snapshot_count_critical"
    OLD_SNAPSHOTS = "old_snapshots"
    # Future tags when PyIceberg supports these operations
    NEEDS_COMPACTION = "needs_compaction"
    NEEDS_ORPHAN_CLEANUP = "needs_orphan_cleanup"
    NEEDS_MANIFEST_REWRITE = "needs_manifest_rewrite"


# =============================================================================
# Table Metrics Models
# =============================================================================


class SnapshotMetrics(BaseModel):
    """Metrics about table snapshots."""

    count: int = 0
    oldest_timestamp_ms: Optional[int] = None
    newest_timestamp_ms: Optional[int] = None
    oldest_age_days: Optional[float] = None
    newest_age_days: Optional[float] = None
    current_snapshot_id: Optional[int] = None


class FileMetrics(BaseModel):
    """Metrics about table data files (estimated from metadata)."""

    # Note: These are estimates from metadata, not S3 scans
    estimated_data_files: Optional[int] = None
    estimated_total_size_bytes: Optional[int] = None
    partitions_count: Optional[int] = None


class TableMetrics(BaseModel):
    """Complete metrics for a table."""

    table_identifier: str
    namespace: str
    table_name: str
    snapshots: SnapshotMetrics = Field(default_factory=SnapshotMetrics)
    files: FileMetrics = Field(default_factory=FileMetrics)
    schema_field_count: int = 0
    partition_spec_id: Optional[int] = None
    format_version: int = 1
    collected_at: datetime = Field(default_factory=_utc_now)


# =============================================================================
# Improvement Tag Models
# =============================================================================


class ImprovementTag(BaseModel):
    """A recommendation for table improvement."""

    tag_type: ImprovementTagType
    severity: str = "info"  # info, warning, critical
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    actionable: bool = True
    operation_type: Optional[MaintenanceOperationType] = None


# =============================================================================
# Health Report Models
# =============================================================================


class TableHealthReport(BaseModel):
    """Complete health report for a table."""

    table_identifier: str
    namespace: str
    table_name: str
    metrics: TableMetrics
    tags: list[ImprovementTag] = Field(default_factory=list)
    health_score: int = Field(ge=0, le=100, default=100)
    analyzed_at: datetime = Field(default_factory=_utc_now)
    thresholds_used: dict[str, Any] = Field(default_factory=dict)


class CatalogHealthSummary(BaseModel):
    """Summary of health across all tables in the catalog."""

    total_tables: int = 0
    healthy_tables: int = 0
    warning_tables: int = 0
    critical_tables: int = 0
    tables_needing_maintenance: int = 0
    analyzed_at: datetime = Field(default_factory=_utc_now)
    table_summaries: list[dict[str, Any]] = Field(default_factory=list)


# =============================================================================
# Maintenance Request/Response Models
# =============================================================================


class SnapshotExpirationOptions(BaseModel):
    """Options for snapshot expiration operation."""

    max_age_days: int = Field(default=7, ge=1, le=365)
    min_to_keep: int = Field(default=5, ge=1, le=100)


class MaintenanceRequest(BaseModel):
    """Request to run maintenance operations on a table."""

    operations: list[MaintenanceOperationType] = Field(
        default_factory=lambda: [MaintenanceOperationType.SNAPSHOT_EXPIRATION]
    )
    dry_run: bool = True
    snapshot_expiration: Optional[SnapshotExpirationOptions] = None
    triggered_by: Optional[str] = None


class MaintenanceOperationResult(BaseModel):
    """Result of a single maintenance operation."""

    operation_type: MaintenanceOperationType
    status: MaintenanceStatus
    message: str = ""
    dry_run: bool = True
    metrics_before: Optional[TableMetrics] = None
    metrics_after: Optional[TableMetrics] = None
    snapshots_expired: int = 0
    files_rewritten: int = 0
    files_deleted: int = 0
    bytes_reclaimed: int = 0
    duration_ms: int = 0
    error_message: Optional[str] = None
    preview: Optional[dict[str, Any]] = None


class MaintenanceResult(BaseModel):
    """Complete result of a maintenance request."""

    table_identifier: str
    namespace: str
    table_name: str
    dry_run: bool = True
    started_at: datetime
    completed_at: Optional[datetime] = None
    total_operations: int = 0
    successful_operations: int = 0
    failed_operations: int = 0
    skipped_operations: int = 0
    operations: list[MaintenanceOperationResult] = Field(default_factory=list)


# =============================================================================
# History Models
# =============================================================================


class MaintenanceHistoryItem(BaseModel):
    """A maintenance history record."""

    id: int
    table_identifier: str
    namespace: str
    table_name: str
    operation_type: MaintenanceOperationType
    status: MaintenanceStatus
    metrics_before: Optional[dict[str, Any]] = None
    metrics_after: Optional[dict[str, Any]] = None
    started_at: datetime
    completed_at: Optional[datetime] = None
    duration_ms: Optional[int] = None
    error_message: Optional[str] = None
    snapshots_expired: int = 0
    files_rewritten: int = 0
    files_deleted: int = 0
    bytes_reclaimed: int = 0
    triggered_by: MaintenanceTriggerType
    triggered_by_user_id: Optional[str] = None
    dry_run: bool = False


class MaintenanceHistoryResponse(BaseModel):
    """Response for listing maintenance history."""

    history: list[MaintenanceHistoryItem]
    total_count: int
    limit: int
    offset: int


# =============================================================================
# API Response Models
# =============================================================================


class TableHealthResponse(BaseModel):
    """API response for table health endpoint."""

    success: bool = True
    report: TableHealthReport


class MaintenanceResponse(BaseModel):
    """API response for maintenance endpoint."""

    success: bool = True
    result: MaintenanceResult


class CatalogHealthResponse(BaseModel):
    """API response for catalog-wide health summary."""

    success: bool = True
    summary: CatalogHealthSummary
