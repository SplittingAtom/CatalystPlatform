"""API routes for Reactor management and workload dispatch."""

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request

from config.settings import get_app_db_uri
from core.dispatcher import DispatchError, NoReactorAvailableError, WorkloadDispatcher, get_dispatcher
from core.reactor_repository import ReactorRepository
from models.reactor import (
    Reactor,
    ReactorHealth,
    ReactorHeartbeat,
    ReactorListFilters,
    ReactorListResponse,
    ReactorRegister,
    ReactorRegistrationResponse,
    ReactorStatus,
    ReactorUpdate,
    Workload,
    WorkloadCompleteCallback,
    WorkloadCreate,
    WorkloadInput,
    WorkloadListFilters,
    WorkloadListResponse,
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
):
    """Create a new workload and optionally dispatch it."""
    try:
        # Create workload
        created = repo.create_workload(workload)

        # Dispatch if requested
        if dispatch:
            base_url = str(request.base_url).rstrip("/") if request else "http://localhost:8000"
            dispatcher = get_dispatcher(callback_base_url=base_url)
            try:
                created = await dispatcher.dispatch(created)
            except NoReactorAvailableError as e:
                logger.warning(f"Workload created but not dispatched: {e}")
                # Return the pending workload - it can be dispatched later
            except DispatchError as e:
                logger.error(f"Dispatch failed: {e}")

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
        return await dispatcher.dispatch(workload, reactor)
    except NoReactorAvailableError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except DispatchError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/workloads/{workload_id}/cancel")
def cancel_workload(
    workload_id: str,
    repo: ReactorRepository = Depends(get_repository),
):
    """Cancel a pending or dispatched workload."""
    success = repo.cancel_workload(workload_id)
    if not success:
        raise HTTPException(
            status_code=400,
            detail="Workload not found or cannot be cancelled",
        )
    return {"status": "cancelled", "workload_id": workload_id}


@router.post("/workloads/{workload_id}/retry", response_model=Workload)
def retry_workload(
    workload_id: str,
    repo: ReactorRepository = Depends(get_repository),
):
    """Retry a failed workload."""
    workload = repo.retry_workload(workload_id)
    if not workload:
        raise HTTPException(
            status_code=400,
            detail="Workload not found, not failed, or exceeded max retries",
        )
    return workload


# ============================================================================
# Callbacks (from Reactors)
# ============================================================================


@router.post("/callback/progress")
def workload_progress_callback(
    callback: WorkloadProgressCallback,
    repo: ReactorRepository = Depends(get_repository),
):
    """Receive progress update from a reactor."""
    logger.debug(
        f"Progress callback for {callback.workload_id}: "
        f"{callback.progress_percent}% - {callback.current_operation}"
    )
    success = repo.update_workload_progress(callback)
    if not success:
        raise HTTPException(status_code=404, detail="Workload not found")
    return {"status": "ok"}


@router.post("/callback/complete")
def workload_complete_callback(
    callback: WorkloadCompleteCallback,
    repo: ReactorRepository = Depends(get_repository),
):
    """Receive completion callback from a reactor."""
    logger.info(
        f"Complete callback for {callback.workload_id}: "
        f"status={callback.status}, duration={callback.duration_ms}ms"
    )

    workload = repo.complete_workload(callback)
    if not workload:
        raise HTTPException(status_code=404, detail="Workload not found")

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
