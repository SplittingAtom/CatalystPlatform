"""CAT-144 — entity-context read (get_entity_features, user story 5).

Real local Iceberg tables behind a stub catalog: latest value wins,
TTL-stale values come back null with the timestamp still reported, missing
keys / unknown entities are clear errors.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pyarrow as pa
import pytest
from pyiceberg.catalog.sql import SqlCatalog

from core.feature_context import EntityContextError, get_entity_context

DAY = 86_400


class _StubCatalog:
    def __init__(self, sql_catalog: SqlCatalog):
        self._catalog = sql_catalog

    def get_table(self, identifier: str, use_cache: bool = False):
        return self._catalog.load_table(identifier)


class _FakeRepo:
    def __init__(self):
        self.entities: dict[str, dict[str, Any]] = {}
        self.views: list[dict[str, Any]] = []

    def get_entity(self, name: str) -> Optional[dict[str, Any]]:
        return self.entities.get(name)

    def list_views(self, entity: Optional[str] = None) -> list[dict[str, Any]]:
        return [v for v in self.views if entity is None or v["entity"] == entity]


@pytest.fixture
def env(tmp_path):
    sql_catalog = SqlCatalog(
        "test", uri=f"sqlite:///{tmp_path}/catalog.db", warehouse=f"file://{tmp_path}/wh"
    )
    sql_catalog.create_namespace(("cat", "ns"))
    catalog = _StubCatalog(sql_catalog)
    repo = _FakeRepo()
    repo.entities["customer"] = {
        "id": uuid.uuid4(),
        "name": "customer",
        "key_columns": ["customer_id"],
    }
    return catalog, sql_catalog, repo


def _add_view(repo, name, table_identifier, event_time_column, feature_columns, ttl_seconds=None):
    namespace, _, table = table_identifier.rpartition(".")
    repo.views.append({
        "name": name,
        "entity": "customer",
        "table_namespace": namespace,
        "table_name": table,
        "event_time_column": event_time_column,
        "feature_columns": [{"name": c} for c in feature_columns],
        "ttl_seconds": ttl_seconds,
    })


def _seed(sql_catalog, rows):
    table = sql_catalog.create_table(
        "cat.ns.behavior",
        schema=pa.schema([
            ("customer_id", pa.int32()),
            ("event_ts", pa.timestamp("us")),
            ("spend", pa.int64()),
        ]),
    )
    table.append(pa.table({
        "customer_id": pa.array([r[0] for r in rows], pa.int32()),
        "event_ts": pa.array([r[1] for r in rows], pa.timestamp("us")),
        "spend": pa.array([r[2] for r in rows], pa.int64()),
    }))


class TestEntityContext:
    def test_latest_value_wins(self, env):
        catalog, sql_catalog, repo = env
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        _seed(sql_catalog, [
            (1, now - timedelta(days=10), 10),
            (1, now - timedelta(days=1), 99),
            (2, now - timedelta(days=2), 55),
        ])
        _add_view(repo, "behavior", "cat.ns.behavior", "event_ts", ["spend"], ttl_seconds=90 * DAY)

        result = get_entity_context(catalog, repo, "customer", {"customer_id": 1})

        assert result["entity"] == "customer"
        assert result["keys"] == {"customer_id": 1}
        view_result = result["views"][0]
        assert view_result["values"] == {"spend": 99}
        assert view_result["within_ttl"] is True
        assert view_result["event_time"] is not None

    def test_stale_value_nulled_with_timestamp(self, env):
        """ac-2: staler-than-TTL → values null, timestamp still reported."""
        catalog, sql_catalog, repo = env
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        _seed(sql_catalog, [(1, now - timedelta(days=30), 10)])
        _add_view(repo, "behavior", "cat.ns.behavior", "event_ts", ["spend"], ttl_seconds=7 * DAY)

        result = get_entity_context(catalog, repo, "customer", {"customer_id": 1})
        view_result = result["views"][0]
        assert view_result["within_ttl"] is False
        assert view_result["values"] == {"spend": None}
        assert view_result["event_time"] is not None

    def test_unknown_key_returns_empty_values(self, env):
        catalog, sql_catalog, repo = env
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        _seed(sql_catalog, [(1, now, 10)])
        _add_view(repo, "behavior", "cat.ns.behavior", "event_ts", ["spend"])

        result = get_entity_context(catalog, repo, "customer", {"customer_id": 404})
        view_result = result["views"][0]
        assert view_result["values"] == {"spend": None}
        assert view_result["event_time"] is None

    def test_no_ttl_always_within(self, env):
        catalog, sql_catalog, repo = env
        _seed(sql_catalog, [(1, datetime(2020, 1, 1), 10)])
        _add_view(repo, "behavior", "cat.ns.behavior", "event_ts", ["spend"], ttl_seconds=None)

        result = get_entity_context(catalog, repo, "customer", {"customer_id": 1})
        view_result = result["views"][0]
        assert view_result["values"] == {"spend": 10}
        assert view_result["within_ttl"] is None  # no TTL declared

    def test_unknown_entity_raises(self, env):
        catalog, _, repo = env
        with pytest.raises(EntityContextError):
            get_entity_context(catalog, repo, "ghost", {"x": 1})

    def test_missing_key_value_raises(self, env):
        catalog, _, repo = env
        with pytest.raises(EntityContextError) as exc_info:
            get_entity_context(catalog, repo, "customer", {"wrong_col": 1})
        assert "customer_id" in str(exc_info.value)
