"""Scheduler module API routes."""

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from api.middleware.permissions import require_access
from config.settings import get_app_db_uri, is_auth_enabled
from core.scheduler_repository import SchedulerRepository
from core.permissions import has_access
from models.auth import AccessLevel, CurrentUser
from models.scheduler import (
    CronNextRuns,
    CronValidation,
    ExecutionListFilters,
    ExecutionListResponse,
    ExecutionStatus,
    IngestionConfigValidation,
    IngestionJobConfig,
    IngestionTestResult,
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


def require_explicit_write_mode(job_type: JobType, config: Optional[dict]) -> None:
    """D4: table-writing jobs must declare write_mode explicitly (422 without).

    Applies to ingestion jobs and query jobs with a target_table. The
    executor's implicit-overwrite fallback was removed; pre-existing jobs
    were stamped by scripts/stamp_scheduled_job_write_mode.py.
    """
    config = config or {}
    writes_to_table = job_type == JobType.INGESTION or (
        job_type == JobType.QUERY and config.get("target_table")
    )
    if not writes_to_table:
        return
    if config.get("write_mode") not in ("append", "overwrite", "upsert"):
        raise HTTPException(
            status_code=422,
            detail=(
                "Jobs that write to a table require an explicit "
                "config.write_mode of 'append', 'overwrite', or 'upsert' — "
                "implicit defaults were removed (spec D4)."
            ),
        )


# ============================================================================
# Health & State Endpoints
# ============================================================================


@router.get("/health", response_model=SchedulerHealth)
def scheduler_health(user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER))):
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

    # Check cron scheduler status
    try:
        from core.scheduler.cron_scheduler import get_cron_scheduler
        cron = get_cron_scheduler()
        cron_running = cron.is_running() if cron else False
    except Exception:
        cron_running = False

    return SchedulerHealth(
        status="healthy" if db_ok else "unhealthy",
        database="connected" if db_ok else "disconnected",
        feature_enabled=feature_enabled,
        scheduler_paused=state.is_paused,
        cron_scheduler_running=cron_running,
        total_jobs=stats["jobs"]["total_jobs"],
        enabled_jobs=stats["jobs"]["enabled_jobs"],
        pending_executions=stats["executions_24h"]["pending_executions"],
        queue_depth=queue_depth,
        active_workers=active_workers,
        jobs_last_hour=jobs_last_hour,
    )


@router.get("/state", response_model=SchedulerState)
def get_scheduler_state(
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
    _: None = Depends(require_scheduler_enabled),
):
    """Get the global scheduler state."""
    repo = get_repository()
    return repo.get_scheduler_state()


@router.post("/pause", response_model=SchedulerState)
def pause_scheduler(
    reason: Optional[str] = Query(None, description="Reason for pausing"),
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.ADMIN)),
    _: None = Depends(require_scheduler_enabled),
):
    """Pause the global scheduler."""
    repo = get_repository()
    return repo.pause_scheduler(user.id, reason)


@router.post("/resume", response_model=SchedulerState)
def resume_scheduler(
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.ADMIN)),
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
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
# Ingestion Job Config Endpoints
# ============================================================================


@router.post("/jobs/ingestion/validate", response_model=IngestionConfigValidation)
def validate_ingestion_config(
    config: dict,
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
    _: None = Depends(require_scheduler_enabled),
):
    """Validate an ingestion job configuration.

    Validates source type, required fields, and target table format.
    Returns the validated configuration or validation errors.
    """
    from pydantic import ValidationError

    try:
        validated = IngestionJobConfig(**config)
        return IngestionConfigValidation(
            valid=True,
            config=validated.model_dump(),
            errors=None,
        )
    except ValidationError as e:
        # Sanitize errors: Pydantic v2 ctx can contain non-serializable types
        sanitized_errors = []
        for err in e.errors():
            clean_err = {
                "type": err.get("type", ""),
                "loc": list(err.get("loc", [])),
                "msg": err.get("msg", ""),
            }
            sanitized_errors.append(clean_err)
        return IngestionConfigValidation(
            valid=False,
            config=None,
            errors=sanitized_errors,
        )


