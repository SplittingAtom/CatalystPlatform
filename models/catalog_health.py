"""Pydantic models for catalog health checks and auto-repair."""

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class HealthCheckType(str, Enum):
    """Types of health checks that can be run."""

    DATABASE_CONNECTIVITY = "database_connectivity"
    BUCKET_CONNECTIVITY = "bucket_connectivity"
    NAMESPACE_CONSISTENCY = "namespace_consistency"
    TABLE_ACCESSIBILITY = "table_accessibility"
    SNAPSHOT_INTEGRITY = "snapshot_integrity"
    ORPHAN_DETECTION = "orphan_detection"


class HealthStatus(str, Enum):
    """Overall health status."""

    HEALTHY = "healthy"
    WARNING = "warning"
    ERROR = "error"
    UNKNOWN = "unknown"


class IssueSeverity(str, Enum):
    """Severity level of detected issues."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class RepairStatus(str, Enum):
    """Status of a repair operation."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class TriggerType(str, Enum):
    """How a health check was triggered."""

    SCHEDULED = "scheduled"
    MANUAL = "manual"
    STARTUP = "startup"
    API = "api"


# =============================================================================
# Check Result Models
# =============================================================================


class CheckResult(BaseModel):
    """Result of a single health check."""

    check_type: HealthCheckType
    status: HealthStatus
    message: str
    resource_type: Optional[str] = None
    resource_identifier: Optional[str] = None
    details: dict[str, Any] = Field(default_factory=dict)
    duration_ms: Optional[int] = None


class BucketCheckResult(CheckResult):
    """Result of a bucket connectivity check."""

    bucket_id: Optional[str] = None
    bucket_name: Optional[str] = None
    endpoint: Optional[str] = None
    can_read: Optional[bool] = None
    can_write: Optional[bool] = None
    latency_ms: Optional[float] = None


class NamespaceCheckResult(CheckResult):
    """Result of a namespace consistency check."""

    namespace: Optional[str] = None
    has_quality_tier: Optional[bool] = None
    quality_tier: Optional[str] = None
    table_count: Optional[int] = None


class TableCheckResult(CheckResult):
    """Result of a table accessibility check."""

    table_identifier: Optional[str] = None
    has_current_snapshot: Optional[bool] = None
    snapshot_count: Optional[int] = None
    schema_field_count: Optional[int] = None


class SnapshotCheckResult(CheckResult):
    """Result of a snapshot integrity check."""

    table_identifier: Optional[str] = None
    snapshot_id: Optional[int] = None
    manifest_count: Optional[int] = None
    manifests_accessible: Optional[bool] = None


# =============================================================================
# Issue Models
# =============================================================================


class CatalogIssue(BaseModel):
    """A detected catalog issue."""

    id: int
    first_detected_at: datetime
    last_detected_at: datetime
    resolved_at: Optional[datetime] = None
    check_type: HealthCheckType
    severity: IssueSeverity
    resource_type: Optional[str] = None
    resource_identifier: Optional[str] = None
    issue_key: str
    title: str
    description: Optional[str] = None
    suggested_action: Optional[str] = None
    detection_count: int = 1
    is_resolved: bool = False
    resolved_by: Optional[str] = None
    resolution_notes: Optional[str] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class IssueCreate(BaseModel):
    """Data for creating or updating an issue."""

    check_type: HealthCheckType
    severity: IssueSeverity
    resource_type: Optional[str] = Field(default=None, max_length=50)
    resource_identifier: Optional[str] = None
    issue_key: str = Field(..., max_length=255)
    title: str = Field(..., max_length=255)
    description: Optional[str] = None
    suggested_action: Optional[str] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class IssueResolveRequest(BaseModel):
    """Request to manually resolve an issue."""

    resolved_by: Optional[str] = None
    resolution_notes: Optional[str] = None


# =============================================================================
# Repair Models
# =============================================================================


