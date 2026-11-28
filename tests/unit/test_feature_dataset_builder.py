"""CAT-140 — training-dataset build orchestration, end-to-end at unit level.

Uses a real local PyIceberg SqlCatalog behind a core.catalog.Catalog-shaped
stub plus an in-memory registry repo, so the whole build path runs for
real: view specs → generated SQL → pins → pinned DuckDB scans → spine
validation → deadline-guarded execution → Iceberg output landing → status
+ build_report bookkeeping. Events are captured via monkeypatch.
"""

from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime
from typing import Any, Optional

import pyarrow as pa
import pytest
from pyiceberg.catalog.sql import SqlCatalog

import core.feature_dataset_builder as builder
from core.feature_dataset_builder import (
    DatasetBuildError,
    execute_build,
    preview_dataset,
    required_spine_keys,
    selected_columns_map,
)
from core.feature_pit_sql import ViewJoinSpec


class StubCatalog:
    """core.catalog.Catalog-shaped adapter over a local SqlCatalog."""

    def __init__(self, sql_catalog: SqlCatalog):
        self._catalog = sql_catalog

    def get_table(self, identifier: str, use_cache: bool = False):
        return self._catalog.load_table(identifier)

    def list_namespaces(self):
        # dotted leaf namespaces, as core.catalog.Catalog returns them
        return ["cat.ns", "cat.out"]

    def list_tables(self, namespace: str):
        return [t[-1] for t in self._catalog.list_tables(namespace)]

    def table_exists(self, identifier: str) -> bool:
        try:
            self._catalog.load_table(identifier)
            return True
        except Exception:
            return False

    def create_table_from_arrow(
        self, namespace: str, table_name: str, arrow_schema, **kwargs
    ) -> str:
        identifier = f"{namespace}.{table_name}"
        self._catalog.create_table(identifier, schema=arrow_schema)
        return identifier

    def invalidate_table_cache(self, identifier: str) -> None:
        pass


class FakeRepo:
    """In-memory FeaturesRepository double for views + datasets."""

    def __init__(self):
        self.views: dict[str, dict[str, Any]] = {}
        self.datasets: dict[str, dict[str, Any]] = {}

    def add_view(self, name, table_identifier, key_columns, event_time_column,
                 feature_columns, ttl_seconds=None):
        namespace, _, table = table_identifier.rpartition(".")
        self.views[name] = {
            "id": uuid.uuid4(),
            "name": name,
            "table_namespace": namespace,
            "table_name": table,
            "key_columns": key_columns,
            "event_time_column": event_time_column,
            "feature_columns": [{"name": c} for c in feature_columns],
            "ttl_seconds": ttl_seconds,
        }

    def get_view(self, name):
        return self.views.get(name)

    def add_dataset(self, spine, refs, output, name="ds") -> str:
        dataset_id = str(uuid.uuid4())
        self.datasets[dataset_id] = {
            "id": dataset_id,
            "name": name,
            "spine": spine,
            "feature_view_refs": refs,
            "snapshot_pins": {},
            "output": output,
            "status": "pending",
            "row_count": None,
            "build_report": {},
            "created_by": "test@test",
        }
        return dataset_id

    def get_dataset(self, dataset_id):
        row = self.datasets.get(dataset_id)
        return dict(row) if row else None

    def get_dataset_status(self, dataset_id) -> Optional[str]:
        row = self.datasets.get(dataset_id)
        return row["status"] if row else None

    def update_dataset(self, dataset_id, fields):
        row = self.datasets.get(dataset_id)
        if row is None:
            return None
        self.datasets[dataset_id] = {**row, **fields}
        return dict(self.datasets[dataset_id])

    def transition_dataset_status(self, dataset_id, from_statuses, to_status) -> bool:
        row = self.datasets.get(dataset_id)
        if row is None or row["status"] not in from_statuses:
            return False
        self.datasets[dataset_id] = {**row, "status": to_status}
        return True


