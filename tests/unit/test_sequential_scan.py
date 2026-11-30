"""Memory-bounded Iceberg streaming for DuckDB (CAT-269)."""

import threading

import duckdb
import pyarrow as pa
import pytest

from core.sequential_scan import (
    count_only_projection,
    is_bare_count,
    narrowest_column,
    sequential_batch_reader,
)


@pytest.fixture
def table(tmp_path):
    """An Iceberg table with 3 data files (one append each)."""
    from pyiceberg.catalog.sql import SqlCatalog

    cat = SqlCatalog("t", uri=f"sqlite:///{tmp_path}/c.db", warehouse=f"file://{tmp_path}/wh")
    cat.create_namespace(("lake", "demo"))
    schema = pa.schema([
        pa.field("id", pa.int64(), nullable=False),
        pa.field("name", pa.string()),
        pa.field("flag", pa.bool_()),
    ])
    tbl = cat.create_table(("lake", "demo", "t"), schema=schema)
    for start in (0, 100, 200):
        ids = list(range(start, start + 100))
        tbl.append(pa.table({"id": ids, "name": [f"n{i}" for i in ids], "flag": [i % 2 == 0 for i in ids]}).cast(schema))
    return tbl


def _rows(reader_or_table):
    t = reader_or_table.read_all() if isinstance(reader_or_table, pa.RecordBatchReader) else reader_or_table
    return sorted(t.to_pylist(), key=lambda r: r["id"])


def test_same_rows_as_pyiceberg(table):
    scan = table.scan()
    assert _rows(sequential_batch_reader(scan)) == _rows(scan.to_arrow())


def test_projection_and_row_filter_respected(table):
    scan = table.scan(row_filter="id >= 150", selected_fields=("id", "flag"))
    reader = sequential_batch_reader(scan)
    assert reader.schema.names == ["id", "flag"]
    rows = _rows(reader)
    assert len(rows) == 150 and rows[0]["id"] == 150


def test_limit_spans_files(table):
    rows = sequential_batch_reader(table.scan(limit=150)).read_all()
    assert rows.num_rows == 150


def test_files_are_read_one_at_a_time(table, monkeypatch):
    from pyiceberg.io.pyarrow import ArrowScan

    original = ArrowScan.to_record_batches
    state = {"active": 0, "peak": 0, "calls": 0}
    lock = threading.Lock()

    def tracked(self, tasks):
        tasks = list(tasks)
        assert len(tasks) == 1, "one file per call"
        with lock:
            state["active"] += 1
            state["calls"] += 1
            state["peak"] = max(state["peak"], state["active"])
        try:
            yield from original(self, tasks)
        finally:
            with lock:
                state["active"] -= 1

    monkeypatch.setattr(ArrowScan, "to_record_batches", tracked)
    sequential_batch_reader(table.scan()).read_all()
    assert state == {"active": 0, "peak": 1, "calls": 3}


def test_duckdb_reads_the_stream(table):
    con = duckdb.connect()
    con.register("t", sequential_batch_reader(table.scan()))
    assert con.execute("SELECT count(*), sum(id) FROM t").fetchone() == (300, sum(range(300)))


@pytest.mark.parametrize("sql,expected", [
    ("SELECT count(*) FROM bench.bench_tpch.lineitem", True),
    ("select COUNT( * ) as n from a.b.c;", True),
    ('SELECT count(*) AS "n" FROM a.b.c', True),
    ("SELECT count(*) FROM a.b.c WHERE x > 1", False),
    ("SELECT count(*), max(x) FROM a.b.c", False),
    ("SELECT count(*) FROM a.b.c GROUP BY y", False),
    ("SELECT count(*) FROM a.b.c JOIN d.e.f ON 1=1", False),
    ("SELECT count(x) FROM a.b.c", False),
])
def test_is_bare_count(sql, expected):
    assert is_bare_count(sql) is expected


def test_narrowest_column_prefers_cheap_types(table):
    assert narrowest_column(table.schema()) == "flag"  # boolean beats long and string


def test_count_only_projection(table):
    assert count_only_projection("SELECT count(*) FROM lake.demo.t", table.schema()) == ("flag",)
    assert count_only_projection("SELECT count(*) FROM lake.demo.t WHERE id > 1", table.schema()) is None


def test_deleted_rows_are_not_returned(table):
    table.delete("id < 50")
    scan = table.scan()
    rows = _rows(sequential_batch_reader(scan))
    assert rows == _rows(scan.to_arrow())
    assert len(rows) == 250 and rows[0]["id"] == 50
