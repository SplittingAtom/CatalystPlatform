"""Job execution tasks for the scheduler.

This module provides the main entry point for executing scheduled jobs.
It integrates the broker for message queuing and the executors for
job type-specific execution. Jobs can be executed locally or dispatched
to remote reactors based on their execution_mode setting.
"""

import asyncio
import logging
import os
from typing import Optional
from uuid import UUID

from config.settings import get_app_db_uri


def _get_default_callback_url() -> str:
    """Get the default callback URL based on PLATFORM_URL."""
    platform_url = os.getenv("PLATFORM_URL", "localhost")
    return f"http://{platform_url}:8000"
from core import event_types
from core.event_publishers import publish_scheduler_event
from core.scheduler.broker import get_broker
from core.scheduler.executors import execute_job_by_type
from core.scheduler_repository import SchedulerRepository
from models.scheduler import ExecutionMode, ExecutionStatus, JobType, TriggerType

logger = logging.getLogger(__name__)


def execute_job(
    job_id: str,
    execution_id: Optional[str] = None,
    trigger_type: str = "scheduled",
    callback_base_url: Optional[str] = None,
) -> dict:
    """Execute a scheduled job.

    This is the main entry point for job execution. It:
    1. Retrieves the job from the database
    2. Creates or updates an execution record
    3. Routes to reactor or local execution based on execution_mode
    4. Records the result in the execution history

    Args:
        job_id: UUID of the job to execute
        execution_id: Optional UUID of existing execution record
        trigger_type: How the job was triggered (scheduled, manual, etc.)
        callback_base_url: Base URL for reactor callbacks. Defaults to PLATFORM_URL:8000.

    Returns:
        Dict with execution result
    """
    callback_base_url = callback_base_url or _get_default_callback_url()
    connection_string = get_app_db_uri()
    if not connection_string:
        raise RuntimeError("Database connection string not configured")

    repo = SchedulerRepository(connection_string)

    # Get the job
    job = repo.get_job(UUID(job_id))
    if not job:
        logger.error(f"Job not found: {job_id}")
        return {"success": False, "error": f"Job not found: {job_id}"}

    logger.info(f"Starting execution of job {job.name} ({job_id})")

    # Create or get execution record
    if execution_id:
        execution = repo.get_execution(UUID(execution_id))
        if not execution:
            logger.error(f"Execution not found: {execution_id}")
            return {"success": False, "error": f"Execution not found: {execution_id}"}
    else:
        # Create new execution record
        trigger = TriggerType(trigger_type) if trigger_type else TriggerType.SCHEDULED
        execution = repo.create_execution(job.id, trigger)

    # Check execution mode - dispatch to reactor or execute locally
    if job.execution_mode == ExecutionMode.REACTOR:
        return _execute_on_reactor(job, execution, repo, callback_base_url)
    else:
        return _execute_locally(job, execution, repo)


def _execute_locally(job, execution, repo) -> dict:
    """Execute a job locally under the per-job single-runner guard (D8).

    A session-scoped pg_try_advisory_lock is held for the run's duration:
    if another live execution of this job holds it (the broker's
    stuck-message recovery can requeue a job whose thread is still
    running), this run SKIPS instead of racing its state/writes.
    """
    from config.settings import get_app_db_uri
    from core.scheduler.incremental import try_job_lock

    with try_job_lock(get_app_db_uri(), job.id) as acquired:
        if not acquired:
            logger.warning(
                f"Job {job.name} skipped: another execution holds the "
                "single-runner lock (job.skipped_concurrent)"
            )
            output = {
                "skipped": True,
                "reason": "concurrent execution of this job is still running",
            }
            repo.complete_execution(
                execution.id, ExecutionStatus.SUCCESS, output=output
            )
            publish_scheduler_event(
                event_types.JOB_SKIPPED_CONCURRENT,
                job_id=str(job.id),
                job_name=job.name,
                execution_id=str(execution.id),
            )
            return {
                "success": True,
                "job_id": str(job.id),
                "execution_id": str(execution.id),
                "mode": "local",
                "output": output,
            }
        return _execute_locally_inner(job, execution, repo)