@pytest.fixture
def env(tmp_path, monkeypatch):
    sql_catalog = SqlCatalog(
        "test", uri=f"sqlite:///{tmp_path}/catalog.db", warehouse=f"file://{tmp_path}/wh"
    )
    sql_catalog.create_namespace(("cat", "ns"))
    sql_catalog.create_namespace(("cat", "out"))
    catalog = StubCatalog(sql_catalog)
    repo = FakeRepo()
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        builder, "publish_feature_event",
        lambda event_type, data=None, **kw: events.append((event_type, data or {})),
    )
    return catalog, sql_catalog, repo, events


TS = lambda day: datetime(2026, 1, day)  # noqa: E731


def _sorted_rows(sql_catalog):
    arrow_result = sql_catalog.load_table("cat.out.ds1").scan().to_arrow()
    columns = sorted(arrow_result.column_names)
    rows = [
        tuple(row[c] for c in columns) for row in arrow_result.to_pylist()
    ]
    return sorted(rows, key=repr)


def _seed(sql_catalog, repo):
    behavior = sql_catalog.create_table(
        "cat.ns.behavior",
        schema=pa.schema([
            ("customer_id", pa.int32()),
            ("event_ts", pa.timestamp("us")),
            ("spend", pa.int64()),
        ]),
    )
    behavior.append(pa.table({
        "customer_id": pa.array([1, 1, 2], pa.int32()),
        "event_ts": pa.array([TS(1), TS(10), TS(5)], pa.timestamp("us")),
        "spend": pa.array([10, 20, 50], pa.int64()),
    }))
    labels = sql_catalog.create_table(
        "cat.ns.labels",
        schema=pa.schema([
            ("customer_id", pa.int32()),
            ("label_ts", pa.timestamp("us")),
        ]),
    )
    labels.append(pa.table({
        "customer_id": pa.array([1, 2], pa.int32()),
        "label_ts": pa.array([TS(12), TS(6)], pa.timestamp("us")),
    }))
    repo.add_view("behavior", "cat.ns.behavior", ["customer_id"], "event_ts", ["spend"])


SPINE = {"type": "table", "identifier": "cat.ns.labels", "timestamp_column": "label_ts"}
REFS = [{"view": "behavior"}]
OUTPUT = {"type": "iceberg", "namespace": "cat.out", "table": "ds1"}