@router.post("/jobs/ingestion/test", response_model=IngestionTestResult)
async def test_ingestion_source(
    config: dict,
    limit: int = Query(10, ge=1, le=100, description="Number of rows to preview"),
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.CONTRIBUTOR)),
    _: None = Depends(require_scheduler_enabled),
):
    """Test an ingestion source and preview data without saving.

    For API sources: Fetches data and returns preview rows
    For file sources: Reads file and returns preview rows
    For directory sources: Lists matching files and returns combined preview
    """
    import logging
    from pathlib import Path

    import httpx
    import polars as pl
    from pydantic import ValidationError

    from core.scheduler.executors import (
        validate_source_path,
        validate_source_url,
        JobExecutionError,
    )

    logger = logging.getLogger(__name__)

    # Validate config first
    try:
        validated = IngestionJobConfig(**config)
    except ValidationError as e:
        return IngestionTestResult(
            success=False,
            source_type=config.get("source_type", "unknown"),
            error=str(e.errors()),
        )

    try:
        if validated.source_type == "api":
            # Security: Validate URL to prevent SSRF
            try:
                validated_url = validate_source_url(validated.source_url)
            except JobExecutionError as e:
                return IngestionTestResult(
                    success=False,
                    source_type="api",
                    error=str(e),
                )

            # Fetch from API
            async with httpx.AsyncClient(timeout=validated.timeout) as client:
                response = await client.get(
                    validated_url,
                    headers=validated.headers or {},
                )
                response.raise_for_status()

            data = response.json()

            # Extract data using json_path if provided
            if validated.json_path:
                for key in validated.json_path.split("."):
                    if isinstance(data, dict):
                        data = data.get(key)
                    elif isinstance(data, list) and key.isdigit():
                        data = data[int(key)]
                    else:
                        break

            if not isinstance(data, list):
                data = [data]

            df = pl.DataFrame(data[:limit])
            return IngestionTestResult(
                success=True,
                source_type="api",
                row_count=len(data),
                columns=df.columns,
                preview_data=df.to_dict(as_series=False),
            )

        elif validated.source_type == "file":
            # Security: Validate path to prevent path traversal
            try:
                source_path = validate_source_path(validated.source_path)
            except JobExecutionError as e:
                return IngestionTestResult(
                    success=False,
                    source_type="file",
                    error=str(e),
                )

            if source_path.endswith(".csv"):
                df = pl.read_csv(source_path, n_rows=limit)
            elif source_path.endswith(".parquet"):
                df = pl.read_parquet(source_path).head(limit)
            elif source_path.endswith(".json"):
                df = pl.read_json(source_path).head(limit)
            elif source_path.endswith((".ndjson", ".jsonl")):
                df = pl.read_ndjson(source_path, n_rows=limit)
            else:
                return IngestionTestResult(
                    success=False,
                    source_type="file",
                    error="Unsupported file format",
                )

            return IngestionTestResult(
                success=True,
                source_type="file",
                row_count=len(df),
                columns=df.columns,
                preview_data=df.to_dict(as_series=False),
            )

        elif validated.source_type == "directory":
            # Security: Validate path to prevent path traversal
            try:
                validated_path = validate_source_path(validated.source_path)
            except JobExecutionError as e:
                return IngestionTestResult(
                    success=False,
                    source_type="directory",
                    error=str(e),
                )

            source_path = Path(validated_path)
            file_pattern = validated.file_pattern or "*"
            recursive = validated.recursive

            if not source_path.exists():
                return IngestionTestResult(
                    success=False,
                    source_type="directory",
                    error="Directory not found",
                )

            if not source_path.is_dir():
                return IngestionTestResult(
                    success=False,
                    source_type="directory",
                    error="Path is not a directory",
                )

            pattern = f"**/{file_pattern}" if recursive else file_pattern
            files = sorted(str(f) for f in source_path.glob(pattern) if f.is_file())

            if not files:
                return IngestionTestResult(
                    success=False,
                    source_type="directory",
                    files_found=[],
                    error=f"No files matching '{file_pattern}' found",
                )

            # Read first file for preview
            first_file = files[0]
            if first_file.endswith(".csv"):
                df = pl.read_csv(first_file, n_rows=limit)
            elif first_file.endswith(".parquet"):
                df = pl.read_parquet(first_file).head(limit)
            elif first_file.endswith(".json"):
                df = pl.read_json(first_file).head(limit)
            elif first_file.endswith((".ndjson", ".jsonl")):
                df = pl.read_ndjson(first_file, n_rows=limit)
            else:
                df = pl.DataFrame()

            return IngestionTestResult(
                success=True,
                source_type="directory",
                row_count=len(df),
                columns=df.columns if len(df) > 0 else [],
                preview_data=df.to_dict(as_series=False) if len(df) > 0 else None,
                files_found=files[:20],  # Limit file list to 20
            )

        else:
            return IngestionTestResult(
                success=False,
                source_type=validated.source_type,
                error=f"Unknown source type: {validated.source_type}",
            )

    except httpx.HTTPStatusError as e:
        logger.warning(f"Ingestion test HTTP error: {e}")
        return IngestionTestResult(
            success=False,
            source_type=validated.source_type,
            error=f"HTTP error {e.response.status_code}",
        )
    except JobExecutionError as e:
        # Security-related errors can be passed through
        return IngestionTestResult(
            success=False,
            source_type=validated.source_type,
            error=str(e),
        )
    except Exception as e:
        # Log the full error but return generic message
        logger.error(f"Ingestion test failed: {e}", exc_info=True)
        return IngestionTestResult(
            success=False,
            source_type=validated.source_type,
            error="Failed to test ingestion source. Please check configuration.",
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.CONTRIBUTOR)),
    _: None = Depends(require_scheduler_enabled),
):
    """Create a new scheduled job."""
    return create_job_checked(get_repository(), job, user)