def _execute_locally_inner(job, execution, repo) -> dict:
    """Execute a job locally using the standard executors.

    Enforces the job's timeout_seconds via a thread pool. If the job
    exceeds its timeout, the execution is recorded as status=timeout.
    """
    import time
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError

    # Mark as running
    execution = repo.start_execution(execution.id)
    publish_scheduler_event(
        event_types.JOB_STARTED,
        job_id=str(job.id),
        job_name=job.name,
        execution_id=str(execution.id),
    )

    timeout = getattr(job, "timeout_seconds", None) or 3600
    start_time = time.monotonic()
    final_status = "failed"

    pool = None
    try:
        # Execute the job with timeout enforcement
        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(execute_job_by_type, job)
        try:
            result = future.result(timeout=timeout)
        except FuturesTimeoutError:
            final_status = "timeout"
            future.cancel()
            pool.shutdown(wait=False, cancel_futures=True)
            pool = None  # Prevent double-shutdown in finally
            logger.warning(
                f"Job {job.name} timed out after {timeout}s"
            )
            repo.complete_execution(
                execution.id,
                ExecutionStatus.TIMEOUT,
                error_message=f"Job timed out after {timeout} seconds",
            )
            publish_scheduler_event(
                event_types.JOB_TIMED_OUT,
                job_id=str(job.id),
                job_name=job.name,
                execution_id=str(execution.id),
                error=f"Job timed out after {timeout} seconds",
            )
            return {
                "success": False,
                "job_id": str(job.id),
                "execution_id": str(execution.id),
                "mode": "local",
                "error": f"Timeout after {timeout}s",
            }

        # Update execution status
        if result.success:
            final_status = "success"
            execution = repo.complete_execution(
                execution.id,
                ExecutionStatus.SUCCESS,
                output=result.output,
            )
            logger.info(f"Job {job.name} completed successfully")
            publish_scheduler_event(
                event_types.JOB_COMPLETED,
                job_id=str(job.id),
                job_name=job.name,
                execution_id=str(execution.id),
                duration_ms=result.duration_ms,
            )
        else:
            final_status = "failed"
            execution = repo.complete_execution(
                execution.id,
                ExecutionStatus.FAILED,
                output=result.output,
                error_message=result.error,
            )
            logger.warning(f"Job {job.name} failed: {result.error}")
            publish_scheduler_event(
                event_types.JOB_FAILED,
                job_id=str(job.id),
                job_name=job.name,
                execution_id=str(execution.id),
                duration_ms=result.duration_ms,
                error=result.error,
            )

        return {
            "success": result.success,
            "job_id": str(job.id),
            "execution_id": str(execution.id),
            "mode": "local",
            "output": result.output,
            "error": result.error,
            "duration_ms": result.duration_ms,
        }

    except Exception as e:
        final_status = "failed"
        # Handle unexpected errors
        logger.exception(f"Unexpected error executing job {job.name}")
        repo.complete_execution(
            execution.id,
            ExecutionStatus.FAILED,
            error_message=str(e),
        )
        publish_scheduler_event(
            event_types.JOB_FAILED,
            job_id=str(job.id),
            job_name=job.name,
            execution_id=str(execution.id),
            error=str(e),
        )
        return {
            "success": False,
            "job_id": str(job.id),
            "execution_id": str(execution.id),
            "mode": "local",
            "error": str(e),
        }
    finally:
        if pool is not None:
            pool.shutdown(wait=False)
        duration = time.monotonic() - start_time
        try:
            from core.scheduler.metrics import (
                SCHEDULER_JOB_DURATION,
                SCHEDULER_JOBS_COMPLETED,
            )
            SCHEDULER_JOB_DURATION.observe(duration)
            SCHEDULER_JOBS_COMPLETED.labels(status=final_status).inc()
        except Exception:
            pass


def _reactor_mode_refusal(job) -> Optional[str]:
    """Why ``job`` may not be dispatched to a reactor, or None (CAT-281).

    Reactor mode skips the local executors, so their guards are re-applied
    here: python scripts need a super-admin owner (CAT-279), and while data
    policies are on, jobs that read lake tables are refused because the
    owner's masks and row filters cannot be handed to a remote reactor.
    """
    from core.data_policies.principal import _policies_enabled
    from core.scheduler.executors import _owner_is_super_admin

    config = job.config or {}
    language = str(config.get("language", "sql")).strip().lower()
    is_script = job.job_type == JobType.SCRIPT

    if is_script and language == "python":
        if job.owner_id is None or not _owner_is_super_admin(job.owner_id):
            return "Python script jobs can only be run when owned by a super admin"

    reads_lake = job.job_type == JobType.QUERY or (is_script and language != "python")
    if reads_lake and _policies_enabled():
        return (
            "Query and SQL script jobs cannot run in reactor mode while data "
            "policies are enabled; switch the job to local execution"
        )
    return None


