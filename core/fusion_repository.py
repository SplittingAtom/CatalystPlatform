from __future__ import annotations

"""Repository for Fusion Tables database operations.

Fusion Tables are stored in the Iceberg Catalog DB (port 5432),
alongside the Iceberg metadata tables.
"""

import logging
from typing import Any, Optional
from uuid import UUID

from core.base_repository import BaseRepository
from models.fusion import (
    CompactionHistoryItem,
    CompactionStatus,
    FusionTable,
    FusionTableCreate,
    FusionTableListResponse,
    FusionTableUpdate,
)

logger = logging.getLogger(__name__)


class FusionRepository(BaseRepository):
    """Repository for Fusion Table CRUD operations."""

    def __init__(self, connection_string: str = None):
        super().__init__(connection_string, pool_type="catalog_db")

    def create(self, req: FusionTableCreate, hot_tier_path: str, created_by: Optional[UUID] = None) -> FusionTable:
        """Create a new Fusion Table record."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO fusion_tables (
                    catalog_name, namespace, table_name, hot_tier_path,
                    compaction_strategy, row_threshold, time_threshold_hours,
                    target_file_size_mb, created_by
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    req.catalog,
                    req.namespace,
                    req.table_name,
                    hot_tier_path,
                    req.compaction_strategy.value,
                    req.row_threshold,
                    req.time_threshold_hours,
                    req.target_file_size_mb,
                    str(created_by) if created_by else None,
                ),
            )
            row = cursor.fetchone()
            return _row_to_fusion_table(row)

    def get(self, fusion_id: UUID) -> Optional[FusionTable]:
        """Get a Fusion Table by ID."""
        with self._get_cursor() as cursor:
            cursor.execute("SELECT * FROM fusion_tables WHERE id = %s", (str(fusion_id),))
            row = cursor.fetchone()
            return _row_to_fusion_table(row) if row else None

    def get_by_identifier(self, catalog: str, namespace: str, table_name: str) -> Optional[FusionTable]:
        """Get a Fusion Table by catalog.namespace.table_name."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT * FROM fusion_tables
                WHERE catalog_name = %s AND namespace = %s AND table_name = %s
                """,
                (catalog, namespace, table_name),
            )
            row = cursor.fetchone()
            return _row_to_fusion_table(row) if row else None

    def update(self, fusion_id: UUID, update: FusionTableUpdate) -> Optional[FusionTable]:
        """Update compaction settings for a Fusion Table."""
        set_clauses = []
        params: list[Any] = []

        if update.compaction_strategy is not None:
            set_clauses.append("compaction_strategy = %s")
            params.append(update.compaction_strategy.value)
        if update.row_threshold is not None:
            set_clauses.append("row_threshold = %s")
            params.append(update.row_threshold)
        if update.time_threshold_hours is not None:
            set_clauses.append("time_threshold_hours = %s")
            params.append(update.time_threshold_hours)
        if update.target_file_size_mb is not None:
            set_clauses.append("target_file_size_mb = %s")
            params.append(update.target_file_size_mb)

        if not set_clauses:
            return self.get(fusion_id)

        set_clauses.append("updated_at = NOW()")
        params.append(str(fusion_id))

        with self._get_cursor() as cursor:
            cursor.execute(
                f"UPDATE fusion_tables SET {', '.join(set_clauses)} WHERE id = %s RETURNING *",
                params,
            )
            row = cursor.fetchone()
            return _row_to_fusion_table(row) if row else None

    def delete(self, fusion_id: UUID) -> bool:
        """Delete a Fusion Table (CASCADE deletes compaction history)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM fusion_tables WHERE id = %s RETURNING id",
                (str(fusion_id),),
            )
            return cursor.fetchone() is not None

    def list(
        self,
        catalog: Optional[str] = None,
        namespace: Optional[str] = None,
        page: int = 1,
        limit: int = 20,
    ) -> FusionTableListResponse:
        """List Fusion Tables with optional filters."""
        conditions = []
        params: list[Any] = []

        if catalog:
            conditions.append("catalog_name = %s")
            params.append(catalog)
        if namespace:
            conditions.append("namespace = %s")
            params.append(namespace)

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        with self._get_cursor() as cursor:
            cursor.execute(f"SELECT COUNT(*) FROM fusion_tables {where_clause}", params)
            total = cursor.fetchone()["count"]

            offset = (page - 1) * limit
            cursor.execute(
                f"""
                SELECT * FROM fusion_tables {where_clause}
                ORDER BY created_at DESC
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            )
            rows = cursor.fetchall()

            return FusionTableListResponse(
                tables=[_row_to_fusion_table(r) for r in rows],
                total=total,
                page=page,
                limit=limit,
                has_more=(page * limit) < total,
            )

    def increment_hot_metrics(self, fusion_id: UUID, row_delta: int, size_delta: int) -> None:
        """Increment hot tier metrics after ingestion."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE fusion_tables
                SET hot_row_count = hot_row_count + %s,
                    hot_size_bytes = hot_size_bytes + %s,
                    hot_oldest_timestamp = COALESCE(hot_oldest_timestamp, NOW()),
                    updated_at = NOW()
                WHERE id = %s
                """,
                (row_delta, size_delta, str(fusion_id)),
            )

    def reset_hot_metrics(self, fusion_id: UUID) -> None:
        """Reset hot tier metrics after compaction."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE fusion_tables
                SET hot_row_count = 0,
                    hot_size_bytes = 0,
                    hot_oldest_timestamp = NULL,
                    last_compaction_at = NOW(),
                    updated_at = NOW()
                WHERE id = %s
                """,
                (str(fusion_id),),
            )

    def record_compaction_start(self, fusion_table_id: UUID) -> UUID:
        """Record the start of a compaction run. Returns the compaction history ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO compaction_history (fusion_table_id, status)
                VALUES (%s, %s)
                RETURNING id
                """,
                (str(fusion_table_id), CompactionStatus.RUNNING.value),
            )
            return cursor.fetchone()["id"]

    def record_compaction_end(
        self,
        compaction_id: UUID,
        status: CompactionStatus,
        rows_compacted: int = 0,
        parquet_bytes: int = 0,
        parquet_path: Optional[str] = None,
        duration_ms: int = 0,
        error_message: Optional[str] = None,
    ) -> None:
        """Record the completion of a compaction run."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE compaction_history
                SET completed_at = NOW(),
                    status = %s,
                    rows_compacted = %s,
                    parquet_bytes = %s,
                    parquet_path = %s,
                    duration_ms = %s,
                    error_message = %s
                WHERE id = %s
                """,
                (
                    status.value,
                    rows_compacted,
                    parquet_bytes,
                    parquet_path,
                    duration_ms,
                    error_message,
                    str(compaction_id),
                ),
            )

    def list_all_identifiers(self) -> dict[str, str]:
        """Return dict mapping 'catalog.namespace.table' -> hot_tier_path.

        Lightweight query used by the query engine to detect which tables
        have a Fusion hot tier that needs merging.
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT catalog_name, namespace, table_name, hot_tier_path FROM fusion_tables"
            )
            result = {}
            for row in cursor.fetchall():
                key = f"{row['catalog_name']}.{row['namespace']}.{row['table_name']}"
                result[key] = row["hot_tier_path"]
            return result

    def list_due_for_compaction(self) -> list[FusionTable]:
        """Return fusion tables that meet their compaction thresholds.

        Uses SQL-level filtering to avoid loading all tables into memory.
        Each table's own compaction_strategy, row_threshold, and
        time_threshold_hours settings are evaluated server-side.
        """
        with self._get_cursor() as cursor:
            cursor.execute("""
                SELECT * FROM fusion_tables
                WHERE hot_row_count > 0
                AND (
                    (compaction_strategy = 'row_count'
                        AND hot_row_count >= row_threshold)
                    OR (compaction_strategy = 'time_based'
                        AND hot_oldest_timestamp IS NOT NULL
                        AND hot_oldest_timestamp <= NOW() - MAKE_INTERVAL(hours => time_threshold_hours))
                    OR (compaction_strategy = 'both' AND (
                        hot_row_count >= row_threshold
                        OR (hot_oldest_timestamp IS NOT NULL
                            AND hot_oldest_timestamp <= NOW() - MAKE_INTERVAL(hours => time_threshold_hours))
                    ))
                )
            """)
            return [_row_to_fusion_table(row) for row in cursor.fetchall()]

    def get_compaction_history(self, fusion_table_id: UUID, limit: int = 20) -> list[CompactionHistoryItem]:
        """Get compaction history for a Fusion Table."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT * FROM compaction_history
                WHERE fusion_table_id = %s
                ORDER BY started_at DESC
                LIMIT %s
                """,
                (str(fusion_table_id), limit),
            )
            return [
                CompactionHistoryItem(
                    id=row["id"],
                    fusion_table_id=row["fusion_table_id"],
                    started_at=row["started_at"],
                    completed_at=row["completed_at"],
                    status=CompactionStatus(row["status"]),
                    rows_compacted=row["rows_compacted"],
                    parquet_bytes=row["parquet_bytes"],
                    parquet_path=row["parquet_path"],
                    error_message=row["error_message"],
                    duration_ms=row["duration_ms"],
                )
                for row in cursor.fetchall()
            ]


def _row_to_fusion_table(row: dict) -> FusionTable:
    """Convert a database row to a FusionTable model."""
    return FusionTable(
        id=row["id"],
        catalog_name=row["catalog_name"],
        namespace=row["namespace"],
        table_name=row["table_name"],
        hot_tier_path=row["hot_tier_path"],
        hot_row_count=row["hot_row_count"],
        hot_size_bytes=row["hot_size_bytes"],
        hot_oldest_timestamp=row["hot_oldest_timestamp"],
        compaction_strategy=row["compaction_strategy"],
        row_threshold=row["row_threshold"],
        time_threshold_hours=row["time_threshold_hours"],
        target_file_size_mb=row["target_file_size_mb"],
        last_compaction_at=row["last_compaction_at"],
        created_by=row["created_by"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )
