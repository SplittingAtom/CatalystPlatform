"""Repository for Query History database operations."""

from __future__ import annotations

import json
import logging
from typing import Any, Optional
from uuid import UUID

from core.base_repository import BaseRepository
from models.query_history import (
    DailyQueryCount,
    QueryAnalytics,
    QueryFrequencyItem,
    QueryHistoryCreate,
    QueryHistoryListFilters,
    QueryHistoryListResponse,
    QueryHistoryResponse,
)

logger = logging.getLogger(__name__)


class QueryHistoryRepository(BaseRepository):
    """Repository for query history CRUD operations."""

    def create(self, item: QueryHistoryCreate, user_id: UUID) -> QueryHistoryResponse:
        """Record a single query execution."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO query_history
                    (user_id, sql, status, row_count, duration_ms,
                     error_message, backend, tables_referenced, executed_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, NOW()))
                RETURNING id, user_id, sql, status, row_count, duration_ms,
                          error_message, backend, tables_referenced,
                          executed_at, created_at
                """,
                (
                    str(user_id),
                    item.sql,
                    item.status.value,
                    item.row_count,
                    item.duration_ms,
                    item.error_message,
                    item.backend,
                    json.dumps(item.tables_referenced),
                    item.executed_at.isoformat() if item.executed_at else None,
                ),
            )
            row = cursor.fetchone()
            return self._row_to_response(row)

    def bulk_create(
        self, items: list[QueryHistoryCreate], user_id: UUID
    ) -> int:
        """Bulk import history entries. Returns count of inserted rows."""
        if not items:
            return 0

        with self._get_cursor() as cursor:
            values = []
            params: list[Any] = []
            for item in items:
                values.append(
                    "(%s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, NOW()))"
                )
                params.extend([
                    str(user_id),
                    item.sql,
                    item.status.value,
                    item.row_count,
                    item.duration_ms,
                    item.error_message,
                    item.backend,
                    json.dumps(item.tables_referenced),
                    item.executed_at.isoformat() if item.executed_at else None,
                ])

            sql = f"""
                INSERT INTO query_history
                    (user_id, sql, status, row_count, duration_ms,
                     error_message, backend, tables_referenced, executed_at)
                VALUES {', '.join(values)}
            """
            cursor.execute(sql, params)
            return cursor.rowcount

    def list(
        self, filters: QueryHistoryListFilters, user_id: UUID
    ) -> QueryHistoryListResponse:
        """List query history with filters and pagination."""
        where_clauses = ["user_id = %s"]
        params: list[Any] = [str(user_id)]

        self._apply_filters(filters, where_clauses, params)

        where_sql = " AND ".join(where_clauses)

        # Validate sort fields
        allowed_sort = {"executed_at", "duration_ms", "status", "row_count"}
        sort_by = filters.sort_by if filters.sort_by in allowed_sort else "executed_at"
        sort_order = "ASC" if filters.sort_order.lower() == "asc" else "DESC"

        # Count total
        with self._get_cursor() as cursor:
            cursor.execute(
                f"SELECT COUNT(*) as count FROM query_history WHERE {where_sql}",
                params,
            )
            total = cursor.fetchone()["count"]

        # Fetch page
        offset = (filters.page - 1) * filters.limit
        with self._get_cursor() as cursor:
            cursor.execute(
                f"""
                SELECT id, user_id, sql, status, row_count, duration_ms,
                       error_message, backend, tables_referenced,
                       executed_at, created_at
                FROM query_history
                WHERE {where_sql}
                ORDER BY {sort_by} {sort_order}
                LIMIT %s OFFSET %s
                """,
                [*params, filters.limit, offset],
            )
            rows = cursor.fetchall()

        items = [self._row_to_response(row) for row in rows]
        return QueryHistoryListResponse(
            items=items,
            total=total,
            page=filters.page,
            limit=filters.limit,
            has_more=(offset + filters.limit) < total,
        )

    def get(self, entry_id: UUID, user_id: UUID) -> Optional[QueryHistoryResponse]:
        """Get a single history entry."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, user_id, sql, status, row_count, duration_ms,
                       error_message, backend, tables_referenced,
                       executed_at, created_at
                FROM query_history
                WHERE id = %s AND user_id = %s
                """,
                (str(entry_id), str(user_id)),
            )
            row = cursor.fetchone()
            return self._row_to_response(row) if row else None

    def delete(self, entry_id: UUID, user_id: UUID) -> bool:
        """Delete a single history entry. Returns True if deleted."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM query_history WHERE id = %s AND user_id = %s",
                (str(entry_id), str(user_id)),
            )
            return cursor.rowcount > 0

    def clear_all(self, user_id: UUID) -> int:
        """Delete all history for a user. Returns count deleted."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM query_history WHERE user_id = %s",
                (str(user_id),),
            )
            return cursor.rowcount

    def get_analytics(self, user_id: UUID, days: int = 30) -> QueryAnalytics:
        """Get analytics summary for a user's query history."""
        with self._get_cursor() as cursor:
            # Basic counts
            cursor.execute(
                """
                SELECT
                    COUNT(*) as total,
                    COUNT(*) FILTER (WHERE status = 'success') as success_count,
                    COUNT(*) FILTER (WHERE status = 'error') as error_count,
                    AVG(duration_ms) FILTER (WHERE duration_ms IS NOT NULL) as avg_duration
                FROM query_history
                WHERE user_id = %s
                  AND executed_at >= NOW() - INTERVAL '%s days'
                """,
                (str(user_id), days),
            )
            stats = cursor.fetchone()

            # Most frequent queries
            cursor.execute(
                """
                SELECT sql,
                       COUNT(*) as execution_count,
                       MAX(executed_at) as last_executed,
                       AVG(duration_ms) as avg_duration_ms
                FROM query_history
                WHERE user_id = %s
                  AND executed_at >= NOW() - INTERVAL '%s days'
                GROUP BY sql
                ORDER BY execution_count DESC
                LIMIT 10
                """,
                (str(user_id), days),
            )
            frequent_rows = cursor.fetchall()

            # Slowest queries
            cursor.execute(
                """
                SELECT id, user_id, sql, status, row_count, duration_ms,
                       error_message, backend, tables_referenced,
                       executed_at, created_at
                FROM query_history
                WHERE user_id = %s
                  AND executed_at >= NOW() - INTERVAL '%s days'
                  AND duration_ms IS NOT NULL
                ORDER BY duration_ms DESC
                LIMIT 10
                """,
                (str(user_id), days),
            )
            slowest_rows = cursor.fetchall()

            # Queries per day
            cursor.execute(
                """
                SELECT DATE(executed_at) as date, COUNT(*) as count
                FROM query_history
                WHERE user_id = %s
                  AND executed_at >= NOW() - INTERVAL '%s days'
                GROUP BY DATE(executed_at)
                ORDER BY date
                """,
                (str(user_id), days),
            )
            daily_rows = cursor.fetchall()

        most_frequent = [
            QueryFrequencyItem(
                sql=row["sql"],
                execution_count=row["execution_count"],
                last_executed=row["last_executed"],
                avg_duration_ms=float(row["avg_duration_ms"])
                if row["avg_duration_ms"]
                else None,
            )
            for row in frequent_rows
        ]

        slowest = [self._row_to_response(row) for row in slowest_rows]

        queries_per_day = [
            DailyQueryCount(date=str(row["date"]), count=row["count"])
            for row in daily_rows
        ]

        return QueryAnalytics(
            total_queries=stats["total"],
            success_count=stats["success_count"],
            error_count=stats["error_count"],
            avg_duration_ms=float(stats["avg_duration"])
            if stats["avg_duration"]
            else None,
            most_frequent=most_frequent,
            slowest=slowest,
            queries_per_day=queries_per_day,
        )

    def export_all(
        self, filters: QueryHistoryListFilters, user_id: UUID
    ) -> list[dict]:
        """Export all matching entries (no pagination limit)."""
        where_clauses = ["user_id = %s"]
        params: list[Any] = [str(user_id)]

        self._apply_filters(filters, where_clauses, params)

        where_sql = " AND ".join(where_clauses)
        sort_order = "ASC" if filters.sort_order.lower() == "asc" else "DESC"

        with self._get_cursor() as cursor:
            cursor.execute(
                f"""
                SELECT id, sql, status, row_count, duration_ms,
                       error_message, backend, tables_referenced,
                       executed_at, created_at
                FROM query_history
                WHERE {where_sql}
                ORDER BY executed_at {sort_order}
                """,
                params,
            )
            return [dict(row) for row in cursor.fetchall()]

    def _apply_filters(
        self,
        filters: QueryHistoryListFilters,
        where_clauses: list[str],
        params: list[Any],
    ) -> None:
        """Apply common filters to WHERE clauses."""
        if filters.search:
            where_clauses.append(
                "to_tsvector('english', sql) @@ plainto_tsquery('english', %s)"
            )
            params.append(filters.search)

        if filters.status:
            where_clauses.append("status = %s")
            params.append(filters.status.value)

        if filters.date_from:
            where_clauses.append("executed_at >= %s")
            params.append(filters.date_from.isoformat())

        if filters.date_to:
            where_clauses.append("executed_at <= %s")
            params.append(filters.date_to.isoformat())

        if filters.min_duration_ms is not None:
            where_clauses.append("duration_ms >= %s")
            params.append(filters.min_duration_ms)

        if filters.max_duration_ms is not None:
            where_clauses.append("duration_ms <= %s")
            params.append(filters.max_duration_ms)

        if filters.table_filter:
            where_clauses.append("tables_referenced @> %s::jsonb")
            params.append(json.dumps([filters.table_filter]))

        if filters.backend:
            where_clauses.append("backend = %s")
            params.append(filters.backend)

    @staticmethod
    def _row_to_response(row: dict) -> QueryHistoryResponse:
        """Convert a database row to a response model."""
        tables = row.get("tables_referenced", [])
        if isinstance(tables, str):
            tables = json.loads(tables)
        return QueryHistoryResponse(
            id=row["id"],
            user_id=row["user_id"],
            sql=row["sql"],
            status=row["status"],
            row_count=row.get("row_count"),
            duration_ms=row.get("duration_ms"),
            error_message=row.get("error_message"),
            backend=row.get("backend", "duckdb"),
            tables_referenced=tables or [],
            executed_at=row["executed_at"],
            created_at=row["created_at"],
        )