class RepairAction(str, Enum):
    """Types of repair actions that can be performed."""

    REFRESH_NAMESPACE_PROPERTIES = "refresh_namespace_properties"
    REMOVE_ORPHANED_METADATA = "remove_orphaned_metadata"
    RECREATE_SNAPSHOT_MANIFEST = "recreate_snapshot_manifest"


class RepairRequest(BaseModel):
    """Request to repair catalog issues."""

    issue_ids: Optional[list[int]] = None
    dry_run: bool = True
    initiated_by: Optional[str] = None


class RepairResult(BaseModel):
    """Result of a single repair operation."""

    issue_id: Optional[int] = None
    repair_action: str
    status: RepairStatus
    resource_type: Optional[str] = None
    resource_identifier: Optional[str] = None
    before_state: Optional[dict[str, Any]] = None
    after_state: Optional[dict[str, Any]] = None
    error_message: Optional[str] = None
    duration_ms: Optional[int] = None
    dry_run: bool = True


class RepairHistoryItem(BaseModel):
    """A repair history record."""

    id: int
    issue_id: Optional[int] = None
    initiated_at: datetime
    completed_at: Optional[datetime] = None
    initiated_by: Optional[str] = None
    dry_run: bool
    repair_action: str
    status: RepairStatus
    resource_type: Optional[str] = None
    resource_identifier: Optional[str] = None
    before_state: Optional[dict[str, Any]] = None
    after_state: Optional[dict[str, Any]] = None
    error_message: Optional[str] = None
    duration_ms: Optional[int] = None


# =============================================================================
# Health Run Models
# =============================================================================


class HealthRunSummary(BaseModel):
    """Summary of a health check run."""

    id: int
    started_at: datetime
    completed_at: Optional[datetime] = None
    status: HealthStatus
    triggered_by: Optional[str] = None
    trigger_type: TriggerType
    check_types: list[HealthCheckType] = Field(default_factory=list)
    include_expensive_checks: bool = False
    total_checks: int = 0
    passed_checks: int = 0
    warning_checks: int = 0
    failed_checks: int = 0
    duration_ms: Optional[int] = None


class HealthRunDetail(HealthRunSummary):
    """Detailed health check run with results."""

    results: list[CheckResult] = Field(default_factory=list)
    issues_created: int = 0
    issues_updated: int = 0
    summary: dict[str, Any] = Field(default_factory=dict)
    error_message: Optional[str] = None


class HealthRunRequest(BaseModel):
    """Request to start a health check run."""

    check_types: Optional[list[HealthCheckType]] = None
    include_expensive_checks: bool = False
    timeout_seconds: int = Field(default=300, ge=30, le=3600)
    triggered_by: Optional[str] = None


# =============================================================================
# API Response Models
# =============================================================================


class CatalogHealthSummary(BaseModel):
    """Overall catalog health summary."""

    status: HealthStatus
    last_check_at: Optional[datetime] = None
    last_check_status: Optional[HealthStatus] = None
    next_scheduled_check: Optional[datetime] = None
    open_issues_count: int = 0
    critical_issues_count: int = 0
    error_issues_count: int = 0
    warning_issues_count: int = 0
    checks_enabled: bool = True
    scheduler_running: bool = False


class HealthRunListResponse(BaseModel):
    """Response for listing health runs."""

    runs: list[HealthRunSummary]
    total_count: int
    limit: int
    offset: int


class IssueListResponse(BaseModel):
    """Response for listing issues."""

    issues: list[CatalogIssue]
    total_count: int
    limit: int
    offset: int


class RepairHistoryResponse(BaseModel):
    """Response for listing repair history."""

    repairs: list[RepairHistoryItem]
    total_count: int
    limit: int
    offset: int


class RepairResponse(BaseModel):
    """Response for a repair operation."""

    dry_run: bool
    total_repairs: int
    successful_repairs: int
    failed_repairs: int
    skipped_repairs: int
    results: list[RepairResult]
