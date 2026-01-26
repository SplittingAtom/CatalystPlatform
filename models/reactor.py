"""Pydantic models for Reactor module."""

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


# ============================================================================
# Enums
# ============================================================================


class ReactorStatus(str, Enum):
    """Status of a reactor."""

    ACTIVE = "active"
    DRAINING = "draining"
    OFFLINE = "offline"
    UNHEALTHY = "unhealthy"


class WorkloadStatus(str, Enum):
    """Status of a workload."""

    PENDING = "pending"
    DISPATCHED = "dispatched"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"


class WorkloadPriority(str, Enum):
    """Priority levels for workloads."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


# ============================================================================
# Reactor Capability Models
# ============================================================================


class ReactorCapabilities(BaseModel):
    """Capabilities of a reactor."""

    job_types: list[str] = Field(
        default_factory=lambda: ["query", "pipeline", "ingestion", "script"],
        description="Supported job types",
    )
    max_concurrent_jobs: int = Field(default=4, ge=1, le=100, description="Max concurrent jobs")
    max_memory_mb: int = Field(default=8192, ge=256, description="Max memory in MB")
    has_gpu: bool = Field(default=False, description="Whether reactor has GPU")
    tags: list[str] = Field(default_factory=list, description="Tags for routing")


# ============================================================================
# Reactor Request Models
# ============================================================================


class ReactorRegister(BaseModel):
    """Request model for reactor registration."""

    reactor_id: str = Field(..., min_length=1, max_length=255, description="Unique reactor identifier")
    name: str = Field(..., min_length=1, max_length=255, description="Human-readable name")
    endpoint: str = Field(..., min_length=1, max_length=500, description="Callback URL for work dispatch")
    capabilities: ReactorCapabilities = Field(default_factory=ReactorCapabilities)
    version: Optional[str] = Field(default=None, max_length=50, description="Reactor version")


class ReactorHeartbeat(BaseModel):
    """Request model for reactor heartbeat."""

    status: ReactorStatus = Field(default=ReactorStatus.ACTIVE)
    current_jobs: int = Field(default=0, ge=0)
    memory_used_mb: Optional[int] = Field(default=None, ge=0)
    cpu_percent: Optional[Decimal] = Field(default=None, ge=0, le=100)
    jobs_completed: Optional[int] = Field(default=None, ge=0)
    jobs_failed: Optional[int] = Field(default=None, ge=0)
    uptime_seconds: Optional[int] = Field(default=None, ge=0)


class ReactorUpdate(BaseModel):
    """Request model for updating a reactor."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    endpoint: Optional[str] = Field(default=None, min_length=1, max_length=500)
    capabilities: Optional[ReactorCapabilities] = Field(default=None)
    status: Optional[ReactorStatus] = Field(default=None)


# ============================================================================
# Reactor Response Models
# ============================================================================


class Reactor(BaseModel):
    """Response model for a reactor."""

    id: UUID
    reactor_id: str
    name: str
    endpoint: str
    status: ReactorStatus
    capabilities: dict[str, Any]
    version: Optional[str]
    last_heartbeat_at: Optional[datetime]
    current_jobs: int
    memory_used_mb: Optional[int]
    cpu_percent: Optional[Decimal]
    jobs_completed: int
    jobs_failed: int
    consecutive_failures: int
    api_token: Optional[str] = None
    registered_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class ReactorSummary(BaseModel):
    """Summary model for reactor in lists."""

    id: UUID
    reactor_id: str
    name: str
    endpoint: str
    status: ReactorStatus
    current_jobs: int
    jobs_completed: int
    jobs_failed: int
    last_heartbeat_at: Optional[datetime]

    class Config:
        from_attributes = True


class ReactorRegistrationResponse(BaseModel):
    """Response model for reactor registration."""

    registered: bool
    reactor_id: str
    heartbeat_interval_seconds: int = 30
    api_token: Optional[str] = None


# ============================================================================
# Workload Request Models
# ============================================================================


class WorkloadInput(BaseModel):
    """Input specification for a workload."""

    type: str = Field(..., description="Input type: table, data, stream")
    source: Optional[str] = Field(default=None, description="Source table identifier")
    data: Optional[dict[str, Any]] = Field(default=None, description="Inline data")
    filters: Optional[dict[str, Any]] = Field(default=None, description="Pre-filters")
    columns: Optional[list[str]] = Field(default=None, description="Columns to fetch")
    limit: Optional[int] = Field(default=None, ge=1, description="Row limit")


