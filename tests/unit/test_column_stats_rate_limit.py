"""CAT-84: /query/sql/column-stats is covered by the per-user query rate limit."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import api.routes.query as query_routes
from api.middleware.query_rate_limit import QueryRateLimiterRegistry, load_query_rate_config
from api.middleware.rate_limit import SlidingWindowRateLimiter


from models.auth import AccessLevel, PermissionMatrix

_READER = PermissionMatrix({"query": AccessLevel.READER})  # CAT-253 gate

def _request(user_id="stats-user"):
    user = SimpleNamespace(id=user_id, email="a@example.com", is_super_admin=False, effective_permissions=_READER)
    return SimpleNamespace(state=SimpleNamespace(user=user), client=SimpleNamespace(host="127.0.0.1"))


@pytest.fixture
def stats_route(monkeypatch):
    registry = QueryRateLimiterRegistry(
        load_query_rate_config({}),
        factory=lambda l: SlidingWindowRateLimiter(requests_per_minute=l.per_minute, requests_per_hour=l.per_hour),
    )
    monkeypatch.setattr(query_routes, "_query_rate_registry", registry)
    monkeypatch.setattr(query_routes, "_enforce_ddl_block", lambda sql, request: None)
    monkeypatch.setattr(query_routes, "_check_data_policies_with_masking", lambda sql, request: ([], []))
    monkeypatch.setattr(query_routes, "get_catalog", lambda: object())
    monkeypatch.setattr(query_routes, "_execute_column_stats_sync", lambda catalog, sql, column: {"count": 1})


@pytest.mark.anyio
async def test_column_stats_is_rate_limited(stats_route):
    body = query_routes.ColumnStatsRequest(sql="SELECT x FROM t", column="x")
    for _ in range(20):
        try:
            await query_routes.get_sql_column_stats(body, _request())
        except HTTPException as e:  # downstream shape differences are irrelevant here
            assert e.status_code != 429
    with pytest.raises(HTTPException) as exc:
        await query_routes.get_sql_column_stats(body, _request())
    assert exc.value.status_code == 429
