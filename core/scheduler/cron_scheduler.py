"""Cron-based scheduler that polls for due jobs and enqueues them.

Uses APScheduler to run a periodic poll loop that checks for jobs
where next_run_at <= NOW() and enqueues them via the PostgreSQL broker.
"""

import logging
import threading
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from config.settings import get_app_db_uri
from core.scheduler.metrics import (
    SCHEDULER_JOBS_QUEUED,
    SCHEDULER_JOBS_SKIPPED,
    SCHEDULER_POLL_DURATION,
    SCHEDULER_QUEUE_DEPTH,
)

logger = logging.getLogger(__name__)


class CronScheduler:
    """Polls the scheduled_jobs table and enqueues due jobs for execution."""

    POLL_JOB_ID = "poll_due_jobs"
    CLEANUP_JOB_ID = "cleanup_old_messages"
    STALE_WORKER_JOB_ID = "cleanup_stale_workers"
    RECOVER_STUCK_JOB_ID = "recover_stuck"
    DROPZONE_SWEEP_JOB_ID = "dropzone_sweep"

    def __init__(self, check_interval: int = 60):
        """Initialize the cron scheduler.

        Args:
            check_interval: Seconds between poll cycles (default 60)
        """
        self._check_interval = check_interval
        self._scheduler: Optional[BackgroundScheduler] = None
        self._running = False

    def start(self) -> None:
        """Start the scheduler and its periodic jobs."""
        if self._running:
            logger.warning("Cron scheduler already running")
            return

        try:
            self._scheduler = BackgroundScheduler()

            # Main poll loop — runs every check_interval seconds
            self._scheduler.add_job(
                self._poll_due_jobs,
                IntervalTrigger(seconds=self._check_interval),
                id=self.POLL_JOB_ID,
                name="Poll for due jobs",
                replace_existing=True,
            )

            # Cleanup old completed/failed messages every 6 hours
            self._scheduler.add_job(
                self._cleanup_old_messages,
                IntervalTrigger(hours=6),
                id=self.CLEANUP_JOB_ID,
                name="Cleanup old queue messages",
                replace_existing=True,
            )

            # Mark stale workers as unhealthy every 15 minutes
            self._scheduler.add_job(
                self._cleanup_stale_workers,
                IntervalTrigger(minutes=15),
                id=self.STALE_WORKER_JOB_ID,
                name="Cleanup stale workers",
                replace_existing=True,
            )

            # Recover stuck executions and messages every 15 minutes
            self._scheduler.add_job(
                self._recover_stuck,
                IntervalTrigger(minutes=15),
                id=self.RECOVER_STUCK_JOB_ID,
                name="Recover stuck executions and messages",
                replace_existing=True,
            )

            # Queue drop-zone files whose notification was lost
            from core.ingestion_dropzone import SWEEP_MINUTES

            self._scheduler.add_job(
                self._sweep_dropzone,
                IntervalTrigger(minutes=SWEEP_MINUTES),
                id=self.DROPZONE_SWEEP_JOB_ID,
                name="Sweep the S3 drop-zone",
                replace_existing=True,
            )

            self._scheduler.start()
            self._running = True
            logger.info(
                f"Scheduler cron poller started "
                f"(poll interval: {self._check_interval}s)"
            )

        except Exception as e:
            logger.error(f"Failed to start cron scheduler: {e}")
            self._running = False

    def stop(self) -> None:
        """Stop the scheduler."""
        if self._scheduler and self._running:
            try:
                self._scheduler.shutdown(wait=False)
                self._running = False
                logger.info("Scheduler cron poller stopped")
            except Exception as e:
                logger.error(f"Error stopping cron scheduler: {e}")

        self._scheduler = None
        self._running = False

    def is_running(self) -> bool:
        """Check if the scheduler is running."""
        return self._running and self._scheduler is not None

    def _poll_due_jobs(self) -> None:
        """Core poll loop: find due jobs and enqueue them."""
        import time

        poll_start = time.monotonic()
        try:
            from core.scheduler.broker import get_broker
            from core.scheduler_repository import SchedulerRepository

            connection_string = get_app_db_uri()
            if not connection_string:
                logger.error("Database connection string not configured")
                return

            repo = SchedulerRepository(connection_string)
            broker = get_broker()

            due_jobs = repo.get_due_jobs(limit=100)

            # Update queue depth gauge
            try:
                SCHEDULER_QUEUE_DEPTH.set(broker.get_queue_depth("scheduler"))
            except Exception:
                pass

            if not due_jobs:
                return

            queued_count = 0
            skipped_count = 0

            for job in due_jobs:
                # Skip jobs that already have an active execution
                if self._has_active_execution(repo, job.id):
                    skipped_count += 1
                    SCHEDULER_JOBS_SKIPPED.inc()
                    logger.debug(
                        f"Skipping job {job.name} ({job.id}): "
                        f"active execution exists"
                    )
                    continue

                # Enqueue first, then advance next_run_at. If enqueue
                # fails we skip advancing so the job is retried next poll.
                # If advance fails after enqueue, the _has_active_execution
                # guard prevents duplicate processing on the next cycle.
                try:
                    broker.enqueue(
                        queue_name="scheduler",
                        message_data={
                            "job_id": str(job.id),
                            "trigger_type": "scheduled",
                        },
                    )
                except Exception as enqueue_err:
                    logger.error(
                        f"Failed to enqueue job {job.name} ({job.id}): "
                        f"{enqueue_err}"
                    )
                    continue

                repo.update_next_run(job.id)
                queued_count += 1
                SCHEDULER_JOBS_QUEUED.inc()
                logger.info(f"Queued job {job.name} ({job.id}) for execution")

            if queued_count > 0 or skipped_count > 0:
                logger.info(
                    f"Poll cycle: queued={queued_count}, "
                    f"skipped={skipped_count}"
                )

        except Exception as e:
            logger.exception(f"Error in cron poll cycle: {e}")
        finally:
            try:
                SCHEDULER_POLL_DURATION.observe(time.monotonic() - poll_start)
            except Exception:
                pass

    def _has_active_execution(self, repo, job_id) -> bool:
        """Check if a job has a pending or running execution."""
        try:
            return repo.has_active_execution(job_id)
        except Exception as e:
            logger.warning(
                f"Error checking active executions for job {job_id}: {e}"
            )
            # If we can't check, don't skip — let the job run
            return False

    def _cleanup_old_messages(self) -> None:
        """Remove old completed/failed messages from the queue."""
        try:
            from core.scheduler.broker import get_broker

            broker = get_broker()
            deleted = broker.cleanup_old_messages(days=7)
            if deleted > 0:
                logger.info(f"Cleaned up {deleted} old queue messages")
        except Exception as e:
            logger.warning(f"Error cleaning up old messages: {e}")

    def _cleanup_stale_workers(self) -> None:
        """Mark workers with stale heartbeats as unhealthy."""
        try:
            from core.scheduler_repository import SchedulerRepository

            connection_string = get_app_db_uri()
            if not connection_string:
                return

            repo = SchedulerRepository(connection_string)
            count = repo.cleanup_stale_workers(stale_minutes=5)
            if count > 0:
                logger.info(f"Marked {count} stale workers as unhealthy")
        except Exception as e:
            logger.warning(f"Error cleaning up stale workers: {e}")

    def _sweep_dropzone(self) -> None:
        """Queue files still in landing/ (no-op while dropzone_enabled is off)."""
        try:
            from core.ingestion_dropzone import sweep

            if get_app_db_uri():
                sweep()
        except Exception as e:
            logger.warning(f"Error sweeping the drop-zone: {e}")

    def _recover_stuck(self) -> None:
        """Recover stuck executions and queue messages."""
        try:
            from core.scheduler.broker import get_broker
            from core.scheduler_repository import SchedulerRepository

            connection_string = get_app_db_uri()
            if not connection_string:
                return

            repo = SchedulerRepository(connection_string)
            exec_count = repo.recover_stuck_executions(stuck_minutes=60)
            if exec_count > 0:
                logger.info(
                    f"Recovered {exec_count} stuck executions"
                )

            broker = get_broker()
            msg_count = broker.recover_stuck_messages(stuck_minutes=30)
            if msg_count > 0:
                logger.info(
                    f"Recovered {msg_count} stuck queue messages"
                )
        except Exception as e:
            logger.warning(f"Error recovering stuck items: {e}")


# =========================================================================
# Module-level global instance
# =========================================================================

_global_scheduler: Optional[CronScheduler] = None
_scheduler_lock = threading.Lock()


def get_cron_scheduler() -> Optional[CronScheduler]:
    """Get the global cron scheduler instance.

    Returns None if the scheduler has not been initialized.
    """
    return _global_scheduler


def start_cron_scheduler(check_interval: int = 60) -> CronScheduler:
    """Initialize and start the global cron scheduler.

    Args:
        check_interval: Seconds between poll cycles

    Returns:
        The initialized scheduler instance.
    """
    global _global_scheduler

    with _scheduler_lock:
        if _global_scheduler is not None:
            logger.warning("Cron scheduler already exists, stopping existing instance")
            _global_scheduler.stop()

        _global_scheduler = CronScheduler(check_interval=check_interval)
        _global_scheduler.start()

        return _global_scheduler


def stop_cron_scheduler() -> None:
    """Stop the global cron scheduler."""
    global _global_scheduler

    with _scheduler_lock:
        if _global_scheduler is not None:
            _global_scheduler.stop()
            _global_scheduler = None