def create_job_checked(repo: SchedulerRepository, job: JobCreate, user: CurrentUser) -> Job:
    """Every public route that creates a scheduler job goes through here
    (POST /scheduler/jobs, /ingest/schedule*): cron, write-mode, python-admin
    and owner lake-read checks, then token/header encryption (spec §3.2 D9)."""
    reject_internal_job_type(job.job_type)
    reject_dropzone_config(job.config)

    valid, error = repo.validate_cron(job.cron_expression)
    if not valid:
        raise HTTPException(status_code=400, detail=f"Invalid cron expression: {error}")

    require_explicit_write_mode(job.job_type, job.config)
    require_python_script_admin(job.job_type, job.config, user)
    require_owner_lake_read(job.job_type, job.config, user)

    from core.ingestion_secrets import encrypt_config_tokens

    stored = job.model_copy(update={"config": encrypt_config_tokens(job.config)})

    # Pass None for owner_id when auth is disabled (anonymous user doesn't exist in DB)
    owner_id = user.id if is_auth_enabled() else None
    return repo.create_job(stored, owner_id=owner_id)


@router.get("/jobs/{job_id}", response_model=Job)
def get_job(
    job_id: UUID,
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
    _: None = Depends(require_scheduler_enabled),
):
    """Get a scheduled job by ID."""
    repo = get_repository()
    job = repo.get_job(job_id)

    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    if _is_python_script(job.job_type, job.config) and not _can_see_job_internals(job, user):
        # the script source may embed credentials
        return job.model_copy(update={"config": {"language": "python", "redacted": True}})
    return job


def _can_see_job_internals(job, user: CurrentUser) -> bool:
    """Owner, scheduler admin or super admin may see a job's execution
    output/logs (python-script jobs: super admin, or the owner only when
    the owner is a super admin themselves)."""
    if not is_auth_enabled() or getattr(user, "is_super_admin", False):
        return True
    if _is_python_script(job.job_type, job.config):
        return False
    if job.owner_id is not None and str(job.owner_id) == str(user.id):
        return True
    return has_access(user, "scheduler", AccessLevel.ADMIN)


def redact_execution(execution: JobExecution, job, user: CurrentUser) -> JobExecution:
    """Strip output/logs/error_message of an execution the caller may not
    read; status and timestamps stay visible to scheduler readers."""
    if job is not None:
        if _can_see_job_internals(job, user):
            return execution
    elif (not is_auth_enabled() or getattr(user, "is_super_admin", False)
          or has_access(user, "scheduler", AccessLevel.ADMIN)):
        return execution  # job deleted: admins only
    return execution.model_copy(update={"output": {}, "logs": None, "error_message": None})


def _redact_executions(repo, executions, user: CurrentUser) -> list:
    jobs: dict = {}
    result = []
    for ex in executions:
        if ex.job_id not in jobs:
            jobs[ex.job_id] = repo.get_job(ex.job_id)
        result.append(redact_execution(ex, jobs[ex.job_id], user))
    return result


def _is_python_script(job_type: JobType, config: Optional[dict]) -> bool:
    language = str((config or {}).get("language", "sql")).strip().lower()
    return job_type == JobType.SCRIPT and language == "python"


def require_python_script_admin(
    job_type: JobType, config: Optional[dict], user: CurrentUser
) -> None:
    """CAT-279: Python script jobs run arbitrary code with the worker's (or,
    for synchronous triggers, the api's) environment and secrets, so only a
    super admin may create, change or trigger one. Auth being disabled is no
    exemption."""
    if _is_python_script(job_type, config) and not getattr(user, "is_super_admin", False):
        raise HTTPException(
            status_code=403,
            detail="Python script jobs can only be managed by a super admin.",
        )


# Created only by platform code through SchedulerRepository.create_job
# (Feature Store builds: api.routes.feature_datasets._queue_scheduler_job).
_INTERNAL_JOB_TYPES = frozenset({JobType.FEATURE_DATASET_BUILD})


