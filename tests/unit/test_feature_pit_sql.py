"""CAT-138 — PIT join SQL generator golden tests.

Seeded DuckDB fixtures with known-correct values, executed against the
generated SQL. Covers every case the ticket lists: basic ASOF correctness,
TTL mask edges, NULL/no-match preservation, composite keys (D4), static
dimensions (D3), multi-view composition, and the D2 spine-validation
error/warning split.

The fixtures mimic production table layout (catalog.namespace.table) so the
generated identifiers resolve exactly as they will against registered
Iceberg scans.
"""

from __future__ import annotations

from datetime import datetime

import duckdb
import pytest

from core.feature_pit_sql import (
    GeneratedPIT,
    SpineValidationError,
    ViewJoinSpec,
    generate_pit_sql,
    validate_spine,
)

DAY = 86_400


@pytest.fixture
def con():
    con = duckdb.connect()
    con.execute("ATTACH ':memory:' AS cat")
    con.execute("CREATE SCHEMA cat.ns")
    yield con
    con.close()


def _seed_behavior(con):
    con.execute(
        """
        CREATE TABLE cat.ns.behavior (customer_id INT, event_ts TIMESTAMP, spend INT, visits INT);
        INSERT INTO cat.ns.behavior VALUES
            (1, TIMESTAMP '2026-01-01 00:00:00', 10, 1),
            (1, TIMESTAMP '2026-01-10 00:00:00', 20, 2),
            (2, TIMESTAMP '2026-01-05 00:00:00', 50, 5);
        """
    )


def _seed_spine(con):
    con.execute(
        """
        CREATE TABLE cat.ns.labels (customer_id INT, label_ts TIMESTAMP, churned BOOLEAN);
        INSERT INTO cat.ns.labels VALUES
            (1, TIMESTAMP '2026-01-12 00:00:00', true),
            (1, TIMESTAMP '2026-01-05 00:00:00', false),
            (2, TIMESTAMP '2026-01-01 00:00:00', false),
            (3, TIMESTAMP '2026-01-10 00:00:00', true);
        """
    )


def _behavior_view(columns=("spend", "visits"), ttl_seconds=None):
    return ViewJoinSpec(
        view_name="behavior",
        table_identifier="cat.ns.behavior",
        key_columns=["customer_id"],
        event_time_column="event_ts",
        columns=list(columns),
        ttl_seconds=ttl_seconds,
    )


SPINE_TABLE = {
    "type": "table",
    "identifier": "cat.ns.labels",
    "timestamp_column": "label_ts",
}


def _rows(con, sql):
    res = con.execute(sql)
    cols = [d[0] for d in res.description]
    return cols, res.fetchall()


class TestGeneratedShape:
    def test_sql_shape_matches_spec(self):
        """ac-1: ASOF LEFT JOIN + TTL validity mask + CTE composition."""
        gen = generate_pit_sql(SPINE_TABLE, [_behavior_view(ttl_seconds=90 * DAY)])
        sql = gen.sql
        assert "ASOF LEFT JOIN cat.ns.behavior" in sql
        assert 'f."event_ts" <= s."label_ts"' in sql
        assert "INTERVAL '7776000 seconds'" in sql
        assert "CASE WHEN" in sql
        assert sql.count("ASOF LEFT JOIN") == 1
        # deterministic: same inputs, byte-identical SQL (regenerate contract)
        assert generate_pit_sql(SPINE_TABLE, [_behavior_view(ttl_seconds=90 * DAY)]).sql == sql

    def test_referenced_tables_reported(self):
        gen = generate_pit_sql(SPINE_TABLE, [_behavior_view()])
        assert gen.referenced_tables == ["cat.ns.labels", "cat.ns.behavior"]

    def test_sql_spine_referenced_tables_exclude_spine(self):
        spine = {
            "type": "sql",
            "sql": "SELECT customer_id, label_ts FROM cat.ns.labels",
            "timestamp_column": "label_ts",
        }
        gen = generate_pit_sql(spine, [_behavior_view()])
        assert gen.referenced_tables == ["cat.ns.behavior"]

    def test_output_columns_listed(self):
        gen = generate_pit_sql(SPINE_TABLE, [_behavior_view()])
        assert [c.name for c in gen.feature_output_columns] == ["spend", "visits"]


