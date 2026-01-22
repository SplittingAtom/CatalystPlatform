"""Scheduler module API routes."""

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from api.middleware.auth import get_current_user
from config.settings import get_app_db_uri, is_auth_enabled
from core.scheduler_repository import SchedulerRepository
from models.auth import CurrentUser
from models.scheduler import (
    CronNextRuns,
    CronValidation,
    ExecutionListFilters,
    ExecutionListResponse,
    ExecutionStatus,
    Job,
    JobCreate,
    JobExecution,
    JobListFilters,
    JobListResponse,
    JobStatus,
    JobType,
    JobUpdate,
    SchedulerHealth,
    SchedulerState,
    TriggerType,
    Worker,
    WorkerPool,
    WorkerPoolCreate,
    WorkerPoolSummary,
    WorkerPoolUpdate,
    WorkerStatus,
)

router = APIRouter(prefix="/scheduler", tags=["Scheduler"])

# Repository instance (initialized on first use)
_repository: Optional[SchedulerRepository] = None


def get_repository() -> SchedulerRepository:
    """Get or create the Scheduler repository instance."""
    global _repository
    if _repository is None:
        connection_string = get_app_db_uri()
        if not connection_string:
            raise HTTPException(
                status_code=500,
                detail="Application database not configured",
            )
        _repository = SchedulerRepository(connection_string)
    return _repository


def get_config_repository():
    """Get the config repository for feature flag checks."""
    from core.config_repository import ConfigRepository

    connection_string = get_app_db_uri()
    if not connection_string:
        raise HTTPException(
            status_code=500,
            detail="Application database not configured",
        )
    return ConfigRepository(connection_string)


def require_scheduler_enabled():
    """Dependency to check if scheduler feature is enabled."""
    config_repo = get_config_repository()
    flag = config_repo.get_flag("scheduler_enabled")
    if not flag or not flag.enabled:
        raise HTTPException(
            status_code=404,
            detail="Scheduler feature is not enabled",
        )


# ============================================================================
# Health & State Endpoints
# ============================================================================


@router.get("/health", response_model=SchedulerHealth)
def scheduler_health():
    """Check Scheduler module health."""
    repo = get_repository()
    db_ok = repo.health_check()

    config_repo = get_config_repository()
    flag = config_repo.get_flag("scheduler_enabled")
    feature_enabled = flag.enabled if flag else False

    state = repo.get_scheduler_state()
    stats = repo.get_stats()

    # Get queue stats (Phase 3)
    try:
        queue_depth = repo.get_queue_depth()
        active_workers = repo.get_active_worker_count()
        jobs_last_hour = repo.get_jobs_completed_last_hour()
    except Exception:
        queue_depth = 0
        active_workers = 0
        jobs_last_hour = 0

    return SchedulerHealth(
        status="healthy" if db_ok else "unhealthy",
        database="connected" if db_ok else "disconnected",
        feature_enabled=feature_enabled,
        scheduler_paused=state.is_paused,
        total_jobs=stats["jobs"]["total_jobs"],
        enabled_jobs=stats["jobs"]["enabled_jobs"],
        pending_executions=stats["executions_24h"]["pending_executions"],
        queue_depth=queue_depth,
        active_workers=active_workers,
        jobs_last_hour=jobs_last_hour,
    )


@router.get("/state", response_model=SchedulerState)
def get_scheduler_state(
    _: None = Depends(require_scheduler_enabled),
):
    """Get the global scheduler state."""
    repo = get_repository()
    return repo.get_scheduler_state()


