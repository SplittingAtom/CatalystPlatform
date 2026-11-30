"""Tests for the DuckDB single-table streaming path (C2-P2-T2 / ↔CAT-92).

The legacy path calls ``scan.to_arrow()`` which fully materializes an Iceberg
table into Arrow before DuckDB sees it — a 60M-row lineitem scan OOM-kills the
6Gi api pod even though an aggregate result is tiny. The streaming path registers
a single-pass ``scan.to_arrow_batch_reader()`` so DuckDB pulls RecordBatches
lazily and the full table never resides in the pod.

Streaming is only single-pass safe, so it must engage ONLY when exactly one
non-fusion Iceberg table is referenced exactly once. Everything else (joins,
self-references, fusion tables, re-scanning callers) must fall back to full
materialization. These tests pin that gating and the correctness of both paths.
"""

from unittest.mock import MagicMock, patch

import pyarrow as pa

from core.query import _setup_duckdb_with_tables, _table_scan_count


def _mock_iceberg_table(arrow_table: pa.Table) -> MagicMock:
    """Mock PyIceberg table exposing both to_arrow() and to_arrow_batch_reader()."""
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
    scan_obj.to_arrow_batch_reader.side_effect = lambda: pa.RecordBatchReader.from_batches(
        arrow_table.schema, arrow_table.to_batches()
    )
    scan_obj.row_filter = None
    iceberg_table.scan.return_value = scan_obj
    return iceberg_table


def _mock_catalog(iceberg_table: MagicMock, tables=("batting",)) -> MagicMock:
    catalog = MagicMock()
    catalog.list_namespaces.return_value = ["baseball.mlb"]
    catalog.list_tables.return_value = list(tables)
    catalog.get_table.return_value = iceberg_table
    return catalog


def _duckdb_cfg(streaming_enabled: bool = True) -> MagicMock:
    cfg = MagicMock()
    cfg.memory_limit = "512MB"
    cfg.threads = 2
    cfg.temp_directory = "/tmp"
    cfg.streaming_enabled = streaming_enabled
    return cfg


def _run(sql: str, streaming: bool, streaming_enabled: bool = True):
    arrow = pa.table({"id": [1, 2, 3], "val": ["a", "b", "c"]})
    iceberg_table = _mock_iceberg_table(arrow)
    catalog = _mock_catalog(iceberg_table)

    # CAT-269: streaming now goes through core.sequential_scan; delegate to the
    # mock scan's reader so these tests keep pinning *when* streaming engages.
    with patch("core.query._get_available_views", return_value={}), \
         patch("core.query._get_fusion_identifiers", return_value={}), \
         patch("core.query.sequential_batch_reader",
               side_effect=lambda scan: scan.to_arrow_batch_reader()), \
         patch("core.query.count_only_projection", return_value=None), \
         patch("config.settings.get_duckdb_config",
               return_value=_duckdb_cfg(streaming_enabled)):
        con, _ = _setup_duckdb_with_tables(catalog, sql, streaming=streaming)
    return con, iceberg_table.scan.return_value


class TestTableScanCount:
    def test_single_reference(self):
        assert _table_scan_count(
            "SELECT * FROM baseball.mlb.batting", "baseball.mlb.batting"
        ) == 1

    def test_self_join_counts_two(self):
        sql = (
            "SELECT a.id FROM baseball.mlb.batting a "
            "JOIN baseball.mlb.batting b ON a.id = b.id"
        )
        assert _table_scan_count(sql, "baseball.mlb.batting") == 2

    def test_quoted_and_spaced_identifier(self):
        sql = 'SELECT * FROM "baseball" . "mlb" . "batting"'
        assert _table_scan_count(sql, "baseball.mlb.batting") == 1

    def test_string_literal_not_counted(self):
        sql = "SELECT * FROM baseball.mlb.batting WHERE val = 'baseball.mlb.batting'"
        assert _table_scan_count(sql, "baseball.mlb.batting") == 1


class TestStreamingGating:
    def test_single_table_single_scan_streams(self):
        con, scan = _run("SELECT count(*) FROM baseball.mlb.batting", streaming=True)
        try:
            scan.to_arrow_batch_reader.assert_called_once()
            scan.to_arrow.assert_not_called()
        finally:
            con.close()

    def test_streaming_false_materializes(self):
        con, scan = _run("SELECT count(*) FROM baseball.mlb.batting", streaming=False)
        try:
            scan.to_arrow.assert_called_once()
            scan.to_arrow_batch_reader.assert_not_called()
        finally:
            con.close()

    def test_streaming_disabled_by_config_materializes(self):
        con, scan = _run(
            "SELECT count(*) FROM baseball.mlb.batting",
            streaming=True,
            streaming_enabled=False,
        )
        try:
            scan.to_arrow.assert_called_once()
            scan.to_arrow_batch_reader.assert_not_called()
        finally:
            con.close()

    def test_self_reference_falls_back_to_materialization(self):
        sql = (
            "SELECT a.id FROM baseball.mlb.batting a "
            "JOIN baseball.mlb.batting b ON a.id = b.id"
        )
        con, scan = _run(sql, streaming=True)
        try:
            # Scanned twice → single-pass reader unsafe → must materialize.
            scan.to_arrow.assert_called_once()
            scan.to_arrow_batch_reader.assert_not_called()
        finally:
            con.close()


class TestStreamingCorrectness:
    def test_streamed_view_returns_correct_rows(self):
        con, _ = _run("SELECT count(*) FROM baseball.mlb.batting", streaming=True)
        try:
            n = con.execute(
                "SELECT count(*) AS n FROM baseball.mlb.batting"
            ).fetchone()[0]
            assert n == 3
        finally:
            con.close()

    def test_streamed_aggregate_matches(self):
        con, _ = _run("SELECT sum(id) FROM baseball.mlb.batting", streaming=True)
        try:
            total = con.execute(
                "SELECT sum(id) AS s FROM baseball.mlb.batting"
            ).fetchone()[0]
            assert total == 6
        finally:
            con.close()
