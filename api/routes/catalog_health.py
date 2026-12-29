"""Catalog health check and auto-repair API routes.

Provides endpoints for:
- Viewing catalog health status
- Running manual health checks
- Viewing health check history
- Managing detected issues
- Running repairs (dry-run or actual)

Note: These endpoints follow the same authentication pattern as other catalog
endpoints. When auth_enabled is true, the auth middleware protects these routes.
The repair endpoint defaults to dry_run=True for safety.
"""

import logging
import threading
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from api.middleware.permissions import require_access
from models.auth import AccessLevel

from config.settings import get_app_db_uri
from core.catalog_health import get_catalog_health_checker
from core.catalog_health_repository import CatalogHealthRepository
from models.catalog_health import (
    CatalogHealthSummary,
    CatalogIssue,
    HealthCheckType,
    HealthRunDetail,
    HealthRunListResponse,
    HealthRunRequest,
    HealthStatus,
    IssueListResponse,
    IssueResolveRequest,
    IssueSeverity,
    RepairHistoryResponse,
    RepairRequest,
    RepairResponse,
    RepairStatus,
    TriggerType,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/catalog/health", tags=["Catalog Health"])

# The auth middleware only establishes who is calling: every route names its guard.
READ = [Depends(require_access("catalog", AccessLevel.READER, log_first=True))]
WRITE = [Depends(require_access("catalog", AccessLevel.CONTRIBUTOR, log_first=True))]

# Repository instance with thread-safe initialization
_repository: Optional[CatalogHealthRepository] = None
_repository_lock = threading.Lock()


def get_repository() -> CatalogHealthRepository:
    """Get or create the repository instance.

    Thread-safe via double-checked locking pattern.
    """
    global _repository
    if _repository is None:
        with _repository_lock:
            if _repository is None:
                connection_string = get_app_db_uri()
                if not connection_string:
                    raise HTTPException(
                        status_code=500,
                        detail="Application database not configured",
                    )
                _repository = CatalogHealthRepository(connection_string)
    return _repository


# ============================================================================
# Health Status Endpoints
# ============================================================================


@router.get("", response_model=CatalogHealthSummary, dependencies=READ)
def get_health_status():
    """Get overall catalog health status.

    Returns a summary including:
    - Current health status (healthy, warning, error, unknown)
    - Last check timestamp and status
    - Next scheduled check time
    - Open issue counts by severity
    - Scheduler status

    This is a lightweight endpoint that reads from cached/database state.
    """
    checker = get_catalog_health_checker()
    return checker.get_health_summary()


# ============================================================================
# Health Run Endpoints
# ============================================================================


@router.post("/run", response_model=HealthRunDetail, dependencies=WRITE)
def run_health_check(request: HealthRunRequest):
    """Trigger a manual health check.

    Args:
        request: Health run configuration including:
            - check_types: Specific checks to run (optional, defaults to all non-expensive)
            - include_expensive_checks: Whether to include snapshot_integrity and orphan_detection
            - timeout_seconds: Maximum time for the check (default 300)
            - triggered_by: Who triggered the check (for audit)

    Returns:
        Detailed results of the health check run.

    Note: This runs synchronously and may take several minutes for large catalogs.
    """
    checker = get_catalog_health_checker()

    try:
        result = checker.run_health_checks(
            check_types=request.check_types,
            include_expensive_checks=request.include_expensive_checks,
            timeout_seconds=request.timeout_seconds,
            triggered_by=request.triggered_by,
            trigger_type=TriggerType.API,
        )
        return result

    except Exception as e:
        logger.exception(f"Health check failed: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Health check failed: {str(e)}",
        )


@router.get("/runs", response_model=HealthRunListResponse, dependencies=READ)
def list_health_runs(
    status: Optional[HealthStatus] = Query(None, description="Filter by status"),
    trigger_type: Optional[TriggerType] = Query(None, description="Filter by trigger type"),
    limit: int = Query(20, ge=1, le=100, description="Max runs to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
):
    """List recent health check runs.

    Args:
        status: Filter by run status (healthy, warning, error, unknown)
        trigger_type: Filter by how the run was triggered (scheduled, manual, api)
        limit: Maximum number of runs to return
        offset: Pagination offset

    Returns:
        Paginated list of health run summaries.
    """
    repo = get_repository()
    runs, total_count = repo.get_recent_runs(
        limit=limit,
        offset=offset,
        status=status,
        trigger_type=trigger_type,
    )

    return HealthRunListResponse(
        runs=runs,
        total_count=total_count,
        limit=limit,
        offset=offset,
    )


@router.get("/runs/{run_id}", response_model=HealthRunDetail, dependencies=READ)
def get_health_run(run_id: int):
    """Get details of a specific health check run.

    Args:
        run_id: The health run ID

    Returns:
        Full run details including all individual check results.
    """
    repo = get_repository()
    run = repo.get_health_run(run_id)

    if not run:
        raise HTTPException(
            status_code=404,
            detail=f"Health run {run_id} not found",
        )

    return run


# ============================================================================
# Issue Endpoints
# ============================================================================


@router.get("/issues", response_model=IssueListResponse, dependencies=READ)
def list_issues(
    include_resolved: bool = Query(False, description="Include resolved issues"),
    severity: Optional[IssueSeverity] = Query(None, description="Filter by severity"),
    check_type: Optional[HealthCheckType] = Query(None, description="Filter by check type"),
    limit: int = Query(50, ge=1, le=500, description="Max issues to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
):
    """List detected catalog issues.

    Issues are sorted by severity (critical first) then by last detected time.

    Args:
        include_resolved: Whether to include resolved issues
        severity: Filter by severity (info, warning, error, critical)
        check_type: Filter by the type of check that detected the issue
        limit: Maximum number of issues to return
        offset: Pagination offset

    Returns:
        Paginated list of catalog issues.
    """
    repo = get_repository()
    issues, total_count = repo.list_issues(
        include_resolved=include_resolved,
        severity=severity,
        check_type=check_type,
        limit=limit,
        offset=offset,
    )

    return IssueListResponse(
        issues=issues,
        total_count=total_count,
        limit=limit,
        offset=offset,
    )


@router.get("/issues/{issue_id}", response_model=CatalogIssue, dependencies=READ)
def get_issue(issue_id: int):
    """Get details of a specific issue.

    Args:
        issue_id: The issue ID

    Returns:
        Full issue details.
    """
    repo = get_repository()
    issue = repo.get_issue(issue_id)

    if not issue:
        raise HTTPException(
            status_code=404,
            detail=f"Issue {issue_id} not found",
        )

    return issue


@router.post("/issues/{issue_id}/resolve", dependencies=WRITE)
def resolve_issue(issue_id: int, request: IssueResolveRequest):
    """Manually resolve an issue.

    Use this when an issue has been fixed outside of the auto-repair system.

    Args:
        issue_id: The issue ID to resolve
        request: Resolution details (who resolved it, notes)

    Returns:
        Success message with the resolved issue.
    """
    repo = get_repository()

    # Check issue exists
    issue = repo.get_issue(issue_id)
    if not issue:
        raise HTTPException(
            status_code=404,
            detail=f"Issue {issue_id} not found",
        )

    if issue.is_resolved:
        raise HTTPException(
            status_code=400,
            detail=f"Issue {issue_id} is already resolved",
        )

    success = repo.resolve_issue(
        issue_id,
        resolved_by=request.resolved_by,
        resolution_notes=request.resolution_notes,
    )

    if not success:
        raise HTTPException(
            status_code=500,
            detail="Failed to resolve issue",
        )

    # Get updated issue
    updated_issue = repo.get_issue(issue_id)

    return {
        "message": f"Issue {issue_id} resolved",
        "issue": updated_issue,
    }


# ============================================================================
# Repair Endpoints
# ============================================================================


@router.post("/repair", response_model=RepairResponse, dependencies=WRITE)
def repair_issues(request: RepairRequest):
    """Attempt to repair catalog issues.

    By default, runs in dry-run mode which simulates repairs without
    making actual changes. Set dry_run=False to apply repairs.

    Args:
        request: Repair configuration including:
            - issue_ids: Specific issues to repair (optional, repairs all if not specified)
            - dry_run: If True (default), simulate repairs without making changes
            - initiated_by: Who initiated the repair (for audit)

    Returns:
        Results of each repair attempt.

    WARNING: Running with dry_run=False will modify catalog data.
    Always review dry-run results before applying.
    """
    checker = get_catalog_health_checker()

    try:
        results = checker.repair_issues(
            issue_ids=request.issue_ids,
            dry_run=request.dry_run,
            initiated_by=request.initiated_by,
        )

        successful = sum(1 for r in results if r.status == RepairStatus.COMPLETED)
        failed = sum(1 for r in results if r.status == RepairStatus.FAILED)
        skipped = sum(1 for r in results if r.status == RepairStatus.SKIPPED)

        return RepairResponse(
            dry_run=request.dry_run,
            total_repairs=len(results),
            successful_repairs=successful,
            failed_repairs=failed,
            skipped_repairs=skipped,
            results=results,
        )

    except Exception as e:
        logger.exception(f"Repair operation failed: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Repair operation failed: {str(e)}",
        )


@router.get("/repair/history", response_model=RepairHistoryResponse, dependencies=READ)
def get_repair_history(
    issue_id: Optional[int] = Query(None, description="Filter by issue ID"),
    dry_run: Optional[bool] = Query(None, description="Filter by dry-run status"),
    status: Optional[RepairStatus] = Query(None, description="Filter by repair status"),
    limit: int = Query(50, ge=1, le=500, description="Max items to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
):
    """Get repair history (audit trail).

    Shows all repair attempts, both dry-run and actual.

    Args:
        issue_id: Filter by issue ID
        dry_run: Filter by dry-run status (True=simulated, False=actual)
        status: Filter by repair status (pending, in_progress, completed, failed, skipped)
        limit: Maximum number of items to return
        offset: Pagination offset

    Returns:
        Paginated list of repair history items.
    """
    repo = get_repository()
    items, total_count = repo.get_repair_history(
        issue_id=issue_id,
        dry_run=dry_run,
        status=status,
        limit=limit,
        offset=offset,
    )

    return RepairHistoryResponse(
        repairs=items,
        total_count=total_count,
        limit=limit,
        offset=offset,
    )


# ============================================================================
# Module Health Check
# ============================================================================


@router.get("/module-health", dependencies=READ)
def module_health():
    """Check health of the catalog health module itself.

    Returns the status of the health check infrastructure.
    """
    repo = get_repository()
    db_ok = repo.health_check()

    # Check scheduler status
    scheduler_running = False
    next_run = None
    try:
        from core.catalog_health_scheduler import get_health_scheduler
        scheduler = get_health_scheduler()
        if scheduler:
            scheduler_running = scheduler.is_running()
            next_run = scheduler.get_next_run_time()
    except Exception:
        pass

    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
        "scheduler": {
            "running": scheduler_running,
            "next_run": next_run.isoformat() if next_run else None,
        },
    }
