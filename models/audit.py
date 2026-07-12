"""Pydantic models for catalog audit logging."""

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class CatalogOperationType(str, Enum):
    """Types of catalog operations that are audited."""

    CREATE_NAMESPACE = "create_namespace"
    DROP_NAMESPACE = "drop_namespace"
    UPDATE_NAMESPACE = "update_namespace"
    CREATE_TABLE = "create_table"
    REGISTER_TABLE = "register_table"
    DROP_TABLE = "drop_table"
    PURGE_TABLE = "purge_table"
    UPDATE_TABLE = "update_table"
    ADD_COLUMN = "add_column"
    DROP_COLUMN = "drop_column"
    RENAME_COLUMN = "rename_column"
    UPDATE_COLUMN = "update_column"
    DELETE_ROWS = "delete_rows"
    OVERWRITE_FILTERED = "overwrite_filtered"
    ROLLBACK_TABLE = "rollback_table"
    CREATE_DOMAIN = "create_domain"
    DROP_DOMAIN = "drop_domain"


class CatalogResourceType(str, Enum):
    """Types of catalog resources."""

    NAMESPACE = "namespace"
    TABLE = "table"
    COLUMN = "column"
    DOMAIN = "domain"


class AuditStatus(str, Enum):
    """Status of an audited operation."""

    SUCCESS = "success"
    ERROR = "error"


class AuditLogEntry(BaseModel):
    """A single audit log entry."""

    id: int
    timestamp: datetime
    user_id: Optional[str] = None
    user_email: Optional[str] = None
    operation: CatalogOperationType
    resource_type: CatalogResourceType
    resource_identifier: str
    status: AuditStatus
    error_message: Optional[str] = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    duration_ms: Optional[int] = None


class AuditTrailRequest(BaseModel):
    """Request parameters for audit trail queries."""

    resource_id: Optional[str] = None
    user_id: Optional[str] = None
    operation: Optional[CatalogOperationType] = None
    resource_type: Optional[CatalogResourceType] = None
    status: Optional[AuditStatus] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    limit: int = Field(default=100, ge=1, le=1000)
    offset: int = Field(default=0, ge=0)


class AuditTrailResponse(BaseModel):
    """Response containing audit log entries."""

    entries: list[AuditLogEntry]
    total_count: int
    limit: int
    offset: int


class AuditStatistics(BaseModel):
    """Statistics about audit log entries."""

    total_operations: int
    unique_users: int
    success_count: int
    error_count: int
    operations_by_type: list[dict[str, Any]]
    period_start: Optional[datetime] = None
    period_end: Optional[datetime] = None