def _execute_on_reactor(job, execution, repo, callback_base_url: str) -> dict:
    """Dispatch a job to a remote reactor for execution."""
    from core.scheduler.reactor_integration import dispatch_job_to_reactor

    refusal = _reactor_mode_refusal(job)
    if refusal:
        logger.warning(f"Job {job.name} refused in reactor mode: {refusal}")
        repo.complete_execution(
            execution.id, ExecutionStatus.FAILED, error_message=refusal
        )
        return {
            "success": False,
            "job_id": str(job.id),
            "execution_id": str(execution.id),
            "mode": "reactor",
            "error": refusal,
        }

    logger.info(f"Dispatching job {job.name} to reactor")

    try:
        # Use asyncio to run the async dispatch function
        result = asyncio.run(
            dispatch_job_to_reactor(job, execution.id, callback_base_url)
        )

        logger.info(
            f"Job {job.name} dispatched to reactor as workload {result['workload_id']}"
        )

        return {
            "success": True,
            "job_id": str(job.id),
            "execution_id": str(execution.id),
            "mode": "reactor",
            "workload_id": result["workload_id"],
            "reactor_id": result["reactor_id"],
            "status": "dispatched",
        }

    except Exception as e:
        logger.error(f"Failed to dispatch job {job.name} to reactor: {e}")
        repo.complete_execution(
            execution.id,
            ExecutionStatus.FAILED,
            error_message=f"Reactor dispatch failed: {e}",
        )
        return {
            "success": False,
            "job_id": str(job.id),
            "execution_id": str(execution.id),
            "mode": "reactor",
            "error": str(e),
        }


def queue_job(
    job_id: str,
    execution_id: Optional[str] = None,
    trigger_type: str = "manual",
    priority: int = 0,
    delay_seconds: int = 0,
) -> str:
    """Queue a job for background execution.

    This function adds a job to the message queue for asynchronous processing
    by a worker. The job will be executed when a worker picks it up.

    Args:
        job_id: UUID of the job to execute
        execution_id: Optional UUID of existing execution record
        trigger_type: How the job was triggered
        priority: Message priority (higher = processed first)
        delay_seconds: Delay before message becomes available

    Returns:
        The message ID for tracking
    """
    broker = get_broker()

    message_data = {
        "job_id": job_id,
        "execution_id": execution_id,
        "trigger_type": trigger_type,
    }

    message_id = broker.enqueue(
        queue_name="scheduler",
        message_data=message_data,
        priority=priority,
        delay_seconds=delay_seconds,
    )

    logger.info(f"Queued job {job_id} for execution (message_id: {message_id})")
    return message_id


def process_queue(
    queue_name: str = "scheduler",
    batch_size: int = 1,
) -> list[dict]:
    """Process messages from the queue.

    This function is called by the worker to process queued jobs.
    It dequeues messages, executes the jobs, and acknowledges completion.

    Args:
        queue_name: Name of the queue to process
        batch_size: Number of messages to process in this batch

    Returns:
        List of execution results
    """
    broker = get_broker()
    results = []

    for _ in range(batch_size):
        message = broker.dequeue(queue_name)
        if not message:
            break

        message_id = message["message_id"]
        data = message["data"]

        logger.info(f"Processing message {message_id}")

        try:
            result = execute_job(
                job_id=data["job_id"],
                execution_id=data.get("execution_id"),
                trigger_type=data.get("trigger_type", "scheduled"),
            )

            if result["success"]:
                broker.ack(queue_name, message_id)
            else:
                broker.nack(queue_name, message_id, error_message=result.get("error"))

            results.append(result)

        except Exception as e:
            logger.exception(f"Error processing message {message_id}")
            broker.nack(queue_name, message_id, error_message=str(e))
            results.append({
                "success": False,
                "message_id": message_id,
                "error": str(e),
            })

    return results


def cancel_queued_job(message_id: str, queue_name: str = "scheduler") -> bool:
    """Cancel a queued job that hasn't started yet.

    Args:
        message_id: The message ID to cancel
        queue_name: Name of the queue

    Returns:
        True if cancelled, False if not found or already running
    """
    broker = get_broker()
    return broker.cancel(queue_name, message_id)


def get_queue_status(queue_name: str = "scheduler") -> dict:
    """Get the current queue status.

    Args:
        queue_name: Name of the queue

    Returns:
        Dict with queue statistics
    """
    broker = get_broker()
    stats = broker.get_stats(queue_name)
    workers = broker.get_active_workers()

    return {
        "queue_name": queue_name,
        "pending": stats.get("pending", 0),
        "running": stats.get("running", 0),
        "completed": stats.get("completed", 0),
        "failed": stats.get("failed", 0),
        "active_workers": len(workers),
        "workers": workers,
    }
