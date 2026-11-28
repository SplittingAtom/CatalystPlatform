"""CAT-96: GET /query/{ns}/{table}/count — dotted namespaces, 404s, Shield."""

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pyiceberg.exceptions import NoSuchTableError

import api.routes.query as query_routes
from api.query_errors import QueryHTTPException, query_exception_handler
from core.data_policies.models import RowFilterDirective


@pytest.fixture
def env(monkeypatch):
    calls = []

    def fake_count(catalog, table_identifier, row_filter=None):
        calls.append((table_identifier, row_filter))
        if table_identifier.endswith("missing"):
            raise NoSuchTableError(f"Table does not exist: {table_identifier} (s3://bucket/x)")
        if table_identifier.endswith("broken"):
            raise OSError("s3://AKIA:secret@bucket/metadata.json unreachable")
        return 42

    monkeypatch.setattr(query_routes, "count_rows", fake_count)
    monkeypatch.setattr(query_routes, "get_catalog", lambda: MagicMock())
    monkeypatch.setattr(query_routes, "_check_table_policies_with_masking", lambda t, r: ([], []))
    app = FastAPI()
    app.include_router(query_routes.router)
    app.add_exception_handler(QueryHTTPException, query_exception_handler)
    return TestClient(app), calls


@pytest.mark.parametrize("path, identifier", [
    ("/query/nyc.taxi/yellowcab2024_25/count", "nyc.taxi.yellowcab2024_25"),
    ("/query/mlb.lahman/batting/count", "mlb.lahman.batting"),
])
def test_count_routes_to_count_handler(env, path, identifier):
    client, calls = env
    resp = client.get(path)
    assert resp.status_code == 200
    assert resp.json() == {"count": 42, "table": identifier}
    assert calls == [(identifier, None)]


def test_table_named_count_still_queryable_via_data_route(env, monkeypatch):
    client, _ = env
    seen = []
    monkeypatch.setattr(query_routes, "_execute_table_query_sync",
                        lambda c, t, *a: seen.append(t) or {"schema": [], "data": {}, "row_count": 0})
    assert client.get("/query/nyc.taxi/yellowcab2024_25").status_code == 200
    assert seen == ["nyc.taxi.yellowcab2024_25"]


def test_unknown_table_404_names_only_identifier(env):
    client, _ = env
    resp = client.get("/query/nyc.taxi/missing/count")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Table not found: nyc.taxi.missing", "error_code": "CATALOG_ERROR"}


def test_storage_failure_is_not_a_404_and_does_not_leak(env):
    client, _ = env
    resp = client.get("/query/nyc.taxi/broken/count")
    assert resp.status_code == 500
    assert "secret" not in resp.text and "s3://" not in resp.text


def test_denied_table_is_403(env, monkeypatch):
    client, calls = env

    def deny(t, r):
        raise PermissionError("Access denied to table(s): nyc.taxi.t")
    monkeypatch.setattr(query_routes, "_check_table_policies_with_masking", deny)
    resp = client.get("/query/nyc.taxi/t/count")
    assert resp.status_code == 403 and resp.json()["error_code"] == "POLICY_DENIED"
    assert calls == []


def test_row_filtered_caller_gets_filtered_count(env, monkeypatch):
    client, calls = env
    rf = RowFilterDirective(table="nyc.taxi.t", expression="vendor_id = 1", matched_policy="p")
    monkeypatch.setattr(query_routes, "_check_table_policies_with_masking", lambda t, r: ([], [rf]))
    assert client.get("/query/nyc.taxi/t/count").status_code == 200
    assert calls == [("nyc.taxi.t", "(vendor_id = 1)")]
