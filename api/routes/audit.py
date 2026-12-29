"""Catalog audit trail API routes.

Provides endpoints for:
- Querying audit trail with filters
- Getting resource history
- Getting user activity
- Getting audit statistics
"""

import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from api.middleware.permissions import require_access
from models.auth import AccessLevel

from config.settings import get_app_db_uri
from core.catalog_auditor import CatalogAuditor
from models.audit import (
    AuditLogEntry,
    AuditStatistics,
    AuditStatus,
    AuditTrailResponse,
    CatalogOperationType,
    CatalogResourceType,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/audit", tags=["Audit"])

# The auth middleware only establishes who is calling: every route names its guard.
READ = [Depends(require_access("logs", AccessLevel.READER, log_first=True))]

# Repository instance (initialized on first use)
_auditor: Optional[CatalogAuditor] = None


def get_auditor() -> CatalogAuditor:
    """Get or create the auditor instance."""
    global _auditor
    if _auditor is None:
        connection_string = get_app_db_uri()
        if not connection_string:
            raise HTTPException(
                status_code=500,
                detail="Application database not configured",
            )
        _auditor = CatalogAuditor(connection_string)
    return _auditor


# ============================================================================
# Audit Trail Endpoints
# ============================================================================


@router.get("/trail", response_model=AuditTrailResponse, dependencies=READ)
def get_audit_trail(
    resource_id: Optional[str] = Query(
        None, description="Filter by resource identifier (e.g., baseball.bronze.batting)"
    ),
    user_id: Optional[str] = Query(None, description="Filter by user ID"),
    operation: Optional[CatalogOperationType] = Query(
        None, description="Filter by operation type"
    ),
    resource_type: Optional[CatalogResourceType] = Query(
        None, description="Filter by resource type"
    ),
    status: Optional[AuditStatus] = Query(None, description="Filter by status"),
    start_time: Optional[datetime] = Query(
        None, description="Filter from timestamp (ISO format)"
    ),
    end_time: Optional[datetime] = Query(
        None, description="Filter to timestamp (ISO format)"
    ),
    limit: int = Query(100, ge=1, le=1000, description="Max entries to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
):
    """Get audit trail with optional filters.

    Returns paginated audit log entries matching the specified criteria.
    Entries are sorted by timestamp descending (newest first).

    Examples:
    - Get all operations: `/audit/trail`
    - Filter by table: `/audit/trail?resource_id=baseball.bronze.batting`
    - Filter by user: `/audit/trail?user_id=user-123`
    - Filter by operation type: `/audit/trail?operation=create_table`
    - Filter by time range: `/audit/trail?start_time=2024-01-01T00:00:00Z`
    """
    auditor = get_auditor()

    entries, total_count = auditor.get_audit_trail(
        resource_id=resource_id,
        user_id=user_id,
        operation=operation,
        resource_type=resource_type,
        status=status,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
        offset=offset,
    )

    return AuditTrailResponse(
        entries=entries,
        total_count=total_count,
        limit=limit,
        offset=offset,
    )


@router.get("/resource/{resource_id:path}", response_model=list[AuditLogEntry], dependencies=READ)
def get_resource_history(
    resource_id: str,
    limit: int = Query(50, ge=1, le=500, description="Max entries to return"),
):
    """Get complete audit history for a specific resource.

    Args:
        resource_id: Full resource path (e.g., baseball.bronze.batting)
        limit: Maximum number of entries to return

    Returns:
        List of audit entries for the resource, newest first
    """
    auditor = get_auditor()
    return auditor.get_resource_history(resource_id, limit=limit)


@router.get("/user/{user_id}", response_model=list[AuditLogEntry], dependencies=READ)
def get_user_activity(
    user_id: str,
    limit: int = Query(100, ge=1, le=1000, description="Max entries to return"),
):
    """Get all catalog operations performed by a user.

    Useful for security investigations and compliance audits.

    Args:
        user_id: User ID to query
        limit: Maximum number of entries to return

    Returns:
        List of audit entries for the user, newest first
    """
    auditor = get_auditor()
    return auditor.get_user_activity(user_id, limit=limit)


@router.get("/errors", response_model=list[AuditLogEntry], dependencies=READ)
def get_recent_errors(
    limit: int = Query(50, ge=1, le=500, description="Max entries to return"),
):
    """Get recent failed catalog operations.

    Useful for monitoring and troubleshooting catalog issues.

    Returns:
        List of failed audit entries, newest first
    """
    auditor = get_auditor()
    return auditor.get_recent_errors(limit=limit)


@router.get("/statistics", response_model=AuditStatistics, dependencies=READ)
def get_audit_statistics(
    start_time: Optional[datetime] = Query(
        None, description="Start of time period (ISO format)"
    ),
    end_time: Optional[datetime] = Query(
        None, description="End of time period (ISO format)"
    ),
):
    """Get audit statistics for a time period.

    Returns:
        Statistics including total operations, unique users, success/error counts,
        and breakdown by operation type.
    """
    auditor = get_auditor()
    return auditor.get_statistics(start_time=start_time, end_time=end_time)


# ============================================================================
# Health Check
# ============================================================================


@router.get("/health", dependencies=READ)
def audit_health():
    """Check audit module health."""
    auditor = get_auditor()
    db_ok = auditor.health_check()

    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
    }
