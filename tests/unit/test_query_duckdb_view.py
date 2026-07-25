"""Regression tests for the DuckDB table-loading path (C0-F1 / CAT-113).

The old `_setup_duckdb_with_tables` path double-materialized every referenced
table: `scan.to_arrow()` (copy #1 into Arrow) followed by
`CREATE TABLE ... AS SELECT *` (copy #2 into DuckDB). Both copies resident at
once OOM-killed the 6Gi api pod on large tables. The fix registers the Arrow
relation as a zero-copy VIEW instead. These tests pin that behavior.
"""

from unittest.mock import MagicMock, patch

import pyarrow as pa

from core.query import _setup_duckdb_with_tables


def _mock_iceberg_table(arrow_table: pa.Table) -> MagicMock:
    """Build a mock PyIceberg table whose scan().to_arrow() yields arrow_table."""
    iceberg_table = MagicMock()

    schema_obj = MagicMock()
    fields = []
    for name in arrow_table.column_names:
        f = MagicMock()
        f.name = name
        fields.append(f)
    schema_obj.fields = fields
    iceberg_table.schema.return_value = schema_obj

    scan_obj = MagicMock()
    scan_obj.to_arrow.return_value = arrow_table
    # row_filter attr accessed during predicate-pushdown validation
    scan_obj.row_filter = None
    iceberg_table.scan.return_value = scan_obj
    return iceberg_table


def _mock_catalog(iceberg_table: MagicMock) -> MagicMock:
    catalog = MagicMock()
    catalog.list_namespaces.return_value = ["baseball.mlb"]
    catalog.list_tables.return_value = ["batting"]
    catalog.get_table.return_value = iceberg_table
    return catalog


def _duckdb_cfg() -> MagicMock:
    cfg = MagicMock()
    cfg.memory_limit = "512MB"
    cfg.threads = 2
    cfg.temp_directory = "/tmp"
    return cfg


def _run(sql: str):
    arrow = pa.table({"id": [1, 2, 3], "val": ["a", "b", "c"]})
    iceberg_table = _mock_iceberg_table(arrow)
    catalog = _mock_catalog(iceberg_table)

    with patch("core.query._get_available_views", return_value={}), \
         patch("core.query._get_fusion_identifiers", return_value={}), \
         patch("config.settings.get_duckdb_config", return_value=_duckdb_cfg()):
        con, expanded = _setup_duckdb_with_tables(catalog, sql)
    return con


class TestDuckDBZeroCopyView:
    def test_referenced_table_is_a_view_not_base_table(self):
        """The queryable relation must be a VIEW (zero-copy) — never a
        CREATE-TABLE materialized copy (that was the C0-F1 double-copy OOM)."""
        con = _run("SELECT * FROM baseball.mlb.batting")
        try:
            row = con.execute(
                "SELECT table_type FROM information_schema.tables "
                "WHERE table_name = 'batting'"
            ).fetchone()
            assert row is not None, "table 'batting' was not registered"
            assert row[0] == "VIEW", f"expected VIEW, got {row[0]} (materialized copy)"
        finally:
            con.close()

    def test_no_base_table_materialized(self):
        """Belt-and-suspenders: DuckDB's catalog must list zero BASE TABLEs for
        the loaded data (only the view + the internal temp relation)."""
        con = _run("SELECT * FROM baseball.mlb.batting")
        try:
            base_tables = con.execute(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_type = 'BASE TABLE' AND table_name = 'batting'"
            ).fetchone()[0]
            assert base_tables == 0, "a BASE TABLE copy was materialized (C0-F1 regression)"
        finally:
            con.close()

    def test_query_returns_correct_rows(self):
        """The view must return the underlying Arrow data unchanged."""
        con = _run("SELECT * FROM baseball.mlb.batting")
        try:
            n = con.execute(
                "SELECT count(*) AS n FROM baseball.mlb.batting"
            ).fetchone()[0]
            assert n == 3
            vals = con.execute(
                "SELECT val FROM baseball.mlb.batting ORDER BY id"
            ).fetchall()
            assert [v[0] for v in vals] == ["a", "b", "c"]
        finally:
            con.close()
