"""Iceberg table maintenance API routes.

Provides endpoints for:
- Table health analysis
- Snapshot expiration
- Maintenance history

Note: These endpoints follow the same authentication pattern as other
table endpoints. When auth_enabled is true, the auth middleware protects
these routes.
"""

import logging
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from api.middleware.permissions import require_access
from models.auth import AccessLevel

from core.table_maintenance import get_table_maintenance_service
from core.table_maintenance_repository import (
    TableMaintenanceRepository,
    get_table_maintenance_repository,
)
from models.table_maintenance import (
    CatalogHealthResponse,
    MaintenanceHistoryItem,
    MaintenanceHistoryResponse,
    MaintenanceOperationType,
    MaintenanceRequest,
    MaintenanceResponse,
    MaintenanceStatus,
    TableHealthResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/maintenance", tags=["Table Maintenance"])

# The auth middleware only establishes who is calling: every route names its guard.
READ = [Depends(require_access("catalog", AccessLevel.READER, log_first=True))]
WRITE = [Depends(require_access("catalog", AccessLevel.CONTRIBUTOR, log_first=True))]

# Validation patterns for table identifiers
# Namespace can have dots (e.g., "baseball.bronze"), table names cannot
NAMESPACE_PATTERN = re.compile(r"^[a-z][a-z0-9_.]*$")
TABLE_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


def get_repository() -> TableMaintenanceRepository:
    """Get the global repository instance."""
    repo = get_table_maintenance_repository()
    if repo is None:
        raise HTTPException(
            status_code=500,
            detail="Application database not configured",
        )
    return repo


def validate_table_identifier(namespace: str, table_name: str) -> str:
    """Validate and return a table identifier.

    Args:
        namespace: Namespace (e.g., "baseball.bronze")
        table_name: Table name

    Returns:
        Full table identifier

    Raises:
        HTTPException: If validation fails
    """
    if not NAMESPACE_PATTERN.match(namespace):
        raise HTTPException(
            status_code=400,
            detail="Invalid namespace format. Must be lowercase letters, numbers, underscores, and dots.",
        )
    if not TABLE_NAME_PATTERN.match(table_name):
        raise HTTPException(
            status_code=400,
            detail="Invalid table name format. Must be lowercase letters, numbers, and underscores.",
        )
    return f"{namespace}.{table_name}"


# ============================================================================
# Table Health Endpoints
# ============================================================================


@router.get("/tables/{namespace}/{table_name}/health", response_model=TableHealthResponse, dependencies=READ)
def get_table_health(
    namespace: str,
    table_name: str,
):
    """Get health report for a table.

    Analyzes the table's metadata to provide:
    - Snapshot metrics (count, age, current snapshot)
    - File metrics (estimated from metadata)
    - Improvement tags (recommendations for maintenance)
    - Health score (0-100)

    Args:
        namespace: Namespace (e.g., "baseball.bronze")
        table_name: Table name

    Returns:
        TableHealthResponse with complete health report.

    Note: This uses metadata analysis only, not S3 scanning.
    """
    table_identifier = validate_table_identifier(namespace, table_name)

    try:
        service = get_table_maintenance_service()
        report = service.get_table_health(table_identifier)
        return TableHealthResponse(success=True, report=report)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Failed to get health for {table_identifier}")
        raise HTTPException(
            status_code=500,
            detail="Failed to analyze table health. Check server logs for details.",
        )


@router.post("/tables/{namespace}/{table_name}/health/refresh", response_model=TableHealthResponse, dependencies=WRITE)
def refresh_table_health(
    namespace: str,
    table_name: str,
):
    """Force re-analyze table health.

    This is equivalent to GET /health but explicitly signals a fresh analysis.
    Useful after performing maintenance operations.

    Args:
        namespace: Namespace (e.g., "baseball.bronze")
        table_name: Table name

    Returns:
        TableHealthResponse with fresh health report.
    """
    # Currently same as get_table_health since we don't cache
    return get_table_health(namespace, table_name)


# ============================================================================
# Maintenance Execution Endpoints
# ============================================================================


@router.post("/tables/{namespace}/{table_name}/maintain", response_model=MaintenanceResponse, dependencies=WRITE)
def run_maintenance(
    namespace: str,
    table_name: str,
    request: MaintenanceRequest,
):
    """Run maintenance operations on a table.

    Currently supported operations:
    - snapshot_expiration: Remove old snapshots (PyIceberg 0.10.0)
    - health_analysis: Run and record health analysis

    Future operations (when PyIceberg supports):
    - compaction: Rewrite small data files
    - orphan_cleanup: Remove orphaned files
    - manifest_rewrite: Optimize manifest files

    Args:
        namespace: Namespace (e.g., "baseball.bronze")
        table_name: Table name
        request: MaintenanceRequest with:
            - operations: List of operations to run
            - dry_run: If True, simulate but don't execute (default: True)
            - snapshot_expiration: Options for snapshot expiration

    Returns:
        MaintenanceResponse with operation results.

    Example request:
    ```json
    {
        "operations": ["snapshot_expiration"],
        "dry_run": false,
        "snapshot_expiration": {
            "max_age_days": 7,
            "min_to_keep": 5
        }
    }
    ```
    """
    table_identifier = validate_table_identifier(namespace, table_name)

    try:
        service = get_table_maintenance_service()
        result = service.run_maintenance(
            table_identifier=table_identifier,
            request=request,
        )
        return MaintenanceResponse(success=True, result=result)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Maintenance failed for {table_identifier}")
        raise HTTPException(
            status_code=500,
            detail="Maintenance operation failed. Check server logs for details.",
        )


# ============================================================================
# Maintenance History Endpoints
# ============================================================================


@router.get(
    "/tables/{namespace}/{table_name}/history",
    response_model=MaintenanceHistoryResponse,
    dependencies=READ,
)
def get_table_maintenance_history(
    namespace: str,
    table_name: str,
    operation_type: Optional[MaintenanceOperationType] = Query(
        None, description="Filter by operation type"
    ),
    status: Optional[MaintenanceStatus] = Query(None, description="Filter by status"),
    dry_run: Optional[bool] = Query(None, description="Filter by dry_run flag"),
    limit: int = Query(50, ge=1, le=100, description="Max items to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
):
    """Get maintenance history for a specific table.

    Args:
        namespace: Namespace (e.g., "baseball.bronze")
        table_name: Table name
        operation_type: Filter by operation type
        status: Filter by status (pending, running, completed, failed, skipped)
        dry_run: Filter by dry_run flag
        limit: Maximum number of items to return
        offset: Pagination offset

    Returns:
        Paginated list of maintenance history items.
    """
    table_identifier = validate_table_identifier(namespace, table_name)

    try:
        repository = get_repository()
        history, total = repository.get_history(
            table_identifier=table_identifier,
            operation_type=operation_type,
            status=status,
            dry_run=dry_run,
            limit=limit,
            offset=offset,
        )

        return MaintenanceHistoryResponse(
            history=history,
            total_count=total,
            limit=limit,
            offset=offset,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Failed to get history for {table_identifier}")
        raise HTTPException(
            status_code=500,
            detail="Failed to retrieve maintenance history. Check server logs for details.",
        )


# ============================================================================
# Catalog-Wide Endpoints
# ============================================================================


@router.get("/summary", response_model=CatalogHealthResponse, dependencies=READ)
def get_catalog_health_summary(
    namespace: Optional[str] = Query(None, description="Filter by namespace"),
):
    """Get aggregated health summary across all tables.

    Provides a high-level overview of table health across the catalog:
    - Total table count
    - Count by health category (healthy, warning, critical)
    - Count of tables needing maintenance
    - Per-table summary with scores

    Args:
        namespace: Optional namespace to filter tables

    Returns:
        CatalogHealthResponse with aggregated summary.

    Note: This may be slow for large catalogs as it analyzes each table.
    """
    try:
        service = get_table_maintenance_service()
        summary = service.get_catalog_health_summary(namespace=namespace)
        return CatalogHealthResponse(success=True, summary=summary)

    except Exception as e:
        logger.exception("Failed to get catalog health summary")
        raise HTTPException(
            status_code=500,
            detail="Failed to generate catalog health summary. Check server logs for details.",
        )


@router.get("/history", response_model=MaintenanceHistoryResponse, dependencies=READ)
def get_all_maintenance_history(
    namespace: Optional[str] = Query(None, description="Filter by namespace"),
    operation_type: Optional[MaintenanceOperationType] = Query(
        None, description="Filter by operation type"
    ),
    status: Optional[MaintenanceStatus] = Query(None, description="Filter by status"),
    dry_run: Optional[bool] = Query(None, description="Filter by dry_run flag"),
    limit: int = Query(50, ge=1, le=100, description="Max items to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
):
    """Get maintenance history across all tables.

    Args:
        namespace: Filter by namespace
        operation_type: Filter by operation type
        status: Filter by status
        dry_run: Filter by dry_run flag
        limit: Maximum number of items to return
        offset: Pagination offset

    Returns:
        Paginated list of maintenance history items.
    """
    try:
        repository = get_repository()
        history, total = repository.get_history(
            namespace=namespace,
            operation_type=operation_type,
            status=status,
            dry_run=dry_run,
            limit=limit,
            offset=offset,
        )

        return MaintenanceHistoryResponse(
            history=history,
            total_count=total,
            limit=limit,
            offset=offset,
        )

    except Exception as e:
        logger.exception("Failed to get maintenance history")
        raise HTTPException(
            status_code=500,
            detail="Failed to retrieve maintenance history. Check server logs for details.",
        )


@router.get("/operations/{operation_id}", response_model=MaintenanceHistoryItem, dependencies=READ)
def get_operation_status(operation_id: int):
    """Get status of a specific maintenance operation.

    Args:
        operation_id: The operation ID

    Returns:
        MaintenanceHistoryItem with full operation details.
    """
    try:
        repository = get_repository()
        operation = repository.get_operation(operation_id)

        if not operation:
            raise HTTPException(
                status_code=404,
                detail=f"Operation {operation_id} not found",
            )

        return operation

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Failed to get operation {operation_id}")
        raise HTTPException(
            status_code=500,
            detail="Failed to retrieve operation. Check server logs for details.",
        )


@router.get("/statistics", dependencies=READ)
def get_maintenance_statistics():
    """Get maintenance statistics.

    Returns aggregate counts and totals for maintenance operations.

    Returns:
        Dictionary with status counts and totals.
    """
    try:
        repository = get_repository()
        stats = repository.get_statistics()

        return {
            "success": True,
            "statistics": stats,
        }

    except Exception as e:
        logger.exception("Failed to get maintenance statistics")
        raise HTTPException(
            status_code=500,
            detail="Failed to retrieve statistics. Check server logs for details.",
        )