class TestBasicASOF:
    def test_latest_value_at_or_before_spine_ts(self, con):
        """Golden: ASOF picks the latest event <= spine_ts per row."""
        _seed_behavior(con)
        _seed_spine(con)
        gen = generate_pit_sql(SPINE_TABLE, [_behavior_view()])
        cols, rows = _rows(con, gen.sql)
        assert cols == ["customer_id", "label_ts", "churned", "spend", "visits"]
        by_key = {(r[0], r[1]): r for r in rows}
        assert len(rows) == 4  # every spine row survives
        # (1, Jan 12) → latest event Jan 10 → spend 20
        assert by_key[(1, datetime(2026, 1, 12))][3:] == (20, 2)
        # (1, Jan 5) → latest event Jan 1 → spend 10
        assert by_key[(1, datetime(2026, 1, 5))][3:] == (10, 1)
        # (2, Jan 1) → no event <= Jan 1 → NULLs, row preserved
        assert by_key[(2, datetime(2026, 1, 1))][3:] == (None, None)
        # (3, Jan 10) → key absent from feature table → NULLs, row preserved
        assert by_key[(3, datetime(2026, 1, 10))][3:] == (None, None)

    def test_same_instant_event_matches(self, con):
        """ASOF uses <=, so an event exactly at spine_ts matches."""
        _seed_behavior(con)
        con.execute(
            """
            CREATE TABLE cat.ns.spine1 (customer_id INT, ts TIMESTAMP);
            INSERT INTO cat.ns.spine1 VALUES (1, TIMESTAMP '2026-01-10 00:00:00');
            """
        )
        spine = {"type": "table", "identifier": "cat.ns.spine1", "timestamp_column": "ts"}
        gen = generate_pit_sql(spine, [_behavior_view(columns=("spend",))])
        _, rows = _rows(con, gen.sql)
        assert rows == [(1, datetime(2026, 1, 10), 20)]


class TestTTLMask:
    def test_stale_match_nulled_not_dropped(self, con):
        """ac-4 golden: staler-than-TTL match → NULL value, row preserved."""
        _seed_behavior(con)
        _seed_spine(con)
        gen = generate_pit_sql(SPINE_TABLE, [_behavior_view(ttl_seconds=3 * DAY)])
        _, rows = _rows(con, gen.sql)
        by_key = {(r[0], r[1]): r for r in rows}
        assert len(rows) == 4
        # (1, Jan 12) matched Jan 10 → age 2d < 3d TTL → value kept
        assert by_key[(1, datetime(2026, 1, 12))][3:] == (20, 2)
        # (1, Jan 5) matched Jan 1 → age 4d > 3d TTL → masked to NULL
        assert by_key[(1, datetime(2026, 1, 5))][3:] == (None, None)

    def test_ttl_boundary_exactly_at_ttl_is_valid(self, con):
        """A match exactly TTL old is still valid (>= boundary)."""
        _seed_behavior(con)
        con.execute(
            """
            CREATE TABLE cat.ns.spine2 (customer_id INT, ts TIMESTAMP);
            INSERT INTO cat.ns.spine2 VALUES (1, TIMESTAMP '2026-01-04 00:00:00');
            """
        )
        spine = {"type": "table", "identifier": "cat.ns.spine2", "timestamp_column": "ts"}
        gen = generate_pit_sql(spine, [_behavior_view(columns=("spend",), ttl_seconds=3 * DAY)])
        _, rows = _rows(con, gen.sql)
        # event Jan 1, spine Jan 4 → age exactly 3d → valid
        assert rows == [(1, datetime(2026, 1, 4), 10)]


class TestCompositeKeys:
    def test_composite_key_asof_join(self, con):
        """D4 golden: ASOF over a two-column entity key."""
        con.execute(
            """
            CREATE TABLE cat.ns.route_stats (
                vendor_id INT, route_id INT, event_ts TIMESTAMP, trips INT);
            INSERT INTO cat.ns.route_stats VALUES
                (1, 10, TIMESTAMP '2026-01-01 00:00:00', 100),
                (1, 10, TIMESTAMP '2026-01-08 00:00:00', 150),
                (1, 20, TIMESTAMP '2026-01-02 00:00:00', 30),
                (2, 10, TIMESTAMP '2026-01-03 00:00:00', 70);
            CREATE TABLE cat.ns.route_spine (vendor_id INT, route_id INT, ts TIMESTAMP);
            INSERT INTO cat.ns.route_spine VALUES
                (1, 10, TIMESTAMP '2026-01-09 00:00:00'),
                (1, 20, TIMESTAMP '2026-01-09 00:00:00'),
                (2, 20, TIMESTAMP '2026-01-09 00:00:00');
            """
        )
        spine = {"type": "table", "identifier": "cat.ns.route_spine", "timestamp_column": "ts"}
        view = ViewJoinSpec(
            view_name="route_stats",
            table_identifier="cat.ns.route_stats",
            key_columns=["vendor_id", "route_id"],
            event_time_column="event_ts",
            columns=["trips"],
            ttl_seconds=None,
        )
        gen = generate_pit_sql(spine, [view])
        _, rows = _rows(con, gen.sql)
        by_key = {(r[0], r[1]): r[3] for r in rows}
        assert by_key[(1, 10)] == 150   # both keys match, latest event
        assert by_key[(1, 20)] == 30    # second key path
        assert by_key[(2, 20)] is None  # (2,20) never seen — NULL preserved


