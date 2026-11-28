"""CAT-94 / CAT-95 ac-3 / CAT-97 ac-1: the query error envelope."""

import asyncio
from unittest.mock import MagicMock, patch

import duckdb
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import api.routes.query as query_routes
from api.query_errors import (
    QueryHTTPException,
    ResultTooLarge,
    classify,
    query_exception_handler,
    sanitize,
)
from core.data_policies.enforcement import PolicyApplicationError, TablePolicy
from core.sql_guard import ForbiddenStatement, SqlSyntaxError


class TestClassify:
    @pytest.mark.parametrize("exc, status, code", [
        (duckdb.ParserException("Parser Error: syntax error at or near \"SELEC\""), 400, "SYNTAX_ERROR"),
        (SqlSyntaxError("Parser Error: x"), 400, "SYNTAX_ERROR"),
        (duckdb.BinderException("Binder Error: Referenced column \"nope\" not found"), 400, "BINDER_ERROR"),
        (duckdb.CatalogException("Catalog Error: Table with name t does not exist!"), 400, "CATALOG_ERROR"),
        (duckdb.PermissionException("Permission Error: Cannot access file \"/etc/hosts\""), 403, "FORBIDDEN_STATEMENT"),
        (ForbiddenStatement("COPY statements are not allowed"), 400, "FORBIDDEN_STATEMENT"),
        (PolicyApplicationError("A data policy on c.n.t could not be applied"), 400, "POLICY_ERROR"),
        (PermissionError("Access denied to table(s): c.n.t"), 403, "POLICY_DENIED"),
        (duckdb.InterruptException("INTERRUPT Error: Interrupted!"), 504, "TIMEOUT"),
        (asyncio.TimeoutError(), 504, "TIMEOUT"),
        (duckdb.OutOfMemoryException("Out of Memory Error: could not allocate"), 503, "RESOURCE_LIMIT"),
        (ResultTooLarge("Query returned 2,000,000 rows"), 400, "RESOURCE_LIMIT"),
        (duckdb.ConversionException("Conversion Error: Could not convert string 'a' to INT32"), 400, "QUERY_ERROR"),
        (QueryHTTPException(429, "RATE_LIMITED", "slow down"), 429, "RATE_LIMITED"),
        (HTTPException(status_code=429, detail="x"), 429, "RATE_LIMITED"),
        (KeyError("boom"), 500, "INTERNAL_ERROR"),
    ])
    def test_codes(self, exc, status, code):
        got_status, got_code, message = classify(exc)
        assert (got_status, got_code) == (status, code)
        assert isinstance(message, str) and message

    def test_binder_root_cause_is_returned(self):
        _, _, message = classify(duckdb.BinderException('Binder Error: Referenced column "regon" not found'))
        assert 'Referenced column "regon" not found' in message

    def test_table_load_error_hides_storage_details(self):
        exc = RuntimeError(
            "Failed to load table c.n.t: s3://AKIAXXXX:supersecret@bucket/warehouse/x.parquet unreachable"
        )
        status, code, message = classify(exc)
        assert (status, code) == (500, "INTERNAL_ERROR")
        assert message == "Failed to load table c.n.t"

    def test_unknown_errors_are_generic(self):
        _, _, message = classify(KeyError("/proc/self/environ"))
        assert "environ" not in message


class TestSanitize:
    @pytest.mark.parametrize("raw, leaked", [
        ('IO Error: Cannot open file "/var/lib/catalyst/secret.db"', "/var/lib"),
        ("HTTP error on s3://AKIA123:topsecret@bucket/key", "topsecret"),
        ("https://user:hunter2@minio:9000/x failed", "hunter2"),
        ("connect failed password=hunter2 host=db", "hunter2"),
        ("AWS_SECRET_ACCESS_KEY=abc123 rejected", "abc123"),
        ("s3.secret-access-key: abc123", "abc123"),
    ])
    def test_strips_secrets_and_paths(self, raw, leaked):
        assert leaked not in sanitize(raw)

    def test_strips_tracebacks_and_truncates(self):
        out = sanitize("Binder Error: x\nTraceback (most recent call last):\n  File \"/app/core/query.py\"")
        assert "Traceback" not in out and "/app" not in out
        assert len(sanitize("e" * 5000)) <= 503

    def test_keeps_table_identifiers(self):
        assert "mlb.lahman.batting" in sanitize("Catalog Error: Table mlb.lahman.batting does not exist")


# ------------------------------------------------------------ endpoints ----

