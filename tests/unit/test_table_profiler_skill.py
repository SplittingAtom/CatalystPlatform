"""Catalog skill table-profiler: MCP client, SQL builders, flags and the paced runner."""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import duckdb
import pytest

from core.sql_guard import lock_down, require_single_select

SCRIPTS = (Path(__file__).resolve().parents[2] / "docker" / "compute-runtimes" / "catalyst-agent-pi"
           / "catalog-skills" / "table-profiler" / "scripts")
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True  # keep __pycache__ out of the shipped skill directory

import catalyst_mcp as mcp_mod  # noqa: E402
import profile_flags as flags  # noqa: E402
import profile_sql as q  # noqa: E402
import profile_table as pt  # noqa: E402
from catalyst_mcp import CatalystMcp, McpAuthError, McpError, McpTimeout, parse_sse, tool_body  # noqa: E402


class TestMcpClient:
    def test_parse_sse_picks_the_answer_to_the_request(self):
        body = ('event: message\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n'
                'event: message\ndata: {"jsonrpc":"2.0","id":7,"result":{"ok":true}}\n\n')
        assert parse_sse(body, 7) == {"jsonrpc": "2.0", "id": 7, "result": {"ok": True}}
        assert parse_sse(body, 8) is None

    def test_parse_sse_keeps_unicode_line_separators_inside_values(self):
        body = 'data: {"jsonrpc":"2.0","id":1,"result":{"v":"a\u2028b\u0085c"}}\r\n\r\n'
        assert parse_sse(body, 1)["result"]["v"] == "a\u2028b\u0085c"

    def test_malformed_event_is_an_mcp_error(self):
        with pytest.raises(McpError):
            parse_sse('data: {"id": 1, \n\n', 1)

    def test_tool_body_prefers_structured_content(self):
        assert tool_body({"structuredContent": {"data": {"n": [1]}}, "content": []}) == {"data": {"n": [1]}}
        assert tool_body({"content": [{"type": "text", "text": '{"a": 1}'}]}) == {"a": 1}

    @pytest.mark.parametrize("status,error", [(400, McpError), (429, McpError), (504, McpTimeout)])
    def test_api_errors_raise_with_status(self, status, error):
        with pytest.raises(error) as e:
            tool_body({"structuredContent": {"error": True, "status_code": status, "detail": "x"}})
        assert e.value.status == status

    def test_tool_failure_mentioning_a_timeout_is_a_timeout(self):
        with pytest.raises(McpTimeout):
            tool_body({"isError": True, "content": [{"type": "text", "text": "ReadTimeout: timed out"}]})

    def test_column_named_timeout_is_not_a_timeout(self):
        with pytest.raises(McpError) as e:
            tool_body({"isError": True, "content": [{"type": "text", "text": "Binder Error: timeout_ms"}]})
        assert not isinstance(e.value, McpTimeout)

    def test_dropped_connection_is_an_mcp_error(self, monkeypatch):
        import http.client

        def drop(*_a, **_k):
            raise http.client.IncompleteRead(b"")

        monkeypatch.setattr(mcp_mod._OPENER, "open", drop)
        with pytest.raises(McpError, match="connection to the MCP server failed"):
            CatalystMcp(url="http://mcp", api_key="pk_live_x").call("list_tables")

    def test_redirects_are_not_followed(self):
        assert mcp_mod._NoRedirect().redirect_request(None, None, 307, "", {}, "http://elsewhere/") is None

    def test_write_tools_are_refused_before_any_request(self):
        client = CatalystMcp(url="http://mcp", api_key="pk_live_test")
        client._post = MagicMock()
        for tool in ("query_sql", "publish_message", "build_training_set"):
            with pytest.raises(McpError, match="not a read-only tool"):
                client.call(tool, sql="DROP TABLE t")
        client._post.assert_not_called()

    def test_missing_environment_is_an_error(self, monkeypatch):
        monkeypatch.delenv("CATALYST_MCP_URL", raising=False)
        monkeypatch.delenv("CATALYST_API_KEY", raising=False)
        with pytest.raises(McpError, match="must be set"):
            CatalystMcp()

    def test_auth_failure_does_not_echo_the_key(self, monkeypatch):
        import urllib.error

        def deny(*_a, **_k):
            raise urllib.error.HTTPError("http://mcp/", 401, "Unauthorized", {}, None)

        monkeypatch.setattr(mcp_mod._OPENER, "open", deny)
        client = CatalystMcp(url="http://mcp", api_key="pk_live_secret_value")
        with pytest.raises(McpAuthError) as e:
            client.call("list_tables")
        assert "pk_live_secret_value" not in str(e.value)
        assert e.value.status == 401


