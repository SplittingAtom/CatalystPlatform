"""Unit tests for the MCP server: proxy behavior, tool registry, auth pass-through."""

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from mcp_server.server import _forward_headers, _proxy, build_mcp


def _fake_ctx(headers=None):
    """Context stand-in exposing request_context.request.headers."""
    request = SimpleNamespace(headers=httpx.Headers(headers or {}))
    return SimpleNamespace(request_context=SimpleNamespace(request=request))


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


@pytest.fixture()
def anyio_backend():
    return "asyncio"


# ===========================================================================
# Header forwarding
# ===========================================================================


class TestForwardHeaders:
    def test_forwards_api_key_and_authorization(self):
        ctx = _fake_ctx({
            "X-API-Key": "sk_live_123",
            "Authorization": "Bearer tok",
            "Cookie": "secret=1",
            "X-Other": "nope",
        })
        headers = _forward_headers(ctx)
        assert headers == {
            "x-api-key": "sk_live_123",
            "authorization": "Bearer tok",
        }

    def test_no_request_returns_empty(self):
        ctx = SimpleNamespace(
            request_context=SimpleNamespace(request=None)
        )
        assert _forward_headers(ctx) == {}


# ===========================================================================
# Proxy behavior (httpx.MockTransport)
# ===========================================================================


def _patched_client(handler):
    """Patch httpx.AsyncClient inside mcp_server.server with a mock transport."""
    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient

    def factory(**kwargs):
        kwargs["transport"] = transport
        return real_client(**kwargs)

    return patch("mcp_server.server.httpx.AsyncClient", side_effect=factory)


class TestProxy:
    async def _call(self, handler, **kwargs):
        with _patched_client(handler):
            return await _proxy(
                _fake_ctx({"X-API-Key": "sk_live_123"}),
                kwargs.pop("method", "GET"),
                kwargs.pop("path", "/event-hub/streams"),
                **kwargs,
            )

    @pytest.mark.anyio
    async def test_success_returns_body_and_forwards_key(self):
        seen = {}

        def handler(request):
            seen["path"] = request.url.path
            seen["api_key"] = request.headers.get("x-api-key")
            return httpx.Response(200, json={"streams": {}})

        result = await self._call(handler)
        assert result == {"streams": {}}
        assert seen["path"] == "/event-hub/streams"
        assert seen["api_key"] == "sk_live_123"

    @pytest.mark.anyio
    async def test_api_error_returned_as_structured_result(self):
        def handler(request):
            return httpx.Response(403, json={"detail": "Insufficient permissions"})

        result = await self._call(handler)
        assert result["error"] is True
        assert result["status_code"] == 403
        assert result["detail"] == "Insufficient permissions"

    @pytest.mark.anyio
    async def test_non_json_body_degrades_gracefully(self):
        def handler(request):
            return httpx.Response(502, text="Bad Gateway")

        result = await self._call(handler)
        assert result["error"] is True
        assert result["status_code"] == 502


# ===========================================================================
# Tool registry
# ===========================================================================


EXPECTED_TOOLS = {
    "list_streams",
    "poll_events",
    "read_group",
    "ack_group",
    "subscribe_webhook",
    "list_namespaces",
    "list_tables",
    "describe_table",
    "query_sql",
    "query_sql_readonly",
    "query_event_log",
    "publish_message",
    # Feature Store agent surface (spec 3f95f4fa P3, CAT-144)
    "list_entities",
    "search_features",
    "get_feature_view",
    "build_training_set",
    "get_training_dataset",
    "get_entity_features",
}


class TestToolRegistry:
    @pytest.mark.anyio
    async def test_v1_tools_registered(self):
        mcp = build_mcp()
        tools = await mcp.list_tools()
        assert {t.name for t in tools} == EXPECTED_TOOLS

    @pytest.mark.anyio
    async def test_query_event_log_builds_deduped_scoped_sql(self):
        mcp = build_mcp()
        captured = {}

        def handler(request):
            import json
            captured.update(json.loads(request.content))
            return httpx.Response(200, json={"row_count": 0})

        tool = next(
            t for t in mcp._tool_manager.list_tools()
            if t.name == "query_event_log"
        )
        with _patched_client(handler):
            await tool.fn(
                ctx=_fake_ctx(),
                where="stream = 'events:catalog'",
                limit=5,
            )

        sql = captured["sql"]
        assert "FROM catalyst.system.events" in sql
        assert "WHERE stream = 'events:catalog'" in sql
        assert "QUALIFY ROW_NUMBER() OVER (PARTITION BY entry_id" in sql
        assert "LIMIT 5" in sql


# ===========================================================================
# Auth middleware pass-through (deliberate test per decision D-14)
# ===========================================================================


class TestAuthMiddlewarePassThrough:
    def test_mcp_mount_is_exempt(self):
        from api.middleware.auth import is_public_endpoint

        assert is_public_endpoint("/mcp") is True
        assert is_public_endpoint("/mcp/") is True

    def test_lookalike_paths_are_not_exempt(self):
        from api.middleware.auth import is_public_endpoint

        assert is_public_endpoint("/mcpfoo") is False
        assert is_public_endpoint("/mcp-admin") is False


