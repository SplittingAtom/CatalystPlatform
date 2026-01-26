"""Repository for Workload Log database operations."""

import json
import logging
from datetime import datetime
from typing import Any, Optional
from uuid import UUID

import psycopg2.extras

from core.base_repository import BaseRepository
from models.reactor import (
    LogSeverity,
    WorkloadLogEntry,
    WorkloadLogEventType,
    WorkloadLogFilter,
    WorkloadLogList,
    WorkloadLogStats,
    WorkloadLogUserStats,
)

logger = logging.getLogger(__name__)

# Register UUID adapter for psycopg2
psycopg2.extras.register_uuid()


class WorkloadLogRepository(BaseRepository):
    """Repository for workload log database operations."""

    def create_log(
        self,
        workload_id: UUID,
        event_type: WorkloadLogEventType,
        message: str,
        module: str,
        severity: LogSeverity = LogSeverity.INFO,
        user_id: Optional[UUID] = None,
        service_account_id: Optional[UUID] = None,
        details: Optional[dict[str, Any]] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        request_id: Optional[UUID] = None,
    ) -> UUID:
        """Create a new workload log entry.

        Args:
            workload_id: UUID of the workload
            event_type: Type of event being logged
            message: Human-readable log message
            module: Module that initiated the workload
            severity: Log severity level
            user_id: UUID of the user (if human user)
            service_account_id: UUID of the service account (if service account)
            details: Additional event details as JSON
            ip_address: Client IP address
            user_agent: Client user agent string
            request_id: Correlation ID for request tracing

        Returns:
            UUID of the created log entry
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO workload_logs
                (workload_id, user_id, service_account_id, module, event_type,
                 severity, message, details, ip_address, user_agent, request_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    workload_id,
                    user_id,
                    service_account_id,
                    module,
                    event_type.value,
                    severity.value,
                    message,
                    psycopg2.extras.Json(details) if details else None,
                    ip_address,
                    user_agent,
                    request_id,
                ),
            )
            row = cursor.fetchone()
            log_id = row["id"]
            logger.debug(f"Created workload log: {log_id} for workload {workload_id}")
            return log_id

    def list_logs(
        self,
        filters: WorkloadLogFilter,
        page: int = 1,
        page_size: int = 50,
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> WorkloadLogList:
        """List workload logs with filtering and pagination.

        Args:
            filters: Filter criteria
            page: Page number (1-indexed)
            page_size: Number of items per page
            sort_by: Field to sort by
            sort_order: Sort order (asc/desc)

        Returns:
            Paginated list of workload logs
        """
        conditions, params = self._build_filter_conditions(filters)
        where_clause = " AND ".join(conditions) if conditions else "1=1"

        # Validate sort_by to prevent SQL injection
        allowed_sort_fields = {"created_at", "event_type", "severity", "module"}
        if sort_by not in allowed_sort_fields:
            sort_by = "created_at"
        sort_order = "DESC" if sort_order.lower() == "desc" else "ASC"

        with self._get_cursor() as cursor:
            # Count query
            cursor.execute(
                f"SELECT COUNT(*) as count FROM workload_logs wl WHERE {where_clause}",
                params,
            )
            total = cursor.fetchone()["count"]

            # Data query with joins
            offset = (page - 1) * page_size
            cursor.execute(
                f"""
                SELECT
                    wl.id, wl.workload_id, wl.user_id, u.email as user_email,
                    wl.service_account_id, sa.name as service_account_name,
                    wl.module, wl.event_type, wl.severity, wl.message,
                    wl.details, wl.ip_address::text as ip_address, wl.request_id, wl.created_at
                FROM workload_logs wl
                LEFT JOIN users u ON wl.user_id = u.id
                LEFT JOIN service_accounts sa ON wl.service_account_id = sa.id
                WHERE {where_clause}
                ORDER BY wl.{sort_by} {sort_order}
                LIMIT %s OFFSET %s
                """,
                params + [page_size, offset],
            )

            items = []
            for row in cursor.fetchall():
                # Convert row to dict and handle enum conversion
                item_dict = dict(row)
                item_dict["event_type"] = WorkloadLogEventType(item_dict["event_type"])
                item_dict["severity"] = LogSeverity(item_dict["severity"])
                items.append(WorkloadLogEntry(**item_dict))

            total_pages = (total + page_size - 1) // page_size if total > 0 else 1

            return WorkloadLogList(
                items=items,
                total=total,
                page=page,
                page_size=page_size,
                total_pages=total_pages,
            )

    def get_logs_for_workload(
        self,
        workload_id: UUID,
        limit: int = 100,
    ) -> list[WorkloadLogEntry]:
        """Get all log entries for a specific workload.

        Args:
            workload_id: UUID of the workload
            limit: Maximum number of entries to return

        Returns:
            List of log entries, sorted by creation time ascending
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    wl.id, wl.workload_id, wl.user_id, u.email as user_email,
                    wl.service_account_id, sa.name as service_account_name,
                    wl.module, wl.event_type, wl.severity, wl.message,
                    wl.details, wl.ip_address::text as ip_address, wl.request_id, wl.created_at
                FROM workload_logs wl
                LEFT JOIN users u ON wl.user_id = u.id
                LEFT JOIN service_accounts sa ON wl.service_account_id = sa.id
                WHERE wl.workload_id = %s
                ORDER BY wl.created_at ASC
                LIMIT %s
                """,
                (workload_id, limit),
            )

            items = []
            for row in cursor.fetchall():
                item_dict = dict(row)
                item_dict["event_type"] = WorkloadLogEventType(item_dict["event_type"])
                item_dict["severity"] = LogSeverity(item_dict["severity"])
                items.append(WorkloadLogEntry(**item_dict))

            return items

    def get_stats(self, filters: WorkloadLogFilter) -> WorkloadLogStats:
        """Get aggregated statistics for workload logs.

        Args:
            filters: Filter criteria

        Returns:
            Aggregated statistics
        """
        conditions, params = self._build_filter_conditions(filters)
        where_clause = " AND ".join(conditions) if conditions else "1=1"

        with self._get_cursor() as cursor:
            # Total count
            cursor.execute(
                f"SELECT COUNT(*) as count FROM workload_logs wl WHERE {where_clause}",
                params,
            )
            total_events = cursor.fetchone()["count"]

            # By event type
            cursor.execute(
                f"""
                SELECT event_type, COUNT(*) as count
                FROM workload_logs wl
                WHERE {where_clause}
                GROUP BY event_type
                ORDER BY count DESC
                """,
                params,
            )
            by_event_type = {row["event_type"]: row["count"] for row in cursor.fetchall()}

            # By severity
            cursor.execute(
                f"""
                SELECT severity, COUNT(*) as count
                FROM workload_logs wl
                WHERE {where_clause}
                GROUP BY severity
                ORDER BY count DESC
                """,
                params,
            )
            by_severity = {row["severity"]: row["count"] for row in cursor.fetchall()}

            # By module
            cursor.execute(
                f"""
                SELECT module, COUNT(*) as count
                FROM workload_logs wl
                WHERE {where_clause}
                GROUP BY module
                ORDER BY count DESC
                """,
                params,
            )
            by_module = {row["module"]: row["count"] for row in cursor.fetchall()}

            # By user (top 10)
            cursor.execute(
                f"""
                SELECT wl.user_id, u.email, COUNT(*) as count
                FROM workload_logs wl
                LEFT JOIN users u ON wl.user_id = u.id
                WHERE {where_clause} AND wl.user_id IS NOT NULL
                GROUP BY wl.user_id, u.email
                ORDER BY count DESC
                LIMIT 10
                """,
                params,
            )
            by_user = [
                WorkloadLogUserStats(
                    user_id=row["user_id"],
                    email=row["email"],
                    count=row["count"],
                )
                for row in cursor.fetchall()
            ]

            # Time range
            cursor.execute(
                f"""
                SELECT MIN(wl.created_at) as from_date, MAX(wl.created_at) as to_date
                FROM workload_logs wl
                WHERE {where_clause}
                """,
                params,
            )
            time_row = cursor.fetchone()

            return WorkloadLogStats(
                total_events=total_events,
                by_event_type=by_event_type,
                by_severity=by_severity,
                by_module=by_module,
                by_user=by_user,
                time_range={
                    "from": time_row["from_date"],
                    "to": time_row["to_date"],
                },
            )

    def _build_filter_conditions(
        self, filters: WorkloadLogFilter
    ) -> tuple[list[str], list[Any]]:
        """Build SQL WHERE conditions from filter object.

        Args:
            filters: Filter criteria

        Returns:
            Tuple of (conditions list, params list)
        """
        conditions = []
        params: list[Any] = []

        if filters.user_id:
            conditions.append("wl.user_id = %s")
            params.append(filters.user_id)

        if filters.module:
            conditions.append("wl.module = %s")
            params.append(filters.module)

        if filters.workload_id:
            conditions.append("wl.workload_id = %s")
            params.append(filters.workload_id)

        if filters.event_types:
            conditions.append("wl.event_type = ANY(%s)")
            params.append([e.value for e in filters.event_types])

        if filters.severities:
            conditions.append("wl.severity = ANY(%s)")
            params.append([s.value for s in filters.severities])

        if filters.from_date:
            conditions.append("wl.created_at >= %s")
            params.append(filters.from_date)

        if filters.to_date:
            conditions.append("wl.created_at <= %s")
            params.append(filters.to_date)

        if filters.search:
            conditions.append(
                "(wl.message ILIKE %s OR wl.details::text ILIKE %s)"
            )
            search_pattern = f"%{filters.search}%"
            params.extend([search_pattern, search_pattern])

        return conditions, params

    def cleanup_old_logs(self, retention_days: int = 90) -> dict[str, int]:
        """Clean up logs older than retention period.

        Args:
            retention_days: Number of days to retain logs

        Returns:
            Dict with counts of logs_deleted and stats_created
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM cleanup_old_workload_logs(%s)",
                (retention_days,),
            )
            row = cursor.fetchone()
            result = {
                "logs_deleted": row["logs_deleted"] if row else 0,
                "stats_created": row["stats_created"] if row else 0,
            }
            if result["logs_deleted"] > 0:
                logger.info(
                    f"Cleaned up {result['logs_deleted']} old workload logs, "
                    f"created {result['stats_created']} stat entries"
                )
            return result