class WorkloadOutput(BaseModel):
    """Output specification for a workload."""

    type: str = Field(default="return", description="Output type: table, return, both")
    target: Optional[str] = Field(default=None, description="Target table identifier")
    mode: str = Field(default="overwrite", description="Write mode: overwrite, append")


class WorkloadCreate(BaseModel):
    """Request model for creating a workload."""

    job_type: str = Field(..., description="Type of job: query, pipeline, ingestion, script")
    priority: WorkloadPriority = Field(default=WorkloadPriority.NORMAL)
    input: WorkloadInput = Field(..., description="Input specification")
    operations: list[dict[str, Any]] = Field(default_factory=list, description="Operations to perform")
    output: WorkloadOutput = Field(default_factory=WorkloadOutput)
    timeout_seconds: int = Field(default=3600, ge=1, le=86400)
    max_retries: int = Field(default=3, ge=0, le=10)


class WorkloadDispatch(BaseModel):
    """Full workload dispatch payload sent to reactor."""

    workload_id: str
    execution_id: Optional[str] = None
    job_type: str
    priority: str
    timeout_seconds: int
    input: dict[str, Any]
    operations: list[dict[str, Any]]
    output: dict[str, Any]
    callback_url: str
    api_token: str


# ============================================================================
# Workload Response Models
# ============================================================================


class Workload(BaseModel):
    """Response model for a workload."""

    id: UUID
    workload_id: str
    execution_id: Optional[UUID]
    reactor_id: Optional[UUID]
    reactor_name: Optional[str] = None
    status: WorkloadStatus
    job_type: str
    priority: str
    input: dict[str, Any]
    operations: list[dict[str, Any]]
    output: dict[str, Any]
    created_at: datetime
    dispatched_at: Optional[datetime]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    timeout_at: Optional[datetime]
    duration_ms: Optional[int]
    result: Optional[dict[str, Any]]
    error: Optional[dict[str, Any]]
    metrics: Optional[dict[str, Any]]
    progress_percent: int
    rows_processed: int
    current_operation: Optional[str]
    retry_count: int
    max_retries: int

    class Config:
        from_attributes = True


class WorkloadSummary(BaseModel):
    """Summary model for workload in lists."""

    id: UUID
    workload_id: str
    reactor_id: Optional[UUID]
    reactor_name: Optional[str] = None
    status: WorkloadStatus
    job_type: str
    priority: str
    progress_percent: int
    created_at: datetime
    duration_ms: Optional[int]


# ============================================================================
# Callback Models (Reactor -> API)
# ============================================================================


class WorkloadProgressCallback(BaseModel):
    """Progress update from reactor."""

    workload_id: str
    execution_id: Optional[str] = None
    reactor_id: str
    status: WorkloadStatus = WorkloadStatus.RUNNING
    progress_percent: int = Field(ge=0, le=100)
    rows_processed: int = Field(default=0, ge=0)
    current_operation: Optional[str] = None
    message: Optional[str] = None


class WorkloadResultData(BaseModel):
    """Result data from workload execution."""

    rows_processed: int = 0
    rows_output: int = 0
    output_written: bool = False
    target_table: Optional[str] = None
    data: Optional[dict[str, Any]] = None


class WorkloadErrorData(BaseModel):
    """Error data from workload failure."""

    code: str
    message: str
    operation_index: Optional[int] = None
    details: Optional[dict[str, Any]] = None


class WorkloadMetrics(BaseModel):
    """Execution metrics from reactor."""

    peak_memory_mb: Optional[int] = None
    cpu_seconds: Optional[float] = None


class WorkloadCompleteCallback(BaseModel):
    """Completion callback from reactor."""

    workload_id: str
    execution_id: Optional[str] = None
    reactor_id: str
    status: WorkloadStatus
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    duration_ms: Optional[int] = None
    result: Optional[WorkloadResultData] = None
    error: Optional[WorkloadErrorData] = None
    metrics: Optional[WorkloadMetrics] = None
    retryable: bool = False


# ============================================================================
# List/Filter Models
# ============================================================================


class ReactorListFilters(BaseModel):
    """Filters for listing reactors."""

    status: Optional[ReactorStatus] = Field(default=None)
    has_capacity: Optional[bool] = Field(default=None, description="Filter to reactors with available capacity")


class ReactorListResponse(BaseModel):
    """Response model for listing reactors."""

    reactors: list[ReactorSummary]
    total: int
    active_count: int
    total_capacity: int
    current_load: int


class WorkloadListFilters(BaseModel):
    """Filters for listing workloads."""

    status: Optional[WorkloadStatus] = Field(default=None)
    reactor_id: Optional[UUID] = Field(default=None)
    job_type: Optional[str] = Field(default=None)
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=50, ge=1, le=100)


