"""Pydantic models for Scheduler module."""

from datetime import datetime
from enum import Enum
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator, field_serializer


# ============================================================================
# Enums
# ============================================================================


class JobType(str, Enum):
    """Types of scheduled jobs."""

    INGESTION = "ingestion"
    QUERY = "query"
    SCRIPT = "script"
    FUSION_COMPACTION = "fusion_compaction"
    FEATURE_DATASET_BUILD = "feature_dataset_build"


class ExecutionMode(str, Enum):
    """How a job should be executed."""

    LOCAL = "local"  # Execute on local worker (default)
    REACTOR = "reactor"  # Dispatch to remote reactor


class JobStatus(str, Enum):
    """Status of a scheduled job."""

    ENABLED = "enabled"
    PAUSED = "paused"
    DISABLED = "disabled"


class ExecutionStatus(str, Enum):
    """Status of a job execution."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"


class TriggerType(str, Enum):
    """How the execution was triggered."""

    SCHEDULED = "scheduled"
    MANUAL = "manual"
    DEPENDENCY = "dependency"
    API = "api"


class WorkerStatus(str, Enum):
    """Status of a worker."""

    STARTING = "starting"
    RUNNING = "running"
    IDLE = "idle"
    BUSY = "busy"
    STOPPING = "stopping"
    STOPPED = "stopped"
    UNHEALTHY = "unhealthy"


# ============================================================================
# Worker Pool Models
# ============================================================================


class WorkerPoolCreate(BaseModel):
    """Request model for creating a worker pool."""

    name: str = Field(..., min_length=2, max_length=100, description="Pool name")
    description: Optional[str] = Field(default=None, description="Pool description")
    queue_name: str = Field(..., min_length=2, max_length=255, description="Queue name for this pool")
    max_workers: int = Field(default=10, ge=1, le=100, description="Maximum workers in pool")
    max_concurrent_jobs: int = Field(default=5, ge=1, le=50, description="Max concurrent jobs per worker")
    is_default: bool = Field(default=False, description="Whether this is the default pool")


class WorkerPoolUpdate(BaseModel):
    """Request model for updating a worker pool."""

    name: Optional[str] = Field(default=None, min_length=2, max_length=100)
    description: Optional[str] = Field(default=None)
    max_workers: Optional[int] = Field(default=None, ge=1, le=100)
    max_concurrent_jobs: Optional[int] = Field(default=None, ge=1, le=50)
    is_default: Optional[bool] = Field(default=None)
    is_active: Optional[bool] = Field(default=None)


class WorkerPool(BaseModel):
    """Response model for a worker pool."""

    id: UUID
    name: str
    description: Optional[str]
    queue_name: str
    max_workers: int
    max_concurrent_jobs: int
    is_default: bool
    is_active: bool
    worker_count: int = 0
    active_worker_count: int = 0
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class WorkerPoolSummary(BaseModel):
    """Summary model for worker pool in lists."""

    id: UUID
    name: str
    queue_name: str
    is_default: bool
    is_active: bool
    worker_count: int
    active_worker_count: int
    jobs_in_queue: int = 0


class Worker(BaseModel):
    """Response model for a registered worker."""

    id: UUID
    pool_id: UUID
    pool_name: Optional[str] = None
    worker_id: str
    hostname: str
    pid: Optional[int]
    status: WorkerStatus
    current_job_id: Optional[UUID] = None
    jobs_processed: int
    jobs_failed: int
    last_heartbeat: datetime
    started_at: datetime
    stopped_at: Optional[datetime] = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    class Config:
        from_attributes = True


class WorkerRegistration(BaseModel):
    """Request model for worker registration."""

    pool_name: str = Field(..., description="Name of pool to join")
    worker_id: str = Field(..., description="Unique worker identifier")
    hostname: str = Field(..., description="Worker hostname")
    pid: Optional[int] = Field(default=None, description="Worker process ID")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Worker metadata")


class WorkerHeartbeat(BaseModel):
    """Request model for worker heartbeat."""

    status: WorkerStatus = Field(default=WorkerStatus.RUNNING)
    current_job_id: Optional[UUID] = Field(default=None)
    jobs_processed: Optional[int] = Field(default=None)
    jobs_failed: Optional[int] = Field(default=None)


# ============================================================================
# Job Request Models
# ============================================================================


class JobCreate(BaseModel):
    """Request model for creating a scheduled job."""

    name: str = Field(..., min_length=1, max_length=255, description="Job name")
    description: Optional[str] = Field(default=None, description="Job description")
    job_type: JobType = Field(..., description="Type of job")
    cron_expression: str = Field(..., min_length=9, description="Cron expression (5 or 6 fields)")
    timezone: str = Field(default="UTC", description="Timezone for cron schedule")
    config: dict[str, Any] = Field(default_factory=dict, description="Job-specific configuration")
    max_runtime_seconds: int = Field(default=3600, ge=1, le=86400, description="Max runtime in seconds")
    retry_count: int = Field(default=0, ge=0, le=10, description="Number of retries on failure")
    retry_delay_seconds: int = Field(default=60, ge=0, le=3600, description="Delay between retries")
    timeout_seconds: int = Field(default=3600, ge=1, le=86400, description="Timeout in seconds")
    tags: list[str] = Field(default_factory=list, description="Tags for organization")
    worker_pool_id: Optional[UUID] = Field(default=None, description="Target worker pool (uses default if not specified)")
    execution_mode: ExecutionMode = Field(default=ExecutionMode.LOCAL, description="Execution mode: local worker or remote reactor")

    @field_validator("cron_expression")
    @classmethod
    def validate_cron(cls, v: str) -> str:
        """Validate cron expression format."""
        parts = v.split()
        if len(parts) < 5 or len(parts) > 6:
            raise ValueError("Cron expression must have 5 or 6 fields")
        return v

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, v: str) -> str:
        """Validate timezone."""
        import pytz
        try:
            pytz.timezone(v)
        except pytz.UnknownTimeZoneError:
            raise ValueError(f"Invalid timezone: {v}")
        return v

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v: list[str]) -> list[str]:
        """Validate tags."""
        if len(v) > 10:
            raise ValueError("Maximum 10 tags per job")
        for tag in v:
            if len(tag) > 50:
                raise ValueError(f"Tag '{tag}' exceeds 50 character limit")
        return v


class JobUpdate(BaseModel):
    """Request model for updating a scheduled job."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=255, description="Job name")
    description: Optional[str] = Field(default=None, description="Job description")
    cron_expression: Optional[str] = Field(default=None, min_length=9, description="Cron expression")
    timezone: Optional[str] = Field(default=None, description="Timezone for cron schedule")
    config: Optional[dict[str, Any]] = Field(default=None, description="Job-specific configuration")
    max_runtime_seconds: Optional[int] = Field(default=None, ge=1, le=86400, description="Max runtime")
    retry_count: Optional[int] = Field(default=None, ge=0, le=10, description="Number of retries")
    retry_delay_seconds: Optional[int] = Field(default=None, ge=0, le=3600, description="Retry delay")
    timeout_seconds: Optional[int] = Field(default=None, ge=1, le=86400, description="Timeout")
    tags: Optional[list[str]] = Field(default=None, description="Tags")
    worker_pool_id: Optional[UUID] = Field(default=None, description="Target worker pool")
    execution_mode: Optional[ExecutionMode] = Field(default=None, description="Execution mode")

    @field_validator("cron_expression")
    @classmethod
    def validate_cron(cls, v: Optional[str]) -> Optional[str]:
        """Validate cron expression format."""
        if v is None:
            return v
        parts = v.split()
        if len(parts) < 5 or len(parts) > 6:
            raise ValueError("Cron expression must have 5 or 6 fields")
        return v

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, v: Optional[str]) -> Optional[str]:
        """Validate timezone."""
        if v is None:
            return v
        import pytz
        try:
            pytz.timezone(v)
        except pytz.UnknownTimeZoneError:
            raise ValueError(f"Invalid timezone: {v}")
        return v

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        """Validate tags."""
        if v is None:
            return v
        if len(v) > 10:
            raise ValueError("Maximum 10 tags per job")
        for tag in v:
            if len(tag) > 50:
                raise ValueError(f"Tag '{tag}' exceeds 50 character limit")
        return v