@pytest.fixture
def client(monkeypatch):
    catalog = MagicMock()
    catalog.list_namespaces.return_value = []
    monkeypatch.setattr(query_routes, "_check_query_rate_limit", lambda request: None)
    monkeypatch.setattr(query_routes, "get_catalog", lambda: catalog)
    monkeypatch.setattr(query_routes, "_auto_routing_enabled", lambda: False)
    app = FastAPI()
    app.include_router(query_routes.router)
    app.add_exception_handler(QueryHTTPException, query_exception_handler)
    with patch("core.query._get_available_views", return_value={}), \
         patch("core.query._get_fusion_identifiers", return_value={}):
        yield TestClient(app)


def _envelope(resp, status, code):
    assert resp.status_code == status, resp.text
    body = resp.json()
    assert body["error_code"] == code
    assert isinstance(body["detail"], str) and body["detail"]
    return body["detail"]


class TestEndpoints:
    def test_binder_error(self, client):
        detail = _envelope(client.post("/query/sql", json={"sql": "SELECT nope"}), 400, "BINDER_ERROR")
        assert "nope" in detail

    def test_syntax_error(self, client):
        _envelope(client.post("/query/sql", json={"sql": "SELEC 1"}), 400, "SYNTAX_ERROR")

    def test_multi_statement(self, client):
        _envelope(client.post("/query/sql", json={"sql": "SELECT 1; SELECT 2"}), 400, "FORBIDDEN_STATEMENT")

    def test_external_access_does_not_leak_path(self, client):
        detail = _envelope(
            client.post("/query/sql", json={"sql": "SELECT * FROM read_text('/etc/hosts')"}),
            403, "FORBIDDEN_STATEMENT",
        )
        assert "/etc/hosts" not in detail

    def test_empty_sql(self, client):
        _envelope(client.post("/query/sql", json={"sql": "   "}), 400, "SYNTAX_ERROR")

    def test_broken_policy_is_policy_error(self, client, monkeypatch):
        def broken(request):
            def resolve(tables):
                raise PolicyApplicationError("A data policy on c.n.t could not be applied")
            return resolve

        monkeypatch.setattr(query_routes, "_policy_resolver", broken)
        catalog = query_routes.get_catalog()
        catalog.list_namespaces.return_value = ["c.n"]
        catalog.list_tables.return_value = ["t"]
        detail = _envelope(client.post("/query/sql", json={"sql": "SELECT * FROM c.n.t"}), 400, "POLICY_ERROR")
        assert "c.n.t" in detail

    def test_policy_denied(self, client, monkeypatch):
        def deny(request):
            def resolve(tables):
                raise PermissionError("Access denied to table(s): c.n.t")
            return resolve

        monkeypatch.setattr(query_routes, "_policy_resolver", deny)
        catalog = query_routes.get_catalog()
        catalog.list_namespaces.return_value = ["c.n"]
        catalog.list_tables.return_value = ["t"]
        _envelope(client.post("/query/sql", json={"sql": "SELECT * FROM c.n.t"}), 403, "POLICY_DENIED")

    def test_paginated_and_explain_and_stats(self, client):
        _envelope(client.post("/query/sql/paginated", json={"sql": "SELECT nope"}), 400, "BINDER_ERROR")
        _envelope(client.post("/query/explain", json={"sql": "SELECT nope"}), 400, "BINDER_ERROR")
        _envelope(client.post("/query/sql/column-stats", json={"sql": "SELECT nope", "column": "x"}),
                  400, "BINDER_ERROR")

    def test_rate_limited(self, client, monkeypatch):
        def limited(request):
            raise QueryHTTPException(429, "RATE_LIMITED", "Query rate limit exceeded.", headers={"Retry-After": "7"})

        monkeypatch.setattr(query_routes, "_check_query_rate_limit", limited)
        resp = client.post("/query/sql", json={"sql": "SELECT 1"})
        _envelope(resp, 429, "RATE_LIMITED")
        assert resp.headers["Retry-After"] == "7"

    def test_success_unchanged(self, client):
        resp = client.post("/query/sql", json={"sql": "SELECT 42 AS x"})
        assert resp.status_code == 200 and resp.json()["data"] == {"x": [42]}


class TestTimeoutMiddleware:
    def test_query_timeout_is_structured_json(self):
        from api.middleware.timeout import TimeoutConfig, TimeoutMiddleware

        cfg = TimeoutConfig()
        cfg.path_timeouts = {"/query": 0.05}
        app = FastAPI()

        @app.post("/query/sql")
        async def slow():
            await asyncio.sleep(1)

        app.add_middleware(TimeoutMiddleware, config=cfg)
        resp = TestClient(app).post("/query/sql")
        assert resp.status_code == 504
        body = resp.json()
        assert body["error_code"] == "TIMEOUT" and "timed out" in body["detail"]
        assert "datafusion" in body["detail"]
