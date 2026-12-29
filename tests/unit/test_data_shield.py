"""Tests for Shield data-policy enforcement on the /data/* exploration routes.

The /query path already enforces Shield policies (column masking, row filters,
access-deny). These tests lock in the equivalent enforcement on /data GET/POST
(the RESTful exploration path) so a reader cannot pull raw, unmasked, unfiltered
rows and bypass every policy /query applies.

Enforcement is exercised by patching ``_check_table_policies_with_masking`` where
it is imported (``api.routes.data``), mirroring the way /query is tested.
"""

from unittest.mock import MagicMock, patch

import pyarrow as pa
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.routes.data as data_route
from core.data_policies.models import MaskingDirective, RowFilterDirective

TABLE = "sales.crm.customers"
URL = "/data/sales/crm/customers"


# --------------------------------------------------------------------------- #
# Harness (mirrors tests/unit/test_data_pushdown.py)
# --------------------------------------------------------------------------- #
def _iceberg_table(arrow: pa.Table, total: int):
    """Mock whose scan(...) records kwargs and returns count()/to_arrow()."""
    table = MagicMock()

    def _scan(**kwargs):
        s = MagicMock()
        s.kwargs = kwargs
        s.count.return_value = total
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


def _customers_table(n=5):
    return pa.table(
        {
            "id": list(range(n)),
            "email": [f"user{i}@example.com" for i in range(n)],
        }
    )


# --------------------------------------------------------------------------- #
# Column masking
# --------------------------------------------------------------------------- #
class TestDataMasking:
    def test_get_masks_configured_column(self):
        tbl = _iceberg_table(_customers_table(), total=5)
        client = _client(tbl)
        directives = [MaskingDirective(table=TABLE, column="email", function="redact", matched_policy="p1")]

        with patch.object(
            data_route,
            "_check_table_policies_with_masking",
            return_value=(directives, []),
        ):
            r = client.get(f"{URL}?limit=100")

        assert r.status_code == 200, r.text
        data = r.json()["data"]
        # email redacted, id untouched
        assert data["email"] == ["***"] * 5
        assert data["id"] == [0, 1, 2, 3, 4]

    def test_post_masks_configured_column(self):
        tbl = _iceberg_table(_customers_table(), total=5)
        client = _client(tbl)
        directives = [MaskingDirective(table=TABLE, column="email", function="redact", matched_policy="p1")]

        with patch.object(
            data_route,
            "_check_table_policies_with_masking",
            return_value=(directives, []),
        ):
            r = client.post(URL, json={"limit": 100})

        assert r.status_code == 200, r.text
        assert r.json()["data"]["email"] == ["***"] * 5

    def test_no_policy_returns_data_unchanged(self):
        tbl = _iceberg_table(_customers_table(), total=5)
        client = _client(tbl)

        with patch.object(
            data_route,
            "_check_table_policies_with_masking",
            return_value=([], []),
        ):
            r = client.get(f"{URL}?limit=100")

        assert r.status_code == 200, r.text
        data = r.json()["data"]
        assert data["email"] == [f"user{i}@example.com" for i in range(5)]


# --------------------------------------------------------------------------- #
# Access deny -> 403
# --------------------------------------------------------------------------- #
class TestDataAccessDeny:
    def _deny(self, *args, **kwargs):
        raise PermissionError("Access denied to table(s): sales.crm.customers.")

    def test_get_permission_error_is_403(self):
        tbl = _iceberg_table(_customers_table(), total=5)
        client = _client(tbl)
        with patch.object(
            data_route, "_check_table_policies_with_masking", side_effect=self._deny
        ):
            r = client.get(f"{URL}?limit=100")
        assert r.status_code == 403
        assert "Access denied" in r.json()["detail"]

    def test_post_permission_error_is_403(self):
        tbl = _iceberg_table(_customers_table(), total=5)
        client = _client(tbl)
        with patch.object(
            data_route, "_check_table_policies_with_masking", side_effect=self._deny
        ):
            r = client.post(URL, json={"limit": 100})
        assert r.status_code == 403

    def test_schema_permission_error_is_403(self, catalog_reader):
        tbl = _iceberg_table(_customers_table(), total=5)
        client = _client(tbl)
        with patch.object(
            data_route, "_check_table_policies_with_masking", side_effect=self._deny
        ):
            r = client.get(f"{URL}/schema")
        assert r.status_code == 403

    def test_stats_permission_error_is_403(self):
        tbl = _iceberg_table(_customers_table(), total=5)
        client = _client(tbl)
        with patch.object(
            data_route, "_check_table_policies_with_masking", side_effect=self._deny
        ):
            r = client.get(f"{URL}/stats")
        assert r.status_code == 403


# --------------------------------------------------------------------------- #
# Row filters: pushed into the scan, limit pushdown disabled
# --------------------------------------------------------------------------- #
class TestDataRowFilter:
    def test_get_row_filter_pushed_into_scan_and_disables_limit_pushdown(self):
        tbl = _iceberg_table(_customers_table(), total=5)
        client = _client(tbl)
        rf = [RowFilterDirective(table=TABLE, expression="id >= 2", matched_policy="p1")]

        with patch.object(
            data_route,
            "_check_table_policies_with_masking",
            return_value=([], rf),
        ):
            r = client.get(f"{URL}?limit=100")

        assert r.status_code == 200, r.text
        # row filter is applied inside the scan (same engine as /query)
        assert any(c.get("row_filter") == "(id >= 2)" for c in tbl.scan_calls), tbl.scan_calls
        # limit pushdown is disabled when a row filter reduces the row set
        assert all("limit" not in c for c in tbl.scan_calls), tbl.scan_calls

    def test_post_row_filter_pushed_into_scan(self):
        tbl = _iceberg_table(_customers_table(), total=5)
        client = _client(tbl)
        rf = [RowFilterDirective(table=TABLE, expression="id >= 2", matched_policy="p1")]

        with patch.object(
            data_route,
            "_check_table_policies_with_masking",
            return_value=([], rf),
        ):
            r = client.post(URL, json={"limit": 100})

        assert r.status_code == 200, r.text
        assert any(c.get("row_filter") == "(id >= 2)" for c in tbl.scan_calls), tbl.scan_calls
        assert all("limit" not in c for c in tbl.scan_calls), tbl.scan_calls

    def test_row_filter_for_other_table_is_ignored(self):
        # A directive scoped to a different table must not affect this scan.
        tbl = _iceberg_table(_customers_table(), total=5)
        client = _client(tbl)
        rf = [RowFilterDirective(table="other.ns.tbl", expression="id >= 2", matched_policy="p1")]

        with patch.object(
            data_route,
            "_check_table_policies_with_masking",
            return_value=([], rf),
        ):
            r = client.get(f"{URL}?limit=100")

        assert r.status_code == 200, r.text
        assert all("row_filter" not in c for c in tbl.scan_calls), tbl.scan_calls
        # no row filter → limit pushdown remains active
        assert any(c.get("limit") == 100 for c in tbl.scan_calls), tbl.scan_calls
