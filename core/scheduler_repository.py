"""Repository for Scheduler module database operations."""

import logging
from datetime import datetime
from typing import Any, Optional
from uuid import UUID

import pytz
from croniter import croniter
from psycopg2.extras import Json, RealDictCursor

from core.base_repository import BaseRepository
from models.scheduler import (
    ExecutionListFilters,
    ExecutionListResponse,
    ExecutionMode,
    ExecutionStatus,
    Job,
    JobCreate,
    JobExecution,
    JobListFilters,
    JobListResponse,
    JobStatus,
    JobSummary,
    JobType,
    JobUpdate,
    SchedulerState,
    TriggerType,
    Worker,
    WorkerHeartbeat,
    WorkerPool,
    WorkerPoolCreate,
    WorkerPoolSummary,
    WorkerPoolUpdate,
    WorkerRegistration,
    WorkerStatus,
)

logger = logging.getLogger(__name__)


class SchedulerRepository(BaseRepository):
    """Repository for Scheduler CRUD operations."""

    # =========================================================================
    # Cron Helpers
    # =========================================================================

    def calculate_next_run(
        self,
        cron_expression: str,
        timezone: str = "UTC",
        base_time: Optional[datetime] = None,
    ) -> datetime:
        """Calculate the next run time for a cron expression."""
        tz = pytz.timezone(timezone)
        if base_time is None:
            base_time = datetime.now(tz)
        elif base_time.tzinfo is None:
            base_time = tz.localize(base_time)

        cron = croniter(cron_expression, base_time)
        next_run = cron.get_next(datetime)
        return next_run.astimezone(pytz.UTC)

    def get_next_runs(
        self,
        cron_expression: str,
        timezone: str = "UTC",
        count: int = 5,
    ) -> list[datetime]:
        """Get the next N scheduled run times."""
        tz = pytz.timezone(timezone)
        base_time = datetime.now(tz)
        cron = croniter(cron_expression, base_time)

        runs = []
        for _ in range(count):
            next_run = cron.get_next(datetime)
            runs.append(next_run.astimezone(pytz.UTC))
        return runs

    def describe_cron(self, cron_expression: str) -> str:
        """Get a human-readable description of a cron expression."""
        try:
            from cron_descriptor import get_description
            return get_description(cron_expression)
        except Exception:
            return cron_expression

    def validate_cron(self, cron_expression: str) -> tuple[bool, Optional[str]]:
        """Validate a cron expression. Returns (valid, error_message)."""
        try:
            croniter(cron_expression)
            return True, None
        except (ValueError, KeyError) as e:
            return False, str(e)

    # =========================================================================
    # Job CRUD
    # =========================================================================

    def create_job(
        self,
        job: JobCreate,
        owner_id: Optional[UUID] = None,
    ) -> Job:
        """Create a new scheduled job."""
        with self._get_cursor() as cursor:
            next_run = self.calculate_next_run(job.cron_expression, job.timezone)

            # Use default pool if not specified
            pool_id = job.worker_pool_id
            if not pool_id:
                cursor.execute(
                    "SELECT id FROM worker_pools WHERE is_default = TRUE AND is_active = TRUE LIMIT 1"
                )
                default_pool = cursor.fetchone()
                if default_pool:
                    pool_id = default_pool["id"]

            cursor.execute(
                """
                INSERT INTO scheduled_jobs (
                    name, description, job_type, cron_expression, timezone, config,
                    status, max_runtime_seconds, retry_count, retry_delay_seconds,
                    timeout_seconds, tags, owner_id, worker_pool_id, execution_mode, next_run_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, name, description, job_type, cron_expression, timezone,
                          config, status, max_runtime_seconds, retry_count,
                          retry_delay_seconds, timeout_seconds, tags, owner_id,
                          worker_pool_id, execution_mode, next_run_at, last_run_at, last_run_status,
                          run_count, success_count, failure_count, created_at, updated_at
                """,
                (
                    job.name,
                    job.description,
                    job.job_type.value,
                    job.cron_expression,
                    job.timezone,
                    Json(job.config),
                    JobStatus.ENABLED.value,
                    job.max_runtime_seconds,
                    job.retry_count,
                    job.retry_delay_seconds,
                    job.timeout_seconds,
                    job.tags,
                    str(owner_id) if owner_id else None,
                    str(pool_id) if pool_id else None,
                    job.execution_mode.value,
                    next_run,
                ),
            )
            row = cursor.fetchone()

            owner_name, owner_email = None, None
            if owner_id:
                owner_name, owner_email = self._get_user_info(cursor, owner_id)

            # Get worker pool name
            pool_name = None
            if row.get("worker_pool_id"):
                cursor.execute(
                    "SELECT name FROM worker_pools WHERE id = %s",
                    (str(row["worker_pool_id"]),),
                )
                pool_row = cursor.fetchone()
                if pool_row:
                    pool_name = pool_row["name"]

            return self._row_to_job(row, owner_name, owner_email, pool_name)

    def get_job(self, job_id: UUID) -> Optional[Job]:
        """Get a job by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT j.*, u.display_name as owner_name, u.email as owner_email,
                       wp.name as worker_pool_name
                FROM scheduled_jobs j
                LEFT JOIN public.users u ON u.id = j.owner_id
                LEFT JOIN worker_pools wp ON wp.id = j.worker_pool_id
                WHERE j.id = %s
                """,
                (str(job_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            return self._row_to_job(
                row, row.get("owner_name"), row.get("owner_email"), row.get("worker_pool_name")
            )

    def list_jobs(self, filters: JobListFilters) -> JobListResponse:
        """List jobs with filters."""
        with self._get_cursor() as cursor:
            conditions = []
            params: list[Any] = []

            if filters.job_type:
                conditions.append("j.job_type = %s")
                params.append(filters.job_type.value)

            if filters.status:
                conditions.append("j.status = %s")
                params.append(filters.status.value)

            if filters.tags:
                conditions.append("j.tags && %s")
                params.append(filters.tags)

            if filters.search:
                conditions.append(
                    "(j.name ILIKE %s OR j.description ILIKE %s)"
                )
                search_term = f"%{filters.search}%"
                params.extend([search_term, search_term])

            where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

            sort_column = {
                "updated": "j.updated_at",
                "created": "j.created_at",
                "name": "j.name",
                "next_run": "j.next_run_at",
            }.get(filters.sort_by, "j.updated_at")
            sort_order = "DESC" if filters.sort_order == "desc" else "ASC"

            cursor.execute(
                f"SELECT COUNT(*) FROM scheduled_jobs j {where_clause}",
                params,
            )
            total = cursor.fetchone()["count"]

            offset = (filters.page - 1) * filters.limit
            query_params = params + [filters.limit, offset]

            cursor.execute(
                f"""
                SELECT j.id, j.name, j.description, j.job_type, j.cron_expression,
                       j.timezone, j.status, j.tags, j.owner_id, j.worker_pool_id,
                       j.next_run_at, j.last_run_at, j.last_run_status, j.run_count,
                       j.success_count, j.failure_count, j.created_at, j.updated_at,
                       u.display_name as owner_name, u.email as owner_email,
                       wp.name as worker_pool_name
                FROM scheduled_jobs j
                LEFT JOIN public.users u ON u.id = j.owner_id
                LEFT JOIN worker_pools wp ON wp.id = j.worker_pool_id
                {where_clause}
                ORDER BY {sort_column} {sort_order}
                LIMIT %s OFFSET %s
                """,
                query_params,
            )
            rows = cursor.fetchall()

            jobs = [
                JobSummary(
                    id=row["id"],
                    name=row["name"],
                    description=row["description"],
                    job_type=JobType(row["job_type"]),
                    cron_expression=row["cron_expression"],
                    timezone=row["timezone"],
                    status=JobStatus(row["status"]),
                    tags=row["tags"] or [],
                    owner_id=row["owner_id"],
                    owner_name=row["owner_name"],
                    owner_email=row["owner_email"],
                    worker_pool_id=row["worker_pool_id"],
                    worker_pool_name=row["worker_pool_name"],
                    next_run_at=row["next_run_at"],
                    last_run_at=row["last_run_at"],
                    last_run_status=ExecutionStatus(row["last_run_status"]) if row["last_run_status"] else None,
                    run_count=row["run_count"],
                    success_count=row["success_count"],
                    failure_count=row["failure_count"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
                for row in rows
            ]

            return JobListResponse(
                jobs=jobs,
                total=total,
                page=filters.page,
                limit=filters.limit,
                has_more=(filters.page * filters.limit) < total,
            )

    def update_job(
        self,
        job_id: UUID,
        update: JobUpdate,
    ) -> Optional[Job]:
        """Update a scheduled job."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT name, description, cron_expression, timezone, config,
                          max_runtime_seconds, retry_count, retry_delay_seconds,
                          timeout_seconds, tags, worker_pool_id, execution_mode
                   FROM scheduled_jobs WHERE id = %s""",
                (str(job_id),),
            )
            current = cursor.fetchone()
            if not current:
                return None

            new_name = update.name if update.name is not None else current["name"]
            new_description = update.description if update.description is not None else current["description"]
            new_cron = update.cron_expression if update.cron_expression is not None else current["cron_expression"]
            new_timezone = update.timezone if update.timezone is not None else current["timezone"]
            new_config = update.config if update.config is not None else current["config"]
            new_max_runtime = update.max_runtime_seconds if update.max_runtime_seconds is not None else current["max_runtime_seconds"]
            new_retry_count = update.retry_count if update.retry_count is not None else current["retry_count"]
            new_retry_delay = update.retry_delay_seconds if update.retry_delay_seconds is not None else current["retry_delay_seconds"]
            new_timeout = update.timeout_seconds if update.timeout_seconds is not None else current["timeout_seconds"]
            new_tags = update.tags if update.tags is not None else current["tags"]
            new_pool_id = str(update.worker_pool_id) if update.worker_pool_id is not None else current["worker_pool_id"]
            new_execution_mode = update.execution_mode.value if update.execution_mode is not None else current["execution_mode"]

            next_run = self.calculate_next_run(new_cron, new_timezone)

            cursor.execute(
                """
                UPDATE scheduled_jobs
                SET name = %s, description = %s, cron_expression = %s, timezone = %s,
                    config = %s, max_runtime_seconds = %s, retry_count = %s,
                    retry_delay_seconds = %s, timeout_seconds = %s, tags = %s,
                    worker_pool_id = %s, execution_mode = %s, next_run_at = %s
                WHERE id = %s
                RETURNING id
                """,
                (
                    new_name,
                    new_description,
                    new_cron,
                    new_timezone,
                    Json(new_config),
                    new_max_runtime,
                    new_retry_count,
                    new_retry_delay,
                    new_timeout,
                    new_tags,
                    new_pool_id,
                    new_execution_mode,
                    next_run,
                    str(job_id),
                ),
            )

            return self.get_job(job_id)

    def delete_job(self, job_id: UUID) -> bool:
        """Delete a scheduled job."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM scheduled_jobs WHERE id = %s RETURNING id",
                (str(job_id),),
            )
            return cursor.fetchone() is not None

    # =========================================================================
    # Job Status Operations
    # =========================================================================

    def enable_job(self, job_id: UUID) -> Optional[Job]:
        """Enable a job."""
        return self._set_job_status(job_id, JobStatus.ENABLED)

    def pause_job(self, job_id: UUID) -> Optional[Job]:
        """Pause a job (can be resumed)."""
        return self._set_job_status(job_id, JobStatus.PAUSED)

    def disable_job(self, job_id: UUID) -> Optional[Job]:
        """Disable a job."""
        return self._set_job_status(job_id, JobStatus.DISABLED)

    def _set_job_status(self, job_id: UUID, status: JobStatus) -> Optional[Job]:
        """Set job status and update next_run if enabling."""
        with self._get_cursor() as cursor:
            if status == JobStatus.ENABLED:
                cursor.execute(
                    "SELECT cron_expression, timezone FROM scheduled_jobs WHERE id = %s",
                    (str(job_id),),
                )
                job_data = cursor.fetchone()
                if not job_data:
                    return None
                next_run = self.calculate_next_run(job_data["cron_expression"], job_data["timezone"])
                cursor.execute(
                    "UPDATE scheduled_jobs SET status = %s, next_run_at = %s WHERE id = %s RETURNING id",
                    (status.value, next_run, str(job_id)),
                )
            else:
                cursor.execute(
                    "UPDATE scheduled_jobs SET status = %s, next_run_at = NULL WHERE id = %s RETURNING id",
                    (status.value, str(job_id)),
                )

            if not cursor.fetchone():
                return None

        return self.get_job(job_id)

    # =========================================================================
    # Execution Operations
    # =========================================================================

    def create_execution(
        self,
        job_id: UUID,
        trigger_type: TriggerType = TriggerType.MANUAL,
        triggered_by: Optional[UUID] = None,
    ) -> JobExecution:
        """Create a new job execution record."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO job_executions (job_id, status, trigger_type, triggered_by)
                VALUES (%s, %s, %s, %s)
                RETURNING id, job_id, status, trigger_type, triggered_by,
                          started_at, completed_at, duration_ms, output,
                          error_message, logs, retry_attempt, created_at
                """,
                (
                    str(job_id),
                    ExecutionStatus.PENDING.value,
                    trigger_type.value,
                    str(triggered_by) if triggered_by else None,
                ),
            )
            row = cursor.fetchone()

            cursor.execute("SELECT name FROM scheduled_jobs WHERE id = %s", (str(job_id),))
            job_row = cursor.fetchone()
            job_name = job_row["name"] if job_row else None

            triggered_by_name = None
            if triggered_by:
                triggered_by_name, _ = self._get_user_info(cursor, triggered_by)

            return self._row_to_execution(row, job_name, triggered_by_name)

    def start_execution(self, execution_id: UUID) -> Optional[JobExecution]:
        """Mark an execution as started."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE job_executions
                SET status = %s, started_at = NOW()
                WHERE id = %s
                RETURNING id
                """,
                (ExecutionStatus.RUNNING.value, str(execution_id)),
            )
            if not cursor.fetchone():
                return None

        return self.get_execution(execution_id)

    def complete_execution(
        self,
        execution_id: UUID,
        status: ExecutionStatus,
        output: Optional[dict[str, Any]] = None,
        error_message: Optional[str] = None,
        logs: Optional[str] = None,
    ) -> Optional[JobExecution]:
        """Mark an execution as completed (success, failed, cancelled, timeout)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE job_executions
                SET status = %s,
                    completed_at = NOW(),
                    duration_ms = EXTRACT(EPOCH FROM (NOW() - started_at)) * 1000,
                    output = %s,
                    error_message = %s,
                    logs = %s
                WHERE id = %s
                RETURNING job_id
                """,
                (
                    status.value,
                    Json(output or {}),
                    error_message,
                    logs,
                    str(execution_id),
                ),
            )
            result = cursor.fetchone()
            if not result:
                return None

            job_id = result["job_id"]
            is_success = status == ExecutionStatus.SUCCESS

            cursor.execute(
                """
                UPDATE scheduled_jobs
                SET run_count = run_count + 1,
                    success_count = success_count + %s,
                    failure_count = failure_count + %s,
                    last_run_at = NOW(),
                    last_run_status = %s
                WHERE id = %s
                """,
                (1 if is_success else 0, 0 if is_success else 1, status.value, str(job_id)),
            )

        return self.get_execution(execution_id)

    def cancel_execution(self, execution_id: UUID) -> Optional[JobExecution]:
        """Cancel a pending or running execution."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE job_executions
                SET status = %s, completed_at = NOW()
                WHERE id = %s AND status IN (%s, %s)
                RETURNING id
                """,
                (
                    ExecutionStatus.CANCELLED.value,
                    str(execution_id),
                    ExecutionStatus.PENDING.value,
                    ExecutionStatus.RUNNING.value,
                ),
            )
            if not cursor.fetchone():
                return None

        return self.get_execution(execution_id)

    def get_execution(self, execution_id: UUID) -> Optional[JobExecution]:
        """Get an execution by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT e.*, j.name as job_name, u.display_name as triggered_by_name
                FROM job_executions e
                LEFT JOIN scheduled_jobs j ON j.id = e.job_id
                LEFT JOIN public.users u ON u.id = e.triggered_by
                WHERE e.id = %s
                """,
                (str(execution_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            return self._row_to_execution(row, row.get("job_name"), row.get("triggered_by_name"))

    def list_executions(self, filters: ExecutionListFilters) -> ExecutionListResponse:
        """List executions with filters."""
        with self._get_cursor() as cursor:
            conditions = []
            params: list[Any] = []

            if filters.job_id:
                conditions.append("e.job_id = %s")
                params.append(str(filters.job_id))

            if filters.status:
                conditions.append("e.status = %s")
                params.append(filters.status.value)

            if filters.trigger_type:
                conditions.append("e.trigger_type = %s")
                params.append(filters.trigger_type.value)

            where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

            cursor.execute(
                f"SELECT COUNT(*) FROM job_executions e {where_clause}",
                params,
            )
            total = cursor.fetchone()["count"]

            offset = (filters.page - 1) * filters.limit
            query_params = params + [filters.limit, offset]

            cursor.execute(
                f"""
                SELECT e.*, j.name as job_name, u.display_name as triggered_by_name
                FROM job_executions e
                LEFT JOIN scheduled_jobs j ON j.id = e.job_id
                LEFT JOIN public.users u ON u.id = e.triggered_by
                {where_clause}
                ORDER BY e.created_at DESC
                LIMIT %s OFFSET %s
                """,
                query_params,
            )
            rows = cursor.fetchall()

            executions = [
                self._row_to_execution(row, row.get("job_name"), row.get("triggered_by_name"))
                for row in rows
            ]

            return ExecutionListResponse(
                executions=executions,
                total=total,
                page=filters.page,
                limit=filters.limit,
                has_more=(filters.page * filters.limit) < total,
            )

    def list_job_executions(
        self,
        job_id: UUID,
        limit: int = 50,
    ) -> list[JobExecution]:
        """List executions for a specific job."""
        filters = ExecutionListFilters(job_id=job_id, limit=limit)
        response = self.list_executions(filters)
        return response.executions

    # =========================================================================
    # Scheduler State Operations
    # =========================================================================

    def get_scheduler_state(self) -> SchedulerState:
        """Get the global scheduler state."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT s.*, u.display_name as paused_by_name
                FROM scheduler_state s
                LEFT JOIN public.users u ON u.id = s.paused_by
                WHERE s.id = 1
                """
            )
            row = cursor.fetchone()
            if not row:
                return SchedulerState(
                    is_paused=False,
                    paused_at=None,
                    paused_by=None,
                    paused_by_name=None,
                    pause_reason=None,
                    updated_at=datetime.utcnow(),
                )

            return SchedulerState(
                is_paused=row["is_paused"],
                paused_at=row["paused_at"],
                paused_by=row["paused_by"],
                paused_by_name=row.get("paused_by_name"),
                pause_reason=row["pause_reason"],
                updated_at=row["updated_at"],
            )

    def pause_scheduler(
        self,
        user_id: Optional[UUID] = None,
        reason: Optional[str] = None,
    ) -> SchedulerState:
        """Pause the global scheduler."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE scheduler_state
                SET is_paused = TRUE, paused_at = NOW(), paused_by = %s,
                    pause_reason = %s, updated_at = NOW()
                WHERE id = 1
                """,
                (str(user_id) if user_id else None, reason),
            )

        return self.get_scheduler_state()

    def resume_scheduler(self) -> SchedulerState:
        """Resume the global scheduler."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE scheduler_state
                SET is_paused = FALSE, paused_at = NULL, paused_by = NULL,
                    pause_reason = NULL, updated_at = NOW()
                WHERE id = 1
                """
            )

        return self.get_scheduler_state()

    # =========================================================================
    # Stats & Health
    # =========================================================================

    def get_stats(self) -> dict[str, Any]:
        """Get scheduler statistics."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    COUNT(*) as total_jobs,
                    COUNT(*) FILTER (WHERE status = 'enabled') as enabled_jobs,
                    COUNT(*) FILTER (WHERE status = 'paused') as paused_jobs,
                    COUNT(*) FILTER (WHERE status = 'disabled') as disabled_jobs
                FROM scheduled_jobs
                """
            )
            job_stats = cursor.fetchone()

            cursor.execute(
                """
                SELECT
                    COUNT(*) as total_executions,
                    COUNT(*) FILTER (WHERE status = 'pending') as pending_executions,
                    COUNT(*) FILTER (WHERE status = 'running') as running_executions,
                    COUNT(*) FILTER (WHERE status = 'success') as success_executions,
                    COUNT(*) FILTER (WHERE status = 'failed') as failed_executions
                FROM job_executions
                WHERE created_at > NOW() - INTERVAL '24 hours'
                """
            )
            execution_stats = cursor.fetchone()

            return {
                "jobs": dict(job_stats),
                "executions_24h": dict(execution_stats),
            }

    # =========================================================================
    # Queue Operations (for Phase 3 background execution)
    # =========================================================================

    def get_queue_depth(self, queue_name: str = "scheduler") -> int:
        """Get the number of pending messages in the queue.

        Args:
            queue_name: Name of the queue (default: "scheduler")

        Returns:
            Number of pending messages
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT COUNT(*) FROM dramatiq_queue
                WHERE queue_name = %s AND status = 'pending'
                """,
                (queue_name,),
            )
            return cursor.fetchone()["count"]

    def get_running_jobs_count(self, queue_name: str = "scheduler") -> int:
        """Get the number of currently running jobs.

        Args:
            queue_name: Name of the queue (default: "scheduler")

        Returns:
            Number of running jobs
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT COUNT(*) FROM dramatiq_queue
                WHERE queue_name = %s AND status = 'running'
                """,
                (queue_name,),
            )
            return cursor.fetchone()["count"]

    def get_active_workers(self) -> list[dict[str, Any]]:
        """Get list of active workers.

        Returns:
            List of worker info dicts with worker_id, running_jobs, and oldest_job_started
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT DISTINCT worker_id,
                       COUNT(*) as running_jobs,
                       MIN(started_at) as oldest_job_started
                FROM dramatiq_queue
                WHERE status = 'running' AND worker_id IS NOT NULL
                GROUP BY worker_id
                """
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_active_worker_count(self) -> int:
        """Get count of active workers.

        Returns:
            Number of unique active workers
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT COUNT(DISTINCT worker_id)
                FROM dramatiq_queue
                WHERE status = 'running' AND worker_id IS NOT NULL
                """
            )
            return cursor.fetchone()["count"]

    def get_jobs_completed_last_hour(self) -> int:
        """Get count of jobs completed in the last hour.

        Returns:
            Number of jobs completed in the last hour
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT COUNT(*)
                FROM job_executions
                WHERE completed_at > NOW() - INTERVAL '1 hour'
                  AND status IN ('success', 'failed')
                """
            )
            return cursor.fetchone()["count"]

    def get_pending_execution_count(self) -> int:
        """Get count of pending executions.

        Returns:
            Number of pending executions
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT COUNT(*)
                FROM job_executions
                WHERE status = 'pending'
                """
            )
            return cursor.fetchone()["count"]

    def get_queue_stats(self, queue_name: str = "scheduler") -> dict[str, Any]:
        """Get comprehensive queue statistics.

        Args:
            queue_name: Name of the queue

        Returns:
            Dict with queue statistics
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE status = 'pending') as pending,
                    COUNT(*) FILTER (WHERE status = 'running') as running,
                    COUNT(*) FILTER (WHERE status = 'completed') as completed,
                    COUNT(*) FILTER (WHERE status = 'failed') as failed,
                    COUNT(*) FILTER (WHERE status = 'cancelled') as cancelled,
                    COUNT(DISTINCT worker_id) FILTER (WHERE status = 'running') as active_workers
                FROM dramatiq_queue
                WHERE queue_name = %s
                """,
                (queue_name,),
            )
            row = cursor.fetchone()
            return dict(row) if row else {}

    def get_due_jobs(self, limit: int = 100) -> list[Job]:
        """Get jobs that are due for execution.

        Finds enabled jobs where next_run_at <= NOW() and the scheduler is not paused.

        Args:
            limit: Maximum number of jobs to return

        Returns:
            List of Job objects ready for execution
        """
        with self._get_cursor() as cursor:
            # Check if scheduler is paused
            cursor.execute("SELECT is_paused FROM scheduler_state WHERE id = 1")
            state = cursor.fetchone()
            if state and state["is_paused"]:
                return []

            cursor.execute(
                """
                SELECT j.*, u.display_name as owner_name, u.email as owner_email
                FROM scheduled_jobs j
                LEFT JOIN public.users u ON u.id = j.owner_id
                WHERE j.status = 'enabled'
                  AND j.next_run_at <= NOW()
                ORDER BY j.next_run_at ASC
                LIMIT %s
                """,
                (limit,),
            )
            rows = cursor.fetchall()

            return [
                self._row_to_job(row, row.get("owner_name"), row.get("owner_email"))
                for row in rows
            ]

    def update_next_run(self, job_id: UUID) -> Optional[datetime]:
        """Update the next_run_at for a job after execution.

        Args:
            job_id: ID of the job to update

        Returns:
            The new next_run_at datetime, or None if job not found
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT cron_expression, timezone FROM scheduled_jobs WHERE id = %s",
                (str(job_id),),
            )
            job_data = cursor.fetchone()
            if not job_data:
                return None

            next_run = self.calculate_next_run(
                job_data["cron_expression"],
                job_data["timezone"],
            )

            cursor.execute(
                "UPDATE scheduled_jobs SET next_run_at = %s WHERE id = %s",
                (next_run, str(job_id)),
            )
            return next_run

    # =========================================================================
    # Helper Methods
    # =========================================================================

    def _get_user_info(
        self,
        cursor: RealDictCursor,
        user_id: UUID,
    ) -> tuple[Optional[str], Optional[str]]:
        """Get user display name and email."""
        cursor.execute(
            "SELECT display_name, email FROM public.users WHERE id = %s",
            (str(user_id),),
        )
        row = cursor.fetchone()
        if row:
            return row["display_name"], row["email"]
        return None, None

    def _row_to_job(
        self,
        row: dict[str, Any],
        owner_name: Optional[str],
        owner_email: Optional[str],
        worker_pool_name: Optional[str] = None,
    ) -> Job:
        """Convert a database row to a Job model."""
        return Job(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            job_type=JobType(row["job_type"]),
            cron_expression=row["cron_expression"],
            timezone=row["timezone"],
            config=row["config"] or {},
            status=JobStatus(row["status"]),
            max_runtime_seconds=row["max_runtime_seconds"],
            retry_count=row["retry_count"],
            retry_delay_seconds=row["retry_delay_seconds"],
            timeout_seconds=row["timeout_seconds"],
            tags=row["tags"] or [],
            owner_id=row["owner_id"],
            owner_name=owner_name,
            owner_email=owner_email,
            worker_pool_id=row.get("worker_pool_id"),
            worker_pool_name=worker_pool_name or row.get("worker_pool_name"),
            execution_mode=ExecutionMode(row.get("execution_mode", "local")),
            next_run_at=row["next_run_at"],
            last_run_at=row["last_run_at"],
            last_run_status=ExecutionStatus(row["last_run_status"]) if row["last_run_status"] else None,
            run_count=row["run_count"],
            success_count=row["success_count"],
            failure_count=row["failure_count"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_execution(
        self,
        row: dict[str, Any],
        job_name: Optional[str],
        triggered_by_name: Optional[str],
    ) -> JobExecution:
        """Convert a database row to a JobExecution model."""
        return JobExecution(
            id=row["id"],
            job_id=row["job_id"],
            job_name=job_name,
            status=ExecutionStatus(row["status"]),
            trigger_type=TriggerType(row["trigger_type"]),
            triggered_by=row["triggered_by"],
            triggered_by_name=triggered_by_name,
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            duration_ms=row["duration_ms"],
            output=row["output"] or {},
            error_message=row["error_message"],
            logs=row["logs"],
            retry_attempt=row["retry_attempt"],
            created_at=row["created_at"],
        )

    # =========================================================================
    # Worker Pool Operations
    # =========================================================================

    def create_worker_pool(self, pool: WorkerPoolCreate) -> WorkerPool:
        """Create a new worker pool."""
        with self._get_cursor() as cursor:
            # If this is the new default, unset existing default
            if pool.is_default:
                cursor.execute(
                    "UPDATE worker_pools SET is_default = FALSE WHERE is_default = TRUE"
                )

            cursor.execute(
                """
                INSERT INTO worker_pools (
                    name, description, queue_name, max_workers, max_concurrent_jobs, is_default
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, name, description, queue_name, max_workers, max_concurrent_jobs,
                          is_default, is_active, created_at, updated_at
                """,
                (
                    pool.name,
                    pool.description,
                    pool.queue_name,
                    pool.max_workers,
                    pool.max_concurrent_jobs,
                    pool.is_default,
                ),
            )
            row = cursor.fetchone()
            return self._row_to_worker_pool(row)

    def get_worker_pool(self, pool_id: UUID) -> Optional[WorkerPool]:
        """Get a worker pool by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT wp.*,
                       COUNT(w.id) as worker_count,
                       COUNT(w.id) FILTER (WHERE w.status IN ('running', 'idle', 'busy')) as active_worker_count
                FROM worker_pools wp
                LEFT JOIN workers w ON w.pool_id = wp.id
                WHERE wp.id = %s
                GROUP BY wp.id
                """,
                (str(pool_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_worker_pool(row)

    def get_worker_pool_by_name(self, name: str) -> Optional[WorkerPool]:
        """Get a worker pool by name."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT wp.*,
                       COUNT(w.id) as worker_count,
                       COUNT(w.id) FILTER (WHERE w.status IN ('running', 'idle', 'busy')) as active_worker_count
                FROM worker_pools wp
                LEFT JOIN workers w ON w.pool_id = wp.id
                WHERE wp.name = %s
                GROUP BY wp.id
                """,
                (name,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_worker_pool(row)

    def get_default_worker_pool(self) -> Optional[WorkerPool]:
        """Get the default worker pool."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT wp.*,
                       COUNT(w.id) as worker_count,
                       COUNT(w.id) FILTER (WHERE w.status IN ('running', 'idle', 'busy')) as active_worker_count
                FROM worker_pools wp
                LEFT JOIN workers w ON w.pool_id = wp.id
                WHERE wp.is_default = TRUE AND wp.is_active = TRUE
                GROUP BY wp.id
                LIMIT 1
                """
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_worker_pool(row)

    def list_worker_pools(self, include_inactive: bool = False) -> list[WorkerPoolSummary]:
        """List all worker pools."""
        with self._get_cursor() as cursor:
            where_clause = "" if include_inactive else "WHERE wp.is_active = TRUE"
            cursor.execute(
                f"""
                SELECT wp.id, wp.name, wp.queue_name, wp.is_default, wp.is_active,
                       COUNT(w.id) as worker_count,
                       COUNT(w.id) FILTER (WHERE w.status IN ('running', 'idle', 'busy')) as active_worker_count,
                       COALESCE(
                           (SELECT COUNT(*) FROM dramatiq_queue dq
                            WHERE dq.queue_name = wp.queue_name AND dq.status = 'pending'),
                           0
                       ) as jobs_in_queue
                FROM worker_pools wp
                LEFT JOIN workers w ON w.pool_id = wp.id
                {where_clause}
                GROUP BY wp.id
                ORDER BY wp.is_default DESC, wp.name ASC
                """
            )
            return [
                WorkerPoolSummary(
                    id=row["id"],
                    name=row["name"],
                    queue_name=row["queue_name"],
                    is_default=row["is_default"],
                    is_active=row["is_active"],
                    worker_count=row["worker_count"],
                    active_worker_count=row["active_worker_count"],
                    jobs_in_queue=row["jobs_in_queue"],
                )
                for row in cursor.fetchall()
            ]

    def update_worker_pool(self, pool_id: UUID, update: WorkerPoolUpdate) -> Optional[WorkerPool]:
        """Update a worker pool."""
        with self._get_cursor() as cursor:
            # If setting as new default, unset existing default
            if update.is_default:
                cursor.execute(
                    "UPDATE worker_pools SET is_default = FALSE WHERE is_default = TRUE AND id != %s",
                    (str(pool_id),),
                )

            updates = []
            params = []

            if update.name is not None:
                updates.append("name = %s")
                params.append(update.name)
            if update.description is not None:
                updates.append("description = %s")
                params.append(update.description)
            if update.max_workers is not None:
                updates.append("max_workers = %s")
                params.append(update.max_workers)
            if update.max_concurrent_jobs is not None:
                updates.append("max_concurrent_jobs = %s")
                params.append(update.max_concurrent_jobs)
            if update.is_default is not None:
                updates.append("is_default = %s")
                params.append(update.is_default)
            if update.is_active is not None:
                updates.append("is_active = %s")
                params.append(update.is_active)

            if not updates:
                return self.get_worker_pool(pool_id)

            params.append(str(pool_id))
            cursor.execute(
                f"UPDATE worker_pools SET {', '.join(updates)} WHERE id = %s RETURNING id",
                params,
            )
            if not cursor.fetchone():
                return None

        return self.get_worker_pool(pool_id)

    def delete_worker_pool(self, pool_id: UUID) -> bool:
        """Delete a worker pool (and all its workers)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM worker_pools WHERE id = %s AND is_default = FALSE RETURNING id",
                (str(pool_id),),
            )
            return cursor.fetchone() is not None

    def _row_to_worker_pool(self, row: dict[str, Any]) -> WorkerPool:
        """Convert a database row to a WorkerPool model."""
        return WorkerPool(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            queue_name=row["queue_name"],
            max_workers=row["max_workers"],
            max_concurrent_jobs=row["max_concurrent_jobs"],
            is_default=row["is_default"],
            is_active=row["is_active"],
            worker_count=row.get("worker_count", 0),
            active_worker_count=row.get("active_worker_count", 0),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # =========================================================================
    # Worker Operations
    # =========================================================================

    def register_worker(self, registration: WorkerRegistration) -> Worker:
        """Register a new worker instance."""
        with self._get_cursor() as cursor:
            # Get pool by name
            cursor.execute(
                "SELECT id, name FROM worker_pools WHERE name = %s AND is_active = TRUE",
                (registration.pool_name,),
            )
            pool_row = cursor.fetchone()
            if not pool_row:
                raise ValueError(f"Worker pool not found or inactive: {registration.pool_name}")

            pool_id = pool_row["id"]
            pool_name = pool_row["name"]

            # Check if worker already exists (upsert)
            cursor.execute(
                """
                INSERT INTO workers (pool_id, worker_id, hostname, pid, status, metadata)
                VALUES (%s, %s, %s, %s, 'running', %s)
                ON CONFLICT (pool_id, worker_id) DO UPDATE SET
                    hostname = EXCLUDED.hostname,
                    pid = EXCLUDED.pid,
                    status = 'running',
                    metadata = EXCLUDED.metadata,
                    last_heartbeat = NOW(),
                    started_at = NOW(),
                    stopped_at = NULL
                RETURNING id, pool_id, worker_id, hostname, pid, status,
                          current_job_id, jobs_processed, jobs_failed,
                          last_heartbeat, started_at, stopped_at, metadata
                """,
                (
                    str(pool_id),
                    registration.worker_id,
                    registration.hostname,
                    registration.pid,
                    Json(registration.metadata),
                ),
            )
            row = cursor.fetchone()
            return self._row_to_worker(row, pool_name)

    def worker_heartbeat(self, worker_id: str, pool_name: str, heartbeat: WorkerHeartbeat) -> Optional[Worker]:
        """Update worker heartbeat and status."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE workers w
                SET status = %s,
                    current_job_id = %s,
                    jobs_processed = COALESCE(%s, w.jobs_processed),
                    jobs_failed = COALESCE(%s, w.jobs_failed),
                    last_heartbeat = NOW()
                FROM worker_pools wp
                WHERE w.pool_id = wp.id
                  AND wp.name = %s
                  AND w.worker_id = %s
                RETURNING w.id, w.pool_id, w.worker_id, w.hostname, w.pid, w.status,
                          w.current_job_id, w.jobs_processed, w.jobs_failed,
                          w.last_heartbeat, w.started_at, w.stopped_at, w.metadata,
                          wp.name as pool_name
                """,
                (
                    heartbeat.status.value,
                    str(heartbeat.current_job_id) if heartbeat.current_job_id else None,
                    heartbeat.jobs_processed,
                    heartbeat.jobs_failed,
                    pool_name,
                    worker_id,
                ),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_worker(row, row["pool_name"])

    def deregister_worker(self, worker_id: str, pool_name: str) -> bool:
        """Deregister a worker (mark as stopped)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE workers w
                SET status = 'stopped', stopped_at = NOW()
                FROM worker_pools wp
                WHERE w.pool_id = wp.id
                  AND wp.name = %s
                  AND w.worker_id = %s
                RETURNING w.id
                """,
                (pool_name, worker_id),
            )
            return cursor.fetchone() is not None

    def get_worker(self, worker_db_id: UUID) -> Optional[Worker]:
        """Get a worker by database ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT w.*, wp.name as pool_name
                FROM workers w
                JOIN worker_pools wp ON wp.id = w.pool_id
                WHERE w.id = %s
                """,
                (str(worker_db_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_worker(row, row["pool_name"])

    def list_workers(
        self,
        pool_id: Optional[UUID] = None,
        status: Optional[WorkerStatus] = None,
        include_stopped: bool = False,
    ) -> list[Worker]:
        """List workers with optional filters."""
        with self._get_cursor() as cursor:
            conditions = []
            params: list[Any] = []

            if pool_id:
                conditions.append("w.pool_id = %s")
                params.append(str(pool_id))

            if status:
                conditions.append("w.status = %s")
                params.append(status.value)
            elif not include_stopped:
                conditions.append("w.status != 'stopped'")

            where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

            cursor.execute(
                f"""
                SELECT w.*, wp.name as pool_name
                FROM workers w
                JOIN worker_pools wp ON wp.id = w.pool_id
                {where_clause}
                ORDER BY wp.name, w.started_at DESC
                """,
                params,
            )
            return [self._row_to_worker(row, row["pool_name"]) for row in cursor.fetchall()]

    def list_pool_workers(self, pool_id: UUID) -> list[Worker]:
        """List all workers in a specific pool."""
        return self.list_workers(pool_id=pool_id)

    def recover_stuck_executions(self, stuck_minutes: int = 60) -> int:
        """Mark old running executions as failed.

        Any execution still in 'running' state after stuck_minutes
        is considered stuck and marked as failed.

        Args:
            stuck_minutes: Minutes after which a running execution is stuck

        Returns:
            Number of executions recovered
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE job_executions
                SET status = 'failed',
                    completed_at = NOW(),
                    error_message = 'Recovered: execution stuck for over '
                                    || %s || ' minutes'
                WHERE status = 'running'
                  AND started_at < NOW() - INTERVAL '1 minute' * %s
                """,
                (stuck_minutes, stuck_minutes),
            )
            return cursor.rowcount

    def has_active_execution(self, job_id) -> bool:
        """Check if a job has any pending or running execution.

        Uses an efficient EXISTS query instead of fetching rows.

        Args:
            job_id: The job ID to check

        Returns:
            True if a pending or running execution exists
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT EXISTS(
                    SELECT 1 FROM job_executions
                    WHERE job_id = %s AND status IN ('pending', 'running')
                )
                """,
                (str(job_id),),
            )
            row = cursor.fetchone()
            return row["exists"] if row else False

    def cleanup_stale_workers(self, stale_minutes: int = 5) -> int:
        """Mark workers as unhealthy if they haven't sent a heartbeat recently."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE workers
                SET status = 'unhealthy'
                WHERE status IN ('running', 'idle', 'busy')
                  AND last_heartbeat < NOW() - INTERVAL '1 minute' * %s
                """,
                (stale_minutes,),
            )
            return cursor.rowcount

    def _row_to_worker(self, row: dict[str, Any], pool_name: str) -> Worker:
        """Convert a database row to a Worker model."""
        return Worker(
            id=row["id"],
            pool_id=row["pool_id"],
            pool_name=pool_name,
            worker_id=row["worker_id"],
            hostname=row["hostname"],
            pid=row["pid"],
            status=WorkerStatus(row["status"]),
            current_job_id=row["current_job_id"],
            jobs_processed=row["jobs_processed"],
            jobs_failed=row["jobs_failed"],
            last_heartbeat=row["last_heartbeat"],
            started_at=row["started_at"],
            stopped_at=row["stopped_at"],
            metadata=row["metadata"] or {},
        )
