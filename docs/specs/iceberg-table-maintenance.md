# Iceberg Table Maintenance Specification

## Overview

This specification defines a comprehensive table maintenance system for Apache Iceberg tables in Catalyst. It includes health metrics stored in table metadata, actionable improvement tags, and an automated maintenance service that optimizes tables based on configurable policies.

## Problem Statement

The current Iceberg implementation lacks:
1. **Health visibility** - No metrics to assess table optimization state
2. **Proactive alerts** - No tags/notifications for maintenance needs
3. **Automated maintenance** - No compaction, snapshot expiration, or orphan cleanup
4. **Partition utilization** - Partition support exists but isn't wired up
5. **Operational tooling** - No endpoints to trigger or schedule maintenance

## Goals

- Store health metrics and improvement tags in Iceberg table properties
- Provide actionable recommendations to users via UI/API
- Automate maintenance operations with configurable policies
- Support both on-demand and scheduled maintenance
- Minimize query performance impact during maintenance windows

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                     Catalyst UI                                  │
│         Table Health Dashboard │ Maintenance Controls            │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                   Maintenance API                                │
│   /tables/{ns}/{table}/health  │  /tables/{ns}/{table}/maintain │
└─────────────────────────────────────────────────────────────────┘
                              │
        ┌─────────────────────┼─────────────────────┐
        ▼                     ▼                     ▼
┌───────────────┐     ┌───────────────┐     ┌───────────────┐
│ Health        │     │ Maintenance   │     │ Scheduler     │
│ Analyzer      │     │ Service       │     │ Jobs          │
│               │     │               │     │               │
│ - Metrics     │     │ - Compaction  │     │ - Daily scan  │
│ - Tags        │     │ - Expiration  │     │ - Auto-maint  │
│ - Thresholds  │     │ - Cleanup     │     │ - Reporting   │
└───────────────┘     └───────────────┘     └───────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    Iceberg Catalog                               │
│         Table Properties (metrics, tags, policies)               │
└─────────────────────────────────────────────────────────────────┘
```

---

## Data Model

### 1. Table Metadata Properties

Health metrics and improvement tags are stored directly in Iceberg table properties, making them portable and accessible via any Iceberg client.

#### Metrics Properties

```python
# Namespace: catalyst.metrics.*
METRICS_PROPERTIES = {
    # File statistics
    "catalyst.metrics.file_count": "1250",
    "catalyst.metrics.total_size_bytes": "5368709120",  # 5GB
    "catalyst.metrics.avg_file_size_bytes": "4294967",  # ~4MB
    "catalyst.metrics.min_file_size_bytes": "1024",
    "catalyst.metrics.max_file_size_bytes": "268435456",
    "catalyst.metrics.small_file_count": "847",         # Files < threshold
    "catalyst.metrics.small_file_threshold_bytes": "67108864",  # 64MB

    # Snapshot statistics
    "catalyst.metrics.snapshot_count": "156",
    "catalyst.metrics.oldest_snapshot_ms": "1704067200000",
    "catalyst.metrics.newest_snapshot_ms": "1737820800000",
    "catalyst.metrics.snapshot_age_days": "45",

    # Manifest statistics
    "catalyst.metrics.manifest_count": "89",
    "catalyst.metrics.manifest_list_count": "156",
    "catalyst.metrics.avg_manifest_size_bytes": "524288",

    # Orphan file estimates
    "catalyst.metrics.orphan_file_estimate": "23",
    "catalyst.metrics.orphan_size_estimate_bytes": "98304000",

    # Partition statistics (if partitioned)
    "catalyst.metrics.partition_count": "365",
    "catalyst.metrics.avg_files_per_partition": "3.4",
    "catalyst.metrics.skewed_partitions": "12",  # Partitions with 10x avg files

    # Last analysis timestamp
    "catalyst.metrics.analyzed_at": "2026-01-25T10:30:00Z",
    "catalyst.metrics.analyzed_snapshot_id": "3776489235176876543",
}
```

#### Improvement Tags Properties

```python
# Namespace: catalyst.tags.*
# Tags indicate actionable improvements. Value is severity: critical, warning, info
TAGS_PROPERTIES = {
    "catalyst.tags.needs_compaction": "warning",
    "catalyst.tags.needs_snapshot_expiration": "critical",
    "catalyst.tags.has_orphan_files": "info",
    "catalyst.tags.needs_manifest_rewrite": "warning",
    "catalyst.tags.partition_skew_detected": "info",
    "catalyst.tags.no_partition_strategy": "info",
    "catalyst.tags.stale_statistics": "info",
}
```

#### Policy Properties

```python
# Namespace: catalyst.maintenance.*
# User-configurable maintenance policies
POLICY_PROPERTIES = {
    # Compaction settings
    "catalyst.maintenance.compaction.enabled": "true",
    "catalyst.maintenance.compaction.target_file_size_bytes": "268435456",  # 256MB
    "catalyst.maintenance.compaction.min_input_files": "5",
    "catalyst.maintenance.compaction.max_concurrent_file_groups": "2",

    # Snapshot retention
    "catalyst.maintenance.snapshots.enabled": "true",
    "catalyst.maintenance.snapshots.max_age_days": "7",
    "catalyst.maintenance.snapshots.min_to_keep": "5",

    # Orphan cleanup
    "catalyst.maintenance.orphans.enabled": "true",
    "catalyst.maintenance.orphans.max_age_days": "3",

    # Manifest rewriting
    "catalyst.maintenance.manifests.enabled": "true",
    "catalyst.maintenance.manifests.target_size_bytes": "8388608",  # 8MB
    "catalyst.maintenance.manifests.min_count_to_merge": "100",

    # Scheduling
    "catalyst.maintenance.schedule.enabled": "true",
    "catalyst.maintenance.schedule.window_start": "02:00",  # UTC
    "catalyst.maintenance.schedule.window_end": "06:00",
    "catalyst.maintenance.schedule.days": "daily",  # daily, weekly, monthly

    # Last maintenance tracking
    "catalyst.maintenance.last_compaction_at": "2026-01-24T03:15:00Z",
    "catalyst.maintenance.last_expiration_at": "2026-01-24T03:20:00Z",
    "catalyst.maintenance.last_orphan_cleanup_at": "2026-01-20T03:00:00Z",
}
```

### 2. Maintenance History Table

Track maintenance operations in Supabase for auditing and monitoring.

```sql
CREATE TABLE iceberg_maintenance_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Table identification
    table_identifier VARCHAR(255) NOT NULL,  -- e.g., "baseball.bronze.batting"
    namespace VARCHAR(255) NOT NULL,
    table_name VARCHAR(128) NOT NULL,

    -- Operation details
    operation_type VARCHAR(50) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',

    -- Metrics before/after
    metrics_before JSONB,
    metrics_after JSONB,

    -- Execution details
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    duration_ms INTEGER,
    error_message TEXT,

    -- What was done
    files_rewritten INTEGER,
    files_deleted INTEGER,
    snapshots_expired INTEGER,
    manifests_rewritten INTEGER,
    bytes_reclaimed BIGINT,

    -- Context
    triggered_by VARCHAR(50) NOT NULL,  -- 'scheduled', 'manual', 'api'
    triggered_by_user_id UUID REFERENCES users(id),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Indexes
