"""APScheduler integration for periodic health monitor execution."""

import logging
import threading
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

logger = logging.getLogger(__name__)


class HealthMonitorScheduler:
    """Schedules health checks based on per-monitor cron expressions."""

    PRUNE_JOB_ID = "health_monitor_prune"

    def __init__(self):
        self._scheduler: Optional[BackgroundScheduler] = None
        self._running = False

    def start(self) -> None:
        """Create scheduler, add jobs for each enabled monitor, and start."""
        if self._running:
            logger.warning("Health monitor scheduler already running")
            return

        try:
            from core.health_monitor_repository import get_health_monitor_repository

            repo = get_health_monitor_repository()
            if not repo:
                logger.warning("Health monitor repository not available — scheduler not started")
                return

            self._scheduler = BackgroundScheduler()

            monitors = repo.list_monitors()
            for mon in monitors:
                if mon.enabled:
                    self._add_monitor_job(mon.check_key, mon.cron_expression)

            # Prune old events every 6 hours
            self._scheduler.add_job(
                self._prune_events,
                IntervalTrigger(hours=6),
                id=self.PRUNE_JOB_ID,
                name="Prune old health monitor events",
                replace_existing=True,
            )

            self._scheduler.start()
            self._running = True
            logger.info(
                f"Health monitor scheduler started with {len(monitors)} monitor(s)"
            )
        except Exception as e:
            logger.error(f"Failed to start health monitor scheduler: {e}")
            self._running = False

    def stop(self) -> None:
        """Shut down the scheduler."""
        if self._scheduler and self._running:
            try:
                self._scheduler.shutdown(wait=False)
                self._running = False
                logger.info("Health monitor scheduler stopped")
            except Exception as e:
                logger.error(f"Error stopping health monitor scheduler: {e}")

        self._scheduler = None
        self._running = False

    def is_running(self) -> bool:
        return self._running and self._scheduler is not None

    def reschedule_monitor(self, check_key: str, cron_expression: str, enabled: bool) -> None:
        """Remove and re-add a monitor job (called when config changes)."""
        if not self._scheduler:
            return

        job_id = f"health_monitor_{check_key}"

        # Remove existing
        try:
            self._scheduler.remove_job(job_id)
        except Exception:
            pass

        if enabled:
            self._add_monitor_job(check_key, cron_expression)
            logger.info(f"Rescheduled monitor {check_key} with cron '{cron_expression}'")
        else:
            logger.info(f"Removed disabled monitor {check_key} from scheduler")

    def _add_monitor_job(self, check_key: str, cron_expression: str) -> None:
        """Add a single monitor job to the scheduler."""
        if not self._scheduler:
            return

        job_id = f"health_monitor_{check_key}"
        try:
            parts = cron_expression.strip().split()
            if len(parts) != 5:
                logger.warning(
                    f"Invalid cron expression for {check_key}: {cron_expression}"
                )
                return

            trigger = CronTrigger(
                minute=parts[0],
                hour=parts[1],
                day=parts[2],
                month=parts[3],
                day_of_week=parts[4],
            )

            self._scheduler.add_job(
                _run_check_job,
                trigger,
                id=job_id,
                name=f"Health check: {check_key}",
                args=[check_key],
                replace_existing=True,
            )
        except Exception as e:
            logger.warning(f"Failed to schedule monitor {check_key}: {e}")

    @staticmethod
    def _prune_events() -> None:
        """Prune events older than 72 hours."""
        try:
            from core.health_monitor_repository import get_health_monitor_repository

            repo = get_health_monitor_repository()
            if repo:
                deleted = repo.prune_old_events(hours=72)
                if deleted > 0:
                    logger.info(f"Pruned {deleted} old health monitor events")
        except Exception as e:
            logger.warning(f"Error pruning health monitor events: {e}")


def _run_check_job(check_key: str) -> None:
    """Job function invoked by APScheduler for each monitor."""
    try:
        from core.health_monitor.runner import HealthMonitorRunner

        runner = HealthMonitorRunner()
        runner.run_monitor(check_key)
    except Exception as e:
        logger.exception(f"Error running health check job {check_key}: {e}")


# =========================================================================
# Module-level singleton
# =========================================================================

_global_scheduler: Optional[HealthMonitorScheduler] = None
_scheduler_lock = threading.Lock()


def start_health_monitor_scheduler() -> HealthMonitorScheduler:
    """Initialize and start the global health monitor scheduler."""
    global _global_scheduler

    with _scheduler_lock:
        if _global_scheduler is not None:
            _global_scheduler.stop()

        _global_scheduler = HealthMonitorScheduler()
        _global_scheduler.start()
        return _global_scheduler


def stop_health_monitor_scheduler() -> None:
    """Stop the global health monitor scheduler."""
    global _global_scheduler

    with _scheduler_lock:
        if _global_scheduler is not None:
            _global_scheduler.stop()
            _global_scheduler = None


def get_health_monitor_scheduler() -> Optional[HealthMonitorScheduler]:
    """Get the current scheduler instance."""
    return _global_scheduler