def reject_internal_job_type(job_type: JobType) -> None:
    """L5: internal job types are never created or reconfigured through the
    public routes (a crafted feature_dataset_build job could rebuild someone
    else's dataset and overwrite its output)."""
    if job_type in _INTERNAL_JOB_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"{job_type.value} jobs are managed by the platform and cannot be "
            "created or changed here.",
        )


def reject_dropzone_config(*configs: Optional[dict]) -> None:
    """Drop-zone jobs are created by the bucket notification, one per table
    (core/ingestion_dropzone.py). They can be paused, rescheduled or deleted
    here, but not written by hand."""
    if any((c or {}).get("source_type") == "dropzone" for c in configs):
        raise HTTPException(
            status_code=400,
            detail="Drop-zone jobs are managed by the platform. Change how a table's "
            "files are loaded in dropzone_rules.",
        )


_LAKE_READING_JOB_TYPES = frozenset({JobType.QUERY, JobType.SCRIPT, JobType.FEATURE_DATASET_BUILD})


def require_owner_lake_read(
    job_type: JobType, config: Optional[dict], user: CurrentUser
) -> None:
    """CAT-253 (M1): a job that reads the lake runs as its owner, so the
    creator/editor must pass the lake-read gate now (the executor re-checks
    the owner at run time). Follows the gate mode (off/audit/enforce)."""
    from api.lake_read_gate import DENIED_MESSAGE
    from api.query_errors import QueryHTTPException
    from core.lake_read_gate import lake_read_allowed

    if job_type not in _LAKE_READING_JOB_TYPES:
        return
    if not lake_read_allowed(user, context=f"scheduler {job_type.value} job"):
        raise QueryHTTPException(403, "POLICY_DENIED", DENIED_MESSAGE)


def require_job_owner_or_admin(job: Job, user: CurrentUser) -> None:
    """CAT-284: a scheduler contributor may change only jobs they own.

    Anyone else's job needs scheduler admin (or super admin). Ownerless jobs
    (created with auth disabled, or platform-queued) stay open to contributors.
    """
    if not is_auth_enabled() or job.owner_id is None:
        return
    if str(job.owner_id) == str(user.id):
        return
    if has_access(user, "scheduler", AccessLevel.ADMIN):
        return
    raise HTTPException(
        status_code=403,
        detail="Only the job owner or a scheduler admin can modify this job.",
    )


def _get_job_for_mutation(
    repo: SchedulerRepository, job_id: UUID, user: CurrentUser, *, allow_internal: bool = False
) -> Job:
    """Load a job (404 if missing) and enforce, before ANY mutation (update,
    enable, pause, disable, delete, trigger): owner-or-admin, python-script
    jobs super-admin only (ownerless included), and no public change to
    platform-internal job types."""
    job = repo.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    require_job_owner_or_admin(job, user)
    require_python_script_admin(job.job_type, job.config, user)
    if not allow_internal:
        reject_internal_job_type(job.job_type)
    return job


def _require_config_owner(job: Job, user: CurrentUser) -> None:
    """Only the owner (or a super admin) may change a job's config (M5).

    Query/script jobs read the lake with the OWNER's Shield policies, so
    letting anyone else rewrite the SQL would run it with the owner's access.
    Ownerless jobs (created with auth disabled) need a super admin: their
    stored secrets would otherwise follow a rewritten source URL (wave5 N2).
    """
    if not is_auth_enabled() or user.is_super_admin:
        return
    if job.owner_id is None or str(job.owner_id) != str(user.id):
        raise HTTPException(
            status_code=403,
            detail="Only the job owner can change its configuration.",
        )


@router.put("/jobs/{job_id}", response_model=Job)
def update_job(
    job_id: UUID,
    update: JobUpdate,
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.CONTRIBUTOR)),
    _: None = Depends(require_scheduler_enabled),
):
    """Update a scheduled job."""
    repo = get_repository()

    if update.cron_expression:
        valid, error = repo.validate_cron(update.cron_expression)
        if not valid:
            raise HTTPException(status_code=400, detail=f"Invalid cron expression: {error}")

    existing = _get_job_for_mutation(repo, job_id, user)
    if update.config is not None:
        _require_config_owner(existing, user)
        reject_dropzone_config(existing.config, update.config)
        require_python_script_admin(existing.job_type, update.config, user)
        require_owner_lake_read(existing.job_type, update.config, user)
        require_explicit_write_mode(existing.job_type, update.config)

        from core.ingestion_secrets import encrypt_config_tokens, merge_masked_secrets

        update.config = encrypt_config_tokens(merge_masked_secrets(update.config, existing.config))

    job = repo.update_job(job_id, update)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return job


