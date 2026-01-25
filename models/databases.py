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
# Backup/Restore Models
# ============================================================================


class BackupInfo(BaseModel):
    """Information about a database backup file."""

    filename: str = Field(..., description="Backup filename")
    database_id: str = Field(..., description="Database ID (iceberg_catalog, app_db)")
    database_name: str = Field(..., description="Database display name")
    created_at: datetime = Field(..., description="When backup was created")
    size_bytes: int = Field(..., description="Backup file size in bytes")
    size_formatted: str = Field(..., description="Human-readable size")


class BackupListResponse(BaseModel):
    """Response model for listing backups."""

    backups: list[BackupInfo] = Field(..., description="List of available backups")
    total: int = Field(..., description="Total number of backups")
    backup_dir: str = Field(..., description="Backup directory path")


class BackupCreateRequest(BaseModel):
    """Request model for creating a backup."""

    pass  # No additional parameters needed for now


class BackupCreateResponse(BaseModel):
    """Response model for backup creation."""

    success: bool = Field(..., description="Whether backup was successful")
    backup: Optional[BackupInfo] = Field(None, description="Backup info if successful")
    error: Optional[str] = Field(None, description="Error message if failed")
    duration_seconds: float = Field(..., description="Time taken for backup")


class RestoreRequest(BaseModel):
    """Request model for restoring from backup."""

    filename: str = Field(..., description="Backup filename to restore from")


class RestoreResponse(BaseModel):
    """Response model for restore operation."""

    success: bool = Field(..., description="Whether restore was successful")
    message: str = Field(..., description="Status message")
    error: Optional[str] = Field(None, description="Error message if failed")
    duration_seconds: float = Field(..., description="Time taken for restore")
