"""Cost-based DuckDB/DataFusion routing for /query/sql (CAT-261)."""

import json
from types import SimpleNamespace

from models.auth import AccessLevel, PermissionMatrix

_READER = PermissionMatrix({"query": AccessLevel.READER})  # CAT-253 gate

import httpx
import pytest
from fastapi import HTTPException

import api.routes.query as query_routes
from api.query_routing import (
    DataFusionClient,
    DataFusionError,
    RouteDecision,
    TableSize,
    Thresholds,
    decide,
    may_fall_back,
    referenced_tables,
    table_size,
)

T = Thresholds(datafusion_min_bytes=64 * 2**20, datafusion_min_rows=10_000_000, duckdb_fallback_max_bytes=512 * 2**20)
BIG = TableSize(rows=60_000_000, bytes=2 * 2**30)
SMALL = TableSize(rows=128_598, bytes=1_579_423)


@pytest.mark.parametrize("sql,expected", [
    ("SELECT * FROM a.b.c", ["a.b.c"]),
    ("SELECT * FROM a.b.c x JOIN d.e.f y ON x.i = y.i", ["a.b.c", "d.e.f"]),
    ("WITH t AS (SELECT * FROM a.b.c) SELECT * FROM t", ["a.b.c"]),
    ("SELECT * FROM (SELECT * FROM A.B.C) s WHERE s.x IN (SELECT x FROM a.b.c)", ["a.b.c"]),
    ("SELECT 1", []),
    ("not sql at all (", []),
])
def test_referenced_tables(sql, expected):
    assert referenced_tables(sql) == expected


def test_explicit_engine_always_wins():
    assert decide("datafusion", "SELECT * FROM a.b.c", False, lambda t: SMALL, T) == RouteDecision("datafusion", "explicit")
    assert decide("duckdb", "SELECT * FROM a.b.c", True, lambda t: BIG, T) == RouteDecision("duckdb", "explicit")


def test_flag_off_and_no_engine_means_duckdb_without_catalog_lookups():
    def boom(t):
        raise AssertionError("no lookup expected")
    assert decide(None, "SELECT * FROM a.b.c", False, boom, T) == RouteDecision("duckdb", "default")


def test_auto_routes_big_tables_to_datafusion_and_small_to_duckdb():
    sizes = {"bench.bench_tpch.lineitem": BIG, "mlb.lahman.batting": SMALL}
    big = decide("auto", "SELECT count(*) FROM bench.bench_tpch.lineitem", False, sizes.get, T)
    assert (big.engine, big.reason) == ("datafusion", "auto:size") and big.est_rows == BIG.rows
    small = decide(None, "SELECT * FROM mlb.lahman.batting LIMIT 10", True, sizes.get, T)
    assert (small.engine, small.reason) == ("duckdb", "auto:small")


def test_auto_sums_joined_tables_and_respects_row_threshold():
    sizes = {"a.b.x": TableSize(6_000_000, 10), "a.b.y": TableSize(6_000_000, 10)}
    d = decide("auto", "SELECT * FROM a.b.x JOIN a.b.y USING (k)", False, sizes.get, T)
    assert d.engine == "datafusion" and d.est_rows == 12_000_000


def test_unknown_table_stays_on_duckdb():
    assert decide("auto", "SELECT * FROM a.b.missing", False, lambda t: None, T).reason == "auto:unknown"


@pytest.mark.parametrize("decision,status,expected", [
    (RouteDecision("datafusion", "auto:size", 100 * 2**20), 500, True),
    (RouteDecision("datafusion", "auto:size", 100 * 2**20), 401, False),
    (RouteDecision("datafusion", "auto:size", 100 * 2**20), 403, False),
    (RouteDecision("datafusion", "auto:size", 100 * 2**20), 429, False),
    (RouteDecision("datafusion", "auto:size", 2 * 2**30), 500, False),  # too big for DuckDB
    (RouteDecision("datafusion", "explicit"), 500, False),
])
def test_fallback_rules(decision, status, expected):
    assert may_fall_back(decision, status, T) is expected