@router.delete("/jobs/{job_id}")
def delete_job(
    job_id: UUID,
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.CONTRIBUTOR)),
    _: None = Depends(require_scheduler_enabled),
):
    """Delete a scheduled job."""
    repo = get_repository()
    _get_job_for_mutation(repo, job_id, user)

    if not repo.delete_job(job_id):
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return {"success": True, "message": f"Job {job_id} deleted"}


# ============================================================================
# Job Status Endpoints
# ============================================================================


@router.post("/jobs/{job_id}/enable", response_model=Job)
def enable_job(
    job_id: UUID,
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.CONTRIBUTOR)),
    _: None = Depends(require_scheduler_enabled),
):
    """Enable a scheduled job."""
    repo = get_repository()
    _get_job_for_mutation(repo, job_id, user)
    job = repo.enable_job(job_id)

    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return job


@router.post("/jobs/{job_id}/pause", response_model=Job)
def pause_job(
    job_id: UUID,
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.CONTRIBUTOR)),
    _: None = Depends(require_scheduler_enabled),
):
    """Pause a scheduled job (can be resumed later)."""
    repo = get_repository()
    _get_job_for_mutation(repo, job_id, user)
    job = repo.pause_job(job_id)

    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return job


@router.post("/jobs/{job_id}/disable", response_model=Job)
def disable_job(
    job_id: UUID,
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.CONTRIBUTOR)),
    _: None = Depends(require_scheduler_enabled),
):
    """Disable a scheduled job."""
    repo = get_repository()
    _get_job_for_mutation(repo, job_id, user)
    job = repo.disable_job(job_id)

    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return job


@router.post("/jobs/{job_id}/trigger", response_model=JobExecution)
def trigger_job(
    job_id: UUID,
    background: bool = Query(True, description="Queue for background execution"),
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.CONTRIBUTOR)),
    _: None = Depends(require_scheduler_enabled),
):
    """Manually trigger a job execution.

    By default, the job is queued for background execution. Set background=false
    to execute synchronously (blocking).
    """
    repo = get_repository()

    job = _get_job_for_mutation(repo, job_id, user)
    require_python_script_admin(job.job_type, job.config, user)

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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
    _: None = Depends(require_scheduler_enabled),
):
    """Get execution history for a specific job."""
    repo = get_repository()

    job = repo.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    return _redact_executions(repo, repo.list_job_executions(job_id, limit), user)


@router.get("/executions", response_model=ExecutionListResponse)
def list_executions(
    job_id: Optional[UUID] = Query(None, description="Filter by job ID"),
    status: Optional[str] = Query(None, description="Filter by status"),
    trigger_type: Optional[str] = Query(None, description="Filter by trigger type"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(50, ge=1, le=100, description="Results per page"),
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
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

    result = repo.list_executions(filters)
    return result.model_copy(
        update={"executions": _redact_executions(repo, result.executions, user)}
    )


@router.get("/executions/{execution_id}", response_model=JobExecution)
def get_execution(
    execution_id: UUID,
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
    _: None = Depends(require_scheduler_enabled),
):
    """Get a specific execution by ID."""
    repo = get_repository()
    execution = repo.get_execution(execution_id)

    if not execution:
        raise HTTPException(status_code=404, detail=f"Execution not found: {execution_id}")

    return redact_execution(execution, repo.get_job(execution.job_id), user)


@router.post("/executions/{execution_id}/cancel", response_model=JobExecution)
def cancel_execution(
    execution_id: UUID,
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.CONTRIBUTOR)),
    _: None = Depends(require_scheduler_enabled),
):
    """Cancel a pending or running execution."""
    repo = get_repository()
    existing = repo.get_execution(execution_id)
    if existing is not None:
        _get_job_for_mutation(repo, existing.job_id, user, allow_internal=True)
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
    _: None = Depends(require_scheduler_enabled),
):
    """List all worker pools."""
    repo = get_repository()
    return repo.list_worker_pools(include_inactive=include_inactive)


@router.post("/pools", response_model=WorkerPool, status_code=201)
def create_worker_pool(
    pool: WorkerPoolCreate,
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.ADMIN)),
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.ADMIN)),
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.ADMIN)),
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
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
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.ADMIN)),
    _: None = Depends(require_scheduler_enabled),
):
    """Mark workers as unhealthy if they haven't sent a heartbeat recently."""
    repo = get_repository()
    count = repo.cleanup_stale_workers(stale_minutes)
    return {"success": True, "workers_marked_unhealthy": count}
