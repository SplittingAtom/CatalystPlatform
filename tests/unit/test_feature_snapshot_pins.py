"""CAT-139 — automatic snapshot pinning + byte-identical regenerate.

Runs against a real local PyIceberg SqlCatalog (sqlite + file warehouse) so
pin resolution, pinned scans, and regeneration are exercised with genuine
Iceberg snapshot semantics — including the core reproducibility contract:
after new writes to a source table, re-running the identical SQL against
the identical pins yields byte-identical output.
"""

from __future__ import annotations

import hashlib

import duckdb
import pyarrow as pa
import pytest
from pyiceberg.catalog.sql import SqlCatalog

from core.feature_pit_sql import ViewJoinSpec, generate_pit_sql
from core.feature_snapshot_pins import (
    PinExpiredError,
    register_pinned_tables,
    resolve_pins,
)


class _StubCatalog:
    """Minimal core.catalog.Catalog-shaped adapter over a raw SqlCatalog."""

    def __init__(self, sql_catalog: SqlCatalog):
        self._catalog = sql_catalog

    def get_table(self, identifier: str, use_cache: bool = False):
        return self._catalog.load_table(identifier)


@pytest.fixture
def iceberg(tmp_path):
    sql_catalog = SqlCatalog(
        "test", uri=f"sqlite:///{tmp_path}/catalog.db", warehouse=f"file://{tmp_path}/wh"
    )
    sql_catalog.create_namespace(("cat", "ns"))
    return _StubCatalog(sql_catalog), sql_catalog


BEHAVIOR_SCHEMA = pa.schema(
    [
        ("customer_id", pa.int32()),
        ("event_ts", pa.timestamp("us")),
        ("spend", pa.int64()),
    ]
)


def _behavior_batch(rows):
    return pa.table(
        {
            "customer_id": pa.array([r[0] for r in rows], pa.int32()),
            "event_ts": pa.array([r[1] for r in rows], pa.timestamp("us")),
            "spend": pa.array([r[2] for r in rows], pa.int64()),
        }
    )


TS = lambda day: __import__("datetime").datetime(2026, 1, day)  # noqa: E731


def _seed_behavior(sql_catalog) -> None:
    table = sql_catalog.create_table("cat.ns.behavior", schema=BEHAVIOR_SCHEMA)
    table.append(_behavior_batch([(1, TS(1), 10), (1, TS(10), 20), (2, TS(5), 50)]))


def _checksum(con, sql: str) -> tuple[int, str]:
    result = con.execute(sql).fetch_arrow_table()
    rows = sorted(map(tuple, zip(*[c.to_pylist() for c in result.columns])))
    digest = hashlib.sha256(repr(rows).encode()).hexdigest()
    return result.num_rows, digest


class TestResolvePins:
    def test_resolves_current_snapshot_per_table(self, iceberg):
        catalog, sql_catalog = iceberg
        _seed_behavior(sql_catalog)
        pins = resolve_pins(catalog, ["cat.ns.behavior"])
        expected = sql_catalog.load_table("cat.ns.behavior").current_snapshot().snapshot_id
        assert pins == {"cat.ns.behavior": expected}

    def test_empty_table_pins_none(self, iceberg):
        catalog, sql_catalog = iceberg
        sql_catalog.create_table("cat.ns.empty", schema=BEHAVIOR_SCHEMA)
        pins = resolve_pins(catalog, ["cat.ns.empty"])
        assert pins == {"cat.ns.empty": None}

    def test_deduplicates_identifiers(self, iceberg):
        catalog, sql_catalog = iceberg
        _seed_behavior(sql_catalog)
        pins = resolve_pins(catalog, ["cat.ns.behavior", "cat.ns.behavior"])
        assert len(pins) == 1