# ===========================================================================
# Flag gating
# ===========================================================================


class TestFlagGatedApp:
    @pytest.mark.anyio
    async def test_disabled_flag_returns_404(self):
        from mcp_server.asgi import FlagGatedMCPApp

        sent = []

        async def send(message):
            sent.append(message)

        async def receive():
            return {"type": "http.request"}

        async def disabled():
            return False

        with patch("mcp_server.asgi._is_mcp_enabled", new=disabled):
            await FlagGatedMCPApp()(
                {"type": "http", "path": "/", "method": "POST"},
                receive,
                send,
            )

        assert sent[0]["status"] == 404
        assert b"MCP is not enabled" in sent[1]["body"]

    @pytest.mark.anyio
    async def test_enabled_flag_delegates_to_mcp_app(self):
        from mcp_server import asgi

        called = {}

        async def fake_app(scope, receive, send):
            called["scope"] = scope

        async def enabled():
            return True

        with patch.object(asgi, "_is_mcp_enabled", new=enabled), \
             patch.object(asgi, "get_mcp_app", return_value=fake_app):
            await asgi.FlagGatedMCPApp()(
                {"type": "http", "path": "/", "method": "POST"},
                None,
                None,
            )
        assert called["scope"]["path"] == "/"


class TestToolAnnotations:
    """Catalyst Agents (fc2ee8af D9): the approval pipeline reads these hints from tools/list."""

    @pytest.mark.anyio
    async def test_read_only_tools_are_annotated_and_lake_sql_is_not(self):
        mcp = build_mcp()
        by_name = {t.name: t for t in await mcp.list_tools()}
        for name in ("list_namespaces", "list_tables", "describe_table", "search_features", "query_event_log",
                     "query_sql_readonly"):
            a = by_name[name].annotations
            assert a is not None and a.read_only_hint is True and a.destructive_hint is False and a.open_world_hint is False, name
        sql = by_name["query_sql"].annotations
        assert sql is not None and sql.read_only_hint is False and sql.destructive_hint is True
        pub = by_name["publish_message"].annotations
        assert pub is not None and pub.read_only_hint is False and pub.destructive_hint is False
        assert all(t.annotations is not None for t in by_name.values()), "every tool declares its hints"
        # on the wire (tools/list) the hints are camelCase, which is what Pi reads
        wire = by_name["list_namespaces"].annotations.model_dump(by_alias=True, exclude_none=True)
        assert wire.get("readOnlyHint") is True


class TestReadOnlyQuery:
    """CAT-214: query_sql_readonly runs SELECT-only SQL; query_event_log shares the path."""

    @staticmethod
    def _tool(name):
        return next(t for t in build_mcp()._tool_manager.list_tools() if t.name == name)

    @staticmethod
    def _recording_handler(captured):
        def handler(request):
            import json
            captured.append(json.loads(request.content))
            return httpx.Response(200, json={"row_count": 1, "data": {"x": [1]}})
        return handler

    @pytest.mark.anyio
    async def test_select_is_proxied_with_read_only(self):
        captured = []
        with _patched_client(self._recording_handler(captured)):
            result = await self._tool("query_sql_readonly").fn(
                ctx=_fake_ctx(), sql="SELECT * FROM mlb.lahman.batting LIMIT 5")
        assert captured == [{"sql": "SELECT * FROM mlb.lahman.batting LIMIT 5", "read_only": True}]
        assert result["row_count"] == 1

    @pytest.mark.anyio
    @pytest.mark.parametrize("sql", [
        "DROP TABLE mlb.lahman.batting",
        "SELECT 1; DROP TABLE t",
        "COPY (SELECT 1) TO 'x.csv'",
        "WITH a AS (SELECT 1) INSERT INTO t SELECT * FROM a",
        "not sql at all",
        "",
    ])
    async def test_non_select_is_rejected_without_calling_the_api(self, sql):
        captured = []
        with _patched_client(self._recording_handler(captured)):
            result = await self._tool("query_sql_readonly").fn(ctx=_fake_ctx(), sql=sql)
        assert captured == []
        assert result["error"] is True and result["status_code"] == 400
        assert "SELECT" in result["detail"]

    @pytest.mark.anyio
    async def test_event_log_query_is_read_only(self):
        captured = []
        with _patched_client(self._recording_handler(captured)):
            await self._tool("query_event_log").fn(ctx=_fake_ctx(), where="stream = 'events:catalog'", limit=5)
        assert captured[0]["read_only"] is True

    @pytest.mark.anyio
    async def test_event_log_where_cannot_smuggle_a_statement(self):
        captured = []
        with _patched_client(self._recording_handler(captured)):
            result = await self._tool("query_event_log").fn(
                ctx=_fake_ctx(), where="true LIMIT 1; COPY (SELECT 1) TO 'x.csv'; SELECT 1 WHERE true", limit=5)
        assert captured == []
        assert result["error"] is True and result["status_code"] == 400
