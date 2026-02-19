"""Check executor and heal coordinator."""

import logging
import time
from datetime import datetime, timezone

from core.health_monitor.registry import get_check
from core.health_monitor_repository import get_health_monitor_repository
from models.health_monitor import (
    HealActionStatus,
    MonitorEventResult,
    MonitorStatus,
)

logger = logging.getLogger(__name__)


class HealthMonitorRunner:
    """Executes a health check and coordinates self-healing."""

    def run_monitor(self, check_key: str) -> dict:
        """Run a single monitor check by its key.

        Returns a dict with the outcome for API response use.
        """
        repo = get_health_monitor_repository()
        if not repo:
            logger.error("Health monitor repository not available")
            return {"error": "Repository not available"}

        monitor = repo.get_monitor_by_key(check_key)
        if not monitor:
            logger.warning(f"Monitor not found for key: {check_key}")
            return {"error": f"Monitor not found: {check_key}"}

        if not monitor.enabled:
            logger.debug(f"Monitor {check_key} is disabled, skipping")
            return {"skipped": True, "reason": "disabled"}

        check = get_check(check_key)
        if not check:
            logger.warning(f"No check class registered for key: {check_key}")
            return {"error": f"No check class for: {check_key}"}

        # Run the check
        try:
            outcome = check.run(monitor.config_overrides)
        except Exception as e:
            logger.exception(f"Check {check_key} raised an exception: {e}")
            from core.health_monitor.base_check import CheckOutcome

            outcome = CheckOutcome(
                passed=False,
                message=f"Check raised exception: {e}",
                duration_ms=0,
                fail_count=1,
                pass_count=0,
            )

        # Record metrics
        try:
            from core.health_monitor.metrics import record_check_result
            record_check_result(check_key, outcome)
        except Exception:
            pass

        # Persist the event
        result = MonitorEventResult.PASS if outcome.passed else MonitorEventResult.FAIL
        repo.record_run_result(
            monitor_id=monitor.id,
            result=result,
            duration_ms=outcome.duration_ms,
            message=outcome.message,
            details=outcome.details,
            pass_count=outcome.pass_count,
            fail_count=outcome.fail_count,
        )

        if outcome.passed:
            repo.reset_failures(monitor.id)
        else:
            new_count = repo.increment_failures(monitor.id)
            if new_count >= monitor.consecutive_failure_threshold:
                self._attempt_heal(monitor, check, repo)

        return {
            "monitor_id": monitor.id,
            "check_key": check_key,
            "result": result.value,
            "message": outcome.message,
            "duration_ms": outcome.duration_ms,
            "pass_count": outcome.pass_count,
            "fail_count": outcome.fail_count,
            "details": outcome.details,
        }

    def _attempt_heal(self, monitor, check, repo) -> None:
        """Try to heal a failing monitor, respecting cooldown and rate limits."""
        if not check.supports_healing:
            logger.debug(f"Monitor {monitor.check_key} does not support healing")
            return

        # Check cooldown
        if monitor.last_heal_at:
            now = datetime.now(timezone.utc)
            last_heal = monitor.last_heal_at
            if last_heal.tzinfo is None:
                last_heal = last_heal.replace(tzinfo=timezone.utc)
            elapsed = (now - last_heal).total_seconds()
            if elapsed < monitor.heal_cooldown_seconds:
                logger.info(
                    f"Monitor {monitor.check_key} heal cooldown active "
                    f"({elapsed:.0f}s / {monitor.heal_cooldown_seconds}s)"
                )
                return

        # Check rate limit
        allowed = repo.check_heal_rate_limit(monitor.id, monitor.max_heals_per_hour)
        if not allowed:
            logger.warning(
                f"Monitor {monitor.check_key} heal rate limit exceeded "
                f"(max {monitor.max_heals_per_hour}/hour)"
            )
            repo.record_heal_attempt(
                monitor_id=monitor.id,
                action=f"heal_{monitor.check_key}",
                status=HealActionStatus.SKIPPED,
                details={"reason": "rate_limit_exceeded"},
            )
            return

        # Execute heal
        logger.info(f"Attempting to heal monitor: {monitor.check_key}")
        try:
            success, message = check.heal(monitor.config_overrides)
            status = HealActionStatus.SUCCESS if success else HealActionStatus.FAILURE
            repo.record_heal_attempt(
                monitor_id=monitor.id,
                action=f"heal_{monitor.check_key}",
                status=status,
                details={"message": message},
                error_message=None if success else message,
            )

            # Record heal metrics
            try:
                from core.health_monitor.metrics import record_heal_attempt
                record_heal_attempt(monitor.check_key, status)
            except Exception:
                pass

            if success:
                logger.info(f"Heal succeeded for {monitor.check_key}: {message}")
                repo.reset_failures(monitor.id)
            else:
                logger.warning(f"Heal failed for {monitor.check_key}: {message}")

        except Exception as e:
            logger.exception(f"Heal exception for {monitor.check_key}: {e}")
            repo.record_heal_attempt(
                monitor_id=monitor.id,
                action=f"heal_{monitor.check_key}",
                status=HealActionStatus.FAILURE,
                error_message=str(e),
            )