CREATE INDEX idx_maintenance_table ON iceberg_maintenance_history(table_identifier);
CREATE INDEX idx_maintenance_status ON iceberg_maintenance_history(status);
CREATE INDEX idx_maintenance_operation ON iceberg_maintenance_history(operation_type);
CREATE INDEX idx_maintenance_created ON iceberg_maintenance_history(created_at DESC);
```

### 3. Operation Types

```python
class MaintenanceOperationType(str, Enum):
    # Core operations
    COMPACTION = "compaction"
    SNAPSHOT_EXPIRATION = "snapshot_expiration"
    ORPHAN_CLEANUP = "orphan_cleanup"
    MANIFEST_REWRITE = "manifest_rewrite"

    # Analysis operations
    HEALTH_ANALYSIS = "health_analysis"
    STATISTICS_COLLECTION = "statistics_collection"

    # Combined operations
    FULL_MAINTENANCE = "full_maintenance"  # All operations in sequence
```

### 4. Maintenance Status

```python
class MaintenanceStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"  # When thresholds not met
    CANCELLED = "cancelled"
```

---

## Health Analysis

### Tag Generation Logic

Tags are generated based on configurable thresholds:

```python
class HealthAnalyzer:
    """Analyzes table health and generates improvement tags."""

    # Default thresholds (can be overridden per-table)
    DEFAULT_THRESHOLDS = {
        # Compaction thresholds
        "small_file_ratio_warning": 0.3,      # 30% small files = warning
        "small_file_ratio_critical": 0.6,     # 60% small files = critical
        "small_file_size_bytes": 67108864,    # Files < 64MB are "small"
        "min_files_for_compaction": 10,       # Need at least 10 files

        # Snapshot thresholds
        "snapshot_count_warning": 50,
        "snapshot_count_critical": 200,
        "snapshot_age_warning_days": 7,
        "snapshot_age_critical_days": 30,

        # Manifest thresholds
        "manifest_count_warning": 100,
        "manifest_count_critical": 500,

        # Orphan thresholds
        "orphan_count_warning": 10,
        "orphan_size_warning_bytes": 104857600,  # 100MB

        # Partition thresholds
        "partition_skew_ratio": 10.0,  # 10x avg = skewed

        # Staleness
        "metrics_stale_days": 1,
    }

    def analyze(self, table: IcebergTable) -> TableHealthReport:
        """Perform full health analysis and return report with tags."""
        metrics = self._collect_metrics(table)
        tags = self._generate_tags(metrics)
        recommendations = self._generate_recommendations(tags, metrics)

        return TableHealthReport(
            table_identifier=table.identifier,
            metrics=metrics,
            tags=tags,
            recommendations=recommendations,
            health_score=self._calculate_health_score(tags),
            analyzed_at=datetime.utcnow(),
        )

    def _generate_tags(self, metrics: TableMetrics) -> dict[str, TagSeverity]:
        """Generate improvement tags based on metrics and thresholds."""
        tags = {}

        # Compaction check
        if metrics.file_count >= self.thresholds["min_files_for_compaction"]:
            small_ratio = metrics.small_file_count / metrics.file_count
            if small_ratio >= self.thresholds["small_file_ratio_critical"]:
                tags["needs_compaction"] = TagSeverity.CRITICAL
            elif small_ratio >= self.thresholds["small_file_ratio_warning"]:
                tags["needs_compaction"] = TagSeverity.WARNING

        # Snapshot expiration check
        if metrics.snapshot_count >= self.thresholds["snapshot_count_critical"]:
            tags["needs_snapshot_expiration"] = TagSeverity.CRITICAL
        elif metrics.snapshot_count >= self.thresholds["snapshot_count_warning"]:
            tags["needs_snapshot_expiration"] = TagSeverity.WARNING
        elif metrics.snapshot_age_days >= self.thresholds["snapshot_age_critical_days"]:
            tags["needs_snapshot_expiration"] = TagSeverity.CRITICAL
        elif metrics.snapshot_age_days >= self.thresholds["snapshot_age_warning_days"]:
            tags["needs_snapshot_expiration"] = TagSeverity.WARNING

        # Orphan files check
        if (metrics.orphan_file_estimate >= self.thresholds["orphan_count_warning"] or
            metrics.orphan_size_estimate_bytes >= self.thresholds["orphan_size_warning_bytes"]):
            tags["has_orphan_files"] = TagSeverity.INFO

        # Manifest check
        if metrics.manifest_count >= self.thresholds["manifest_count_critical"]:
            tags["needs_manifest_rewrite"] = TagSeverity.WARNING
        elif metrics.manifest_count >= self.thresholds["manifest_count_warning"]:
            tags["needs_manifest_rewrite"] = TagSeverity.INFO

        # Partition check
        if not metrics.is_partitioned:
            tags["no_partition_strategy"] = TagSeverity.INFO
        elif metrics.skewed_partitions > 0:
            tags["partition_skew_detected"] = TagSeverity.INFO

        return tags

    def _calculate_health_score(self, tags: dict[str, TagSeverity]) -> int:
        """Calculate 0-100 health score based on tags."""
        score = 100
        for severity in tags.values():
            if severity == TagSeverity.CRITICAL:
                score -= 30
            elif severity == TagSeverity.WARNING:
                score -= 15
            elif severity == TagSeverity.INFO:
                score -= 5
        return max(0, score)