class TestPinnedRegistration:
    def test_pinned_scan_ignores_later_writes(self, iceberg):
        """ac-2 core: a pinned registration reads the pinned snapshot even
        after the table has moved on."""
        catalog, sql_catalog = iceberg
        _seed_behavior(sql_catalog)
        pins = resolve_pins(catalog, ["cat.ns.behavior"])

        sql_catalog.load_table("cat.ns.behavior").append(
            _behavior_batch([(3, TS(2), 99)])
        )

        con = duckdb.connect()
        register_pinned_tables(con, catalog, pins)
        count = con.execute("SELECT count(*) FROM cat.ns.behavior").fetchone()[0]
        assert count == 3  # not 4
        con.close()

    def test_unpinned_none_registers_empty(self, iceberg):
        """A None pin (table was empty at build time) stays empty on
        regenerate even after the table gained data."""
        catalog, sql_catalog = iceberg
        sql_catalog.create_table("cat.ns.late", schema=BEHAVIOR_SCHEMA)
        pins = resolve_pins(catalog, ["cat.ns.late"])
        sql_catalog.load_table("cat.ns.late").append(_behavior_batch([(1, TS(1), 5)]))

        con = duckdb.connect()
        register_pinned_tables(con, catalog, pins)
        assert con.execute("SELECT count(*) FROM cat.ns.late").fetchone()[0] == 0
        con.close()

    def test_expired_pin_raises_clear_error(self, iceberg):
        """ac-3: a pin no longer in the table's snapshot log fails loudly,
        never silently returns a wrong (current) result."""
        catalog, sql_catalog = iceberg
        _seed_behavior(sql_catalog)
        con = duckdb.connect()
        with pytest.raises(PinExpiredError) as exc_info:
            register_pinned_tables(con, catalog, {"cat.ns.behavior": 123456789})
        assert "cat.ns.behavior" in str(exc_info.value)
        assert exc_info.value.expired == {"cat.ns.behavior": 123456789}
        con.close()

    def test_column_selection_prunes(self, iceberg):
        catalog, sql_catalog = iceberg
        _seed_behavior(sql_catalog)
        pins = resolve_pins(catalog, ["cat.ns.behavior"])
        con = duckdb.connect()
        register_pinned_tables(
            con, catalog, pins,
            selected_columns={"cat.ns.behavior": ["customer_id", "spend"]},
        )
        cols = [d[0] for d in con.execute("SELECT * FROM cat.ns.behavior").description]
        assert cols == ["customer_id", "spend"]
        con.close()


class TestByteIdenticalRegenerate:
    def test_regenerate_after_writes_is_byte_identical(self, iceberg):
        """ac-2 golden: full PIT SQL over pinned scans; append new source
        rows; re-register with the same pins and re-run identical SQL —
        identical row count and checksum."""
        catalog, sql_catalog = iceberg
        _seed_behavior(sql_catalog)
        spine_table = sql_catalog.create_table(
            "cat.ns.labels",
            schema=pa.schema(
                [("customer_id", pa.int32()), ("label_ts", pa.timestamp("us"))]
            ),
        )
        spine_table.append(
            pa.table(
                {
                    "customer_id": pa.array([1, 1, 2], pa.int32()),
                    "label_ts": pa.array([TS(12), TS(5), TS(1)], pa.timestamp("us")),
                }
            )
        )

        gen = generate_pit_sql(
            {"type": "table", "identifier": "cat.ns.labels", "timestamp_column": "label_ts"},
            [
                ViewJoinSpec(
                    view_name="behavior",
                    table_identifier="cat.ns.behavior",
                    key_columns=["customer_id"],
                    event_time_column="event_ts",
                    columns=["spend"],
                    ttl_seconds=None,
                )
            ],
        )
        pins = resolve_pins(catalog, gen.referenced_tables)

        con1 = duckdb.connect()
        register_pinned_tables(con1, catalog, pins)
        first = _checksum(con1, gen.sql)
        con1.close()

        # source tables move on: new feature rows AND new spine rows
        sql_catalog.load_table("cat.ns.behavior").append(
            _behavior_batch([(1, TS(11), 777), (2, TS(1), 888)])
        )
        sql_catalog.load_table("cat.ns.labels").append(
            pa.table(
                {
                    "customer_id": pa.array([9], pa.int32()),
                    "label_ts": pa.array([TS(9)], pa.timestamp("us")),
                }
            )
        )

        con2 = duckdb.connect()
        register_pinned_tables(con2, catalog, pins)
        second = _checksum(con2, gen.sql)
        con2.close()

        assert first == second  # (row_count, sha256) both identical

        # sanity: an UNpinned rebuild does see the new data
        fresh_pins = resolve_pins(catalog, gen.referenced_tables)
        assert fresh_pins != pins
        con3 = duckdb.connect()
        register_pinned_tables(con3, catalog, fresh_pins)
        third = _checksum(con3, gen.sql)
        con3.close()
        assert third != first
