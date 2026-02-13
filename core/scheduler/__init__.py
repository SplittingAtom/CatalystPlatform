"""Scheduler background execution module.

This module provides background job execution for the Catalyst Scheduler using
a custom PostgreSQL-backed message broker.

Components:
- broker: PostgreSQL broker configuration
- tasks: Job execution functions
- executors: Job type-specific execution logic
- worker: Background worker for processing queued jobs

Usage:
    # Queue a job for background execution
    from core.scheduler.tasks import queue_job
    message_id = queue_job(job_id="...", trigger_type="manual")

    # Execute a job synchronously
    from core.scheduler.tasks import execute_job
    result = execute_job(job_id="...")

    # Start a worker to process queued jobs
    python -m core.scheduler.worker
"""

from core.scheduler.broker import PostgreSQLBroker, get_broker, init_broker
from core.scheduler.cron_scheduler import (
    CronScheduler,
    get_cron_scheduler,
    start_cron_scheduler,
    stop_cron_scheduler,
)
from core.scheduler.executors import (
    JobExecutionError,
    JobExecutionResult,
    execute_job_by_type,
)
from core.scheduler.tasks import (
    cancel_queued_job,
    execute_job,
    get_queue_status,
    process_queue,
    queue_job,
)

__all__ = [
    # Broker
    "PostgreSQLBroker",
    "get_broker",
    "init_broker",
    # Cron Scheduler
    "CronScheduler",
    "get_cron_scheduler",
    "start_cron_scheduler",
    "stop_cron_scheduler",
    # Tasks
    "execute_job",
    "queue_job",
    "process_queue",
    "cancel_queued_job",
    "get_queue_status",
    # Executors
    "execute_job_by_type",
    "JobExecutionResult",
    "JobExecutionError",
]