# ============================================================================
# Job Response Models
# ============================================================================


class JobSummary(BaseModel):
    """Summary model for job list views."""

    id: UUID
    name: str
    description: Optional[str]
    job_type: JobType
    cron_expression: str
    timezone: str
    status: JobStatus
    tags: list[str]
    owner_id: Optional[UUID]
    owner_name: Optional[str] = None
    owner_email: Optional[str] = None
    worker_pool_id: Optional[UUID] = None
    worker_pool_name: Optional[str] = None
    execution_mode: ExecutionMode = ExecutionMode.LOCAL
    next_run_at: Optional[datetime]
    last_run_at: Optional[datetime]
    last_run_status: Optional[ExecutionStatus]
    run_count: int
    success_count: int
    failure_count: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class Job(BaseModel):
    """Full response model for a scheduled job."""

    id: UUID
    name: str
    description: Optional[str]
    job_type: JobType
    cron_expression: str
    timezone: str
    config: dict[str, Any]
    # Incremental ingestion state (spec §3.1); CAS-guarded via state_version
    state: dict[str, Any] = {}
    state_version: int = 0
    status: JobStatus
    max_runtime_seconds: int
    retry_count: int
    retry_delay_seconds: int
    timeout_seconds: int
    tags: list[str]
    owner_id: Optional[UUID]
    owner_name: Optional[str] = None
    owner_email: Optional[str] = None
    worker_pool_id: Optional[UUID] = None
    worker_pool_name: Optional[str] = None
    execution_mode: ExecutionMode = ExecutionMode.LOCAL
    next_run_at: Optional[datetime]
    last_run_at: Optional[datetime]
    last_run_status: Optional[ExecutionStatus]
    run_count: int
    success_count: int
    failure_count: int
    created_at: datetime
    updated_at: datetime

    @field_serializer("config")
    def _mask_config_secrets(self, config: dict[str, Any]) -> dict[str, Any]:
        """API responses never leak tokens — plaintext OR ciphertext (D9).

        Serialization-only: in-process consumers (executors, reactor
        dispatch) read job.config directly and see real values.
        """
        from core.ingestion_secrets import mask_job_config

        return mask_job_config(config)

    class Config:
        from_attributes = True


