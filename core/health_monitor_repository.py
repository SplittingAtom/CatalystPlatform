"""Repository for health monitor data operations."""

import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Optional

from config.settings import get_app_db_uri
from core.base_repository import BaseRepository
from models.health_monitor import (
    HealActionStatus,
    HealLogEntry,
    HealthMonitor,
    HealthMonitorEvent,
    MonitorEventResult,
    MonitorStatus,
    SparklineBar,
)

logger = logging.getLogger(__name__)


class HealthMonitorRepository(BaseRepository):
    """Repository for health monitor CRUD and event recording."""

    def __init__(self, connection_string: Optional[str] = None):
        conn_str = connection_string or get_app_db_uri()
        if not conn_str:
            raise ValueError("Application database not configured")
        super().__init__(conn_str, pool_type="app_db")

    # =========================================================================
    # Monitor CRUD
    # =========================================================================

    def list_monitors(self) -> list[HealthMonitor]:
        """List all health monitors."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, check_key, display_name, description, enabled,
                       cron_expression, consecutive_failure_threshold,
                       heal_cooldown_seconds, max_heals_per_hour, config_overrides,
                       current_status, last_run_at, last_heal_at,
                       consecutive_failures, heal_count_this_hour,
                       created_at, updated_at
                FROM health_monitors
                ORDER BY id
                """
            )
            return [self._row_to_monitor(row) for row in cursor.fetchall()]

    def get_monitor_by_key(self, check_key: str) -> Optional[HealthMonitor]:
        """Get a monitor by its check_key."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, check_key, display_name, description, enabled,
                       cron_expression, consecutive_failure_threshold,
                       heal_cooldown_seconds, max_heals_per_hour, config_overrides,
                       current_status, last_run_at, last_heal_at,
                       consecutive_failures, heal_count_this_hour,
                       created_at, updated_at
                FROM health_monitors
                WHERE check_key = %s
                """,
                (check_key,),
            )
            row = cursor.fetchone()
            return self._row_to_monitor(row) if row else None

    def get_monitor_by_id(self, monitor_id: int) -> Optional[HealthMonitor]:
        """Get a monitor by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, check_key, display_name, description, enabled,
                       cron_expression, consecutive_failure_threshold,
                       heal_cooldown_seconds, max_heals_per_hour, config_overrides,
                       current_status, last_run_at, last_heal_at,
                       consecutive_failures, heal_count_this_hour,
                       created_at, updated_at
                FROM health_monitors
                WHERE id = %s
                """,
                (monitor_id,),
            )
            row = cursor.fetchone()
            return self._row_to_monitor(row) if row else None

    def update_monitor(self, monitor_id: int, updates: dict[str, Any]) -> Optional[HealthMonitor]:
        """Update a monitor's configurable fields."""
        allowed = {
            "enabled", "cron_expression", "consecutive_failure_threshold",
            "heal_cooldown_seconds", "max_heals_per_hour", "config_overrides",
        }
        filtered = {k: v for k, v in updates.items() if k in allowed and v is not None}
        if not filtered:
            return self.get_monitor_by_id(monitor_id)

        set_clauses = []
        params: list[Any] = []
        for key, value in filtered.items():
            if key == "config_overrides":
                set_clauses.append(f"{key} = %s")
                params.append(json.dumps(value))
            else:
                set_clauses.append(f"{key} = %s")
                params.append(value)

        set_clauses.append("updated_at = NOW()")
        params.append(monitor_id)

        with self._get_cursor() as cursor:
            cursor.execute(
                f"""
                UPDATE health_monitors
                SET {', '.join(set_clauses)}
                WHERE id = %s
                RETURNING id
                """,
                params,
            )
            if cursor.fetchone() is None:
                return None

        return self.get_monitor_by_id(monitor_id)

    # =========================================================================
    # Event Recording
    # =========================================================================

    def record_run_result(
        self,
        monitor_id: int,
        result: MonitorEventResult,
        duration_ms: int,
        message: str,
        details: Optional[dict[str, Any]] = None,
        pass_count: int = 1,
        fail_count: int = 0,
    ) -> int:
        """Insert an event row and update the monitor's last_run_at."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO health_monitor_events
                    (monitor_id, result, duration_ms, message, details, pass_count, fail_count)
                VALUES (%s, %s::monitor_event_result, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    monitor_id,
                    result.value,
                    duration_ms,
                    message,
                    json.dumps(details or {}),
                    pass_count,
                    fail_count,
                ),
            )
            event_id = cursor.fetchone()["id"]

            cursor.execute(
                "UPDATE health_monitors SET last_run_at = NOW() WHERE id = %s",
                (monitor_id,),
            )
            return event_id

    def increment_failures(self, monitor_id: int) -> int:
        """Atomically increment consecutive_failures and set status to failing.

        Returns the new failure count.
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE health_monitors
                SET consecutive_failures = consecutive_failures + 1,
                    current_status = 'failing'::monitor_status,
                    updated_at = NOW()
                WHERE id = %s
                RETURNING consecutive_failures
                """,
                (monitor_id,),
            )
            row = cursor.fetchone()
            return row["consecutive_failures"] if row else 0

    def reset_failures(self, monitor_id: int) -> None:
        """Reset consecutive failures and set status to passing."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE health_monitors
                SET consecutive_failures = 0,
                    current_status = 'passing'::monitor_status,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (monitor_id,),
            )

    def check_heal_rate_limit(self, monitor_id: int, max_heals: int) -> bool:
        """Check and atomically increment the heal counter within the current hour.

        Returns True if healing is allowed, False if rate-limited.
        """
        now = datetime.now(timezone.utc)
        current_hour = now.replace(minute=0, second=0, microsecond=0)

        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT heal_count_this_hour, heal_hour_bucket FROM health_monitors WHERE id = %s",
                (monitor_id,),
            )
            row = cursor.fetchone()
            if not row:
                return False

            db_bucket = row["heal_hour_bucket"]
            count = row["heal_count_this_hour"]

            # Reset counter if we're in a new hour
            if db_bucket is None or db_bucket < current_hour:
                cursor.execute(
                    """
                    UPDATE health_monitors
                    SET heal_count_this_hour = 1,
                        heal_hour_bucket = %s,
                        last_heal_at = NOW(),
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (current_hour, monitor_id),
                )
                return True

            if count >= max_heals:
                return False

            cursor.execute(
                """
                UPDATE health_monitors
                SET heal_count_this_hour = heal_count_this_hour + 1,
                    last_heal_at = NOW(),
                    updated_at = NOW()
                WHERE id = %s
                """,
                (monitor_id,),
            )
            return True

    # =========================================================================
    # Heal Log
    # =========================================================================

    def record_heal_attempt(
        self,
        monitor_id: int,
        action: str,
        status: HealActionStatus,
        details: Optional[dict[str, Any]] = None,
        error_message: Optional[str] = None,
    ) -> int:
        """Record a self-healing attempt in the audit log."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO health_heal_log
                    (monitor_id, action, status, details, error_message)
                VALUES (%s, %s, %s::heal_action_status, %s, %s)
                RETURNING id
                """,
                (
                    monitor_id,
                    action,
                    status.value,
                    json.dumps(details or {}),
                    error_message,
                ),
            )
            return cursor.fetchone()["id"]

    def get_heal_log(
        self, monitor_id: int, limit: int = 20
    ) -> tuple[list[HealLogEntry], int]:
        """Get heal log entries for a monitor."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) as count FROM health_heal_log WHERE monitor_id = %s",
                (monitor_id,),
            )
            total = cursor.fetchone()["count"]

            cursor.execute(
                """
                SELECT id, monitor_id, attempted_at, action, status, details, error_message
                FROM health_heal_log
                WHERE monitor_id = %s
                ORDER BY attempted_at DESC
                LIMIT %s
                """,
                (monitor_id, limit),
            )
            entries = [self._row_to_heal_entry(row) for row in cursor.fetchall()]
            return entries, total

    # =========================================================================
    # Sparkline
    # =========================================================================

    def get_sparkline(self, monitor_id: int, hours: int = 48) -> list[SparklineBar]:
        """Aggregate events into 30-minute buckets for the sparkline."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    date_trunc('hour', ran_at)
                        + INTERVAL '30 min' * (EXTRACT(MINUTE FROM ran_at)::int / 30)
                        AS bucket_start,
                    SUM(pass_count) AS total_pass,
                    SUM(fail_count) AS total_fail,
                    COUNT(*) AS total_checks
                FROM health_monitor_events
                WHERE monitor_id = %s
                  AND ran_at >= NOW() - INTERVAL '%s hours'
                GROUP BY bucket_start
                ORDER BY bucket_start
                """,
                (monitor_id, hours),
            )
            rows = cursor.fetchall()

        return [
            SparklineBar(
                bucket_start=row["bucket_start"],
                pass_count=int(row["total_pass"] or 0),
                fail_count=int(row["total_fail"] or 0),
                total_checks=int(row["total_checks"] or 0),
                status=self._bucket_status(
                    int(row["total_pass"] or 0),
                    int(row["total_fail"] or 0),
                ),
            )
            for row in rows
        ]

    def get_recent_events(
        self, monitor_id: int, limit: int = 10
    ) -> list[HealthMonitorEvent]:
        """Get recent events for a monitor."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, monitor_id, result, ran_at, duration_ms,
                       message, details, pass_count, fail_count
                FROM health_monitor_events
                WHERE monitor_id = %s
                ORDER BY ran_at DESC
                LIMIT %s
                """,
                (monitor_id, limit),
            )
            return [self._row_to_event(row) for row in cursor.fetchall()]

    def prune_old_events(self, hours: int = 72) -> int:
        """Delete events older than the specified hours."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM health_monitor_events
                WHERE ran_at < NOW() - INTERVAL '%s hours'
                """,
                (hours,),
            )
            return cursor.rowcount

    # =========================================================================
    # Helpers
    # =========================================================================

    @staticmethod
    def _bucket_status(pass_count: int, fail_count: int) -> str:
        if pass_count > 0 and fail_count == 0:
            return "pass"
        if fail_count > 0 and pass_count == 0:
            return "fail"
        if pass_count > 0 and fail_count > 0:
            return "mixed"
        return "no_data"

    def _row_to_monitor(self, row: dict) -> HealthMonitor:
        config = row["config_overrides"]
        if isinstance(config, str):
            config = json.loads(config)

        return HealthMonitor(
            id=row["id"],
            check_key=row["check_key"],
            display_name=row["display_name"],
            description=row.get("description"),
            enabled=row["enabled"],
            cron_expression=row["cron_expression"],
            consecutive_failure_threshold=row["consecutive_failure_threshold"],
            heal_cooldown_seconds=row["heal_cooldown_seconds"],
            max_heals_per_hour=row["max_heals_per_hour"],
            config_overrides=config or {},
            current_status=MonitorStatus(row["current_status"]),
            last_run_at=row.get("last_run_at"),
            last_heal_at=row.get("last_heal_at"),
            consecutive_failures=row["consecutive_failures"],
            heal_count_this_hour=row["heal_count_this_hour"],
            created_at=row.get("created_at"),
            updated_at=row.get("updated_at"),
        )

    def _row_to_event(self, row: dict) -> HealthMonitorEvent:
        details = row.get("details")
        if isinstance(details, str):
            details = json.loads(details)

        return HealthMonitorEvent(
            id=row["id"],
            monitor_id=row["monitor_id"],
            result=MonitorEventResult(row["result"]),
            ran_at=row["ran_at"],
            duration_ms=row.get("duration_ms"),
            message=row.get("message"),
            details=details or {},
            pass_count=row.get("pass_count", 1),
            fail_count=row.get("fail_count", 0),
        )

    def _row_to_heal_entry(self, row: dict) -> HealLogEntry:
        details = row.get("details")
        if isinstance(details, str):
            details = json.loads(details)

        return HealLogEntry(
            id=row["id"],
            monitor_id=row["monitor_id"],
            attempted_at=row["attempted_at"],
            action=row["action"],
            status=HealActionStatus(row["status"]),
            details=details or {},
            error_message=row.get("error_message"),
        )


# Singleton
_global_repository: Optional[HealthMonitorRepository] = None
_repository_lock = threading.Lock()


def get_health_monitor_repository() -> Optional[HealthMonitorRepository]:
    """Get the global health monitor repository instance."""
    global _global_repository
    if _global_repository is None:
        with _repository_lock:
            if _global_repository is None:
                try:
                    db_uri = get_app_db_uri()
                    if db_uri:
                        _global_repository = HealthMonitorRepository(db_uri)
                except Exception as e:
                    logger.warning(f"Failed to initialize health monitor repository: {e}")
    return _global_repository
