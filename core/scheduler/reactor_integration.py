"""Integration between scheduler jobs and the reactor system.

This module provides functionality to:
1. Convert scheduled jobs to reactor workloads
2. Dispatch jobs to reactors instead of local execution
3. Track execution via workloads and callbacks
"""

import logging
import os
from typing import Any, Optional
from uuid import UUID

from config.settings import get_app_db_uri


def _get_default_callback_url() -> str:
    """Get the default callback URL based on PLATFORM_URL."""
    platform_url = os.getenv("PLATFORM_URL", "localhost")
    return f"http://{platform_url}:8000"
from core.dispatcher import DispatchError, NoReactorAvailableError, WorkloadDispatcher
from core.reactor_repository import ReactorRepository
from core.scheduler_repository import SchedulerRepository
from models.reactor import WorkloadCreate, WorkloadInput, WorkloadOutput, WorkloadPriority
from models.scheduler import ExecutionMode, ExecutionStatus, Job, JobType, TriggerType

logger = logging.getLogger(__name__)


def convert_job_to_workload(job: Job) -> WorkloadCreate:
    """Convert a scheduled job configuration to a workload specification.

    Args:
        job: The scheduled job to convert

    Returns:
        WorkloadCreate specification for reactor dispatch
    """
    config = job.config or {}

    # Determine input based on job type
    if job.job_type == JobType.QUERY:
        # Query jobs need SQL
        input_spec = WorkloadInput(
            type="query",
            source=config.get("sql"),
            data=None,
        )
        operations = []  # Query jobs execute SQL directly
        output_spec = WorkloadOutput(
            type="table" if config.get("target_table") else "return",
            target=config.get("target_table"),
            mode=config.get("write_mode", "overwrite"),
        )

    elif job.job_type == JobType.PIPELINE:
        # Pipeline jobs have source table and operations
        input_spec = WorkloadInput(
            type="table",
            source=config.get("source_table"),
            columns=config.get("columns"),
            filters=config.get("filters"),
            limit=config.get("limit"),
        )
        operations = config.get("operations", [])
        output_spec = WorkloadOutput(
            type="table" if config.get("target_table") else "return",
            target=config.get("target_table"),
            mode=config.get("write_mode", "overwrite"),
        )

    elif job.job_type == JobType.INGESTION:
        from core.ingestion_secrets import resolve_headers

        # Ingestion jobs fetch from external sources
        source_type = config.get("source_type", "api")
        if source_type == "api":
            input_spec = WorkloadInput(
                type="api",
                source=config.get("source_url"),
                data={"headers": resolve_headers(config), "json_path": config.get("json_path")},
            )
        else:
            input_spec = WorkloadInput(
                type="file",
                source=config.get("source_path"),
            )
        operations = []
        output_spec = WorkloadOutput(
            type="table",
            target=config.get("target_table"),
            mode=config.get("write_mode", "overwrite"),
        )

    elif job.job_type == JobType.SCRIPT:
        # Script jobs execute code
        input_spec = WorkloadInput(
            type="script",
            source=config.get("language", "sql"),
            data={"code": config.get("code"), "parameters": config.get("parameters", {})},
        )
        operations = []
        output_spec = WorkloadOutput(type="return")

    else:
        raise ValueError(f"Unsupported job type for reactor: {job.job_type}")

    return WorkloadCreate(
        job_type=job.job_type.value,
        priority=WorkloadPriority.NORMAL,
        input=input_spec,
        operations=operations,
        output=output_spec,
        timeout_seconds=job.timeout_seconds,
        max_retries=job.retry_count,
    )


async def dispatch_job_to_reactor(
    job: Job,
    execution_id: UUID,
    callback_base_url: Optional[str] = None,
) -> dict[str, Any]:
    """Dispatch a job to a remote reactor for execution.

    Args:
        job: The job to execute
        execution_id: The execution ID for tracking
        callback_base_url: Base URL for reactor callbacks. Defaults to PLATFORM_URL:8000.

    Returns:
        Dict with workload_id and dispatch status

    Raises:
        NoReactorAvailableError: If no reactor is available
        DispatchError: If dispatch fails
    """
    logger.info(f"Dispatching job {job.id} ({job.name}) to reactor")

    # Get repositories
    connection_string = get_app_db_uri()
    if not connection_string:
        raise RuntimeError("Database connection string not configured")

    reactor_repo = ReactorRepository(connection_string)
    dispatcher = WorkloadDispatcher(
        repository=reactor_repo,
        callback_base_url=callback_base_url or _get_default_callback_url(),
    )

    try:
        # Convert job to workload
        workload_spec = convert_job_to_workload(job)

        # Create workload in database
        workload = reactor_repo.create_workload(workload_spec, execution_id)

        # Dispatch to reactor
        workload = await dispatcher.dispatch(workload)

        logger.info(
            f"Job {job.id} dispatched as workload {workload.workload_id} "
            f"to reactor {workload.reactor_id}"
        )

        return {
            "success": True,
            "workload_id": workload.workload_id,
            "reactor_id": str(workload.reactor_id),
            "status": workload.status.value,
        }

    except NoReactorAvailableError as e:
        logger.error(f"No reactor available for job {job.id}: {e}")
        raise
    except DispatchError as e:
        logger.error(f"Failed to dispatch job {job.id}: {e}")
        raise
    finally:
        await dispatcher.close()