class TestExecuteBuild:
    def test_successful_build(self, env):
        catalog, sql_catalog, repo, events = env
        _seed(sql_catalog, repo)
        dataset_id = repo.add_dataset(SPINE, REFS, OUTPUT)

        summary = execute_build(dataset_id, catalog, repo)

        assert summary["success"] is True
        row = repo.get_dataset(dataset_id)
        assert row["status"] == "ready"
        assert row["row_count"] == 2
        # ac-1 (CAT-139): pins recorded automatically for every source table
        assert set(row["snapshot_pins"]) == {"cat.ns.labels", "cat.ns.behavior"}
        assert all(p is not None for p in row["snapshot_pins"].values())
        assert row["build_report"]["sql"].startswith("WITH spine AS")
        # output landed as a real Iceberg table (ac-2)
        landed = sql_catalog.load_table("cat.out.ds1").scan().to_arrow()
        assert landed.num_rows == 2
        assert "spend" in landed.column_names
        # events (ac-3)
        assert [e[0] for e in events] == [
            "feature.dataset.build_started", "feature.dataset.ready",
        ]

    def test_spine_validation_failure_marks_failed(self, env):
        catalog, sql_catalog, repo, events = env
        _seed(sql_catalog, repo)
        bad_spine = {"type": "table", "identifier": "cat.ns.labels", "timestamp_column": "customer_id"}
        dataset_id = repo.add_dataset(bad_spine, REFS, OUTPUT)

        summary = execute_build(dataset_id, catalog, repo)

        assert summary["success"] is False
        row = repo.get_dataset(dataset_id)
        assert row["status"] == "failed"
        assert "customer_id" in row["error_message"]
        assert events[-1][0] == "feature.dataset.build_failed"

    def test_existing_output_table_fails_honestly(self, env):
        catalog, sql_catalog, repo, events = env
        _seed(sql_catalog, repo)
        sql_catalog.create_table(
            "cat.out.ds1", schema=pa.schema([("x", pa.int32())])
        )
        dataset_id = repo.add_dataset(SPINE, REFS, OUTPUT)
        summary = execute_build(dataset_id, catalog, repo)
        assert summary["success"] is False
        assert "already exists" in repo.get_dataset(dataset_id)["error_message"]

    def test_timeout_marks_failed_with_real_error(self, env, monkeypatch):
        """CAT-137 ac-2: deadline exceeded → status failed + honest error."""
        catalog, sql_catalog, repo, events = env
        _seed(sql_catalog, repo)
        dataset_id = repo.add_dataset(SPINE, REFS, OUTPUT)

        # make the build query take effectively forever
        real_generate = builder.generate_pit_sql

        def slow_generate(spine, specs):
            gen = real_generate(spine, specs)
            slow_sql = (
                "SELECT count(*) FROM range(1000000) a, range(1000000) b "
                "WHERE (a.range * b.range) % 7 = 3"
            )
            return type(gen)(
                sql=slow_sql,
                referenced_tables=gen.referenced_tables,
                feature_output_columns=gen.feature_output_columns,
                warnings=gen.warnings,
            )

        monkeypatch.setattr(builder, "generate_pit_sql", slow_generate)
        start = time.monotonic()
        summary = execute_build(dataset_id, catalog, repo, timeout_seconds=1)
        assert time.monotonic() - start < 15
        assert summary["success"] is False
        row = repo.get_dataset(dataset_id)
        assert row["status"] == "failed"
        assert "deadline" in row["error_message"]

    def test_cancel_via_status_poll(self, env, monkeypatch):
        """CAT-137 ac-3 cross-process path: status→cancelling is picked up
        by the watchdog, the query interrupted, status lands cancelled."""
        catalog, sql_catalog, repo, events = env
        _seed(sql_catalog, repo)
        dataset_id = repo.add_dataset(SPINE, REFS, OUTPUT)

        real_generate = builder.generate_pit_sql

        def slow_generate(spine, specs):
            gen = real_generate(spine, specs)
            return type(gen)(
                sql=(
                    "SELECT count(*) FROM range(1000000) a, range(1000000) b "
                    "WHERE (a.range * b.range) % 7 = 3"
                ),
                referenced_tables=gen.referenced_tables,
                feature_output_columns=gen.feature_output_columns,
                warnings=gen.warnings,
            )

        monkeypatch.setattr(builder, "generate_pit_sql", slow_generate)
        monkeypatch.setattr(builder, "_CANCEL_POLL_SECONDS", 0.2)

        def cancel_soon():
            time.sleep(1.0)
            repo.update_dataset(dataset_id, {"status": "cancelling"})

        canceller = threading.Thread(target=cancel_soon)
        canceller.start()
        summary = execute_build(dataset_id, catalog, repo, timeout_seconds=300)
        canceller.join()

        assert summary["status"] == "cancelled"
        assert repo.get_dataset(dataset_id)["status"] == "cancelled"

    def test_regenerate_is_byte_identical_after_source_writes(self, env):
        """CAT-139 ac-2 at the orchestration level."""
        catalog, sql_catalog, repo, events = env
        _seed(sql_catalog, repo)
        dataset_id = repo.add_dataset(SPINE, REFS, OUTPUT)
        assert execute_build(dataset_id, catalog, repo)["success"]
        first = repo.get_dataset(dataset_id)
        first_rows = _sorted_rows(sql_catalog)

        # source moves on
        sql_catalog.load_table("cat.ns.behavior").append(pa.table({
            "customer_id": pa.array([1], pa.int32()),
            "event_ts": pa.array([TS(11)], pa.timestamp("us")),
            "spend": pa.array([999], pa.int64()),
        }))

        summary = execute_build(dataset_id, catalog, repo, regenerate=True)
        assert summary["success"] is True
        second = repo.get_dataset(dataset_id)
        assert second["snapshot_pins"] == first["snapshot_pins"]
        assert second["row_count"] == first["row_count"]
        # identical content — DuckDB's parallel execution does not promise
        # physical row order, so the contract is the row multiset + count
        second_rows = _sorted_rows(sql_catalog)
        assert second_rows == first_rows

    def test_build_not_found_raises(self, env):
        catalog, _, repo, _ = env
        with pytest.raises(DatasetBuildError):
            execute_build(str(uuid.uuid4()), catalog, repo)