# ============================================================================
# Execution Models
# ============================================================================


class JobExecution(BaseModel):
    """Response model for a job execution."""

    id: UUID
    job_id: UUID
    job_name: Optional[str] = None
    status: ExecutionStatus
    trigger_type: TriggerType
    triggered_by: Optional[UUID]
    triggered_by_name: Optional[str] = None
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    duration_ms: Optional[int]
    output: dict[str, Any]
    error_message: Optional[str]
    logs: Optional[str]
    retry_attempt: int
    created_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# List/Filter Models
# ============================================================================


class JobListFilters(BaseModel):
    """Filters for listing jobs."""

    job_type: Optional[JobType] = Field(default=None, description="Filter by job type")
    status: Optional[JobStatus] = Field(default=None, description="Filter by status")
    tags: Optional[list[str]] = Field(default=None, description="Filter by tags")
    search: Optional[str] = Field(default=None, description="Search in name/description")
    page: int = Field(default=1, ge=1, description="Page number")
    limit: int = Field(default=20, ge=1, le=100, description="Results per page")
    sort_by: str = Field(default="updated", description="Sort by: updated, created, name, next_run")
    sort_order: str = Field(default="desc", description="Sort order: asc, desc")


class JobListResponse(BaseModel):
    """Response model for listing jobs."""

    jobs: list[JobSummary]
    total: int
    page: int
    limit: int
    has_more: bool


class ExecutionListFilters(BaseModel):
    """Filters for listing executions."""

    job_id: Optional[UUID] = Field(default=None, description="Filter by job ID")
    status: Optional[ExecutionStatus] = Field(default=None, description="Filter by status")
    trigger_type: Optional[TriggerType] = Field(default=None, description="Filter by trigger type")
    page: int = Field(default=1, ge=1, description="Page number")
    limit: int = Field(default=50, ge=1, le=100, description="Results per page")


