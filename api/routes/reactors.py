"""API routes for Reactor management and workload dispatch."""

import logging
from datetime import datetime
from typing import Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request

from config.settings import get_app_db_uri
from core.dispatcher import DispatchError, NoReactorAvailableError, WorkloadDispatcher, get_dispatcher
from core.reactor_repository import ReactorRepository
from core.workload_log_repository import WorkloadLogRepository
from core.workload_log_service import WorkloadLogService
from models.reactor import (
    LogSeverity,
    Reactor,
    ReactorHealth,
    ReactorHeartbeat,
    ReactorListFilters,
    ReactorListResponse,
    ReactorRegister,
    ReactorRegistrationResponse,
    ReactorStatus,
    ReactorUpdate,
    RequestContext,
    Workload,
    WorkloadCompleteCallback,
    WorkloadCreate,
    WorkloadInput,
    WorkloadListFilters,
    WorkloadListResponse,
    WorkloadLogEntry,
    WorkloadLogEventType,
    WorkloadLogFilter,
    WorkloadLogList,
    WorkloadLogStats,
    WorkloadOutput,
    WorkloadPriority,
    WorkloadProgressCallback,
    WorkloadStatus,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/reactors", tags=["reactors"])


def get_repository() -> ReactorRepository:
    """Get the reactor repository."""
    connection_string = get_app_db_uri()
    if not connection_string:
        raise HTTPException(status_code=500, detail="Database not configured")
    return ReactorRepository(connection_string)


def get_log_service() -> WorkloadLogService:
    """Get the workload log service."""
    connection_string = get_app_db_uri()
    if not connection_string:
        raise HTTPException(status_code=500, detail="Database not configured")
    return WorkloadLogService(WorkloadLogRepository(connection_string))


def get_request_context(request: Request) -> RequestContext:
    """Extract context from the current request for logging.

    Args:
        request: FastAPI Request object

    Returns:
        RequestContext with user/module info
    """
    user = getattr(request.state, "user", None) if request else None
    is_service_account = getattr(user, "is_service_account", False) if user else False

    return RequestContext(
        user_id=user.id if user and not is_service_account else None,
        service_account_id=user.id if user and is_service_account else None,
        module="reactors",
        ip_address=request.client.host if request and request.client else None,
        user_agent=request.headers.get("user-agent") if request else None,
        request_id=uuid4(),
    )


# ============================================================================
# Health Check
# ============================================================================


@router.get("/health", response_model=ReactorHealth)
def reactor_health(repo: ReactorRepository = Depends(get_repository)):
    """Get reactor subsystem health status."""
    try:
        stats = repo.get_reactor_stats()
        return ReactorHealth(
            status="healthy" if stats["active_reactors"] > 0 else "degraded",
            total_reactors=stats["active_reactors"] + stats["unhealthy_reactors"] + stats["offline_reactors"],
            active_reactors=stats["active_reactors"],
            total_capacity=stats["total_capacity"],
            current_load=stats["current_load"],
            pending_workloads=stats["pending_workloads"],
            running_workloads=stats["running_workloads"] + stats["dispatched_workloads"],
        )
    except Exception as e:
        logger.error(f"Failed to get reactor health: {e}")
        return ReactorHealth(
            status="error",
            total_reactors=0,
            active_reactors=0,
            total_capacity=0,
            current_load=0,
            pending_workloads=0,
            running_workloads=0,
        )


# ============================================================================
# Reactor Registration & Management
# ============================================================================


@router.post("/register", response_model=ReactorRegistrationResponse)
def register_reactor(
    registration: ReactorRegister,
    repo: ReactorRepository = Depends(get_repository),
):
    """Register a new reactor or update existing registration.

    Reactors must register on startup to receive workloads.
    """
    try:
        result = repo.register_reactor(registration)
        logger.info(f"Reactor registered: {registration.reactor_id} at {registration.endpoint}")
        return result
    except Exception as e:
        logger.error(f"Failed to register reactor: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("", response_model=ReactorListResponse)
def list_reactors(
    status: Optional[ReactorStatus] = Query(None, description="Filter by status"),
    has_capacity: Optional[bool] = Query(None, description="Filter to reactors with available capacity"),
    repo: ReactorRepository = Depends(get_repository),
):
    """List all registered reactors."""
    filters = ReactorListFilters(status=status, has_capacity=has_capacity)
    return repo.list_reactors(filters)


# ============================================================================
# Workload Management
# ============================================================================
# Note: These routes MUST come before /{reactor_id} to avoid path conflicts


@router.post("/workloads", response_model=Workload)
async def create_workload(
    workload: WorkloadCreate,
    dispatch: bool = Query(True, description="Immediately dispatch to a reactor"),
    request: Request = None,
    repo: ReactorRepository = Depends(get_repository),
    log_service: WorkloadLogService = Depends(get_log_service),
):
    """Create a new workload and optionally dispatch it."""
    context = get_request_context(request)

    try:
        # Create workload
        created = repo.create_workload(workload)

        # Log creation
        log_service.log_created(created, context)

        # Dispatch if requested
        if dispatch:
            base_url = str(request.base_url).rstrip("/") if request else "http://localhost:8000"
            dispatcher = get_dispatcher(callback_base_url=base_url)
            try:
                dispatched_workload = await dispatcher.dispatch(created)
                # Log dispatch success
                if dispatched_workload.reactor_id:
                    reactor = repo.get_reactor_by_uuid(dispatched_workload.reactor_id)
                    if reactor:
                        log_service.log_dispatched(
                            workload_id=created.id,
                            workload_str_id=created.workload_id,
                            reactor_id=reactor.reactor_id,
                            reactor_name=reactor.name,
                        )
                created = dispatched_workload
            except NoReactorAvailableError as e:
                logger.warning(f"Workload created but not dispatched: {e}")
                log_service.log_reactor_unavailable(
                    workload_id=created.id,
                    workload_str_id=created.workload_id,
                )
            except DispatchError as e:
                logger.error(f"Dispatch failed: {e}")
                log_service.log_dispatch_error(
                    workload_id=created.id,
                    error=str(e),
                )

        return created
    except Exception as e:
        logger.error(f"Failed to create workload: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/workloads", response_model=WorkloadListResponse)
def list_workloads(
    status: Optional[WorkloadStatus] = Query(None),
    reactor_id: Optional[UUID] = Query(None),
    job_type: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100),
    repo: ReactorRepository = Depends(get_repository),
):
    """List workloads with optional filtering."""
    filters = WorkloadListFilters(
        status=status,
        reactor_id=reactor_id,
        job_type=job_type,
        page=page,
        limit=limit,
    )
    return repo.list_workloads(filters)


@router.get("/workloads/{workload_id}", response_model=Workload)
def get_workload(
    workload_id: str,
    repo: ReactorRepository = Depends(get_repository),
):
    """Get a workload by its ID."""
    workload = repo.get_workload(workload_id)
    if not workload:
        raise HTTPException(status_code=404, detail="Workload not found")
    return workload


@router.post("/workloads/{workload_id}/dispatch", response_model=Workload)
async def dispatch_workload(
    workload_id: str,
    reactor_id: Optional[str] = Query(None, description="Target specific reactor"),
    request: Request = None,
    repo: ReactorRepository = Depends(get_repository),
    log_service: WorkloadLogService = Depends(get_log_service),
):
    """Dispatch a pending workload to a reactor."""
    workload = repo.get_workload(workload_id)
    if not workload:
        raise HTTPException(status_code=404, detail="Workload not found")

    if workload.status != WorkloadStatus.PENDING:
        raise HTTPException(
            status_code=400,
            detail=f"Workload is {workload.status}, only pending workloads can be dispatched",
        )

    base_url = str(request.base_url).rstrip("/") if request else "http://localhost:8000"
    dispatcher = get_dispatcher(callback_base_url=base_url)

    reactor = None
    if reactor_id:
        reactor = repo.get_reactor(reactor_id)
        if not reactor:
            raise HTTPException(status_code=404, detail="Specified reactor not found")

    try:
        dispatched = await dispatcher.dispatch(workload, reactor)
        # Log dispatch
        if dispatched.reactor_id:
            assigned_reactor = repo.get_reactor_by_uuid(dispatched.reactor_id)
            if assigned_reactor:
                log_service.log_dispatched(
                    workload_id=workload.id,
                    workload_str_id=workload.workload_id,
                    reactor_id=assigned_reactor.reactor_id,
                    reactor_name=assigned_reactor.name,
                )
        return dispatched
    except NoReactorAvailableError as e:
        log_service.log_reactor_unavailable(
            workload_id=workload.id,
            workload_str_id=workload.workload_id,
        )
        raise HTTPException(status_code=503, detail=str(e))
    except DispatchError as e:
        log_service.log_dispatch_error(
            workload_id=workload.id,
            error=str(e),
        )
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/workloads/{workload_id}/cancel")
def cancel_workload(
    workload_id: str,
    request: Request = None,
    repo: ReactorRepository = Depends(get_repository),
    log_service: WorkloadLogService = Depends(get_log_service),
):
    """Cancel a pending or dispatched workload."""
    context = get_request_context(request)

    # Get workload first to get its UUID for logging
    workload = repo.get_workload(workload_id)
    if not workload:
        raise HTTPException(status_code=404, detail="Workload not found")

    success = repo.cancel_workload(workload_id)
    if not success:
        raise HTTPException(
            status_code=400,
            detail="Workload cannot be cancelled (already completed or running)",
        )

    # Log cancellation
    log_service.log_cancelled(workload.id, context)

    return {"status": "cancelled", "workload_id": workload_id}


@router.post("/workloads/{workload_id}/retry", response_model=Workload)
def retry_workload(
    workload_id: str,
    repo: ReactorRepository = Depends(get_repository),
    log_service: WorkloadLogService = Depends(get_log_service),
):
    """Retry a failed workload."""
    # Get the workload first to log the retry attempt
    existing = repo.get_workload(workload_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Workload not found")

    workload = repo.retry_workload(workload_id)
    if not workload:
        raise HTTPException(
            status_code=400,
            detail="Workload is not failed or exceeded max retries",
        )

    # Log retry scheduled
    log_service.log_retry_scheduled(
        workload_id=workload.id,
        retry_count=workload.retry_count - 1,  # Already incremented in repo
        max_retries=workload.max_retries,
    )

    return workload


# ============================================================================
# Callbacks (from Reactors)
# ============================================================================


@router.post("/callback/progress")
def workload_progress_callback(
    callback: WorkloadProgressCallback,
    repo: ReactorRepository = Depends(get_repository),
    log_service: WorkloadLogService = Depends(get_log_service),
):
    """Receive progress update from a reactor."""
    logger.debug(
        f"Progress callback for {callback.workload_id}: "
        f"{callback.progress_percent}% - {callback.current_operation}"
    )

    # Get workload to retrieve UUID
    workload = repo.get_workload(callback.workload_id)
    if not workload:
        raise HTTPException(status_code=404, detail="Workload not found")

    success = repo.update_workload_progress(callback)
    if not success:
        raise HTTPException(status_code=404, detail="Workload not found")

    # Log start event if this is the first progress callback (status changing to running)
    if callback.status == WorkloadStatus.RUNNING and callback.progress_percent == 0:
        log_service.log_started(workload.id, callback.reactor_id)

    # Log progress (at debug level to avoid flooding logs)
    log_service.log_progress(
        workload_id=workload.id,
        progress_percent=callback.progress_percent,
        rows_processed=callback.rows_processed,
        current_operation=callback.current_operation,
    )

    return {"status": "ok"}


@router.post("/callback/complete")
def workload_complete_callback(
    callback: WorkloadCompleteCallback,
    repo: ReactorRepository = Depends(get_repository),
    log_service: WorkloadLogService = Depends(get_log_service),
):
    """Receive completion callback from a reactor."""
    logger.info(
        f"Complete callback for {callback.workload_id}: "
        f"status={callback.status}, duration={callback.duration_ms}ms"
    )

    # Get workload first to get the UUID
    existing = repo.get_workload(callback.workload_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Workload not found")

    workload = repo.complete_workload(callback)
    if not workload:
        raise HTTPException(status_code=404, detail="Workload not found")

    # Log completion based on status
    if callback.status == WorkloadStatus.SUCCESS:
        log_service.log_completed(
            workload_id=existing.id,
            duration_ms=callback.duration_ms,
            rows_processed=callback.result.rows_processed if callback.result else None,
            metrics=callback.metrics.model_dump() if callback.metrics else None,
        )
    elif callback.status == WorkloadStatus.TIMEOUT:
        log_service.log_timeout(
            workload_id=existing.id,
            timeout_seconds=3600,  # TODO: Get actual timeout from workload
        )
    elif callback.status == WorkloadStatus.FAILED:
        log_service.log_failed(
            workload_id=existing.id,
            error=callback.error.message if callback.error else "Unknown error",
            error_code=callback.error.code if callback.error else None,
            retry_count=existing.retry_count,
            max_retries=existing.max_retries,
        )

    # Update scheduler execution if this workload is tied to one
    if callback.execution_id:
        try:
            from core.scheduler_repository import SchedulerRepository
            from models.scheduler import ExecutionStatus

            connection_string = get_app_db_uri()
            if connection_string:
                scheduler_repo = SchedulerRepository(connection_string)

                # First, ensure started_at is set (it may not be if job was dispatched directly)
                scheduler_repo.start_execution(UUID(callback.execution_id))

                # Map workload status to execution status
                if callback.status == WorkloadStatus.SUCCESS:
                    exec_status = ExecutionStatus.SUCCESS
                elif callback.status == WorkloadStatus.FAILED:
                    exec_status = ExecutionStatus.FAILED
                elif callback.status == WorkloadStatus.TIMEOUT:
                    exec_status = ExecutionStatus.TIMEOUT
                elif callback.status == WorkloadStatus.CANCELLED:
                    exec_status = ExecutionStatus.CANCELLED
                else:
                    exec_status = ExecutionStatus.FAILED

                # Build output from result
                output = {"workload_id": callback.workload_id}
                if callback.result:
                    output.update({
                        "rows_processed": callback.result.rows_processed,
                        "rows_output": callback.result.rows_output,
                        "output_written": callback.result.output_written,
                        "target_table": callback.result.target_table,
                    })

                # Build error message
                error_message = None
                if callback.error:
                    error_message = callback.error.message

                scheduler_repo.complete_execution(
                    UUID(callback.execution_id),
                    exec_status,
                    output=output,
                    error_message=error_message,
                )
                logger.info(
                    f"Updated scheduler execution {callback.execution_id} "
                    f"to status {exec_status.value}"
                )
        except Exception as e:
            logger.error(f"Failed to update scheduler execution: {e}")

    # Log success or failure
    if callback.status == WorkloadStatus.SUCCESS:
        logger.info(f"Workload {callback.workload_id} completed successfully")
    else:
        error_msg = callback.error.message if callback.error else "Unknown error"
        logger.warning(f"Workload {callback.workload_id} failed: {error_msg}")

    return {"status": "ok", "workload_id": callback.workload_id}


# ============================================================================
# Maintenance Operations
# ============================================================================


@router.post("/maintenance/check-timeouts")
async def check_workload_timeouts(
    background_tasks: BackgroundTasks,
    request: Request = None,
    repo: ReactorRepository = Depends(get_repository),
):
    """Check for and handle timed-out workloads."""
    base_url = str(request.base_url).rstrip("/") if request else "http://localhost:8000"
    dispatcher = get_dispatcher(callback_base_url=base_url)
    count = dispatcher.check_timeouts()
    return {"timed_out": count}


@router.post("/maintenance/mark-unhealthy")
def mark_unhealthy_reactors(
    timeout_seconds: int = Query(90, description="Heartbeat timeout threshold"),
    repo: ReactorRepository = Depends(get_repository),
):
    """Mark reactors without recent heartbeat as unhealthy."""
    count = repo.mark_unhealthy_reactors(timeout_seconds)
    return {"marked_unhealthy": count}


@router.post("/maintenance/dispatch-pending")
async def dispatch_pending_workloads(
    max_dispatches: int = Query(10, ge=1, le=100),
    request: Request = None,
):
    """Dispatch pending workloads to available reactors."""
    base_url = str(request.base_url).rstrip("/") if request else "http://localhost:8000"
    dispatcher = get_dispatcher(callback_base_url=base_url)
    dispatched = await dispatcher.dispatch_pending(max_dispatches)
    return {
        "dispatched": len(dispatched),
        "workload_ids": [w.workload_id for w in dispatched],
    }


# ============================================================================
# Workload Logs
# ============================================================================


@router.get("/workloads/logs", response_model=WorkloadLogList)
def list_workload_logs(
    user_id: Optional[UUID] = Query(None, description="Filter by user ID"),
    module: Optional[str] = Query(None, description="Filter by module name"),
    workload_id: Optional[UUID] = Query(None, description="Filter by workload ID"),
    event_type: Optional[str] = Query(None, description="Comma-separated event types"),
    severity: Optional[str] = Query(None, description="Comma-separated severities"),
    from_date: Optional[datetime] = Query(None, description="Start of time range"),
    to_date: Optional[datetime] = Query(None, description="End of time range"),
    search: Optional[str] = Query(None, max_length=200, description="Search in message/details"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    sort_by: str = Query("created_at", description="Sort field"),
    sort_order: str = Query("desc", pattern="^(asc|desc)$"),
    log_service: WorkloadLogService = Depends(get_log_service),
):
    """List workload logs with filtering and pagination.

    Query Parameters:
        user_id: Filter by user UUID
        module: Filter by module name (e.g., 'wrangling', 'query')
        workload_id: Filter by specific workload UUID
        event_type: Comma-separated list of event types (created, dispatched, completed, etc.)
        severity: Comma-separated list of severities (debug, info, warning, error, critical)
        from_date: Start of time range (ISO 8601)
        to_date: End of time range (ISO 8601)
        search: Full-text search in message and details
        page: Page number (default: 1)
        page_size: Items per page (default: 50, max: 500)
        sort_by: Sort field (created_at, event_type, severity, module)
        sort_order: asc or desc (default: desc)
    """
    # Parse comma-separated event types
    event_types = None
    if event_type:
        try:
            event_types = [WorkloadLogEventType(e.strip()) for e in event_type.split(",")]
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"Invalid event_type: {e}")

    # Parse comma-separated severities
    severities = None
    if severity:
        try:
            severities = [LogSeverity(s.strip()) for s in severity.split(",")]
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"Invalid severity: {e}")

    filters = WorkloadLogFilter(
        user_id=user_id,
        module=module,
        workload_id=workload_id,
        event_types=event_types,
        severities=severities,
        from_date=from_date,
        to_date=to_date,
        search=search,
    )

    return log_service.list_logs(
        filters=filters,
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_order=sort_order,
    )


@router.get("/workloads/logs/stats", response_model=WorkloadLogStats)
def get_workload_log_stats(
    user_id: Optional[UUID] = Query(None, description="Filter by user ID"),
    module: Optional[str] = Query(None, description="Filter by module name"),
    workload_id: Optional[UUID] = Query(None, description="Filter by workload ID"),
    event_type: Optional[str] = Query(None, description="Comma-separated event types"),
    severity: Optional[str] = Query(None, description="Comma-separated severities"),
    from_date: Optional[datetime] = Query(None, description="Start of time range"),
    to_date: Optional[datetime] = Query(None, description="End of time range"),
    search: Optional[str] = Query(None, max_length=200),
    log_service: WorkloadLogService = Depends(get_log_service),
):
    """Get aggregated statistics for workload logs.

    Returns counts grouped by event type, severity, module, and user.
    Supports the same filters as the list endpoint.
    """
    # Parse comma-separated event types
    event_types = None
    if event_type:
        try:
            event_types = [WorkloadLogEventType(e.strip()) for e in event_type.split(",")]
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"Invalid event_type: {e}")

    # Parse comma-separated severities
    severities = None
    if severity:
        try:
            severities = [LogSeverity(s.strip()) for s in severity.split(",")]
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"Invalid severity: {e}")

    filters = WorkloadLogFilter(
        user_id=user_id,
        module=module,
        workload_id=workload_id,
        event_types=event_types,
        severities=severities,
        from_date=from_date,
        to_date=to_date,
        search=search,
    )

    return log_service.get_stats(filters)


