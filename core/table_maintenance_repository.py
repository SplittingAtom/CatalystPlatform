"""Repository for Iceberg table maintenance history.

Provides data access layer for:
- Maintenance operation tracking
- History retrieval and filtering
"""

import json
import logging
import threading
from datetime import datetime
from typing import Any, Optional

from config.settings import get_app_db_uri
from core.base_repository import BaseRepository
from models.table_maintenance import (
    MaintenanceHistoryItem,
    MaintenanceOperationType,
    MaintenanceStatus,
    MaintenanceTriggerType,
)

logger = logging.getLogger(__name__)


class TableMaintenanceRepository(BaseRepository):
    """Repository for table maintenance history operations."""

    def __init__(self, connection_string: Optional[str] = None):
        """Initialize the repository.

        Args:
            connection_string: PostgreSQL connection string.
                If None, will use get_app_db_uri().
        """
        conn_str = connection_string or get_app_db_uri()
        if not conn_str:
            raise ValueError("Application database not configured")
        super().__init__(conn_str, pool_type="app_db")

    # =========================================================================
    # Create Operations
    # =========================================================================

    def create_operation(
        self,
        table_identifier: str,
        namespace: str,
        table_name: str,
        operation_type: MaintenanceOperationType,
        triggered_by: MaintenanceTriggerType = MaintenanceTriggerType.API,
        triggered_by_user_id: Optional[str] = None,
        dry_run: bool = False,
        metrics_before: Optional[dict[str, Any]] = None,
    ) -> int:
        """Create a new maintenance operation record.

        Returns:
            The ID of the created operation.
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO iceberg_maintenance_history (
                    table_identifier, namespace, table_name, operation_type,
                    triggered_by, triggered_by_user_id, dry_run, metrics_before,
                    status
                )
                VALUES (%s, %s, %s, %s::maintenance_operation_type,
                        %s::maintenance_trigger_type, %s, %s, %s,
                        'running'::maintenance_status)
                RETURNING id
                """,
                (
                    table_identifier,
                    namespace,
                    table_name,
                    operation_type.value,
                    triggered_by.value,
                    triggered_by_user_id,
                    dry_run,
                    json.dumps(metrics_before) if metrics_before else None,
                ),
            )
            result = cursor.fetchone()
            return result["id"]

    # =========================================================================
    # Complete/Fail Operations
    # =========================================================================

    def complete_operation(
        self,
        operation_id: int,
        status: MaintenanceStatus,
        duration_ms: int,
        metrics_after: Optional[dict[str, Any]] = None,
        snapshots_expired: int = 0,
        files_rewritten: int = 0,
        files_deleted: int = 0,
        bytes_reclaimed: int = 0,
    ) -> None:
        """Mark an operation as complete with results."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE iceberg_maintenance_history
                SET completed_at = NOW(),
                    status = %s::maintenance_status,
                    duration_ms = %s,
                    metrics_after = %s,
                    snapshots_expired = %s,
                    files_rewritten = %s,
                    files_deleted = %s,
                    bytes_reclaimed = %s
                WHERE id = %s
                """,
                (
                    status.value,
                    duration_ms,
                    json.dumps(metrics_after) if metrics_after else None,
                    snapshots_expired,
                    files_rewritten,
                    files_deleted,
                    bytes_reclaimed,
                    operation_id,
                ),
            )

    def fail_operation(
        self,
        operation_id: int,
        error_message: str,
        duration_ms: int,
    ) -> None:
        """Mark an operation as failed with error message."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE iceberg_maintenance_history
                SET completed_at = NOW(),
                    status = 'failed'::maintenance_status,
                    duration_ms = %s,
                    error_message = %s
                WHERE id = %s
                """,
                (duration_ms, error_message, operation_id),
            )

    def skip_operation(
        self,
        operation_id: int,
        reason: str,
        duration_ms: int,
    ) -> None:
        """Mark an operation as skipped with reason."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE iceberg_maintenance_history
                SET completed_at = NOW(),
                    status = 'skipped'::maintenance_status,
                    duration_ms = %s,
                    error_message = %s
                WHERE id = %s
                """,
                (duration_ms, reason, operation_id),
            )

    # =========================================================================
    # Read Operations
    # =========================================================================

    def get_operation(self, operation_id: int) -> Optional[MaintenanceHistoryItem]:
        """Get a maintenance operation by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, table_identifier, namespace, table_name, operation_type,
                       status, metrics_before, metrics_after, started_at, completed_at,
                       duration_ms, error_message, snapshots_expired, files_rewritten,
                       files_deleted, bytes_reclaimed, triggered_by, triggered_by_user_id,
                       dry_run
                FROM iceberg_maintenance_history
                WHERE id = %s
                """,
                (operation_id,),
            )
            row = cursor.fetchone()
            if row:
                return self._row_to_history_item(row)
            return None

    def get_history(
        self,
        table_identifier: Optional[str] = None,
        namespace: Optional[str] = None,
        operation_type: Optional[MaintenanceOperationType] = None,
        status: Optional[MaintenanceStatus] = None,
        dry_run: Optional[bool] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[MaintenanceHistoryItem], int]:
        """Get maintenance history with optional filters.

        Returns:
            Tuple of (list of history items, total count)
        """
        conditions: list[str] = []
        params: list[Any] = []

        if table_identifier:
            conditions.append("table_identifier = %s")
            params.append(table_identifier)

        if namespace:
            conditions.append("namespace = %s")
            params.append(namespace)

        if operation_type:
            conditions.append("operation_type = %s::maintenance_operation_type")
            params.append(operation_type.value)

        if status:
            conditions.append("status = %s::maintenance_status")
            params.append(status.value)

        if dry_run is not None:
            conditions.append("dry_run = %s")
            params.append(dry_run)

        where_clause = " AND ".join(conditions) if conditions else "TRUE"

        with self._get_cursor() as cursor:
            # Get total count
            cursor.execute(
                f"SELECT COUNT(*) as count FROM iceberg_maintenance_history WHERE {where_clause}",
                params,
            )
            total_count = cursor.fetchone()["count"]

            # Get history
            cursor.execute(
                f"""
                SELECT id, table_identifier, namespace, table_name, operation_type,
                       status, metrics_before, metrics_after, started_at, completed_at,
                       duration_ms, error_message, snapshots_expired, files_rewritten,
                       files_deleted, bytes_reclaimed, triggered_by, triggered_by_user_id,
                       dry_run
                FROM iceberg_maintenance_history
                WHERE {where_clause}
                ORDER BY started_at DESC
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            )

            items = [self._row_to_history_item(row) for row in cursor.fetchall()]
            return items, total_count

    def get_last_operation(
        self,
        table_identifier: str,
        operation_type: Optional[MaintenanceOperationType] = None,
    ) -> Optional[MaintenanceHistoryItem]:
        """Get the most recent maintenance operation for a table."""
        conditions = ["table_identifier = %s"]
        params: list[Any] = [table_identifier]

        if operation_type:
            conditions.append("operation_type = %s::maintenance_operation_type")
            params.append(operation_type.value)

        where_clause = " AND ".join(conditions)

        with self._get_cursor() as cursor:
            cursor.execute(
                f"""
                SELECT id, table_identifier, namespace, table_name, operation_type,
                       status, metrics_before, metrics_after, started_at, completed_at,
                       duration_ms, error_message, snapshots_expired, files_rewritten,
                       files_deleted, bytes_reclaimed, triggered_by, triggered_by_user_id,
                       dry_run
                FROM iceberg_maintenance_history
                WHERE {where_clause}
                ORDER BY started_at DESC
                LIMIT 1
                """,
                params,
            )
            row = cursor.fetchone()
            if row:
                return self._row_to_history_item(row)
            return None

    def get_statistics(
        self,
        table_identifier: Optional[str] = None,
        since: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Get maintenance statistics.

        Returns:
            Dictionary with operation counts and totals.
        """
        conditions: list[str] = []
        params: list[Any] = []

        if table_identifier:
            conditions.append("table_identifier = %s")
            params.append(table_identifier)

        if since:
            conditions.append("started_at >= %s")
            params.append(since)

        where_clause = " AND ".join(conditions) if conditions else "TRUE"

        with self._get_cursor() as cursor:
            # Get counts by status
            cursor.execute(
                f"""
                SELECT status, COUNT(*) as count
                FROM iceberg_maintenance_history
                WHERE {where_clause}
                GROUP BY status
                """,
                params,
            )
            status_counts = {
                "pending": 0,
                "running": 0,
                "completed": 0,
                "failed": 0,
                "skipped": 0,
            }
            for row in cursor.fetchall():
                status_counts[row["status"]] = row["count"]

            # Get totals
            cursor.execute(
                f"""
                SELECT
                    COALESCE(SUM(snapshots_expired), 0) as total_snapshots_expired,
                    COALESCE(SUM(files_rewritten), 0) as total_files_rewritten,
                    COALESCE(SUM(files_deleted), 0) as total_files_deleted,
                    COALESCE(SUM(bytes_reclaimed), 0) as total_bytes_reclaimed,
                    COUNT(*) as total_operations
                FROM iceberg_maintenance_history
                WHERE {where_clause} AND dry_run = FALSE
                """,
                params,
            )
            totals = cursor.fetchone()

            return {
                "status_counts": status_counts,
                "total_operations": totals["total_operations"],
                "total_snapshots_expired": totals["total_snapshots_expired"],
                "total_files_rewritten": totals["total_files_rewritten"],
                "total_files_deleted": totals["total_files_deleted"],
                "total_bytes_reclaimed": totals["total_bytes_reclaimed"],
            }

    # =========================================================================
    # Helper Methods
    # =========================================================================

    def _row_to_history_item(self, row: dict) -> MaintenanceHistoryItem:
        """Convert database row to MaintenanceHistoryItem model."""
        metrics_before = row["metrics_before"]
        metrics_after = row["metrics_after"]

        if isinstance(metrics_before, str):
            metrics_before = json.loads(metrics_before)
        if isinstance(metrics_after, str):
            metrics_after = json.loads(metrics_after)

        return MaintenanceHistoryItem(
            id=row["id"],
            table_identifier=row["table_identifier"],
            namespace=row["namespace"],
            table_name=row["table_name"],
            operation_type=MaintenanceOperationType(row["operation_type"]),
            status=MaintenanceStatus(row["status"]),
            metrics_before=metrics_before,
            metrics_after=metrics_after,
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            duration_ms=row["duration_ms"],
            error_message=row["error_message"],
            snapshots_expired=row["snapshots_expired"] or 0,
            files_rewritten=row["files_rewritten"] or 0,
            files_deleted=row["files_deleted"] or 0,
            bytes_reclaimed=row["bytes_reclaimed"] or 0,
            triggered_by=MaintenanceTriggerType(row["triggered_by"]),
            triggered_by_user_id=str(row["triggered_by_user_id"])
            if row["triggered_by_user_id"]
            else None,
            dry_run=row["dry_run"],
        )


# Singleton instance with thread-safe initialization
_global_repository: Optional[TableMaintenanceRepository] = None
_repository_lock = threading.Lock()


def get_table_maintenance_repository() -> Optional[TableMaintenanceRepository]:
    """Get the global table maintenance repository instance.

    Thread-safe via double-checked locking pattern.
    Returns None if the application database is not configured.
    """
    global _global_repository
    if _global_repository is None:
        with _repository_lock:
            if _global_repository is None:
                try:
                    db_uri = get_app_db_uri()
                    if db_uri:
                        _global_repository = TableMaintenanceRepository(db_uri)
                except Exception as e:
                    logger.warning(
                        f"Failed to initialize table maintenance repository: {e}"
                    )
    return _global_repository