@router.post("/pause", response_model=SchedulerState)
def pause_scheduler(
    reason: Optional[str] = Query(None, description="Reason for pausing"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Pause the global scheduler."""
    repo = get_repository()
    return repo.pause_scheduler(user.id, reason)


@router.post("/resume", response_model=SchedulerState)
def resume_scheduler(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Resume the global scheduler."""
    repo = get_repository()
    return repo.resume_scheduler()


# ============================================================================
# Cron Helper Endpoints
# ============================================================================


@router.get("/workers")
def get_worker_status(
    _: None = Depends(require_scheduler_enabled),
):
    """Get status of scheduler workers and queue."""
    repo = get_repository()

    try:
        from core.scheduler.tasks import get_queue_status

        queue_status = get_queue_status("scheduler")
    except Exception:
        # Fallback if broker not available
        queue_status = {
            "queue_name": "scheduler",
            "pending": repo.get_queue_depth(),
            "running": repo.get_running_jobs_count(),
            "active_workers": repo.get_active_worker_count(),
            "workers": repo.get_active_workers(),
        }

    return {
        "status": "healthy",
        "workers": queue_status.get("workers", []),
        "queue_depth": queue_status.get("pending", 0),
        "running_jobs": queue_status.get("running", 0),
        "active_workers": queue_status.get("active_workers", 0),
        "jobs_completed_last_hour": repo.get_jobs_completed_last_hour(),
    }


# ============================================================================
# Cron Helper Endpoints
# ============================================================================


@router.get("/cron/validate", response_model=CronValidation)
def validate_cron(
    expression: str = Query(..., description="Cron expression to validate"),
    _: None = Depends(require_scheduler_enabled),
):
    """Validate a cron expression."""
    repo = get_repository()
    valid, error = repo.validate_cron(expression)

    description = None
    if valid:
        try:
            description = repo.describe_cron(expression)
        except Exception:
            pass

    return CronValidation(
        valid=valid,
        expression=expression,
        description=description,
        error=error,
    )


@router.get("/cron/describe")
def describe_cron(
    expression: str = Query(..., description="Cron expression to describe"),
    _: None = Depends(require_scheduler_enabled),
):
    """Get a human-readable description of a cron expression."""
    repo = get_repository()
    valid, error = repo.validate_cron(expression)
    if not valid:
        raise HTTPException(status_code=400, detail=f"Invalid cron expression: {error}")

    description = repo.describe_cron(expression)
    return {"expression": expression, "description": description}


@router.get("/cron/next", response_model=CronNextRuns)
def get_cron_next_runs(
    expression: str = Query(..., description="Cron expression"),
    timezone: str = Query("UTC", description="Timezone"),
    count: int = Query(5, ge=1, le=20, description="Number of runs to return"),
    _: None = Depends(require_scheduler_enabled),
):
    """Get the next N scheduled run times for a cron expression."""
    repo = get_repository()
    valid, error = repo.validate_cron(expression)
    if not valid:
        raise HTTPException(status_code=400, detail=f"Invalid cron expression: {error}")

    try:
        next_runs = repo.get_next_runs(expression, timezone, count)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid timezone: {e}")

    return CronNextRuns(
        expression=expression,
        timezone=timezone,
        next_runs=next_runs,
    )


# ============================================================================
# Job CRUD Endpoints
# ============================================================================


@router.get("/jobs", response_model=JobListResponse)
def list_jobs(
    job_type: Optional[str] = Query(None, description="Filter by job type"),
    status: Optional[str] = Query(None, description="Filter by status"),
    tags: Optional[str] = Query(None, description="Comma-separated tags"),
    search: Optional[str] = Query(None, description="Search in name/description"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(20, ge=1, le=100, description="Results per page"),
    sort_by: str = Query("updated", description="Sort by: updated, created, name, next_run"),
    sort_order: str = Query("desc", description="Sort order: asc, desc"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """List scheduled jobs with filters."""
    repo = get_repository()

    filters = JobListFilters(
        job_type=JobType(job_type) if job_type else None,
        status=JobStatus(status) if status else None,
        tags=tags.split(",") if tags else None,
        search=search,
        page=page,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
    )

    return repo.list_jobs(filters)


@router.post("/jobs", response_model=Job, status_code=201)
def create_job(
    job: JobCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Create a new scheduled job."""
    repo = get_repository()

    valid, error = repo.validate_cron(job.cron_expression)
    if not valid:
        raise HTTPException(status_code=400, detail=f"Invalid cron expression: {error}")

    # Pass None for owner_id when auth is disabled (anonymous user doesn't exist in DB)
    owner_id = user.id if is_auth_enabled() else None
    return repo.create_job(job, owner_id)


@router.get("/jobs/{job_id}", response_model=Job)
def get_job(
    job_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Get a scheduled job by ID."""
    repo = get_repository()
    job = repo.get_job(job_id)

    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return job


@router.put("/jobs/{job_id}", response_model=Job)
def update_job(
    job_id: UUID,
    update: JobUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Update a scheduled job."""
    repo = get_repository()

    if update.cron_expression:
        valid, error = repo.validate_cron(update.cron_expression)
        if not valid:
            raise HTTPException(status_code=400, detail=f"Invalid cron expression: {error}")

    job = repo.update_job(job_id, update)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return job


@router.delete("/jobs/{job_id}")
def delete_job(
    job_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Delete a scheduled job."""
    repo = get_repository()

    if not repo.delete_job(job_id):
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return {"success": True, "message": f"Job {job_id} deleted"}


# ============================================================================
# Job Status Endpoints
# ============================================================================


@router.post("/jobs/{job_id}/enable", response_model=Job)
def enable_job(
    job_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Enable a scheduled job."""
    repo = get_repository()
    job = repo.enable_job(job_id)

    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return job


@router.post("/jobs/{job_id}/pause", response_model=Job)
def pause_job(
    job_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Pause a scheduled job (can be resumed later)."""
    repo = get_repository()
    job = repo.pause_job(job_id)

    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return job


@router.post("/jobs/{job_id}/disable", response_model=Job)
def disable_job(
    job_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Disable a scheduled job."""
    repo = get_repository()
    job = repo.disable_job(job_id)

    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return job


@router.post("/jobs/{job_id}/trigger", response_model=JobExecution)
def trigger_job(
    job_id: UUID,
    background: bool = Query(True, description="Queue for background execution"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Manually trigger a job execution.

    By default, the job is queued for background execution. Set background=false
    to execute synchronously (blocking).
    """
    repo = get_repository()

    job = repo.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    # Pass None for triggered_by when auth is disabled
    triggered_by = user.id if is_auth_enabled() else None
    execution = repo.create_execution(job_id, TriggerType.MANUAL, triggered_by)

    if background:
        # Queue for background execution
        try:
            from core.scheduler.tasks import queue_job

            message_id = queue_job(
                job_id=str(job_id),
                execution_id=str(execution.id),
                trigger_type="manual",
            )
            # Return execution with pending status (worker will update)
            return execution
        except Exception as e:
            # If queueing fails, fall back to synchronous execution
            pass

    # Synchronous execution (blocking)
    from core.scheduler.tasks import execute_job

    result = execute_job(
        job_id=str(job_id),
        execution_id=str(execution.id),
        trigger_type="manual",
    )

    # Refresh execution from DB
    execution = repo.get_execution(execution.id)
    return execution


# ============================================================================
# Job Execution Endpoints
# ============================================================================


@router.get("/jobs/{job_id}/executions", response_model=list[JobExecution])
def get_job_executions(
    job_id: UUID,
    limit: int = Query(50, ge=1, le=100, description="Maximum executions to return"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Get execution history for a specific job."""
    repo = get_repository()

    job = repo.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return repo.list_job_executions(job_id, limit)


@router.get("/executions", response_model=ExecutionListResponse)
def list_executions(
    job_id: Optional[UUID] = Query(None, description="Filter by job ID"),
    status: Optional[str] = Query(None, description="Filter by status"),
    trigger_type: Optional[str] = Query(None, description="Filter by trigger type"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(50, ge=1, le=100, description="Results per page"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """List all job executions with filters."""
    repo = get_repository()

    filters = ExecutionListFilters(
        job_id=job_id,
        status=ExecutionStatus(status) if status else None,
        trigger_type=TriggerType(trigger_type) if trigger_type else None,
        page=page,
        limit=limit,
    )

    return repo.list_executions(filters)


@router.get("/executions/{execution_id}", response_model=JobExecution)
def get_execution(
    execution_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Get a specific execution by ID."""
    repo = get_repository()
    execution = repo.get_execution(execution_id)

    if not execution:
        raise HTTPException(status_code=404, detail=f"Execution not found: {execution_id}")

    return execution


@router.post("/executions/{execution_id}/cancel", response_model=JobExecution)
def cancel_execution(
    execution_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Cancel a pending or running execution."""
    repo = get_repository()
    execution = repo.cancel_execution(execution_id)

    if not execution:
        raise HTTPException(
            status_code=404,
            detail=f"Execution not found or not cancellable: {execution_id}",
        )

    return execution


# ============================================================================
# Worker Pool Endpoints
# ============================================================================


@router.get("/pools", response_model=list[WorkerPoolSummary])
def list_worker_pools(
    include_inactive: bool = Query(False, description="Include inactive pools"),
    _: None = Depends(require_scheduler_enabled),
):
    """List all worker pools."""
    repo = get_repository()
    return repo.list_worker_pools(include_inactive=include_inactive)


@router.post("/pools", response_model=WorkerPool, status_code=201)
def create_worker_pool(
    pool: WorkerPoolCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Create a new worker pool."""
    repo = get_repository()

    # Check for duplicate name or queue_name
    existing = repo.get_worker_pool_by_name(pool.name)
    if existing:
        raise HTTPException(status_code=400, detail=f"Pool name already exists: {pool.name}")

    return repo.create_worker_pool(pool)


@router.get("/pools/{pool_id}", response_model=WorkerPool)
def get_worker_pool(
    pool_id: UUID,
    _: None = Depends(require_scheduler_enabled),
):
    """Get a worker pool by ID."""
    repo = get_repository()
    pool = repo.get_worker_pool(pool_id)

    if not pool:
        raise HTTPException(status_code=404, detail=f"Pool not found: {pool_id}")

    return pool


@router.put("/pools/{pool_id}", response_model=WorkerPool)
def update_worker_pool(
    pool_id: UUID,
    update: WorkerPoolUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Update a worker pool."""
    repo = get_repository()
    pool = repo.update_worker_pool(pool_id, update)

    if not pool:
        raise HTTPException(status_code=404, detail=f"Pool not found: {pool_id}")

    return pool


@router.delete("/pools/{pool_id}")
def delete_worker_pool(
    pool_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Delete a worker pool (cannot delete default pool)."""
    repo = get_repository()

    pool = repo.get_worker_pool(pool_id)
    if not pool:
        raise HTTPException(status_code=404, detail=f"Pool not found: {pool_id}")

    if pool.is_default:
        raise HTTPException(status_code=400, detail="Cannot delete default worker pool")

    if not repo.delete_worker_pool(pool_id):
        raise HTTPException(status_code=400, detail="Failed to delete pool")

    return {"success": True, "message": f"Pool {pool.name} deleted"}


@router.get("/pools/{pool_id}/workers", response_model=list[Worker])
def list_pool_workers(
    pool_id: UUID,
    include_stopped: bool = Query(False, description="Include stopped workers"),
    _: None = Depends(require_scheduler_enabled),
):
    """List all workers in a pool."""
    repo = get_repository()

    pool = repo.get_worker_pool(pool_id)
    if not pool:
        raise HTTPException(status_code=404, detail=f"Pool not found: {pool_id}")

    return repo.list_workers(pool_id=pool_id, include_stopped=include_stopped)


# ============================================================================
# Worker Endpoints
# ============================================================================


@router.get("/workers/all", response_model=list[Worker])
def list_all_workers(
    pool_id: Optional[UUID] = Query(None, description="Filter by pool ID"),
    status: Optional[str] = Query(None, description="Filter by status"),
    include_stopped: bool = Query(False, description="Include stopped workers"),
    _: None = Depends(require_scheduler_enabled),
):
    """List all workers across all pools."""
    repo = get_repository()
    worker_status = WorkerStatus(status) if status else None
    return repo.list_workers(
        pool_id=pool_id,
        status=worker_status,
        include_stopped=include_stopped,
    )


@router.get("/workers/{worker_id}", response_model=Worker)
def get_worker(
    worker_id: UUID,
    _: None = Depends(require_scheduler_enabled),
):
    """Get a worker by database ID."""
    repo = get_repository()
    worker = repo.get_worker(worker_id)

    if not worker:
        raise HTTPException(status_code=404, detail=f"Worker not found: {worker_id}")

    return worker


@router.post("/workers/cleanup")
def cleanup_stale_workers(
    stale_minutes: int = Query(5, ge=1, le=60, description="Minutes without heartbeat to consider stale"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Mark workers as unhealthy if they haven't sent a heartbeat recently."""
    repo = get_repository()
    count = repo.cleanup_stale_workers(stale_minutes)
    return {"success": True, "workers_marked_unhealthy": count}