def should_use_reactor(job: Job) -> bool:
    """Determine if a job should be dispatched to a reactor.

    Args:
        job: The job to check

    Returns:
        True if the job should use reactor execution
    """
    return job.execution_mode == ExecutionMode.REACTOR


class ReactorJobExecutor:
    """Executor that routes jobs to reactors based on execution mode."""

    def __init__(self, callback_base_url: Optional[str] = None):
        self.callback_base_url = callback_base_url or _get_default_callback_url()
        self._scheduler_repo: Optional[SchedulerRepository] = None
        self._reactor_repo: Optional[ReactorRepository] = None

    def _get_scheduler_repo(self) -> SchedulerRepository:
        if self._scheduler_repo is None:
            connection_string = get_app_db_uri()
            if not connection_string:
                raise RuntimeError("Database connection string not configured")
            self._scheduler_repo = SchedulerRepository(connection_string)
        return self._scheduler_repo

    def _get_reactor_repo(self) -> ReactorRepository:
        if self._reactor_repo is None:
            connection_string = get_app_db_uri()
            if not connection_string:
                raise RuntimeError("Database connection string not configured")
            self._reactor_repo = ReactorRepository(connection_string)
        return self._reactor_repo

    async def execute_job(
        self,
        job: Job,
        trigger_type: TriggerType = TriggerType.SCHEDULED,
        triggered_by: Optional[UUID] = None,
    ) -> dict[str, Any]:
        """Execute a job, routing to reactor or local based on execution mode.

        Args:
            job: The job to execute
            trigger_type: How the execution was triggered
            triggered_by: User ID if manually triggered

        Returns:
            Execution result dictionary
        """
        scheduler_repo = self._get_scheduler_repo()

        # Create execution record
        execution = scheduler_repo.create_execution(
            job_id=job.id,
            trigger_type=trigger_type,
            triggered_by=triggered_by,
        )

        try:
            if should_use_reactor(job):
                # Dispatch to reactor
                result = await dispatch_job_to_reactor(
                    job,
                    execution.id,
                    self.callback_base_url,
                )

                # Update execution with workload info
                scheduler_repo.update_execution_status(
                    execution.id,
                    ExecutionStatus.RUNNING,
                    output={"workload_id": result["workload_id"]},
                )

                return {
                    "job_id": str(job.id),
                    "execution_id": str(execution.id),
                    "mode": "reactor",
                    "workload_id": result["workload_id"],
                    "reactor_id": result["reactor_id"],
                    "status": "dispatched",
                }

            else:
                # Execute locally
                from core.scheduler.executors import execute_job_by_type

                scheduler_repo.update_execution_status(execution.id, ExecutionStatus.RUNNING)

                result = execute_job_by_type(job)

                # Update execution status based on result
                if result.success:
                    scheduler_repo.complete_execution(
                        execution.id,
                        ExecutionStatus.SUCCESS,
                        result.output,
                        duration_ms=result.duration_ms,
                    )
                else:
                    scheduler_repo.complete_execution(
                        execution.id,
                        ExecutionStatus.FAILED,
                        result.output,
                        error_message=result.error,
                        duration_ms=result.duration_ms,
                    )

                return {
                    "job_id": str(job.id),
                    "execution_id": str(execution.id),
                    "mode": "local",
                    "success": result.success,
                    "output": result.output,
                    "error": result.error,
                    "duration_ms": result.duration_ms,
                }

        except Exception as e:
            # Mark execution as failed
            scheduler_repo.complete_execution(
                execution.id,
                ExecutionStatus.FAILED,
                {},
                error_message=str(e),
            )
            raise