class TestSql:
    @pytest.mark.parametrize("bad", ["a.b", "a.b.c.d", "a.b.c; DROP TABLE x", "a.b.\"c\"", "a..c", "a.b.c\n"])
    def test_table_identifier_rejects_anything_but_three_plain_parts(self, bad):
        with pytest.raises(ValueError):
            q.table_identifier(bad)

    def test_quote_always(self):
        assert q.quote("order") == '"order"'
        assert q.quote('we"ird') == '"we""ird"'

    def test_there_is_no_row_filter_option(self, capsys):
        # A filtered LIMIT on a large table OOM-killed the api pod (2026-10-16).
        with pytest.raises(SystemExit):
            pt.main(["c.n.t", "--where", "x > 1"])

    def test_every_query_mentions_the_table_once_and_names_columns(self):
        basis = q.Basis("c.n.t", 200_000)
        for sql in (q.probe("c.n.t", "x"), q.summarize(basis, ["x", "s"]),
                    q.checks(basis, [("s", ["string", "key", "top"]), ("x", ["tails"])])):
            require_single_select(sql)
            assert sql.count("c.n.t") == 1
            assert "*" not in sql.split("FROM c.n.t")[0].rsplit("SELECT", 1)[-1]


class TestFlags:
    def test_outliers_need_a_value_far_past_the_p01_p99_range(self):
        base = {"name": "fare", "kind": "numeric", "null_pct": 0, "non_null": 100, "distinct_approx": 90}
        assert "OUTLIERS" in flags.column_flags({**base, "min": 0, "max": 99999, "p01": 1, "p99": 80}, 100)
        assert "OUTLIERS" not in flags.column_flags({**base, "min": 0, "max": 200, "p01": 1, "p99": 80}, 100)

    def test_small_integer_codes_are_not_outliers(self):
        col = {"name": "vendor_id", "kind": "numeric", "null_pct": 0, "non_null": 100,
               "distinct_approx": 4, "min": 1, "max": 7, "p01": 1, "p99": 2}
        assert "OUTLIERS" not in flags.column_flags(col, 100)

    def test_key_flags(self):
        base = {"name": "order_id", "kind": "string", "null_pct": 0, "non_null": 1000}
        assert "LIKELY_KEY" in flags.column_flags({**base, "duplicates": 0}, 1000)
        assert "DUPLICATE_KEY" in flags.column_flags({**base, "duplicates": 35}, 1000)
        assert not {"LIKELY_KEY", "DUPLICATE_KEY"} & set(flags.column_flags({**base, "duplicates": 900}, 1000))

    def test_string_and_null_flags(self):
        checks = {"nn": 100, "numeric": 98, "date": 0, "blank": 0}
        col = {"name": "zip", "kind": "string", "null_pct": 60, "non_null": 100, "string_checks": checks}
        assert {"TYPE_SUSPECT", "MOSTLY_NULL"} <= set(flags.column_flags(col, 250))
        assert flags.column_flags({"name": "x", "rows": 10, "non_null": 0, "null_pct": 100}, 10) == ["EMPTY"]
        # SUMMARIZE rounds 99.996% to 100.00; one real value is not empty
        assert "EMPTY" not in flags.column_flags({"name": "x", "rows": 25_000, "non_null": 1, "null_pct": 100}, 25_000)

    def test_negative_measure(self):
        col = {"name": "total_amount", "kind": "numeric", "null_pct": 0, "non_null": 10,
               "distinct_approx": 50, "min": -5, "max": 10}
        assert "NEGATIVE" in flags.column_flags(col, 10)


class LocalMcp:
    """Stands in for the MCP server: runs each query on a locked-down DuckDB."""

    def __init__(self, rows: int):
        self.con = duckdb.connect()
        self.con.execute("ATTACH ':memory:' AS c")
        self.con.execute("CREATE SCHEMA c.n")
        self.con.execute(f"""CREATE TABLE c.n.t AS SELECT
            'o' || range AS order_id,
            (range % 3)::VARCHAR AS status,
            (range % 50)::VARCHAR AS code,
            range % 1000 * 1.5 AS fare,
            TIMESTAMP '2020-01-01' + to_days((range % 100)::INT) AS ts,
            NULL::VARCHAR AS empty_col,
            range % 4 AS "order",
            TIME '10:00:00' + to_minutes((range % 60)::INT) AS tod,
            [1] AS tags
            FROM range({rows})""")
        lock_down(self.con)
        self.sqls: list[str] = []

    def call(self, tool, **args):
        assert tool == "describe_table"
        return {"schema": [
            {"name": "order_id", "type": "string"}, {"name": "status", "type": "string"},
            {"name": "code", "type": "string"}, {"name": "fare", "type": "double"},
            {"name": "ts", "type": "timestamp"}, {"name": "empty_col", "type": "string"},
            {"name": "order", "type": "int"}, {"name": "tod", "type": "time"},
            {"name": "tags", "type": "list<int>"}]}

    def sql(self, query):
        require_single_select(query)
        self.sqls.append(query)
        rel = self.con.execute(query)
        names = [d[0] for d in rel.description]
        rows = rel.fetchall()
        return {n: [r[i] for r in rows] for i, n in enumerate(names)}


