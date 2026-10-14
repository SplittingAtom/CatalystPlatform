"""CAT-214: POST /query/sql with read_only=true accepts only a single SELECT."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

import api.routes.query as query_routes
from api.routes.query import SQLQueryRequest


def _request(super_admin=False):
    user = SimpleNamespace(id="u1", email="a@example.com", is_super_admin=super_admin)
    return SimpleNamespace(state=SimpleNamespace(user=user), client=SimpleNamespace(host="127.0.0.1"))


@pytest.fixture
def route(monkeypatch):
    calls = []

    def fake_execute(catalog, sql, read_only=False):
        calls.append((sql, read_only))
        return {"schema": [], "data": {}, "row_count": 0, "execution_time_ms": 1.0}

    monkeypatch.setattr(query_routes, "_check_query_rate_limit", lambda request: None)
    monkeypatch.setattr(query_routes, "_check_data_policies_with_masking", lambda sql, request: ([], []))
    monkeypatch.setattr(query_routes, "get_catalog", lambda: object())
    monkeypatch.setattr(query_routes, "_execute_sql_sync", fake_execute)
    return calls


def test_read_only_defaults_to_false():
    assert SQLQueryRequest(sql="SELECT 1").read_only is False


@pytest.mark.anyio
async def test_read_only_select_executes_sandboxed(route):
    await query_routes.execute_sql_query(SQLQueryRequest(sql="SELECT 1", read_only=True), _request())
    assert route == [("SELECT 1", True)]


@pytest.mark.anyio
@pytest.mark.parametrize("super_admin", [False, True])
@pytest.mark.parametrize("sql", [
    "CREATE TABLE t AS SELECT 1",
    "SELECT 1; DROP TABLE t",
    "COPY (SELECT 1) TO 'x.csv'",
    "SELEC 1",
])
async def test_read_only_rejects_non_select_for_everyone(route, sql, super_admin):
    with pytest.raises(HTTPException) as exc:
        await query_routes.execute_sql_query(
            SQLQueryRequest(sql=sql, read_only=True), _request(super_admin=super_admin))
    assert exc.value.status_code == 400
    assert route == []


@pytest.mark.anyio
async def test_row_filtered_sql_is_revalidated(route, monkeypatch):
    monkeypatch.setattr(query_routes, "_check_data_policies_with_masking",
                        lambda sql, request: ([], ["filter"]))
    with patch("core.data_policies.row_filter.apply_row_filters",
               return_value="SELECT 1; SELECT 2"):
        with pytest.raises(HTTPException) as exc:
            await query_routes.execute_sql_query(
                SQLQueryRequest(sql="SELECT 1", read_only=True), _request())
    assert exc.value.status_code == 400
    assert route == []


@pytest.mark.anyio
async def test_default_path_is_not_sandboxed(route):
    await query_routes.execute_sql_query(SQLQueryRequest(sql="SELECT 1"), _request())
    assert route == [("SELECT 1", False)]