```

### Health Score Interpretation

| Score | Status | Description |
|-------|--------|-------------|
| 90-100 | Excellent | Table is well-optimized |
| 70-89 | Good | Minor improvements available |
| 50-69 | Fair | Maintenance recommended |
| 30-49 | Poor | Maintenance required |
| 0-29 | Critical | Immediate maintenance needed |

---

## Pydantic Models

### Request Models

```python
class MaintenanceRequest(BaseModel):
    """Request to perform maintenance on a table."""
    operations: list[MaintenanceOperationType] = Field(
        default=[MaintenanceOperationType.FULL_MAINTENANCE],
        description="Operations to perform"
    )
    dry_run: bool = Field(
        default=False,
        description="Preview changes without applying"
    )
    # Operation-specific overrides
    compaction: Optional[CompactionOptions] = None
    snapshot_expiration: Optional[SnapshotExpirationOptions] = None
    orphan_cleanup: Optional[OrphanCleanupOptions] = None


class CompactionOptions(BaseModel):
    """Options for compaction operation."""
    target_file_size_bytes: int = Field(default=268435456)  # 256MB
    min_input_files: int = Field(default=5, ge=2)
    max_concurrent_file_groups: int = Field(default=2, ge=1)
    partial_progress_enabled: bool = Field(default=True)


class SnapshotExpirationOptions(BaseModel):
    """Options for snapshot expiration."""
    max_age_days: int = Field(default=7, ge=1)
    min_to_keep: int = Field(default=5, ge=1)
    expire_older_than: Optional[datetime] = None


class OrphanCleanupOptions(BaseModel):
    """Options for orphan file cleanup."""
    max_age_days: int = Field(default=3, ge=1)
    location: Optional[str] = None  # Specific location to scan


class MaintenancePolicyUpdate(BaseModel):
    """Update maintenance policy for a table."""
    compaction_enabled: Optional[bool] = None
    compaction_target_file_size_bytes: Optional[int] = None
    snapshots_enabled: Optional[bool] = None
    snapshots_max_age_days: Optional[int] = None
    snapshots_min_to_keep: Optional[int] = None
    orphans_enabled: Optional[bool] = None
    orphans_max_age_days: Optional[int] = None
    schedule_enabled: Optional[bool] = None
    schedule_window_start: Optional[str] = None  # HH:MM UTC
    schedule_window_end: Optional[str] = None
    schedule_days: Optional[str] = None  # daily, weekly, monthly


class HealthAnalysisRequest(BaseModel):
    """Request health analysis for tables."""
    table_identifiers: Optional[list[str]] = None  # None = all tables
    force_refresh: bool = Field(default=False)
    include_recommendations: bool = Field(default=True)
```

### Response Models

```python
class TableMetrics(BaseModel):
    """Health metrics for a table."""
    # File statistics
    file_count: int
    total_size_bytes: int
    avg_file_size_bytes: int
    min_file_size_bytes: int
    max_file_size_bytes: int
    small_file_count: int
    small_file_threshold_bytes: int

    # Snapshot statistics
    snapshot_count: int
    oldest_snapshot_timestamp: Optional[datetime]
    newest_snapshot_timestamp: Optional[datetime]
    snapshot_age_days: int

    # Manifest statistics
    manifest_count: int
    manifest_list_count: int

    # Orphan estimates
    orphan_file_estimate: int
    orphan_size_estimate_bytes: int

    # Partition statistics
    is_partitioned: bool
    partition_count: Optional[int]
    avg_files_per_partition: Optional[float]
    skewed_partitions: Optional[int]

    # Metadata
    analyzed_at: datetime
    analyzed_snapshot_id: Optional[int]


class ImprovementTag(BaseModel):
    """Improvement tag with context."""
    tag: str
    severity: TagSeverity
    description: str
    recommendation: str
    estimated_impact: Optional[str] = None