def test_table_size_reads_snapshot_summary(tmp_path):
    import pyarrow as pa
    from pyiceberg.catalog.sql import SqlCatalog

    cat = SqlCatalog("t", uri=f"sqlite:///{tmp_path}/c.db", warehouse=f"file://{tmp_path}/wh")
    cat.create_namespace(("lake", "demo"))
    schema = pa.schema([pa.field("id", pa.int64(), nullable=False)])
    tbl = cat.create_table(("lake", "demo", "t"), schema=schema)
    tbl.append(pa.table({"id": list(range(100))}).cast(schema))
    wrapper = SimpleNamespace(get_table=lambda name, use_cache=True: cat.load_table(name))
    size = table_size(wrapper, "lake.demo.t")
    assert size.rows == 100 and size.bytes > 0
    assert table_size(SimpleNamespace(get_table=lambda *a, **k: (_ for _ in ()).throw(KeyError())), "x.y.z") is None


def _flight(handler):
    return DataFusionClient(base_url="http://flight", transport=httpx.MockTransport(handler))


@pytest.mark.anyio
async def test_client_forwards_only_caller_credentials_and_maps_response():
    seen = {}

    def handler(req):
        seen.update(headers=dict(req.headers), body=json.loads(req.content))
        return httpx.Response(200, json={"schema": [{"name": "n", "type": "int64"}], "data": {"n": [5]},
                                         "row_count": 1, "execution_time_ms": 7, "truncated": False})
    out = await _flight(handler).query("SELECT 5 AS n", {"Authorization": "Bearer u", "Cookie": "c", "X-API-Key": "pk"}, 100)
    assert out == {"schema": [{"name": "n", "type": "int64"}], "data": {"n": [5]}, "row_count": 1,
                   "execution_time_ms": 7, "truncated": False}
    assert seen["headers"]["authorization"] == "Bearer u" and seen["headers"]["x-api-key"] == "pk"
    assert "cookie" not in seen["headers"] and seen["body"] == {"sql": "SELECT 5 AS n", "max_rows": 100}


@pytest.mark.anyio
async def test_client_errors_carry_status_and_retry_after():
    client = _flight(lambda req: httpx.Response(429, json={"error": "busy"}, headers={"Retry-After": "1"}))
    with pytest.raises(DataFusionError) as exc:
        await client.query("SELECT 1", {})
    assert (exc.value.status, exc.value.detail, exc.value.retry_after) == (429, "busy", "1")


# ---- handler integration ---------------------------------------------------

def _request():
    user = SimpleNamespace(id="u1", email="a@example.com", is_super_admin=False, effective_permissions=_READER)
    return SimpleNamespace(state=SimpleNamespace(user=user), client=SimpleNamespace(host="127.0.0.1"),
                           headers={"authorization": "Bearer caller"})


@pytest.fixture
def handler_env(monkeypatch):
    calls = {"duckdb": 0, "policies": 0}

    def fake_duckdb(catalog, sql, read_only=False, policy_resolver=None):
        calls["duckdb"] += 1
        return {"schema": [{"name": "x", "type": "int"}], "data": {"x": [1]}, "row_count": 1, "execution_time_ms": 1.0}

    def fake_policies(sql, request):
        calls["policies"] += 1
        return [], []
    monkeypatch.setattr(query_routes, "_check_query_rate_limit", lambda request: None)
    monkeypatch.setattr(query_routes, "_check_data_policies_with_masking", fake_policies)
    monkeypatch.setattr(query_routes, "get_catalog", lambda: object())
    monkeypatch.setattr(query_routes, "_execute_sql_sync", fake_duckdb)
    monkeypatch.setattr(query_routes, "_auto_routing_enabled", lambda: False)
    return calls


@pytest.mark.anyio
async def test_default_is_duckdb_and_reports_engine(handler_env):
    out = await query_routes.execute_sql_query(query_routes.SQLQueryRequest(sql="SELECT 1"), _request())
    assert out["engine"] == "duckdb" and out["routed_reason"] == "default" and handler_env["duckdb"] == 1