class ExecutionListResponse(BaseModel):
    """Response model for listing executions."""

    executions: list[JobExecution]
    total: int
    page: int
    limit: int
    has_more: bool


# ============================================================================
# Scheduler State Models
# ============================================================================


class SchedulerState(BaseModel):
    """Response model for scheduler state."""

    is_paused: bool
    paused_at: Optional[datetime]
    paused_by: Optional[UUID]
    paused_by_name: Optional[str] = None
    pause_reason: Optional[str]
    updated_at: datetime

    class Config:
        from_attributes = True


class SchedulerHealth(BaseModel):
    """Response model for scheduler health check."""

    status: str
    database: str
    feature_enabled: bool
    scheduler_paused: bool
    cron_scheduler_running: bool = False
    total_jobs: int
    enabled_jobs: int
    pending_executions: int
    # Phase 3 queue fields (optional for backwards compatibility)
    queue_depth: int = 0
    active_workers: int = 0
    jobs_last_hour: int = 0


# ============================================================================
# Cron Helper Models
# ============================================================================


class CronValidation(BaseModel):
    """Response model for cron validation."""

    valid: bool
    expression: str
    description: Optional[str] = None
    error: Optional[str] = None


class CronNextRuns(BaseModel):
    """Response model for next scheduled runs."""

    expression: str
    timezone: str
    next_runs: list[datetime]


# ============================================================================
# Job Configuration Models
# ============================================================================


class IngestionJobConfig(BaseModel):
    """Validated configuration for ingestion jobs."""

    source_type: Literal["api", "file", "directory", "application"] = "api"

    # API source fields
    source_url: Optional[str] = Field(default=None, description="URL for API ingestion")
    headers: Optional[dict[str, str]] = Field(default=None, description="HTTP headers for API requests")
    json_path: Optional[str] = Field(default=None, description="JSON path for extracting data from API response")
    timeout: int = Field(default=30, ge=5, le=300, description="Request timeout in seconds")

    # File/directory source fields
    source_path: Optional[str] = Field(default=None, description="File or directory path")
    file_pattern: Optional[str] = Field(default=None, description="Glob pattern for directory (e.g., '*.csv')")
    recursive: bool = Field(default=False, description="Recursively scan subdirectories")

    # Application source fields
    app_name: Optional[str] = Field(default=None, description="Application name (e.g., 'home_assistant')")
    app_url: Optional[str] = Field(default=None, description="Application base URL")
    app_token: Optional[str] = Field(default=None, description="Application access token")
    app_endpoint: Optional[str] = Field(default=None, description="Application endpoint (e.g., 'states', 'history')")
    entity_filter: Optional[str] = Field(default=None, description="Comma-separated entity ID prefixes to filter")

    # Target configuration
    target_table: str = Field(..., min_length=5, description="Target table in 'catalog.namespace.table' format")
    write_mode: Literal["append", "overwrite", "upsert"] = Field(..., description="How to write to target table (explicit — no implicit default, spec D4). Upsert keys come from the table's identifier fields (D1)")
    create_table: bool = Field(default=False, description="Create table if it doesn't exist")
    normalize_columns: bool = Field(default=True, description="Normalize column names to snake_case")

    @field_validator("headers")
    @classmethod
    def validate_headers(cls, v: Optional[dict[str, str]]) -> Optional[dict[str, str]]:
        """Validate HTTP headers for security."""
        if v is None:
            return v

        blocked_headers = {"host", "content-length", "transfer-encoding"}
        for key, value in v.items():
            if key.lower() in blocked_headers:
                raise ValueError(f"Header '{key}' is not allowed")
            # Check for header injection (newlines)
            if "\n" in key or "\r" in key or "\n" in value or "\r" in value:
                raise ValueError(f"Invalid characters in header: {key}")
        return v

    @model_validator(mode="after")
    def validate_source(self) -> "IngestionJobConfig":
        """Validate source configuration based on source type."""
        if self.source_type == "api" and not self.source_url:
            raise ValueError("source_url is required for API ingestion")
        if self.source_type in ("file", "directory") and not self.source_path:
            raise ValueError("source_path is required for file/directory ingestion")
        if self.source_type == "application":
            if not self.app_url:
                raise ValueError("app_url is required for application ingestion")
            if not self.app_token:
                raise ValueError("app_token is required for application ingestion")

        # Validate target table format
        parts = self.target_table.split(".")
        if len(parts) != 3:
            raise ValueError("target_table must be in 'catalog.namespace.table' format")

        return self