class TestStaticDimension:
    def test_static_dim_no_ttl_joins_everywhere(self, con):
        """D3 golden: static valid_from dimension with no TTL joins values;
        rows before the valid_from get NULL."""
        con.execute(
            """
            CREATE TABLE cat.ns.demographics (
                customer_id INT, valid_from TIMESTAMP, region VARCHAR);
            INSERT INTO cat.ns.demographics VALUES
                (1, TIMESTAMP '2025-01-01 00:00:00', 'west'),
                (2, TIMESTAMP '2025-01-01 00:00:00', 'east');
            """
        )
        _seed_spine(con)
        view = ViewJoinSpec(
            view_name="demographics",
            table_identifier="cat.ns.demographics",
            key_columns=["customer_id"],
            event_time_column="valid_from",
            columns=["region"],
            ttl_seconds=None,
        )
        gen = generate_pit_sql(SPINE_TABLE, [view])
        _, rows = _rows(con, gen.sql)
        by_key = {(r[0], r[1]): r[3] for r in rows}
        assert by_key[(1, datetime(2026, 1, 12))] == "west"
        assert by_key[(2, datetime(2026, 1, 1))] == "east"
        assert by_key[(3, datetime(2026, 1, 10))] is None


class TestMultiView:
    def test_two_views_compose_left_to_right(self, con):
        """Golden: multiple views each contribute independently; partial
        coverage degrades to NULLs per view, never dropped rows."""
        _seed_behavior(con)
        _seed_spine(con)
        con.execute(
            """
            CREATE TABLE cat.ns.demographics (
                customer_id INT, valid_from TIMESTAMP, region VARCHAR);
            INSERT INTO cat.ns.demographics VALUES
                (1, TIMESTAMP '2025-01-01 00:00:00', 'west'),
                (3, TIMESTAMP '2025-01-01 00:00:00', 'north');
            """
        )
        views = [
            _behavior_view(columns=("spend",), ttl_seconds=3 * DAY),
            ViewJoinSpec(
                view_name="demographics",
                table_identifier="cat.ns.demographics",
                key_columns=["customer_id"],
                event_time_column="valid_from",
                columns=["region"],
                ttl_seconds=None,
            ),
        ]
        gen = generate_pit_sql(SPINE_TABLE, views)
        cols, rows = _rows(con, gen.sql)
        assert cols == ["customer_id", "label_ts", "churned", "spend", "region"]
        by_key = {(r[0], r[1]): r for r in rows}
        assert len(rows) == 4
        # behavior in-TTL + demo present
        assert by_key[(1, datetime(2026, 1, 12))][3:] == (20, "west")
        # behavior stale (TTL) + demo present
        assert by_key[(1, datetime(2026, 1, 5))][3:] == (None, "west")
        # behavior no match, demo absent for 2
        assert by_key[(2, datetime(2026, 1, 1))][3:] == (None, None)
        # behavior key absent, demo present for 3
        assert by_key[(3, datetime(2026, 1, 10))][3:] == (None, "north")

    def test_colliding_feature_names_get_view_prefix(self, con):
        """Two views exposing the same column name: later view's output is
        disambiguated as <view>__<col>, with a warning."""
        _seed_behavior(con)
        _seed_spine(con)
        con.execute(
            """
            CREATE TABLE cat.ns.behavior2 (customer_id INT, event_ts TIMESTAMP, spend INT);
            INSERT INTO cat.ns.behavior2 VALUES (1, TIMESTAMP '2026-01-02 00:00:00', 999);
            """
        )
        views = [
            _behavior_view(columns=("spend",)),
            ViewJoinSpec(
                view_name="behavior2",
                table_identifier="cat.ns.behavior2",
                key_columns=["customer_id"],
                event_time_column="event_ts",
                columns=["spend"],
                ttl_seconds=None,
            ),
        ]
        gen = generate_pit_sql(SPINE_TABLE, views)
        assert [c.name for c in gen.feature_output_columns] == ["spend", "behavior2__spend"]
        assert any(w.code == "feature_name_collision" for w in gen.warnings)
        cols, rows = _rows(con, gen.sql)
        assert cols == ["customer_id", "label_ts", "churned", "spend", "behavior2__spend"]
        by_key = {(r[0], r[1]): r for r in rows}
        assert by_key[(1, datetime(2026, 1, 12))][3:] == (20, 999)