@pytest.mark.anyio
async def test_explicit_datafusion_skips_duckdb_and_api_side_policies(handler_env, monkeypatch):
    monkeypatch.setattr(query_routes, "_datafusion", _flight(
        lambda req: httpx.Response(200, json={"schema": [], "data": {}, "row_count": 0, "execution_time_ms": 2})))
    out = await query_routes.execute_sql_query(
        query_routes.SQLQueryRequest(sql="SELECT * FROM a.b.c", engine="datafusion"), _request())
    assert out["engine"] == "datafusion" and out["routed_reason"] == "explicit"
    assert handler_env == {"duckdb": 0, "policies": 0}, "Shield is evaluated by rust-flight for the caller"


@pytest.mark.anyio
async def test_explicit_datafusion_error_is_not_retried(handler_env, monkeypatch):
    monkeypatch.setattr(query_routes, "_datafusion", _flight(lambda req: httpx.Response(500, json={"error": "boom"})))
    with pytest.raises(HTTPException) as exc:
        await query_routes.execute_sql_query(
            query_routes.SQLQueryRequest(sql="SELECT * FROM a.b.c", engine="datafusion"), _request())
    assert exc.value.status_code == 500 and handler_env["duckdb"] == 0


@pytest.mark.anyio
async def test_auto_fallback_to_duckdb_for_moderate_tables(handler_env, monkeypatch):
    monkeypatch.setattr(query_routes, "_datafusion", _flight(lambda req: httpx.Response(500, json={"error": "plan"})))

    async def route(body):
        return RouteDecision("datafusion", "auto:size", 100 * 2**20, 20_000_000)
    monkeypatch.setattr(query_routes, "_route_query", route)
    out = await query_routes.execute_sql_query(
        query_routes.SQLQueryRequest(sql="SELECT * FROM a.b.c", engine="auto"), _request())
    assert out["engine"] == "duckdb" and out["routed_reason"] == "auto:fallback" and handler_env["duckdb"] == 1


# ---- CAT-256 admission header ----------------------------------------------

def test_admission_header_is_hmac_over_principal_and_timestamp():
    import hashlib, hmac
    from api.query_routing import admission_header_value

    value = admission_header_value("u-1", "s3cret", now=1_000_000)
    expected = hmac.new(b"s3cret", b"u-1.1000000", hashlib.sha256).hexdigest()
    assert value == f"1000000.{expected}"
    assert admission_header_value("u-1", None) is None
    assert admission_header_value("u-1", "") is None
    assert admission_header_value(None, "s3cret") is None


@pytest.mark.anyio
async def test_client_sends_admission_header_only_with_secret_and_principal(monkeypatch):
    seen = []

    def handler(req):
        seen.append(dict(req.headers))
        return httpx.Response(200, json={"schema": [], "data": {}, "row_count": 0})

    monkeypatch.delenv("QUERY_ADMISSION_SECRET", raising=False)
    await _flight(handler).query("SELECT 1", {}, principal_id="u-1")
    assert "x-catalyst-query-admitted" not in seen[-1]

    monkeypatch.setenv("QUERY_ADMISSION_SECRET", "s3cret")
    await _flight(handler).query("SELECT 1", {}, principal_id="u-1")
    ts, mac = seen[-1]["x-catalyst-query-admitted"].split(".")
    assert ts.isdigit() and len(mac) == 64
    await _flight(handler).query("SELECT 1", {})
    assert "x-catalyst-query-admitted" not in seen[-1]


@pytest.mark.anyio
async def test_client_surfaces_rate_limited_detail_and_code():
    client = _flight(lambda req: httpx.Response(
        429, json={"detail": "Query rate limit exceeded.", "error_code": "RATE_LIMITED"},
        headers={"Retry-After": "7"}))
    with pytest.raises(DataFusionError) as exc:
        await client.query("SELECT 1", {})
    assert (exc.value.status, exc.value.detail, exc.value.retry_after) == (429, "Query rate limit exceeded.", "7")


@pytest.mark.anyio
async def test_client_surfaces_policy_error_code():
    client = _flight(lambda req: httpx.Response(
        400, json={"detail": "Hash masking is disabled", "error_code": "POLICY_ERROR"}))
    with pytest.raises(DataFusionError) as exc:
        await client.query("SELECT 1", {})
    assert exc.value.error_code == "POLICY_ERROR"