class TestProfile:
    @pytest.fixture(autouse=True)
    def _no_pacing(self, monkeypatch):
        monkeypatch.setattr(pt, "MIN_INTERVAL_S", 0)

    def test_small_table_end_to_end(self):
        mcp = LocalMcp(5_000)
        out = pt.profile(mcp, "c.n.t", None, 200_000)
        cols = {c["name"]: c for c in out["columns"]}
        assert out["row_count"] == 5_000 and out["basis"]["kind"] == "full"
        assert out["aborted"] is None and out["errors"] == []
        assert [c["name"] for c in out["not_profiled"]] == ["tags"]
        assert "LIKELY_KEY" in cols["order_id"]["flags"]
        assert "TYPE_SUSPECT" in cols["code"]["flags"]
        assert cols["empty_col"]["flags"] == ["EMPTY"]
        assert sorted(v for v, _ in cols["status"]["top"]) == ["0", "1", "2"]
        assert sum(n for _, n in cols["status"]["top"]) == 5_000
        assert cols["ts"]["future_rows"] == 0 and cols["fare"]["p99"] is not None
        assert sorted(v for v, _ in cols["order"]["top"]) == ["0", "1", "2", "3"]  # reserved word
        assert cols["tod"]["kind"] == "clock" and cols["tod"]["non_null"] == 5_000
        assert out["queries"] == 3  # probe + one SUMMARIZE + one checks query (8 columns, one batch)
        assert all(s.count("c.n.t") == 1 for s in mcp.sqls)

    def test_large_table_is_sampled(self, monkeypatch):
        monkeypatch.setattr(q, "SMALL_ROWS", 1_000)
        out = pt.profile(LocalMcp(5_000), "c.n.t", ["order_id", "fare"], 2_000)
        assert out["row_count"] == "> 1,000" and out["basis"]["rows_limit"] == 2_000
        assert {c["name"]: c["rows"] for c in out["columns"]} == {"order_id": 2_000, "fare": 2_000}

    def test_unknown_column_is_an_error(self):
        with pytest.raises(McpError, match="not in the table"):
            pt.profile(LocalMcp(10), "c.n.t", ["nope"], 200_000)


class TestRunner:
    def _runner(self, effects):
        mcp = MagicMock()
        mcp.sql.side_effect = effects
        sleeps = []
        return pt.Runner(mcp, sleep=sleeps.append, clock=lambda: 0.0), mcp, sleeps

    def test_rate_limit_waits_and_retries(self):
        run, mcp, sleeps = self._runner([McpError("429", 429), {"n": [1]}])
        assert run.sql("probe", "SELECT 1") == {"n": [1]}
        assert pt.RATE_LIMIT_WAIT_S in sleeps and mcp.sql.call_count == 2

    def test_rate_limit_that_persists_aborts(self):
        run, _, _ = self._runner([McpError("429", 429)] * (pt.RATE_LIMIT_RETRIES + 1))
        assert run.sql("probe", "SELECT 1") is None
        assert "rate limit" in run.aborted

    def test_timeout_stops_every_later_query(self):
        run, mcp, _ = self._runner([McpTimeout("504", 504)])
        assert run.sql("summarize", "SELECT 1") is None
        assert run.sql("checks", "SELECT 2") is None
        assert mcp.sql.call_count == 1 and "timed out" in run.aborted

    def test_auth_errors_propagate(self):
        run, _, _ = self._runner([McpAuthError("denied", 401)])
        with pytest.raises(McpAuthError):
            run.sql("probe", "SELECT 1")

    def test_policy_denial_on_one_query_is_recorded_not_fatal(self):
        run, _, _ = self._runner([McpError("HTTP 403: denied", 403), {"n": [1]}])
        assert run.sql("checks", "SELECT 1") is None
        assert run.sql("checks", "SELECT 2") == {"n": [1]}
        assert run.aborted is None and len(run.errors) == 1

    def test_queries_are_paced(self):
        mcp = MagicMock()
        mcp.sql.return_value = {}
        sleeps = []
        run = pt.Runner(mcp, sleep=sleeps.append, clock=lambda: 100.0)
        run.sql("a", "SELECT 1")
        run.sql("b", "SELECT 2")
        assert sleeps == [pt.MIN_INTERVAL_S]