class WorkloadListResponse(BaseModel):
    """Response model for listing workloads."""

    workloads: list[WorkloadSummary]
    total: int
    page: int
    limit: int
    has_more: bool


# ============================================================================
# Health Models
# ============================================================================


class ReactorHealth(BaseModel):
    """Health status for reactor subsystem."""

    status: str
    total_reactors: int
    active_reactors: int
    total_capacity: int
    current_load: int
    pending_workloads: int
    running_workloads: int


# ============================================================================
# Workload Logging Enums
# ============================================================================


class WorkloadLogEventType(str, Enum):
    """Event types for workload logging."""

    # Lifecycle events
    CREATED = "created"
    DISPATCHED = "dispatched"
    STARTED = "started"
    PROGRESS = "progress"
    COMPLETED = "completed"
    FAILED = "failed"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"

    # Retry events
    RETRY_SCHEDULED = "retry_scheduled"
    RETRY_STARTED = "retry_started"

    # Reactor events
    REACTOR_ASSIGNED = "reactor_assigned"
    REACTOR_REASSIGNED = "reactor_reassigned"
    REACTOR_UNAVAILABLE = "reactor_unavailable"

    # Error events
    VALIDATION_ERROR = "validation_error"
    DISPATCH_ERROR = "dispatch_error"
    CALLBACK_ERROR = "callback_error"


class LogSeverity(str, Enum):
    """Severity levels for workload logs."""

    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


# ============================================================================
# Workload Log Filter Models
# ============================================================================


class WorkloadLogFilter(BaseModel):
    """Filters for querying workload logs."""

    user_id: Optional[UUID] = Field(default=None, description="Filter by user ID")
    module: Optional[str] = Field(default=None, description="Filter by module name")
    workload_id: Optional[UUID] = Field(default=None, description="Filter by workload ID")
    event_types: Optional[list[WorkloadLogEventType]] = Field(
        default=None, description="Filter by event types"
    )
    severities: Optional[list[LogSeverity]] = Field(
        default=None, description="Filter by severity levels"
    )
    from_date: Optional[datetime] = Field(default=None, description="Start of time range")
    to_date: Optional[datetime] = Field(default=None, description="End of time range")
    search: Optional[str] = Field(
        default=None, max_length=200, description="Full-text search in message/details"
    )


class WorkloadLogQuery(BaseModel):
    """Query parameters for workload log listing."""

    filters: WorkloadLogFilter = Field(default_factory=WorkloadLogFilter)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=1, le=500)
    sort_by: str = Field(default="created_at")
    sort_order: str = Field(default="desc", pattern="^(asc|desc)$")

    @field_validator("sort_by")
    @classmethod
    def validate_sort_by(cls, v: str) -> str:
        allowed = {"created_at", "event_type", "severity", "module"}
        if v not in allowed:
            raise ValueError(f"sort_by must be one of: {allowed}")
        return v


# ============================================================================
# Workload Log Response Models
# ============================================================================


class WorkloadLogEntry(BaseModel):
    """Single workload log entry."""

    id: UUID
    workload_id: UUID
    user_id: Optional[UUID] = None
    user_email: Optional[str] = None
    service_account_id: Optional[UUID] = None
    service_account_name: Optional[str] = None
    module: str
    event_type: WorkloadLogEventType
    severity: LogSeverity
    message: str
    details: Optional[dict[str, Any]] = None
    ip_address: Optional[str] = None
    request_id: Optional[UUID] = None
    created_at: datetime

    class Config:
        from_attributes = True


class WorkloadLogList(BaseModel):
    """Paginated list of workload logs."""

    items: list[WorkloadLogEntry]
    total: int
    page: int
    page_size: int
    total_pages: int


class WorkloadLogUserStats(BaseModel):
    """User statistics for workload logs."""

    user_id: Optional[UUID]
    email: Optional[str]
    count: int


class WorkloadLogStats(BaseModel):
    """Aggregated statistics for workload logs."""

    total_events: int
    by_event_type: dict[str, int]
    by_severity: dict[str, int]
    by_module: dict[str, int]
    by_user: list[WorkloadLogUserStats]
    time_range: dict[str, Optional[datetime]]


# ============================================================================
# Request Context for Logging
# ============================================================================


class RequestContext(BaseModel):
    """Context extracted from a request for logging purposes."""

    user_id: Optional[UUID] = None
    service_account_id: Optional[UUID] = None
    module: str = "unknown"
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    request_id: UUID

    class Config:
        from_attributes = True
