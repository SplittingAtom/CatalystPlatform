"""CAT-260: api forwards /query/* to the DuckDB query workers behind a flag."""

import httpx
import pytest

from api.middleware.query_offload import QueryOffloadMiddleware, is_query_path


async def inner_app(scope, receive, send):
    """Stands in for the api's own (in-process) handlers."""
    await send({"type": "http.response.start", "status": 200, "headers": [(b"x-served-by", b"api")]})
    await send({"type": "http.response.body", "body": b'{"served":"api"}'})


def resp(status, body: bytes, headers=None) -> httpx.Response:
    """Upstream response with a streamed body, like a real network response."""
    async def chunks():
        yield body
    return httpx.Response(status, content=chunks(), headers={"content-type": "application/json", **(headers or {})})


def make(flag=True, upstream="http://duckdb-query:8000", handler=None, flag_reader=None):
    seen = []

    def default_handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return resp(200, b'{"served":"worker"}', {"x-served-by": "worker"})

    transport = httpx.MockTransport(handler or default_handler)
    mw = QueryOffloadMiddleware(
        inner_app, upstream=upstream, flag_reader=flag_reader or (lambda key: flag), transport=transport
    )
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=mw, client=("10.0.0.9", 5555)), base_url="http://api")
    return client, seen


@pytest.mark.parametrize("path,expected", [
    ("/query", True), ("/query/sql", True), ("/query/a.b/t/count", True),
    ("/query-history", False), ("/queryx", False), ("/tables", False),
])
def test_is_query_path(path, expected):
    assert is_query_path(path) is expected


@pytest.mark.anyio
async def test_flag_off_runs_in_process():
    client, seen = make(flag=False)
    r = await client.post("/query/sql", json={"sql": "SELECT 1"})
    assert r.json() == {"served": "api"} and seen == []


@pytest.mark.anyio
async def test_flag_on_forwards_request_with_caller_credentials():
    client, seen = make(flag=True)
    r = await client.post(
        "/query/sql?x=1",
        json={"sql": "SELECT 1"},
        headers={"Authorization": "Bearer caller-token", "X-API-Key": "pk_live_k", "X-Forwarded-For": "1.2.3.4"},
    )
    assert r.status_code == 200 and r.json() == {"served": "worker"}
    assert r.headers["x-served-by"] == "worker"
    (req,) = seen
    assert req.method == "POST" and req.url.path == "/query/sql" and req.url.query == b"x=1"
    assert req.headers["authorization"] == "Bearer caller-token"
    assert req.headers["x-api-key"] == "pk_live_k"
    assert req.headers["x-forwarded-for"] == "1.2.3.4, 10.0.0.9"
    assert b'"sql"' in req.content


@pytest.mark.anyio
async def test_upstream_status_and_errors_are_relayed():
    client, _ = make(handler=lambda req: resp(429, b'{"detail":"rate"}', {"Retry-After": "60"}))
    r = await client.post("/query/sql", json={"sql": "SELECT 1"})
    assert r.status_code == 429 and r.headers["retry-after"] == "60"


@pytest.mark.anyio
async def test_unreachable_worker_returns_503():
    def boom(req):
        raise httpx.ConnectError("refused")
    client, _ = make(handler=boom)
    r = await client.post("/query/sql", json={"sql": "SELECT 1"})
    assert r.status_code == 503 and "unavailable" in r.json()["detail"]


@pytest.mark.anyio
@pytest.mark.parametrize("path", ["/tables", "/query-history", "/health"])
async def test_non_query_paths_never_forwarded(path):
    client, seen = make(flag=True)
    r = await client.get(path)
    assert r.json() == {"served": "api"} and seen == []


@pytest.mark.anyio
async def test_no_upstream_configured_runs_in_process():
    client, seen = make(flag=True, upstream="")
    r = await client.post("/query/sql", json={"sql": "SELECT 1"})
    assert r.json() == {"served": "api"} and seen == []


@pytest.mark.anyio
async def test_flag_read_failure_keeps_last_value():
    calls = {"n": 0}

    def flaky(key):
        calls["n"] += 1
        raise RuntimeError("db down")
    client, seen = make(flag_reader=flaky)
    r = await client.post("/query/sql", json={"sql": "SELECT 1"})
    assert r.json() == {"served": "api"}, "unknown flag state defaults to in-process"


def test_upstream_client_never_pools_connections():
    """Pooled keep-alive connections pin all queries to one worker pod."""
    mw = QueryOffloadMiddleware(inner_app, upstream="http://duckdb-query:8000", flag_reader=lambda k: True)
    pool = mw._http()._transport._pool
    assert pool._max_keepalive_connections == 0