@router.get("/workloads/{workload_id}/logs", response_model=list[WorkloadLogEntry])
def get_workload_logs(
    workload_id: str,
    limit: int = Query(100, ge=1, le=1000),
    repo: ReactorRepository = Depends(get_repository),
    log_service: WorkloadLogService = Depends(get_log_service),
):
    """Get all log entries for a specific workload.

    Returns log entries sorted by creation time (oldest first).
    """
    # Get the workload to retrieve its UUID
    workload = repo.get_workload(workload_id)
    if not workload:
        raise HTTPException(status_code=404, detail="Workload not found")

    return log_service.get_logs_for_workload(workload.id, limit)


@router.post("/maintenance/cleanup-logs")
def cleanup_old_logs(
    retention_days: int = Query(90, ge=1, le=365, description="Days to retain logs"),
    log_service: WorkloadLogService = Depends(get_log_service),
):
    """Clean up workload logs older than retention period.

    Aggregates old logs into daily statistics before deletion.
    """
    result = log_service.cleanup_old_logs(retention_days)
    return {
        "logs_deleted": result["logs_deleted"],
        "stats_created": result["stats_created"],
        "retention_days": retention_days,
    }


# ============================================================================
# Individual Reactor Operations
# ============================================================================
# Note: These routes use /{reactor_id} pattern and MUST come last to avoid
# matching specific paths like /workloads, /callback/*, /maintenance/*


