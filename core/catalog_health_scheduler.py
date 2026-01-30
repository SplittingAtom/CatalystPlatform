"""Background scheduler for catalog health checks.

Uses APScheduler to run health checks on a configurable schedule.
Default: Daily at 2 AM.
"""

import logging
from datetime import datetime
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from models.catalog_health import TriggerType

logger = logging.getLogger(__name__)


class CatalogHealthScheduler:
    """Schedules and manages periodic catalog health checks.

    Uses APScheduler to run health checks on a cron schedule.
    Default schedule is daily at 2 AM local time.
    """

    # Job ID for the health check job
    HEALTH_CHECK_JOB_ID = "catalog_health_check"

    def __init__(
        self,
        hour: int = 2,
        minute: int = 0,
        include_expensive_checks: bool = False,
    ):
        """Initialize the scheduler.

        Args:
            hour: Hour to run the check (0-23, default 2)
            minute: Minute to run the check (0-59, default 0)
            include_expensive_checks: Whether to include expensive checks
        """
        self._scheduler: Optional[BackgroundScheduler] = None
        self._hour = hour
        self._minute = minute
        self._include_expensive_checks = include_expensive_checks
        self._running = False

    def start(self) -> None:
        """Start the scheduler.

        Creates and starts the APScheduler background scheduler with
        the health check job.
        """
        if self._running:
            logger.warning("Health scheduler already running")
            return

        try:
            self._scheduler = BackgroundScheduler()

            # Add the health check job
            self._scheduler.add_job(
                self._run_health_check,
                CronTrigger(hour=self._hour, minute=self._minute),
                id=self.HEALTH_CHECK_JOB_ID,
                name="Catalog Health Check",
                replace_existing=True,
            )

            self._scheduler.start()
            self._running = True
            logger.info(
                f"Catalog health scheduler started. "
                f"Next run at {self.get_next_run_time()}"
            )

        except Exception as e:
            logger.error(f"Failed to start health scheduler: {e}")
            self._running = False

    def stop(self) -> None:
        """Stop the scheduler."""
        if self._scheduler and self._running:
            try:
                self._scheduler.shutdown(wait=False)
                self._running = False
                logger.info("Catalog health scheduler stopped")
            except Exception as e:
                logger.error(f"Error stopping health scheduler: {e}")

        self._scheduler = None
        self._running = False

    def is_running(self) -> bool:
        """Check if the scheduler is running."""
        return self._running and self._scheduler is not None

    def get_next_run_time(self) -> Optional[datetime]:
        """Get the next scheduled run time."""
        if not self._scheduler or not self._running:
            return None

        try:
            job = self._scheduler.get_job(self.HEALTH_CHECK_JOB_ID)
            if job and job.next_run_time:
                return job.next_run_time
        except Exception as e:
            logger.debug(f"Failed to get next run time: {e}")

        return None

    def trigger_now(self) -> None:
        """Trigger an immediate health check (outside the schedule).

        This does not affect the scheduled run time.
        """
        logger.info("Triggering immediate health check")
        self._run_health_check(trigger_type=TriggerType.MANUAL)

    def _run_health_check(
        self,
        trigger_type: TriggerType = TriggerType.SCHEDULED,
    ) -> None:
        """Execute the health check.

        This is called by the scheduler or manually via trigger_now().
        """
        try:
            from core.catalog_health import get_catalog_health_checker

            checker = get_catalog_health_checker()
            result = checker.run_health_checks(
                include_expensive_checks=self._include_expensive_checks,
                triggered_by="scheduler",
                trigger_type=trigger_type,
            )

            logger.info(
                f"Scheduled health check completed: "
                f"status={result.status.value}, "
                f"passed={result.passed_checks}, "
                f"warnings={result.warning_checks}, "
                f"failed={result.failed_checks}"
            )

        except Exception as e:
            logger.exception(f"Scheduled health check failed: {e}")


# Global scheduler instance
_global_scheduler: Optional[CatalogHealthScheduler] = None


def get_health_scheduler() -> Optional[CatalogHealthScheduler]:
    """Get the global health scheduler instance.

    Returns None if the scheduler has not been initialized.
    """
    return _global_scheduler


def start_health_scheduler(
    hour: int = 2,
    minute: int = 0,
    include_expensive_checks: bool = False,
) -> CatalogHealthScheduler:
    """Initialize and start the global health scheduler.

    Args:
        hour: Hour to run the check (0-23, default 2)
        minute: Minute to run the check (0-59, default 0)
        include_expensive_checks: Whether to include expensive checks

    Returns:
        The initialized scheduler instance.
    """
    global _global_scheduler

    if _global_scheduler is not None:
        logger.warning("Health scheduler already exists, stopping existing instance")
        _global_scheduler.stop()

    _global_scheduler = CatalogHealthScheduler(
        hour=hour,
        minute=minute,
        include_expensive_checks=include_expensive_checks,
    )
    _global_scheduler.start()

    return _global_scheduler


def stop_health_scheduler() -> None:
    """Stop the global health scheduler."""
    global _global_scheduler

    if _global_scheduler is not None:
        _global_scheduler.stop()
        _global_scheduler = None