class TestSqlSpineOverViewTable:
    def test_sql_spine_referencing_view_table_sees_all_columns(self, env):
        """CAT-148 regression: a SQL spine deriving labels from the SAME
        table that backs a feature view must see the table's non-feature
        columns (pruning previously starved the spine → Binder Error)."""
        catalog, sql_catalog, repo, _ = env
        behavior = sql_catalog.create_table(
            "cat.ns.behavior",
            schema=pa.schema([
                ("customer_id", pa.int32()),
                ("event_ts", pa.timestamp("us")),
                ("spend", pa.int64()),
                ("segment", pa.string()),  # NOT a feature column
            ]),
        )
        behavior.append(pa.table({
            "customer_id": pa.array([1, 1], pa.int32()),
            "event_ts": pa.array([TS(1), TS(10)], pa.timestamp("us")),
            "spend": pa.array([10, 20], pa.int64()),
            "segment": pa.array(["gold", "gold"], pa.string()),
        }))
        repo.add_view("behavior", "cat.ns.behavior", ["customer_id"], "event_ts", ["spend"])

        spine = {
            "type": "sql",
            # references 'segment', which is not among the view's columns
            "sql": "SELECT customer_id, event_ts AS obs_ts, segment FROM cat.ns.behavior",
            "timestamp_column": "obs_ts",
        }
        result = preview_dataset(catalog, repo, spine, REFS, limit=10)
        assert result["row_count"] == 2
        assert "segment" in result["data"]
        assert "spend" in result["data"]

        dataset_id = repo.add_dataset(spine, REFS, OUTPUT)
        summary = execute_build(dataset_id, catalog, repo)
        assert summary["success"] is True, repo.get_dataset(dataset_id)["error_message"]


class TestPreview:
    def test_preview_returns_capped_rows_and_sql(self, env):
        catalog, sql_catalog, repo, _ = env
        _seed(sql_catalog, repo)
        result = preview_dataset(catalog, repo, SPINE, REFS, limit=1)
        assert result["row_count"] == 1
        assert "spend" in result["data"]
        assert result["generated_sql"].startswith("WITH spine AS")

    def test_preview_spine_error_raises(self, env):
        catalog, sql_catalog, repo, _ = env
        _seed(sql_catalog, repo)
        bad = {"type": "table", "identifier": "cat.ns.labels", "timestamp_column": "nope"}
        with pytest.raises(DatasetBuildError):
            preview_dataset(catalog, repo, bad, REFS, limit=10)

    def test_preview_unknown_view_raises(self, env):
        catalog, sql_catalog, repo, _ = env
        _seed(sql_catalog, repo)
        with pytest.raises(DatasetBuildError):
            preview_dataset(catalog, repo, SPINE, [{"view": "ghost"}], limit=10)


class TestHelpers:
    def test_required_spine_keys_union_ordered(self):
        specs = [
            ViewJoinSpec("a", "c.n.t1", ["k1", "k2"], "ts", ["x"], None),
            ViewJoinSpec("b", "c.n.t2", ["k2", "k3"], "ts", ["y"], None),
        ]
        assert required_spine_keys(specs) == ["k1", "k2", "k3"]

    def test_selected_columns_map_prunes_views_not_spine(self):
        specs = [ViewJoinSpec("a", "c.n.t1", ["k"], "ts", ["x"], None)]
        spine = {"type": "table", "identifier": "c.n.spine", "timestamp_column": "sts"}
        assert selected_columns_map(spine, specs) == {"c.n.t1": ["k", "ts", "x"]}

    def test_spine_table_also_a_view_table_is_not_pruned(self):
        specs = [ViewJoinSpec("a", "c.n.t1", ["k"], "ts", ["x"], None)]
        spine = {"type": "table", "identifier": "c.n.t1", "timestamp_column": "ts"}
        assert selected_columns_map(spine, specs) == {}


def test_spine_sql_cannot_read_connection_settings():
    """Wave-2 L1: the spine SQL runs through the settings-introspection guard."""
    import pytest

    from core.feature_dataset_builder import _policy_bound_connection
    from core.sql_guard import ForbiddenStatement

    spine = {"type": "sql", "sql": "SELECT current_setting('temp_directory') AS d"}
    with pytest.raises(ForbiddenStatement):
        _policy_bound_connection(None, spine, {}, {}, None)