class TagSeverity(str, Enum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


class TableHealthReport(BaseModel):
    """Complete health report for a table."""
    table_identifier: str
    namespace: str
    table_name: str

    # Health assessment
    health_score: int  # 0-100
    health_status: str  # excellent, good, fair, poor, critical

    # Metrics and tags
    metrics: TableMetrics
    tags: list[ImprovementTag]

    # Maintenance info
    maintenance_policy: MaintenancePolicy
    last_maintenance: Optional[datetime]
    next_scheduled_maintenance: Optional[datetime]

    # Recommendations
    recommendations: list[MaintenanceRecommendation]

    analyzed_at: datetime


class MaintenanceRecommendation(BaseModel):
    """Actionable maintenance recommendation."""
    operation: MaintenanceOperationType
    priority: int  # 1 = highest
    reason: str
    expected_benefit: str
    estimated_files_affected: Optional[int] = None
    estimated_bytes_reclaimed: Optional[int] = None


class MaintenanceResult(BaseModel):
    """Result of a maintenance operation."""
    operation_id: UUID
    table_identifier: str
    operation_type: MaintenanceOperationType
    status: MaintenanceStatus

    # Execution details
    started_at: datetime
    completed_at: Optional[datetime]
    duration_ms: Optional[int]

    # What was done
    files_rewritten: int = 0
    files_deleted: int = 0
    snapshots_expired: int = 0
    manifests_rewritten: int = 0
    bytes_reclaimed: int = 0

    # Dry run preview
    dry_run: bool = False
    preview: Optional[MaintenancePreview] = None

    # Error info
    error_message: Optional[str] = None


class MaintenancePreview(BaseModel):
    """Preview of what maintenance would do (dry run)."""
    files_to_rewrite: int
    files_to_delete: int
    snapshots_to_expire: int
    manifests_to_rewrite: int
    estimated_bytes_reclaimed: int
    estimated_duration_ms: int


class MaintenancePolicy(BaseModel):
    """Maintenance policy configuration for a table."""
    # Compaction
    compaction_enabled: bool = True
    compaction_target_file_size_bytes: int = 268435456
    compaction_min_input_files: int = 5

    # Snapshots
    snapshots_enabled: bool = True
    snapshots_max_age_days: int = 7
    snapshots_min_to_keep: int = 5

    # Orphans
    orphans_enabled: bool = True
    orphans_max_age_days: int = 3

    # Manifests
    manifests_enabled: bool = True
    manifests_target_size_bytes: int = 8388608
    manifests_min_count_to_merge: int = 100

    # Schedule
    schedule_enabled: bool = True
    schedule_window_start: str = "02:00"
    schedule_window_end: str = "06:00"
    schedule_days: str = "daily"


class CatalogHealthSummary(BaseModel):
    """Summary of health across all tables in the catalog."""
    total_tables: int
    tables_analyzed: int

    # Health distribution
    excellent_count: int
    good_count: int
    fair_count: int
    poor_count: int
    critical_count: int

    # Tag summary
    tables_needing_compaction: int
    tables_needing_snapshot_expiration: int
    tables_with_orphan_files: int
    tables_needing_manifest_rewrite: int

    # Storage summary
    total_size_bytes: int
    estimated_reclaimable_bytes: int

    # Tables requiring attention
    critical_tables: list[str]

    analyzed_at: datetime
```

---

## API Endpoints

### Health Analysis Endpoints

#### Get Table Health

```
GET /tables/{namespace}/{table_name}/health
```

Returns health metrics, tags, and recommendations for a specific table.

Response:
```json
{
  "table_identifier": "baseball.bronze.batting",
  "namespace": "baseball.bronze",
  "table_name": "batting",
  "health_score": 65,
  "health_status": "fair",
  "metrics": {
    "file_count": 1250,
    "total_size_bytes": 5368709120,
    "avg_file_size_bytes": 4294967,
    "small_file_count": 847,
    "small_file_threshold_bytes": 67108864,
    "snapshot_count": 156,
    "snapshot_age_days": 45,
    "manifest_count": 89,
    "orphan_file_estimate": 23,
    "is_partitioned": false,
    "analyzed_at": "2026-01-25T10:30:00Z"
  },
  "tags": [
    {
      "tag": "needs_compaction",
      "severity": "warning",
      "description": "68% of files are below optimal size",
      "recommendation": "Run compaction to merge small files",
      "estimated_impact": "Improve query performance by ~40%"
    },
    {
      "tag": "needs_snapshot_expiration",
      "severity": "critical",
      "description": "156 snapshots, oldest is 45 days",
      "recommendation": "Expire snapshots older than 7 days",
      "estimated_impact": "Reclaim metadata storage"
    }
  ],
  "maintenance_policy": {
    "compaction_enabled": true,
    "snapshots_enabled": true,
    "schedule_enabled": true,
    "schedule_window_start": "02:00"
  },
  "last_maintenance": "2026-01-20T03:15:00Z",
  "next_scheduled_maintenance": "2026-01-26T02:00:00Z",
  "recommendations": [
    {
      "operation": "snapshot_expiration",
      "priority": 1,
      "reason": "156 snapshots exceeds threshold of 50",
      "expected_benefit": "Faster metadata operations",
      "estimated_files_affected": 151
    },
    {
      "operation": "compaction",
      "priority": 2,
      "reason": "847 small files (68% of total)",
      "expected_benefit": "40% query performance improvement",
      "estimated_bytes_reclaimed": 0
    }
  ],
  "analyzed_at": "2026-01-25T10:30:00Z"
}
```

#### Get Catalog Health Summary

```
GET /tables/health/summary
```

Returns aggregated health across all tables.

Query parameters:
| Parameter | Type | Description |
|-----------|------|-------------|
| `namespace` | string | Filter by namespace prefix |
| `min_health_score` | int | Filter tables below this score |
| `tags` | string[] | Filter by tags (comma-separated) |

Response:
```json
{
  "total_tables": 45,
  "tables_analyzed": 45,
  "excellent_count": 12,
  "good_count": 18,
  "fair_count": 8,
  "poor_count": 5,
  "critical_count": 2,
  "tables_needing_compaction": 15,
  "tables_needing_snapshot_expiration": 8,
  "tables_with_orphan_files": 6,
  "tables_needing_manifest_rewrite": 3,
  "total_size_bytes": 107374182400,
  "estimated_reclaimable_bytes": 5368709120,
  "critical_tables": [
    "analytics.gold.daily_metrics",
    "sales.silver.transactions"
  ],
  "analyzed_at": "2026-01-25T10:30:00Z"
}
```

#### Refresh Table Health

```
POST /tables/{namespace}/{table_name}/health/refresh
```

Forces re-analysis of table health metrics.

Response: `TableHealthReport`

#### Batch Health Analysis

```
POST /tables/health/analyze
```

Request:
```json
{
  "table_identifiers": ["baseball.bronze.batting", "sales.silver.orders"],
  "force_refresh": true,
  "include_recommendations": true
}
```

Response:
```json
{
  "results": [
    { "table_identifier": "baseball.bronze.batting", "health_score": 65, ... },
    { "table_identifier": "sales.silver.orders", "health_score": 85, ... }
  ],
  "summary": {
    "total": 2,
    "analyzed": 2,
    "avg_health_score": 75
  }
}
```

### Maintenance Operation Endpoints

#### Run Maintenance

```
POST /tables/{namespace}/{table_name}/maintain
```

Triggers maintenance operations on a table.

Request:
```json
{
  "operations": ["compaction", "snapshot_expiration"],
  "dry_run": false,
  "compaction": {
    "target_file_size_bytes": 268435456,
    "min_input_files": 5
  },
  "snapshot_expiration": {
    "max_age_days": 7,
    "min_to_keep": 5
  }
}
```

Response:
```json
{
  "operation_id": "550e8400-e29b-41d4-a716-446655440000",
  "table_identifier": "baseball.bronze.batting",
  "operations": [
    {
      "operation_type": "compaction",
      "status": "completed",
      "files_rewritten": 847,
      "bytes_reclaimed": 0,
      "duration_ms": 45000
    },
    {
      "operation_type": "snapshot_expiration",
      "status": "completed",
      "snapshots_expired": 151,
      "duration_ms": 1200
    }
  ],
  "total_duration_ms": 46200
}
```

#### Dry Run Maintenance

```
POST /tables/{namespace}/{table_name}/maintain?dry_run=true
```

Preview maintenance without applying changes.

Response includes `preview` field:
```json
{
  "operation_id": "...",
  "dry_run": true,
  "preview": {
    "files_to_rewrite": 847,
    "files_to_delete": 0,
    "snapshots_to_expire": 151,
    "manifests_to_rewrite": 0,
    "estimated_bytes_reclaimed": 98304000,
    "estimated_duration_ms": 50000
  }
}
```

#### Get Maintenance Status

```
GET /tables/maintenance/{operation_id}
```

Returns status of a maintenance operation.

#### List Maintenance History

```
GET /tables/{namespace}/{table_name}/maintenance/history
```

Query parameters:
| Parameter | Type | Description |
|-----------|------|-------------|
| `operation_type` | string | Filter by operation type |
| `status` | string | Filter by status |
| `from_date` | datetime | Start of time range |
| `to_date` | datetime | End of time range |
| `page` | int | Page number |
| `page_size` | int | Items per page |

### Policy Management Endpoints

#### Get Maintenance Policy

```
GET /tables/{namespace}/{table_name}/maintenance/policy
```

Response: `MaintenancePolicy`

#### Update Maintenance Policy

```
PUT /tables/{namespace}/{table_name}/maintenance/policy
```

Request:
```json
{
  "compaction_enabled": true,
  "compaction_target_file_size_bytes": 134217728,
  "snapshots_max_age_days": 14,
  "schedule_enabled": true,
  "schedule_window_start": "03:00",
  "schedule_days": "weekly"
}
```

#### Set Default Policy

```
PUT /tables/maintenance/policy/default
```

Sets default policy for new tables.

---

## Maintenance Service

### Service Architecture

```python
class MaintenanceService:
    """
    Orchestrates table maintenance operations.

    Responsibilities:
    - Execute maintenance operations (compaction, expiration, cleanup)
    - Update table properties with metrics and tags
    - Record maintenance history
    - Handle errors and partial failures
    """

    def __init__(
        self,
        catalog: Catalog,
        health_analyzer: HealthAnalyzer,
        history_repository: MaintenanceHistoryRepository,
    ):
        self.catalog = catalog
        self.health_analyzer = health_analyzer
        self.history_repository = history_repository

    async def run_maintenance(
        self,
        table_identifier: str,
        request: MaintenanceRequest,
        triggered_by: str = "api",
        user_id: Optional[UUID] = None,
    ) -> MaintenanceResult:
        """Execute maintenance operations on a table."""

        # Load table
        table = self.catalog.load_table(table_identifier)

        # Create history record
        history_id = self.history_repository.create(
            table_identifier=table_identifier,
            operations=request.operations,
            triggered_by=triggered_by,
            user_id=user_id,
        )

        # Collect before metrics
        metrics_before = self.health_analyzer.collect_metrics(table)

        results = []

        try:
            for operation in request.operations:
                if operation == MaintenanceOperationType.FULL_MAINTENANCE:
                    # Run all operations in optimal order
                    results.extend(await self._run_full_maintenance(
                        table, request, request.dry_run
                    ))
                else:
                    result = await self._run_operation(
                        table, operation, request, request.dry_run
                    )
                    results.append(result)

            # Collect after metrics and update properties
            if not request.dry_run:
                metrics_after = self.health_analyzer.collect_metrics(table)
                await self._update_table_properties(table, metrics_after)

            # Update history
            self.history_repository.complete(
                history_id,
                results=results,
                metrics_before=metrics_before,
                metrics_after=metrics_after if not request.dry_run else None,
            )

        except Exception as e:
            self.history_repository.fail(history_id, str(e))
            raise

        return MaintenanceResult(
            operation_id=history_id,
            table_identifier=table_identifier,
            results=results,
            dry_run=request.dry_run,
        )

    async def _run_full_maintenance(
        self,
        table: IcebergTable,
        request: MaintenanceRequest,
        dry_run: bool,
    ) -> list[OperationResult]:
        """Run all maintenance operations in optimal order."""
        results = []

        # Order matters: expire snapshots first to reduce work
        # 1. Expire snapshots (removes old metadata)
        # 2. Remove orphan files (cleans up unreferenced data)
        # 3. Compact files (merge small files)
        # 4. Rewrite manifests (consolidate metadata)

        operations = [
            MaintenanceOperationType.SNAPSHOT_EXPIRATION,
            MaintenanceOperationType.ORPHAN_CLEANUP,
            MaintenanceOperationType.COMPACTION,
            MaintenanceOperationType.MANIFEST_REWRITE,
        ]

        for op in operations:
            result = await self._run_operation(table, op, request, dry_run)
            results.append(result)

        return results

    async def _run_operation(
        self,
        table: IcebergTable,
        operation: MaintenanceOperationType,
        request: MaintenanceRequest,
        dry_run: bool,
    ) -> OperationResult:
        """Execute a single maintenance operation."""

        if operation == MaintenanceOperationType.COMPACTION:
            return await self._run_compaction(
                table,
                request.compaction or CompactionOptions(),
                dry_run,
            )
        elif operation == MaintenanceOperationType.SNAPSHOT_EXPIRATION:
            return await self._run_snapshot_expiration(
                table,
                request.snapshot_expiration or SnapshotExpirationOptions(),
                dry_run,
            )
        elif operation == MaintenanceOperationType.ORPHAN_CLEANUP:
            return await self._run_orphan_cleanup(
                table,
                request.orphan_cleanup or OrphanCleanupOptions(),
                dry_run,
            )
        elif operation == MaintenanceOperationType.MANIFEST_REWRITE:
            return await self._run_manifest_rewrite(table, dry_run)
        else:
            raise ValueError(f"Unknown operation: {operation}")

    async def _run_compaction(
        self,
        table: IcebergTable,
        options: CompactionOptions,
        dry_run: bool,
    ) -> OperationResult:
        """Compact small files into larger ones."""
        start_time = datetime.utcnow()

        # Get current file statistics
        scan = table.scan()
        files = list(scan.plan_files())
        small_files = [
            f for f in files
            if f.file.file_size_in_bytes < options.target_file_size_bytes
        ]

        if len(small_files) < options.min_input_files:
            return OperationResult(
                operation=MaintenanceOperationType.COMPACTION,
                status=MaintenanceStatus.SKIPPED,
                reason=f"Only {len(small_files)} small files, need {options.min_input_files}",
            )

        if dry_run:
            return OperationResult(
                operation=MaintenanceOperationType.COMPACTION,
                status=MaintenanceStatus.COMPLETED,
                dry_run=True,
                preview=MaintenancePreview(
                    files_to_rewrite=len(small_files),
                ),
            )

        # Execute compaction via PyIceberg
        # Note: PyIceberg compaction API may vary by version
        rewrite_result = table.rewrite_data_files(
            target_file_size_bytes=options.target_file_size_bytes,
            min_input_files=options.min_input_files,
            max_concurrent_file_groups=options.max_concurrent_file_groups,
            partial_progress_enabled=options.partial_progress_enabled,
        )

        duration = (datetime.utcnow() - start_time).total_seconds() * 1000

        return OperationResult(
            operation=MaintenanceOperationType.COMPACTION,
            status=MaintenanceStatus.COMPLETED,
            files_rewritten=rewrite_result.rewritten_data_files_count,
            duration_ms=int(duration),
        )

    async def _run_snapshot_expiration(
        self,
        table: IcebergTable,
        options: SnapshotExpirationOptions,
        dry_run: bool,
    ) -> OperationResult:
        """Expire old snapshots."""
        start_time = datetime.utcnow()

        # Calculate expiration timestamp
        if options.expire_older_than:
            expire_ts = options.expire_older_than
        else:
            expire_ts = datetime.utcnow() - timedelta(days=options.max_age_days)

        expire_ts_ms = int(expire_ts.timestamp() * 1000)

        # Count snapshots that would be expired
        snapshots = list(table.snapshots())
        snapshots_to_expire = [
            s for s in snapshots
            if s.timestamp_ms < expire_ts_ms
        ]

        # Ensure we keep minimum
        keep_count = max(options.min_to_keep, len(snapshots) - len(snapshots_to_expire))
        actual_expire_count = len(snapshots) - keep_count

        if actual_expire_count <= 0:
            return OperationResult(
                operation=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                status=MaintenanceStatus.SKIPPED,
                reason="No snapshots eligible for expiration",
            )

        if dry_run:
            return OperationResult(
                operation=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                status=MaintenanceStatus.COMPLETED,
                dry_run=True,
                preview=MaintenancePreview(
                    snapshots_to_expire=actual_expire_count,
                ),
            )

        # Execute expiration
        table.expire_snapshots() \
            .expire_older_than(expire_ts_ms) \
            .retain_last(options.min_to_keep) \
            .commit()

        duration = (datetime.utcnow() - start_time).total_seconds() * 1000

        return OperationResult(
            operation=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
            status=MaintenanceStatus.COMPLETED,
            snapshots_expired=actual_expire_count,
            duration_ms=int(duration),
        )

    async def _run_orphan_cleanup(
        self,
        table: IcebergTable,
        options: OrphanCleanupOptions,
        dry_run: bool,
    ) -> OperationResult:
        """Remove orphan files not referenced by any snapshot."""
        start_time = datetime.utcnow()

        # Calculate cutoff time (safety buffer)
        cutoff_ts = datetime.utcnow() - timedelta(days=options.max_age_days)
        cutoff_ts_ms = int(cutoff_ts.timestamp() * 1000)

        if dry_run:
            # Estimate orphan files (actual implementation would scan storage)
            # This is a simplified estimate
            return OperationResult(
                operation=MaintenanceOperationType.ORPHAN_CLEANUP,
                status=MaintenanceStatus.COMPLETED,
                dry_run=True,
                preview=MaintenancePreview(
                    files_to_delete=0,  # Would need storage scan
                    estimated_bytes_reclaimed=0,
                ),
            )

        # Execute orphan removal
        result = table.remove_orphan_files() \
            .older_than(cutoff_ts_ms) \
            .commit()

        duration = (datetime.utcnow() - start_time).total_seconds() * 1000

        return OperationResult(
            operation=MaintenanceOperationType.ORPHAN_CLEANUP,
            status=MaintenanceStatus.COMPLETED,
            files_deleted=result.orphan_file_count if result else 0,
            bytes_reclaimed=result.orphan_file_size if result else 0,
            duration_ms=int(duration),
        )

    async def _run_manifest_rewrite(
        self,
        table: IcebergTable,
        dry_run: bool,
    ) -> OperationResult:
        """Rewrite manifests to consolidate metadata."""
        start_time = datetime.utcnow()

        current_manifest_count = len(list(table.current_snapshot().manifests(table.io)))

        if dry_run:
            return OperationResult(
                operation=MaintenanceOperationType.MANIFEST_REWRITE,
                status=MaintenanceStatus.COMPLETED,
                dry_run=True,
                preview=MaintenancePreview(
                    manifests_to_rewrite=current_manifest_count,
                ),
            )

        # Execute manifest rewrite
        table.rewrite_manifests()

        new_manifest_count = len(list(table.current_snapshot().manifests(table.io)))

        duration = (datetime.utcnow() - start_time).total_seconds() * 1000

        return OperationResult(
            operation=MaintenanceOperationType.MANIFEST_REWRITE,
            status=MaintenanceStatus.COMPLETED,
            manifests_rewritten=current_manifest_count - new_manifest_count,
            duration_ms=int(duration),
        )

    async def _update_table_properties(
        self,
        table: IcebergTable,
        metrics: TableMetrics,
    ) -> None:
        """Update table properties with metrics and tags."""

        # Generate tags from metrics
        tags = self.health_analyzer.generate_tags(metrics)

        # Build properties dict
        properties = {}

        # Metrics
        properties["catalyst.metrics.file_count"] = str(metrics.file_count)
        properties["catalyst.metrics.total_size_bytes"] = str(metrics.total_size_bytes)
        properties["catalyst.metrics.avg_file_size_bytes"] = str(metrics.avg_file_size_bytes)
        properties["catalyst.metrics.small_file_count"] = str(metrics.small_file_count)
        properties["catalyst.metrics.snapshot_count"] = str(metrics.snapshot_count)
        properties["catalyst.metrics.manifest_count"] = str(metrics.manifest_count)
        properties["catalyst.metrics.analyzed_at"] = metrics.analyzed_at.isoformat()

        # Tags
        for tag, severity in tags.items():
            properties[f"catalyst.tags.{tag}"] = severity.value

        # Clear old tags that no longer apply
        current_props = table.properties()
        for key in current_props:
            if key.startswith("catalyst.tags.") and key not in properties:
                properties[key] = None  # Remove property

        # Update table properties
        with table.transaction() as txn:
            txn.set_properties(properties)
```

### Scheduled Maintenance Jobs

```python
class MaintenanceScheduler:
    """
    Schedules and runs maintenance jobs across the catalog.

    Jobs:
    - health_scan: Analyze all tables, update metrics/tags (hourly)
    - auto_maintenance: Run maintenance on tables that need it (daily)
    - reporting: Generate maintenance reports (weekly)
    """

    def __init__(
        self,
        catalog: Catalog,
        maintenance_service: MaintenanceService,
        scheduler: APScheduler,
    ):
        self.catalog = catalog
        self.maintenance_service = maintenance_service
        self.scheduler = scheduler

    def register_jobs(self) -> None:
        """Register scheduled maintenance jobs."""

        # Health scan - runs hourly
        self.scheduler.add_job(
            self.health_scan_job,
            trigger=CronTrigger(minute=0),  # Every hour
            id="maintenance_health_scan",
            name="Iceberg Health Scan",
            replace_existing=True,
        )

        # Auto maintenance - runs daily at 2 AM UTC
        self.scheduler.add_job(
            self.auto_maintenance_job,
            trigger=CronTrigger(hour=2, minute=0),
            id="maintenance_auto_maintain",
            name="Iceberg Auto Maintenance",
            replace_existing=True,
        )

        # Weekly report - runs Sunday at 8 AM UTC
        self.scheduler.add_job(
            self.weekly_report_job,
            trigger=CronTrigger(day_of_week="sun", hour=8),
            id="maintenance_weekly_report",
            name="Iceberg Maintenance Report",
            replace_existing=True,
        )

    async def health_scan_job(self) -> None:
        """Scan all tables and update health metrics."""
        logger.info("Starting catalog health scan")

        tables = self.catalog.list_tables()

        for table_identifier in tables:
            try:
                table = self.catalog.load_table(table_identifier)
                report = self.maintenance_service.health_analyzer.analyze(table)

                # Update table properties with metrics and tags
                await self.maintenance_service._update_table_properties(
                    table, report.metrics
                )

                logger.info(
                    f"Health scan complete for {table_identifier}: "
                    f"score={report.health_score}"
                )

            except Exception as e:
                logger.error(f"Health scan failed for {table_identifier}: {e}")

        logger.info(f"Catalog health scan complete: {len(tables)} tables")

    async def auto_maintenance_job(self) -> None:
        """Run maintenance on tables that need it."""
        logger.info("Starting auto maintenance")

        tables = self.catalog.list_tables()
        maintained = 0

        for table_identifier in tables:
            try:
                table = self.catalog.load_table(table_identifier)
                policy = self._get_policy(table)

                # Check if maintenance is enabled and in window
                if not policy.schedule_enabled:
                    continue

                if not self._in_maintenance_window(policy):
                    continue

                # Check what maintenance is needed
                report = self.maintenance_service.health_analyzer.analyze(table)

                operations = []

                if policy.snapshots_enabled and "needs_snapshot_expiration" in report.tags:
                    operations.append(MaintenanceOperationType.SNAPSHOT_EXPIRATION)

                if policy.orphans_enabled and "has_orphan_files" in report.tags:
                    operations.append(MaintenanceOperationType.ORPHAN_CLEANUP)

                if policy.compaction_enabled and "needs_compaction" in report.tags:
                    operations.append(MaintenanceOperationType.COMPACTION)

                if policy.manifests_enabled and "needs_manifest_rewrite" in report.tags:
                    operations.append(MaintenanceOperationType.MANIFEST_REWRITE)

                if operations:
                    await self.maintenance_service.run_maintenance(
                        table_identifier,
                        MaintenanceRequest(operations=operations),
                        triggered_by="scheduled",
                    )
                    maintained += 1
                    logger.info(f"Maintenance complete for {table_identifier}")

            except Exception as e:
                logger.error(f"Auto maintenance failed for {table_identifier}: {e}")

        logger.info(f"Auto maintenance complete: {maintained}/{len(tables)} tables")

    async def weekly_report_job(self) -> None:
        """Generate weekly maintenance report."""
        logger.info("Generating weekly maintenance report")

        # Get catalog summary
        summary = await self.maintenance_service.get_catalog_summary()

        # Get maintenance history for the week
        history = self.maintenance_service.history_repository.list(
            from_date=datetime.utcnow() - timedelta(days=7),
        )

        # Generate report (could send email, store in DB, etc.)
        report = {
            "period": "weekly",
            "generated_at": datetime.utcnow().isoformat(),
            "catalog_health": {
                "total_tables": summary.total_tables,
                "excellent": summary.excellent_count,
                "good": summary.good_count,
                "fair": summary.fair_count,
                "poor": summary.poor_count,
                "critical": summary.critical_count,
            },
            "maintenance_operations": {
                "total": len(history),
                "by_type": Counter(h.operation_type for h in history),
                "bytes_reclaimed": sum(h.bytes_reclaimed for h in history),
                "files_affected": sum(h.files_rewritten + h.files_deleted for h in history),
            },
            "critical_tables": summary.critical_tables,
        }

        logger.info(f"Weekly report: {json.dumps(report)}")

        # TODO: Send report via configured notification channel

    def _get_policy(self, table: IcebergTable) -> MaintenancePolicy:
        """Extract maintenance policy from table properties."""
        props = table.properties()
        return MaintenancePolicy(
            compaction_enabled=props.get("catalyst.maintenance.compaction.enabled", "true") == "true",
            snapshots_enabled=props.get("catalyst.maintenance.snapshots.enabled", "true") == "true",
            orphans_enabled=props.get("catalyst.maintenance.orphans.enabled", "true") == "true",
            schedule_enabled=props.get("catalyst.maintenance.schedule.enabled", "true") == "true",
            schedule_window_start=props.get("catalyst.maintenance.schedule.window_start", "02:00"),
            schedule_window_end=props.get("catalyst.maintenance.schedule.window_end", "06:00"),
        )

    def _in_maintenance_window(self, policy: MaintenancePolicy) -> bool:
        """Check if current time is within maintenance window."""
        now = datetime.utcnow()
        current_time = now.strftime("%H:%M")
        return policy.schedule_window_start <= current_time <= policy.schedule_window_end
```

---

## UI Integration

### Table Health Badge

Display health status on table list and detail views:

```tsx
interface TableHealthBadgeProps {
  healthScore: number;
  healthStatus: 'excellent' | 'good' | 'fair' | 'poor' | 'critical';
  tags: ImprovementTag[];
}

function TableHealthBadge({ healthScore, healthStatus, tags }: TableHealthBadgeProps) {
  const statusColors = {
    excellent: 'bg-green-100 text-green-800',
    good: 'bg-blue-100 text-blue-800',
    fair: 'bg-yellow-100 text-yellow-800',
    poor: 'bg-orange-100 text-orange-800',
    critical: 'bg-red-100 text-red-800',
  };

  return (
    <div className="flex items-center gap-2">
      <Badge className={statusColors[healthStatus]}>
        {healthScore}% {healthStatus}
      </Badge>
      {tags.filter(t => t.severity === 'critical').length > 0 && (
        <AlertCircle className="h-4 w-4 text-red-500" />
      )}
    </div>
  );
}
```

### Maintenance Panel

Add maintenance controls to table detail page:

```tsx
function TableMaintenancePanel({ tableIdentifier }: { tableIdentifier: string }) {
  const { data: health } = useQuery(['tableHealth', tableIdentifier],
    () => api.getTableHealth(tableIdentifier)
  );

  const maintenanceMutation = useMutation(
    (operations: string[]) => api.runMaintenance(tableIdentifier, { operations })
  );

  return (
    <Card>
      <CardHeader>
        <CardTitle>Table Maintenance</CardTitle>
      </CardHeader>
      <CardContent>
        {/* Health Score */}
        <div className="mb-4">
          <div className="text-2xl font-bold">
            Health Score: {health?.health_score}%
          </div>
          <Progress value={health?.health_score} className="mt-2" />
        </div>

        {/* Improvement Tags */}
        <div className="mb-4">
          <h4 className="font-medium mb-2">Recommendations</h4>
          {health?.tags.map(tag => (
            <Alert key={tag.tag} variant={tag.severity === 'critical' ? 'destructive' : 'default'}>
              <AlertTitle>{tag.description}</AlertTitle>
              <AlertDescription>{tag.recommendation}</AlertDescription>
            </Alert>
          ))}
        </div>

        {/* Maintenance Actions */}
        <div className="flex gap-2">
          <Button
            onClick={() => maintenanceMutation.mutate(['full_maintenance'])}
            disabled={maintenanceMutation.isLoading}
          >
            Run Full Maintenance
          </Button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="outline">Specific Operations</Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              <DropdownMenuItem onClick={() => maintenanceMutation.mutate(['compaction'])}>
                Compact Files
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => maintenanceMutation.mutate(['snapshot_expiration'])}>
                Expire Snapshots
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => maintenanceMutation.mutate(['orphan_cleanup'])}>
                Clean Orphan Files
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>

        {/* Policy Settings */}
        <MaintenancePolicySettings
          tableIdentifier={tableIdentifier}
          policy={health?.maintenance_policy}
        />
      </CardContent>
    </Card>
  );
}
```

### Catalog Health Dashboard

Dashboard view showing health across all tables:

```tsx
function CatalogHealthDashboard() {
  const { data: summary } = useQuery('catalogHealth', api.getCatalogHealthSummary);

  return (
    <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
      {/* Health Distribution */}
      <Card>
        <CardHeader>
          <CardTitle>Table Health Distribution</CardTitle>
        </CardHeader>
        <CardContent>
          <PieChart data={[
            { name: 'Excellent', value: summary?.excellent_count, color: '#22c55e' },
            { name: 'Good', value: summary?.good_count, color: '#3b82f6' },
            { name: 'Fair', value: summary?.fair_count, color: '#eab308' },
            { name: 'Poor', value: summary?.poor_count, color: '#f97316' },
            { name: 'Critical', value: summary?.critical_count, color: '#ef4444' },
          ]} />
        </CardContent>
      </Card>

      {/* Maintenance Needs */}
      <Card>
        <CardHeader>
          <CardTitle>Maintenance Needs</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="space-y-2">
            <div className="flex justify-between">
              <span>Needs Compaction</span>
              <Badge>{summary?.tables_needing_compaction}</Badge>
            </div>
            <div className="flex justify-between">
              <span>Needs Snapshot Expiration</span>
              <Badge>{summary?.tables_needing_snapshot_expiration}</Badge>
            </div>
            <div className="flex justify-between">
              <span>Has Orphan Files</span>
              <Badge>{summary?.tables_with_orphan_files}</Badge>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Storage Reclaim */}
      <Card>
        <CardHeader>
          <CardTitle>Reclaimable Storage</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="text-3xl font-bold">
            {formatBytes(summary?.estimated_reclaimable_bytes)}
          </div>
          <p className="text-muted-foreground">
            of {formatBytes(summary?.total_size_bytes)} total
          </p>
        </CardContent>
      </Card>

      {/* Critical Tables */}
      <Card>
        <CardHeader>
          <CardTitle>Critical Tables</CardTitle>
        </CardHeader>
        <CardContent>
          {summary?.critical_tables.map(table => (
            <Link key={table} to={`/tables/${table}`}>
              <Badge variant="destructive" className="mr-1 mb-1">
                {table}
              </Badge>
            </Link>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}
```

---

## Migration Plan

### Phase 1: Schema and Core (Week 1)

1. Create `iceberg_maintenance_history` table
2. Implement `HealthAnalyzer` class
3. Implement `MaintenanceService` with compaction and snapshot expiration
4. Add health endpoints to API

### Phase 2: Full Operations (Week 2)

1. Implement orphan file cleanup
2. Implement manifest rewriting
3. Add policy management endpoints
4. Implement property updates for metrics/tags

### Phase 3: Scheduling (Week 3)

1. Implement `MaintenanceScheduler`
2. Register scheduled jobs
3. Add maintenance history endpoints
4. Create maintenance report generation

### Phase 4: UI Integration (Week 4)

1. Add health badge to table list
2. Create table maintenance panel
3. Build catalog health dashboard
4. Add maintenance history viewer

---

## Security Considerations

1. **Access Control**: Require `ADMIN` permission for maintenance operations
2. **Rate Limiting**: Limit concurrent maintenance operations per user
3. **Audit Trail**: Log all maintenance operations with user context
4. **Dry Run**: Always support dry run for preview before changes
5. **Rollback**: Document that Iceberg supports time-travel for recovery

---

## Performance Considerations

1. **Async Execution**: Run maintenance operations asynchronously via reactors
2. **Throttling**: Limit concurrent file operations to avoid I/O saturation
3. **Batching**: Process files in batches for large tables
4. **Maintenance Windows**: Default to off-peak hours (2-6 AM UTC)
5. **Progress Tracking**: Support partial progress for long-running operations
6. **Table Locking**: Use Iceberg's optimistic concurrency, retry on conflicts

---

## Configuration

### Environment Variables

```bash
# Maintenance defaults
ICEBERG_MAINTENANCE_COMPACTION_TARGET_SIZE=268435456
ICEBERG_MAINTENANCE_SNAPSHOT_MAX_AGE_DAYS=7
ICEBERG_MAINTENANCE_ORPHAN_MAX_AGE_DAYS=3
ICEBERG_MAINTENANCE_SCHEDULE_ENABLED=true
ICEBERG_MAINTENANCE_SCHEDULE_WINDOW_START=02:00
ICEBERG_MAINTENANCE_SCHEDULE_WINDOW_END=06:00
```

### App Config

```json
{
  "iceberg_maintenance": {
    "enabled": true,
    "health_scan_interval_hours": 1,
    "auto_maintenance_enabled": true,
    "default_compaction_target_bytes": 268435456,
    "default_snapshot_retention_days": 7,
    "default_orphan_cleanup_days": 3,
    "max_concurrent_maintenance_jobs": 3,
    "notification_channel": "slack"
  }
}
```

---

## Open Questions

1. Should maintenance operations run synchronously or always via reactors?
2. What notification channels should be supported for alerts (email, Slack, webhook)?
3. Should we support per-namespace default policies?
4. How should we handle tables with active writers during maintenance?
5. Should dry-run mode estimate storage savings more accurately by scanning S3?
