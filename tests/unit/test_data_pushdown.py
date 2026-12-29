"""Tests for Cycle-3 data-path pushdowns (C3-P1-B / C3-P1-C).

Two levers, both closing the C0-F1 full-materialization OOM class on the
exploration/count paths:
- `core.query.count_rows` counts from Iceberg manifest stats (`scan.count()`)
  instead of `scan().to_arrow().num_rows`.
- `/data/{cat}/{ns}/{tbl}` GET/POST push the page bound (`offset+limit`) into the
  Iceberg scan when there is no server-side filter and no sort, and take the
  total from `scan.count()`. Filtered/sorted requests keep full materialization
  (exact-semantics fallback).
"""

from unittest.mock import MagicMock, patch

import pyarrow as pa
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.routes.data as data_route
from core.query import count_rows


# --------------------------------------------------------------------------- #
# count_rows fast-path
# --------------------------------------------------------------------------- #
class TestCountRowsFastPath:
    def test_count_rows_uses_scan_count_not_materialize(self):
        scan = MagicMock()
        scan.count.return_value = 59_986_052
        table = MagicMock()
        table.scan.return_value = scan
        catalog = MagicMock()
        catalog.get_table.return_value = table

        assert count_rows(catalog, "bench.bench_tpch.lineitem") == 59_986_052
        scan.count.assert_called_once()
        scan.to_arrow.assert_not_called()


# --------------------------------------------------------------------------- #
# /data pushdown
# --------------------------------------------------------------------------- #
def _iceberg_table(arrow: pa.Table, total: int):
    """Mock whose scan(...) records kwargs and returns count()/to_arrow()."""
    table = MagicMock()

    def _scan(**kwargs):
        s = MagicMock()
        s.kwargs = kwargs
        s.count.return_value = total
        # limit pushdown: the scan honours the limit kwarg
        lim = kwargs.get("limit")
        s.to_arrow.return_value = arrow.slice(0, lim) if lim is not None else arrow
        table.scan_calls.append(kwargs)
        return s

    table.scan_calls = []
    table.scan.side_effect = _scan
    return table


def _client(iceberg_table):
    app = FastAPI()
    app.include_router(data_route.router)
    cat = MagicMock()
    cat.get_table.return_value = iceberg_table
    data_route.set_catalog(cat)
    return TestClient(app)


class TestDataGetPushdown:
    def test_no_filter_no_sort_pushes_limit_and_uses_manifest_count(self):
        arrow = pa.table({"id": list(range(1000)), "v": ["x"] * 1000})
        tbl = _iceberg_table(arrow, total=5_000_000)
        client = _client(tbl)

        r = client.get("/data/bench/bench_tpch/lineitem?limit=100&offset=10")
        assert r.status_code == 200, r.text
        body = r.json()
        # total_count comes from manifest stats, not the materialized slice
        assert body["total_count"] == 5_000_000
        assert body["row_count"] == 100
        # a scan was issued with limit = offset + limit = 110
        assert any(c.get("limit") == 110 for c in tbl.scan_calls), tbl.scan_calls

    def test_filter_present_falls_back_to_full_scan(self):
        arrow = pa.table({"id": list(range(1000)), "v": ["x"] * 1000})
        tbl = _iceberg_table(arrow, total=1000)
        client = _client(tbl)

        r = client.get("/data/bench/bench_tpch/lineitem?limit=100&filter=id:gte:500")
        assert r.status_code == 200, r.text
        # No limit pushed (filter reduces rows → limit-before-filter unsafe)
        assert all("limit" not in c for c in tbl.scan_calls), tbl.scan_calls
        # total_count reflects the filtered materialized count (>=1 row, <1000)
        assert r.json()["total_count"] == 500

    def test_sort_present_falls_back_to_full_scan(self):
        arrow = pa.table({"id": list(range(10)), "v": ["x"] * 10})
        tbl = _iceberg_table(arrow, total=10)
        client = _client(tbl)

        r = client.get("/data/bench/bench_tpch/lineitem?limit=5&sort=-id")
        assert r.status_code == 200, r.text
        assert all("limit" not in c for c in tbl.scan_calls), tbl.scan_calls


class TestDataSchemaNoMaterialize:
    def test_schema_uses_batch_reader_not_full_arrow(self, catalog_reader):
        arrow = pa.table({"id": [1], "v": ["x"]})
        table = MagicMock()
        scan = MagicMock()
        reader = MagicMock()
        reader.schema = arrow.schema
        scan.to_arrow_batch_reader.return_value = reader
        table.scan.return_value = scan
        catalog = MagicMock()
        catalog.get_table.return_value = table

        app = FastAPI()
        app.include_router(data_route.router)
        data_route.set_catalog(catalog)
        client = TestClient(app)

        r = client.get("/data/bench/bench_tpch/lineitem/schema")
        assert r.status_code == 200, r.text
        assert {c["name"] for c in r.json()["schema"]} == {"id", "v"}
        scan.to_arrow_batch_reader.assert_called_once()
        scan.to_arrow.assert_not_called()