@router.get("/{reactor_id}", response_model=Reactor)
def get_reactor(
    reactor_id: str,
    repo: ReactorRepository = Depends(get_repository),
):
    """Get a reactor by its ID."""
    reactor = repo.get_reactor(reactor_id)
    if not reactor:
        raise HTTPException(status_code=404, detail="Reactor not found")
    return reactor


@router.put("/{reactor_id}", response_model=Reactor)
def update_reactor(
    reactor_id: str,
    update: ReactorUpdate,
    repo: ReactorRepository = Depends(get_repository),
):
    """Update a reactor's configuration."""
    reactor = repo.update_reactor(reactor_id, update)
    if not reactor:
        raise HTTPException(status_code=404, detail="Reactor not found")
    return reactor


@router.post("/{reactor_id}/heartbeat")
def reactor_heartbeat(
    reactor_id: str,
    heartbeat: ReactorHeartbeat,
    repo: ReactorRepository = Depends(get_repository),
):
    """Process a reactor heartbeat.

    Reactors should send heartbeats every 30 seconds.
    """
    success = repo.reactor_heartbeat(reactor_id, heartbeat)
    if not success:
        raise HTTPException(status_code=404, detail="Reactor not found")
    return {"status": "ok"}


@router.post("/{reactor_id}/drain")
def drain_reactor(
    reactor_id: str,
    repo: ReactorRepository = Depends(get_repository),
):
    """Mark a reactor as draining (no new workloads)."""
    reactor = repo.update_reactor(reactor_id, ReactorUpdate(status=ReactorStatus.DRAINING))
    if not reactor:
        raise HTTPException(status_code=404, detail="Reactor not found")
    return {"status": "draining", "reactor_id": reactor_id}


@router.delete("/{reactor_id}")
def deregister_reactor(
    reactor_id: str,
    permanent: bool = Query(False, description="Permanently delete reactor"),
    repo: ReactorRepository = Depends(get_repository),
):
    """Deregister a reactor (mark offline or delete)."""
    if permanent:
        success = repo.delete_reactor(reactor_id)
    else:
        success = repo.deregister_reactor(reactor_id)

    if not success:
        raise HTTPException(status_code=404, detail="Reactor not found")

    return {"status": "deleted" if permanent else "offline", "reactor_id": reactor_id}