class TestColumnSubset:
    def test_subset_selects_only_requested_columns(self, con):
        _seed_behavior(con)
        _seed_spine(con)
        gen = generate_pit_sql(SPINE_TABLE, [_behavior_view(columns=("visits",))])
        cols, _ = _rows(con, gen.sql)
        assert cols == ["customer_id", "label_ts", "churned", "visits"]


class TestSqlSpine:
    def test_sql_spine_executes(self, con):
        _seed_behavior(con)
        _seed_spine(con)
        spine = {
            "type": "sql",
            "sql": "SELECT customer_id, label_ts, churned FROM cat.ns.labels WHERE churned",
            "timestamp_column": "label_ts",
        }
        gen = generate_pit_sql(spine, [_behavior_view(columns=("spend",))])
        _, rows = _rows(con, gen.sql)
        assert len(rows) == 2  # only churned spine rows
        by_key = {(r[0], r[1]): r[3] for r in rows}
        assert by_key[(1, datetime(2026, 1, 12))] == 20
        assert by_key[(3, datetime(2026, 1, 10))] is None


class TestGeneratorErrors:
    def test_no_views_rejected(self):
        with pytest.raises(ValueError):
            generate_pit_sql(SPINE_TABLE, [])

    def test_unknown_spine_type_rejected(self):
        with pytest.raises(ValueError):
            generate_pit_sql({"type": "csv"}, [_behavior_view()])

    def test_spine_missing_timestamp_column_rejected(self):
        with pytest.raises(ValueError):
            generate_pit_sql({"type": "table", "identifier": "cat.ns.labels"}, [_behavior_view()])


class TestSpineValidation:
    """D2: hard-reject NULL timestamps, non-timestamp spine column, missing
    entity keys; warn loudly with counts on future timestamps."""

    def test_valid_spine_passes(self, con):
        _seed_spine(con)
        result = validate_spine(
            con,
            spine_sql="SELECT * FROM cat.ns.labels",
            timestamp_column="label_ts",
            required_key_columns=["customer_id"],
        )
        assert result.errors == []
        assert result.warnings == []
        assert "churned" in result.columns

    def test_null_timestamps_hard_rejected_with_count(self, con):
        _seed_spine(con)
        con.execute("INSERT INTO cat.ns.labels VALUES (9, NULL, false), (8, NULL, true)")
        result = validate_spine(
            con,
            spine_sql="SELECT * FROM cat.ns.labels",
            timestamp_column="label_ts",
            required_key_columns=["customer_id"],
        )
        assert any("2" in e and "NULL" in e for e in result.errors)

    def test_non_timestamp_column_hard_rejected(self, con):
        _seed_spine(con)
        result = validate_spine(
            con,
            spine_sql="SELECT * FROM cat.ns.labels",
            timestamp_column="churned",
            required_key_columns=["customer_id"],
        )
        assert any("churned" in e for e in result.errors)

    def test_missing_timestamp_column_hard_rejected(self, con):
        _seed_spine(con)
        result = validate_spine(
            con,
            spine_sql="SELECT * FROM cat.ns.labels",
            timestamp_column="nope_ts",
            required_key_columns=["customer_id"],
        )
        assert any("nope_ts" in e for e in result.errors)

    def test_missing_entity_key_hard_rejected(self, con):
        _seed_spine(con)
        result = validate_spine(
            con,
            spine_sql="SELECT * FROM cat.ns.labels",
            timestamp_column="label_ts",
            required_key_columns=["customer_id", "merchant_id"],
        )
        assert any("merchant_id" in e for e in result.errors)

    def test_future_rows_warn_with_count(self, con):
        _seed_spine(con)
        con.execute(
            "INSERT INTO cat.ns.labels VALUES (7, now()::TIMESTAMP + INTERVAL '365 days', false)"
        )
        result = validate_spine(
            con,
            spine_sql="SELECT * FROM cat.ns.labels",
            timestamp_column="label_ts",
            required_key_columns=["customer_id"],
        )
        assert result.errors == []
        future_warnings = [w for w in result.warnings if w.code == "future_spine_rows"]
        assert len(future_warnings) == 1
        assert future_warnings[0].details.get("count") == 1

    def test_invalid_spine_sql_is_error_not_crash(self, con):
        result = validate_spine(
            con,
            spine_sql="SELECT * FROM cat.ns.does_not_exist",
            timestamp_column="ts",
            required_key_columns=["customer_id"],
        )
        assert result.errors
