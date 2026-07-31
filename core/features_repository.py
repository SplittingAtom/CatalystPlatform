"""Repository for the Feature Store registry (app DB, public schema).

Tables: feature_entities, feature_views, training_datasets — created by
docker/supabase/migrations/feature_store_registry.sql (CAT-132).
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from core.base_repository import BaseRepository

logger = logging.getLogger(__name__)

_VIEW_SELECT = """
    SELECT v.id, v.name, e.name AS entity, v.entity_id, e.key_columns,
           v.table_namespace, v.table_name, v.event_time_column,
           v.feature_columns, v.ttl_seconds, v.description, v.owner,
           v.tags, v.online_enabled, v.created_at, v.updated_at
    FROM feature_views v
    JOIN feature_entities e ON e.id = v.entity_id
"""


class FeaturesRepository(BaseRepository):
    """CRUD for feature entities and feature views."""

    # -- entities -----------------------------------------------------------

    def create_entity(
        self,
        name: str,
        description: Optional[str],
        key_columns: list[str],
        created_by: str,
    ) -> dict[str, Any]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO feature_entities (name, description, key_columns, created_by)
                VALUES (%s, %s, %s, %s)
                RETURNING id, name, description, key_columns, created_by, created_at
                """,
                (name, description, json.dumps(key_columns), created_by),
            )
            return dict(cursor.fetchone())

    def list_entities(self) -> list[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT e.id, e.name, e.description, e.key_columns, e.created_by,
                       e.created_at, COUNT(v.id) AS feature_view_count
                FROM feature_entities e
                LEFT JOIN feature_views v ON v.entity_id = e.id
                GROUP BY e.id
                ORDER BY e.name
                """
            )
            return [dict(r) for r in cursor.fetchall()]

    def get_entity(self, name: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT e.id, e.name, e.description, e.key_columns, e.created_by,
                       e.created_at, COUNT(v.id) AS feature_view_count
                FROM feature_entities e
                LEFT JOIN feature_views v ON v.entity_id = e.id
                WHERE e.name = %s
                GROUP BY e.id
                """,
                (name,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_entity_detail(self, name: str) -> Optional[dict[str, Any]]:
        """Entity + its views + its datasets in ONE pool checkout (perf:
        the entity panel's critical path — three sequential checkouts cost
        more than the ~1ms queries themselves)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT e.id, e.name, e.description, e.key_columns, e.created_by,
                       e.created_at, COUNT(v.id) AS feature_view_count
                FROM feature_entities e
                LEFT JOIN feature_views v ON v.entity_id = e.id
                WHERE e.name = %s
                GROUP BY e.id
                """,
                (name,),
            )
            entity = cursor.fetchone()
            if not entity:
                return None
            cursor.execute(
                _VIEW_SELECT + " WHERE e.name = %s ORDER BY v.name", (name,)
            )
            views = [dict(r) for r in cursor.fetchall()]
            cursor.execute(
                """
                SELECT DISTINCT d.id, d.name, d.output, d.status, d.row_count,
                       d.created_by, d.created_at
                FROM training_datasets d
                CROSS JOIN LATERAL jsonb_array_elements(d.feature_view_refs) AS ref
                JOIN feature_views v ON v.id = (ref ->> 'view_id')::uuid
                JOIN feature_entities e ON e.id = v.entity_id
                WHERE e.name = %s
                ORDER BY d.created_at DESC
                """,
                (name,),
            )
            datasets = [dict(r) for r in cursor.fetchall()]
        return {"entity": dict(entity), "views": views, "datasets": datasets}

    def delete_entity(self, name: str) -> bool:
        """Delete an entity with no feature views. Returns False when the
        entity is absent; raises ValueError when views still reference it."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT e.id, COUNT(v.id) AS view_count
                FROM feature_entities e
                LEFT JOIN feature_views v ON v.entity_id = e.id
                WHERE e.name = %s
                GROUP BY e.id
                """,
                (name,),
            )
            row = cursor.fetchone()
            if not row:
                return False
            if row["view_count"]:
                raise ValueError(
                    f"entity '{name}' still has {row['view_count']} feature view(s)"
                )
            cursor.execute("DELETE FROM feature_entities WHERE id = %s", (row["id"],))
            return True

    # -- feature views ------------------------------------------------------

    def create_view(
        self,
        name: str,
        entity_id: str,
        table_namespace: str,
        table_name: str,
        event_time_column: str,
        feature_columns: list[dict[str, Any]],
        ttl_seconds: Optional[int],
        description: Optional[str],
        owner: Optional[str],
        tags: list[str],
    ) -> dict[str, Any]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO feature_views
                    (name, entity_id, table_namespace, table_name,
                     event_time_column, feature_columns, ttl_seconds,
                     description, owner, tags)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    name,
                    entity_id,
                    table_namespace,
                    table_name,
                    event_time_column,
                    json.dumps(feature_columns),
                    ttl_seconds,
                    description,
                    owner,
                    json.dumps(tags),
                ),
            )
        created = self.get_view(name)
        assert created is not None
        return created

    def get_view(self, name: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(_VIEW_SELECT + " WHERE v.name = %s", (name,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def list_views(
        self,
        entity: Optional[str] = None,
        table_namespace: Optional[str] = None,
        table_name: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        conditions: list[str] = []
        params: list[Any] = []
        if entity:
            conditions.append("e.name = %s")
            params.append(entity)
        if table_namespace:
            conditions.append("v.table_namespace = %s")
            params.append(table_namespace)
        if table_name:
            conditions.append("v.table_name = %s")
            params.append(table_name)
        where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
        with self._get_cursor() as cursor:
            cursor.execute(_VIEW_SELECT + where + " ORDER BY v.name", params)
            return [dict(r) for r in cursor.fetchall()]

    def update_view(self, name: str, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Update whitelisted columns; returns the updated row or None."""
        column_sql = {
            "event_time_column": "event_time_column = %s",
            "feature_columns": "feature_columns = %s",
            "ttl_seconds": "ttl_seconds = %s",
            "description": "description = %s",
            "owner": "owner = %s",
            "tags": "tags = %s",
        }
        sets: list[str] = []
        params: list[Any] = []
        for key, value in fields.items():
            if key not in column_sql:
                raise ValueError(f"non-updatable field: {key}")
            sets.append(column_sql[key])
            params.append(json.dumps(value) if key in ("feature_columns", "tags") else value)
        if not sets:
            return self.get_view(name)
        params.append(name)
        with self._get_cursor() as cursor:
            cursor.execute(
                f"UPDATE feature_views SET {', '.join(sets)} WHERE name = %s RETURNING id",
                params,
            )
            if cursor.fetchone() is None:
                return None
        return self.get_view(name)

    def delete_view(self, name: str) -> Optional[dict[str, Any]]:
        """Delete a view; returns the deleted row (for projection cleanup)."""
        existing = self.get_view(name)
        if existing is None:
            return None
        with self._get_cursor() as cursor:
            cursor.execute("DELETE FROM feature_views WHERE name = %s", (name,))
        return existing

    def search_views(self, text: str) -> list[dict[str, Any]]:
        """Substring search across view name/description/tags/columns and
        entity name (MCP search_features; semantic search arrives with
        roadmap #7)."""
        pattern = f"%{text}%"
        with self._get_cursor() as cursor:
            cursor.execute(
                _VIEW_SELECT
                + """
                WHERE v.name ILIKE %s
                   OR v.description ILIKE %s
                   OR e.name ILIKE %s
                   OR v.feature_columns::text ILIKE %s
                   OR v.tags::text ILIKE %s
                ORDER BY v.name
                """,
                (pattern, pattern, pattern, pattern, pattern),
            )
            return [dict(r) for r in cursor.fetchall()]

    def list_table_badges(self) -> list[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT v.table_namespace, v.table_name, v.name AS view_name,
                       e.name AS entity_name
                FROM feature_views v
                JOIN feature_entities e ON e.id = v.entity_id
                ORDER BY v.table_namespace, v.table_name
                """
            )
            return [dict(r) for r in cursor.fetchall()]

    def count_training_datasets_using_view(self, view_id: str) -> int:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT COUNT(*) AS n FROM training_datasets
                WHERE feature_view_refs @> %s::jsonb
                """,
                (json.dumps([{"view_id": str(view_id)}]),),
            )
            return int(cursor.fetchone()["n"])

    # -- training datasets (P2) --------------------------------------------

    _DATASET_SELECT = """
        SELECT id, name, spine, feature_view_refs, snapshot_pins, output,
               status, row_count, error_message, build_report, build_job_id,
               created_by, created_at, updated_at, completed_at
        FROM training_datasets
    """

    def create_dataset(
        self,
        name: str,
        spine: dict[str, Any],
        feature_view_refs: list[dict[str, Any]],
        output: dict[str, Any],
        created_by: str,
    ) -> dict[str, Any]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO training_datasets
                    (name, spine, feature_view_refs, snapshot_pins, output,
                     status, created_by)
                VALUES (%s, %s, %s, '{}', %s, 'pending', %s)
                RETURNING id
                """,
                (
                    name,
                    json.dumps(spine),
                    json.dumps(feature_view_refs),
                    json.dumps(output),
                    created_by,
                ),
            )
            dataset_id = cursor.fetchone()["id"]
        created = self.get_dataset(str(dataset_id))
        assert created is not None
        return created

    def get_dataset(self, dataset_id: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(self._DATASET_SELECT + " WHERE id = %s", (dataset_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_dataset_status(self, dataset_id: str) -> Optional[str]:
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT status FROM training_datasets WHERE id = %s", (dataset_id,)
            )
            row = cursor.fetchone()
            return row["status"] if row else None

    def list_datasets(self, status: Optional[str] = None) -> list[dict[str, Any]]:
        where = " WHERE status = %s" if status else ""
        params = [status] if status else []
        with self._get_cursor() as cursor:
            cursor.execute(
                self._DATASET_SELECT + where + " ORDER BY created_at DESC", params
            )
            return [dict(r) for r in cursor.fetchall()]

    def list_datasets_for_output_table(
        self, namespace: str, table: str
    ) -> list[dict[str, Any]]:
        """Datasets that landed in a given output table (lineage panel)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                self._DATASET_SELECT + " WHERE output @> %s::jsonb ORDER BY created_at DESC",
                (json.dumps({"namespace": namespace, "table": table}),),
            )
            return [dict(r) for r in cursor.fetchall()]

    def update_dataset(
        self, dataset_id: str, fields: dict[str, Any]
    ) -> Optional[dict[str, Any]]:
        """Update whitelisted build-bookkeeping columns."""
        column_sql = {
            "status": "status = %s",
            "row_count": "row_count = %s",
            "error_message": "error_message = %s",
            "snapshot_pins": "snapshot_pins = %s",
            "build_report": "build_report = %s",
            "build_job_id": "build_job_id = %s",
            "completed_at": "completed_at = %s",
        }
        sets: list[str] = []
        params: list[Any] = []
        for key, value in fields.items():
            if key not in column_sql:
                raise ValueError(f"non-updatable field: {key}")
            sets.append(column_sql[key])
            params.append(
                json.dumps(value) if key in ("snapshot_pins", "build_report") else value
            )
        if not sets:
            return self.get_dataset(dataset_id)
        params.append(dataset_id)
        with self._get_cursor() as cursor:
            cursor.execute(
                f"UPDATE training_datasets SET {', '.join(sets)} WHERE id = %s RETURNING id",
                params,
            )
            if cursor.fetchone() is None:
                return None
        return self.get_dataset(dataset_id)

    def list_datasets_for_entity(self, entity_name: str) -> list[dict[str, Any]]:
        """Datasets built on any feature view of this entity (entity page)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT DISTINCT d.id, d.name, d.output, d.status, d.row_count,
                       d.created_by, d.created_at
                FROM training_datasets d
                CROSS JOIN LATERAL jsonb_array_elements(d.feature_view_refs) AS ref
                JOIN feature_views v ON v.id = (ref ->> 'view_id')::uuid
                JOIN feature_entities e ON e.id = v.entity_id
                WHERE e.name = %s
                ORDER BY d.created_at DESC
                """,
                (entity_name,),
            )
            return [dict(r) for r in cursor.fetchall()]

    def pins_for_table(
        self, table_identifier: str, max_age_days: int
    ) -> list[dict[str, Any]]:
        """Datasets younger than the protection window holding a snapshot pin
        on this table (CAT-141 / D1). Returns dataset name + pinned id."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, created_at,
                       snapshot_pins ->> %s AS pinned_snapshot
                FROM training_datasets
                WHERE snapshot_pins ? %s
                  AND created_at > now() - make_interval(days => %s)
                """,
                (table_identifier, table_identifier, max_age_days),
            )
            return [dict(r) for r in cursor.fetchall()]

    def transition_dataset_status(
        self, dataset_id: str, from_statuses: list[str], to_status: str
    ) -> bool:
        """Atomically move a dataset between statuses; False when the row is
        absent or not in one of ``from_statuses`` (lost race)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE training_datasets SET status = %s
                WHERE id = %s AND status = ANY(%s)
                RETURNING id
                """,
                (to_status, dataset_id, from_statuses),
            )
            return cursor.fetchone() is not None
