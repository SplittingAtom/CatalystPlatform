"""Repository for Reactor module database operations."""

import logging
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID, uuid4

import psycopg2
import psycopg2.extras

from models.reactor import (
    Reactor,
    ReactorHeartbeat,
    ReactorListFilters,
    ReactorListResponse,
    ReactorRegister,
    ReactorRegistrationResponse,
    ReactorStatus,
    ReactorSummary,
    ReactorUpdate,
    Workload,
    WorkloadCompleteCallback,
    WorkloadCreate,
    WorkloadListFilters,
    WorkloadListResponse,
    WorkloadProgressCallback,
    WorkloadStatus,
    WorkloadSummary,
)

logger = logging.getLogger(__name__)

# Register UUID adapter for psycopg2
psycopg2.extras.register_uuid()


class ReactorRepository:
    """Repository for reactor and workload database operations."""

    def __init__(self, connection_string: str):
        """Initialize with database connection string."""
        self._connection_string = connection_string

    @contextmanager
    def _get_cursor(self):
        """Get a database cursor with automatic connection management."""
        conn = psycopg2.connect(self._connection_string)
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cursor:
                yield cursor
            conn.commit()
        except Exception as e:
            conn.rollback()
            logger.error(f"Database error: {e}")
            raise
        finally:
            conn.close()

    # =========================================================================
    # Reactor CRUD
    # =========================================================================

    def register_reactor(self, registration: ReactorRegister) -> ReactorRegistrationResponse:
        """Register a new reactor or update existing registration."""
        with self._get_cursor() as cursor:
            # Generate API token for the reactor
            api_token = f"reactor_{secrets.token_urlsafe(32)}"

            cursor.execute(
                """
                INSERT INTO reactors (
                    reactor_id, name, endpoint, capabilities, version,
                    api_token, status, last_heartbeat_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, 'active', NOW())
                ON CONFLICT (reactor_id) DO UPDATE SET
                    name = EXCLUDED.name,
                    endpoint = EXCLUDED.endpoint,
                    capabilities = EXCLUDED.capabilities,
                    version = EXCLUDED.version,
                    api_token = EXCLUDED.api_token,
                    status = 'active',
                    last_heartbeat_at = NOW(),
                    updated_at = NOW()
                RETURNING reactor_id, api_token
                """,
                (
                    registration.reactor_id,
                    registration.name,
                    registration.endpoint,
                    psycopg2.extras.Json(registration.capabilities.model_dump()),
                    registration.version,
                    api_token,
                ),
            )
            row = cursor.fetchone()
            logger.info(f"Registered reactor: {registration.reactor_id}")

            return ReactorRegistrationResponse(
                registered=True,
                reactor_id=row["reactor_id"],
                heartbeat_interval_seconds=30,
                api_token=row["api_token"],
            )

    def get_reactor(self, reactor_id: str) -> Optional[Reactor]:
        """Get a reactor by its reactor_id."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT * FROM reactors WHERE reactor_id = %s
                """,
                (reactor_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return Reactor(**row)

    def get_reactor_by_uuid(self, uuid: UUID) -> Optional[Reactor]:
        """Get a reactor by its UUID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT * FROM reactors WHERE id = %s
                """,
                (uuid,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return Reactor(**row)

    def list_reactors(self, filters: Optional[ReactorListFilters] = None) -> ReactorListResponse:
        """List all reactors with optional filtering."""
        with self._get_cursor() as cursor:
            conditions = []
            params = []

            if filters:
                if filters.status:
                    conditions.append("status = %s")
                    params.append(filters.status.value)
                if filters.has_capacity:
                    conditions.append(
                        "current_jobs < (capabilities->>'max_concurrent_jobs')::int"
                    )

            where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

            cursor.execute(
                f"""
                SELECT id, reactor_id, name, endpoint, status, current_jobs,
                       jobs_completed, jobs_failed, last_heartbeat_at
                FROM reactors
                {where_clause}
                ORDER BY name
                """,
                params,
            )
            rows = cursor.fetchall()
            reactors = [ReactorSummary(**row) for row in rows]

            # Calculate aggregates
            cursor.execute(
                """
                SELECT
                    COUNT(*) as total,
                    COUNT(*) FILTER (WHERE status = 'active') as active_count,
                    COALESCE(SUM((capabilities->>'max_concurrent_jobs')::int), 0) as total_capacity,
                    COALESCE(SUM(current_jobs), 0) as current_load
                FROM reactors
                """
            )
            stats = cursor.fetchone()

            return ReactorListResponse(
                reactors=reactors,
                total=stats["total"],
                active_count=stats["active_count"],
                total_capacity=stats["total_capacity"],
                current_load=stats["current_load"],
            )

    def update_reactor(self, reactor_id: str, update: ReactorUpdate) -> Optional[Reactor]:
        """Update a reactor's configuration."""
        with self._get_cursor() as cursor:
            updates = []
            params = []

            if update.name is not None:
                updates.append("name = %s")
                params.append(update.name)
            if update.endpoint is not None:
                updates.append("endpoint = %s")
                params.append(update.endpoint)
            if update.capabilities is not None:
                updates.append("capabilities = %s")
                params.append(psycopg2.extras.Json(update.capabilities.model_dump()))
            if update.status is not None:
                updates.append("status = %s")
                params.append(update.status.value)

            if not updates:
                return self.get_reactor(reactor_id)

            params.append(reactor_id)
            cursor.execute(
                f"""
                UPDATE reactors
                SET {', '.join(updates)}, updated_at = NOW()
                WHERE reactor_id = %s
                RETURNING *
                """,
                params,
            )
            row = cursor.fetchone()
            if not row:
                return None
            return Reactor(**row)

    def reactor_heartbeat(self, reactor_id: str, heartbeat: ReactorHeartbeat) -> bool:
        """Process a reactor heartbeat update."""
        with self._get_cursor() as cursor:
            updates = ["last_heartbeat_at = NOW()"]
            params = []

            if heartbeat.status:
                updates.append("status = %s")
                params.append(heartbeat.status.value)
            if heartbeat.current_jobs is not None:
                updates.append("current_jobs = %s")
                params.append(heartbeat.current_jobs)
            if heartbeat.memory_used_mb is not None:
                updates.append("memory_used_mb = %s")
                params.append(heartbeat.memory_used_mb)
            if heartbeat.cpu_percent is not None:
                updates.append("cpu_percent = %s")
                params.append(float(heartbeat.cpu_percent))
            if heartbeat.jobs_completed is not None:
                updates.append("jobs_completed = %s")
                params.append(heartbeat.jobs_completed)
            if heartbeat.jobs_failed is not None:
                updates.append("jobs_failed = %s")
                params.append(heartbeat.jobs_failed)

            # Reset consecutive failures on successful heartbeat
            updates.append("consecutive_failures = 0")

            params.append(reactor_id)
            cursor.execute(
                f"""
                UPDATE reactors
                SET {', '.join(updates)}
                WHERE reactor_id = %s
                RETURNING id
                """,
                params,
            )
            return cursor.fetchone() is not None

    def deregister_reactor(self, reactor_id: str) -> bool:
        """Mark a reactor as offline."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE reactors
                SET status = 'offline', updated_at = NOW()
                WHERE reactor_id = %s
                RETURNING id
                """,
                (reactor_id,),
            )
            return cursor.fetchone() is not None

    def delete_reactor(self, reactor_id: str) -> bool:
        """Permanently delete a reactor."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM reactors WHERE reactor_id = %s RETURNING id
                """,
                (reactor_id,),
            )
            return cursor.fetchone() is not None

    def get_healthy_reactors(self) -> list[Reactor]:
        """Get all healthy reactors with available capacity."""
        with self._get_cursor() as cursor:
            # Consider reactor unhealthy if no heartbeat in 90 seconds
            cutoff = datetime.now(timezone.utc) - timedelta(seconds=90)
            cursor.execute(
                """
                SELECT * FROM reactors
                WHERE status = 'active'
                  AND last_heartbeat_at > %s
                  AND current_jobs < (capabilities->>'max_concurrent_jobs')::int
                ORDER BY current_jobs ASC
                """,
                (cutoff,),
            )
            return [Reactor(**row) for row in cursor.fetchall()]

    def mark_unhealthy_reactors(self, heartbeat_timeout_seconds: int = 90) -> int:
        """Mark reactors without recent heartbeat as unhealthy."""
        with self._get_cursor() as cursor:
            cutoff = datetime.now(timezone.utc) - timedelta(seconds=heartbeat_timeout_seconds)
            cursor.execute(
                """
                UPDATE reactors
                SET status = 'unhealthy',
                    consecutive_failures = consecutive_failures + 1,
                    updated_at = NOW()
                WHERE status = 'active'
                  AND last_heartbeat_at < %s
                RETURNING reactor_id
                """,
                (cutoff,),
            )
            count = cursor.rowcount
            if count > 0:
                logger.warning(f"Marked {count} reactors as unhealthy")
            return count

    # =========================================================================
    # Workload CRUD
    # =========================================================================

    def create_workload(
        self,
        workload: WorkloadCreate,
        execution_id: Optional[UUID] = None,
    ) -> Workload:
        """Create a new workload."""
        workload_id = f"wl-{uuid4().hex[:12]}"

        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO workloads (
                    workload_id, execution_id, job_type, priority,
                    input, operations, output, max_retries, status
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'pending')
                RETURNING *
                """,
                (
                    workload_id,
                    execution_id,
                    workload.job_type,
                    workload.priority.value,
                    psycopg2.extras.Json(workload.input.model_dump()),
                    psycopg2.extras.Json(workload.operations),
                    psycopg2.extras.Json(workload.output.model_dump()),
                    workload.max_retries,
                ),
            )
            row = cursor.fetchone()
            logger.info(f"Created workload: {workload_id}")
            return Workload(**row)

    def get_workload(self, workload_id: str) -> Optional[Workload]:
        """Get a workload by its workload_id."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT w.*, r.name as reactor_name
                FROM workloads w
                LEFT JOIN reactors r ON w.reactor_id = r.id
                WHERE w.workload_id = %s
                """,
                (workload_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return Workload(**row)

    def get_workload_by_uuid(self, uuid: UUID) -> Optional[Workload]:
        """Get a workload by its UUID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT w.*, r.name as reactor_name
                FROM workloads w
                LEFT JOIN reactors r ON w.reactor_id = r.id
                WHERE w.id = %s
                """,
                (uuid,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return Workload(**row)

    def list_workloads(self, filters: Optional[WorkloadListFilters] = None) -> WorkloadListResponse:
        """List workloads with optional filtering."""
        filters = filters or WorkloadListFilters()

        with self._get_cursor() as cursor:
            conditions = []
            params = []

            if filters.status:
                conditions.append("w.status = %s")
                params.append(filters.status.value)
            if filters.reactor_id:
                conditions.append("w.reactor_id = %s")
                params.append(filters.reactor_id)
            if filters.job_type:
                conditions.append("w.job_type = %s")
                params.append(filters.job_type)

            where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

            # Count total
            cursor.execute(
                f"""
                SELECT COUNT(*) FROM workloads w {where_clause}
                """,
                params,
            )
            total = cursor.fetchone()["count"]

            # Fetch page
            offset = (filters.page - 1) * filters.limit
            params.extend([filters.limit, offset])

            cursor.execute(
                f"""
                SELECT w.id, w.workload_id, w.reactor_id, r.name as reactor_name,
                       w.status, w.job_type, w.priority, w.progress_percent,
                       w.created_at, w.duration_ms
                FROM workloads w
                LEFT JOIN reactors r ON w.reactor_id = r.id
                {where_clause}
                ORDER BY w.created_at DESC
                LIMIT %s OFFSET %s
                """,
                params,
            )
            workloads = [WorkloadSummary(**row) for row in cursor.fetchall()]

            return WorkloadListResponse(
                workloads=workloads,
                total=total,
                page=filters.page,
                limit=filters.limit,
                has_more=offset + len(workloads) < total,
            )

    def dispatch_workload(
        self, workload_id: str, reactor_id: UUID, timeout_seconds: int = 3600
    ) -> Optional[Workload]:
        """Mark a workload as dispatched to a reactor."""
        timeout_at = datetime.now(timezone.utc) + timedelta(seconds=timeout_seconds)

        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE workloads
                SET status = 'dispatched',
                    reactor_id = %s,
                    dispatched_at = NOW(),
                    timeout_at = %s
                WHERE workload_id = %s AND status = 'pending'
                RETURNING *
                """,
                (reactor_id, timeout_at, workload_id),
            )
            row = cursor.fetchone()
            if not row:
                return None

            # Increment reactor's current_jobs
            cursor.execute(
                """
                UPDATE reactors
                SET current_jobs = current_jobs + 1
                WHERE id = %s
                """,
                (reactor_id,),
            )

            return Workload(**row)

    def update_workload_progress(self, callback: WorkloadProgressCallback) -> bool:
        """Update workload progress from reactor callback."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE workloads
                SET status = %s,
                    started_at = COALESCE(started_at, NOW()),
                    progress_percent = %s,
                    rows_processed = %s,
                    current_operation = %s
                WHERE workload_id = %s
                RETURNING id
                """,
                (
                    callback.status.value,
                    callback.progress_percent,
                    callback.rows_processed,
                    callback.current_operation,
                    callback.workload_id,
                ),
            )
            return cursor.fetchone() is not None

    def complete_workload(self, callback: WorkloadCompleteCallback) -> Optional[Workload]:
        """Mark a workload as complete (success or failure)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE workloads
                SET status = %s,
                    started_at = COALESCE(started_at, %s),
                    completed_at = %s,
                    duration_ms = %s,
                    result = %s,
                    error = %s,
                    metrics = %s,
                    progress_percent = CASE WHEN %s = 'success' THEN 100 ELSE progress_percent END
                WHERE workload_id = %s
                RETURNING reactor_id, *
                """,
                (
                    callback.status.value,
                    callback.started_at,
                    callback.completed_at or datetime.now(timezone.utc),
                    callback.duration_ms,
                    psycopg2.extras.Json(callback.result.model_dump() if callback.result else None),
                    psycopg2.extras.Json(callback.error.model_dump() if callback.error else None),
                    psycopg2.extras.Json(callback.metrics.model_dump() if callback.metrics else None),
                    callback.status.value,
                    callback.workload_id,
                ),
            )
            row = cursor.fetchone()
            if not row:
                return None

            # Decrement reactor's current_jobs and update stats
            reactor_id = row["reactor_id"]
            if reactor_id:
                if callback.status == WorkloadStatus.SUCCESS:
                    cursor.execute(
                        """
                        UPDATE reactors
                        SET current_jobs = GREATEST(0, current_jobs - 1),
                            jobs_completed = jobs_completed + 1,
                            consecutive_failures = 0
                        WHERE id = %s
                        """,
                        (reactor_id,),
                    )
                else:
                    cursor.execute(
                        """
                        UPDATE reactors
                        SET current_jobs = GREATEST(0, current_jobs - 1),
                            jobs_failed = jobs_failed + 1,
                            consecutive_failures = consecutive_failures + 1
                        WHERE id = %s
                        """,
                        (reactor_id,),
                    )

            return Workload(**row)

    def cancel_workload(self, workload_id: str) -> bool:
        """Cancel a pending or dispatched workload."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE workloads
                SET status = 'cancelled',
                    completed_at = NOW()
                WHERE workload_id = %s
                  AND status IN ('pending', 'dispatched')
                RETURNING reactor_id
                """,
                (workload_id,),
            )
            row = cursor.fetchone()
            if not row:
                return False

            # Decrement reactor's current_jobs if was dispatched
            if row["reactor_id"]:
                cursor.execute(
                    """
                    UPDATE reactors
                    SET current_jobs = GREATEST(0, current_jobs - 1)
                    WHERE id = %s
                    """,
                    (row["reactor_id"],),
                )

            return True

    def get_pending_workloads(self, limit: int = 10) -> list[Workload]:
        """Get pending workloads for dispatch."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT * FROM workloads
                WHERE status = 'pending'
                ORDER BY
                    CASE priority
                        WHEN 'critical' THEN 0
                        WHEN 'high' THEN 1
                        WHEN 'normal' THEN 2
                        WHEN 'low' THEN 3
                    END,
                    created_at ASC
                LIMIT %s
                """,
                (limit,),
            )
            return [Workload(**row) for row in cursor.fetchall()]

    def get_timed_out_workloads(self) -> list[Workload]:
        """Get workloads that have exceeded their timeout."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT w.*, r.name as reactor_name
                FROM workloads w
                LEFT JOIN reactors r ON w.reactor_id = r.id
                WHERE w.status IN ('dispatched', 'running')
                  AND w.timeout_at < NOW()
                """
            )
            return [Workload(**row) for row in cursor.fetchall()]

    def timeout_workload(self, workload_id: str) -> bool:
        """Mark a workload as timed out."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE workloads
                SET status = 'timeout',
                    completed_at = NOW(),
                    error = '{"code": "TIMEOUT", "message": "Workload exceeded timeout"}'::jsonb
                WHERE workload_id = %s
                  AND status IN ('dispatched', 'running')
                RETURNING reactor_id
                """,
                (workload_id,),
            )
            row = cursor.fetchone()
            if not row:
                return False

            # Update reactor stats
            if row["reactor_id"]:
                cursor.execute(
                    """
                    UPDATE reactors
                    SET current_jobs = GREATEST(0, current_jobs - 1),
                        jobs_failed = jobs_failed + 1,
                        consecutive_failures = consecutive_failures + 1
                    WHERE id = %s
                    """,
                    (row["reactor_id"],),
                )

            return True

    def retry_workload(self, workload_id: str) -> Optional[Workload]:
        """Reset a failed workload for retry."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE workloads
                SET status = 'pending',
                    reactor_id = NULL,
                    dispatched_at = NULL,
                    started_at = NULL,
                    completed_at = NULL,
                    timeout_at = NULL,
                    result = NULL,
                    error = NULL,
                    progress_percent = 0,
                    rows_processed = 0,
                    current_operation = NULL,
                    retry_count = retry_count + 1
                WHERE workload_id = %s
                  AND status IN ('failed', 'timeout')
                  AND retry_count < max_retries
                RETURNING *
                """,
                (workload_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return Workload(**row)

    # =========================================================================
    # Statistics
    # =========================================================================

    def get_reactor_stats(self) -> dict[str, Any]:
        """Get aggregate statistics for reactors and workloads."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE status = 'active') as active_reactors,
                    COUNT(*) FILTER (WHERE status = 'unhealthy') as unhealthy_reactors,
                    COUNT(*) FILTER (WHERE status = 'offline') as offline_reactors,
                    COALESCE(SUM(CASE WHEN status = 'active' THEN (capabilities->>'max_concurrent_jobs')::int ELSE 0 END), 0) as total_capacity,
                    COALESCE(SUM(CASE WHEN status = 'active' THEN current_jobs ELSE 0 END), 0) as current_load
                FROM reactors
                """
            )
            reactor_stats = cursor.fetchone()

            cursor.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE status = 'pending') as pending_workloads,
                    COUNT(*) FILTER (WHERE status = 'dispatched') as dispatched_workloads,
                    COUNT(*) FILTER (WHERE status = 'running') as running_workloads,
                    COUNT(*) FILTER (WHERE status = 'success' AND completed_at > NOW() - INTERVAL '1 hour') as success_last_hour,
                    COUNT(*) FILTER (WHERE status = 'failed' AND completed_at > NOW() - INTERVAL '1 hour') as failed_last_hour
                FROM workloads
                """
            )
            workload_stats = cursor.fetchone()

            return {
                **dict(reactor_stats),
                **dict(workload_stats),
            }