class IngestionConfigValidation(BaseModel):
    """Response model for ingestion config validation."""

    valid: bool
    config: Optional[dict[str, Any]] = None
    errors: Optional[list[dict[str, Any]]] = None


class IngestionTestResult(BaseModel):
    """Response model for ingestion source test/preview."""

    success: bool
    source_type: str
    row_count: int = 0
    columns: list[str] = Field(default_factory=list)
    preview_data: Optional[dict[str, list[Any]]] = None
    files_found: Optional[list[str]] = None  # For directory source
    error: Optional[str] = None


# ============================================================================
# Scheduled Ingestion Models (Convenience layer for Ingestion Module)
# ============================================================================


class ScheduledIngestionCreate(BaseModel):
    """Request model for creating a scheduled ingestion job.

    This is a convenience model that combines ingestion config with
    scheduler settings. It creates a Job with job_type=INGESTION.
    """

    # Job identification
    name: str = Field(..., min_length=1, max_length=255, description="Job name")
    description: Optional[str] = Field(default=None, description="Job description")

    # Schedule
    cron_expression: str = Field(..., min_length=9, description="Cron expression (5 or 6 fields)")
    timezone: str = Field(default="UTC", description="Timezone for cron schedule")

    # Ingestion source configuration
    source_type: Literal["api", "file", "directory", "application"] = Field(default="api", description="Source type")

    # API source fields
    source_url: Optional[str] = Field(default=None, description="URL for API ingestion")
    headers: Optional[dict[str, str]] = Field(default=None, description="HTTP headers for API requests")
    json_path: Optional[str] = Field(default=None, description="JSON path for extracting data")
    timeout: int = Field(default=30, ge=5, le=300, description="Request timeout in seconds")

    # File/directory source fields
    source_path: Optional[str] = Field(default=None, description="File or directory path")
    file_pattern: Optional[str] = Field(default=None, description="Glob pattern for directory")
    recursive: bool = Field(default=False, description="Recursively scan subdirectories")

    # Application source fields
    app_name: Optional[str] = Field(default=None, description="Application name (e.g., 'home_assistant')")
    app_url: Optional[str] = Field(default=None, description="Application base URL")
    app_token: Optional[str] = Field(default=None, description="Application access token")
    app_endpoint: Optional[str] = Field(default=None, description="Application endpoint (e.g., 'states', 'history')")
    entity_filter: Optional[str] = Field(default=None, description="Comma-separated entity ID prefixes to filter")

    # Target configuration
    target_table: str = Field(..., min_length=5, description="Target table in 'catalog.namespace.table' format")
    write_mode: Literal["append", "overwrite", "upsert"] = Field(..., description="How to write to target table (explicit — no implicit default, spec D4). Upsert keys come from the table's identifier fields (D1)")
    create_table: bool = Field(default=False, description="Create table if it doesn't exist")
    normalize_columns: bool = Field(default=True, description="Normalize column names to snake_case")

    # Scheduler settings
    tags: list[str] = Field(default_factory=list, description="Tags for organization")
    max_runtime_seconds: int = Field(default=3600, ge=1, le=86400, description="Max runtime in seconds")
    retry_count: int = Field(default=0, ge=0, le=10, description="Number of retries on failure")

    @field_validator("cron_expression")
    @classmethod
    def validate_cron(cls, v: str) -> str:
        """Validate cron expression format."""
        parts = v.split()
        if len(parts) < 5 or len(parts) > 6:
            raise ValueError("Cron expression must have 5 or 6 fields")
        return v

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, v: str) -> str:
        """Validate timezone."""
        import pytz
        try:
            pytz.timezone(v)
        except pytz.UnknownTimeZoneError:
            raise ValueError(f"Invalid timezone: {v}")
        return v

    @field_validator("headers")
    @classmethod
    def validate_headers(cls, v: Optional[dict[str, str]]) -> Optional[dict[str, str]]:
        """Validate HTTP headers for security."""
        if v is None:
            return v

        blocked_headers = {"host", "content-length", "transfer-encoding"}
        for key, value in v.items():
            if key.lower() in blocked_headers:
                raise ValueError(f"Header '{key}' is not allowed")
            if "\n" in key or "\r" in key or "\n" in value or "\r" in value:
                raise ValueError(f"Invalid characters in header: {key}")
        return v

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, v: list[str]) -> list[str]:
        """Validate tags."""
        if len(v) > 10:
            raise ValueError("Maximum 10 tags per job")
        for tag in v:
            if len(tag) > 50:
                raise ValueError(f"Tag '{tag}' exceeds 50 character limit")
        return v

    @model_validator(mode="after")
    def validate_source(self) -> "ScheduledIngestionCreate":
        """Validate source configuration based on source type."""
        if self.source_type == "api" and not self.source_url:
            raise ValueError("source_url is required for API ingestion")
        if self.source_type in ("file", "directory") and not self.source_path:
            raise ValueError("source_path is required for file/directory ingestion")
        if self.source_type == "application":
            if not self.app_url:
                raise ValueError("app_url is required for application ingestion")
            if not self.app_token:
                raise ValueError("app_token is required for application ingestion")

        # Validate target table format
        parts = self.target_table.split(".")
        if len(parts) != 3:
            raise ValueError("target_table must be in 'catalog.namespace.table' format")

        return self

    def to_job_create(self) -> "JobCreate":
        """Convert to JobCreate for creating the scheduled job."""
        config = {
            "source_type": self.source_type,
            "target_table": self.target_table,
            "write_mode": self.write_mode,
            "create_table": self.create_table,
            "normalize_columns": self.normalize_columns,
        }

        # Add source-specific fields
        if self.source_type == "api":
            config["source_url"] = self.source_url
            config["timeout"] = self.timeout
            if self.headers:
                config["headers"] = self.headers
            if self.json_path:
                config["json_path"] = self.json_path
        elif self.source_type == "application":
            config["app_name"] = self.app_name
            config["app_url"] = self.app_url
            # spec §3.2 (D9): ciphertext only — plaintext never persists
            from core.ingestion_secrets import encrypt_token

            config["app_token_enc"] = encrypt_token(self.app_token)
            config["app_endpoint"] = self.app_endpoint or "states"
            if self.entity_filter:
                config["entity_filter"] = self.entity_filter
        else:
            config["source_path"] = self.source_path
            if self.source_type == "directory":
                if self.file_pattern:
                    config["file_pattern"] = self.file_pattern
                config["recursive"] = self.recursive

        # Ensure source_type is included as a tag for UI display
        tags = list(self.tags)
        if self.source_type not in tags:
            tags.append(self.source_type)

        return JobCreate(
            name=self.name,
            description=self.description,
            job_type=JobType.INGESTION,
            cron_expression=self.cron_expression,
            timezone=self.timezone,
            config=config,
            max_runtime_seconds=self.max_runtime_seconds,
            retry_count=self.retry_count,
            tags=tags,
        )


class ScheduledIngestionListFilters(BaseModel):
    """Filters for listing scheduled ingestion jobs."""

    source_type: Optional[Literal["api", "file", "directory", "application"]] = Field(
        default=None, description="Filter by source type"
    )
    target_table: Optional[str] = Field(default=None, description="Filter by target table (partial match)")
    status: Optional[JobStatus] = Field(default=None, description="Filter by status")
    search: Optional[str] = Field(default=None, description="Search in name/description")
    page: int = Field(default=1, ge=1, description="Page number")
    limit: int = Field(default=20, ge=1, le=100, description="Results per page")
