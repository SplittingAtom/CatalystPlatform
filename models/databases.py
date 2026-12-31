"""Database status and health models."""

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class DatabaseStatus(str, Enum):
    """Database connection status."""

    ONLINE = "online"
    OFFLINE = "offline"
    DEGRADED = "degraded"


class DatabaseMetrics(BaseModel):
    """Database performance and usage metrics."""

    version: Optional[str] = Field(None, description="PostgreSQL version string")
    uptime_seconds: Optional[float] = Field(None, description="Seconds since server start")
    active_connections: Optional[int] = Field(None, description="Currently active connections")
    max_connections: Optional[int] = Field(None, description="Maximum allowed connections")
    database_size_bytes: Optional[int] = Field(None, description="Database size in bytes")
    database_size_formatted: Optional[str] = Field(None, description="Human-readable size")
    tables_count: Optional[int] = Field(None, description="Number of tables in public schema")


class DatabaseInfo(BaseModel):
    """Information about a single database."""

    id: str = Field(..., description="Unique identifier (e.g., 'iceberg_catalog', 'app_db')")
    name: str = Field(..., description="Display name")
    role: str = Field(..., description="Description of database purpose")
    host: str = Field(..., description="Database host")
    port: int = Field(..., description="Database port")
    database: str = Field(..., description="Database name")
    status: DatabaseStatus = Field(..., description="Connection status")
    connection_time_ms: Optional[float] = Field(None, description="Connection latency in ms")
    metrics: Optional[DatabaseMetrics] = Field(None, description="Database metrics")
    error: Optional[str] = Field(None, description="Error message if connection failed")


class OverallStatus(str, Enum):
    """Overall system health status."""

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"


class DatabaseStatusResponse(BaseModel):
    """Response model for database status endpoint."""

    databases: list[DatabaseInfo] = Field(..., description="List of database statuses")
    overall_status: OverallStatus = Field(..., description="Overall system health")
    checked_at: datetime = Field(..., description="Timestamp of health check")


# ============================================================================
# Backup Models (CAT-375)
# ============================================================================


class BackupRunStatus(str, Enum):
    """State of one backup run."""

    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class BackupRun(BaseModel):
    """One run of the backup job. It covers all platform databases."""

    name: str = Field(..., description="Name of the Kubernetes Job")
    status: BackupRunStatus
    manual: bool = Field(..., description="Started by a person, not by the schedule")
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class BackupStatusResponse(BaseModel):
    """The backup schedule and its recent runs."""

    available: bool = Field(..., description="False when this installation has no backup job")
    reason: Optional[str] = Field(None, description="Why backups are not available")
    schedule: Optional[str] = Field(None, description="Cron expression")
    time_zone: Optional[str] = None
    suspended: bool = False
    last_success_at: Optional[datetime] = None
    runs: list[BackupRun] = Field(default_factory=list, description="Newest first")
