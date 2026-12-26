"""CAT-215: every caller-SQL DuckDB path is sandboxed and single-statement.

Covers the statement classifier (parsed statement types, not the first word),
the core query paths (/query/sql, /paginated, /column-stats, /explain all run
through core.query._setup_duckdb_with_tables) and the route-level block.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import duckdb
import pytest
from fastapi import HTTPException

from core.sql_guard import (
    ForbiddenStatement,
    SqlSyntaxError,
    enforce_statement_policy,
    require_single_statement,
)
from core.view_access import ViewRecord  # public by default

HOSTS = "/etc/hosts"


# --------------------------------------------------------------- classifier --

class TestStatementPolicy:
    @pytest.mark.parametrize("sql", [
        "SELECT 1",
        "WITH a AS (SELECT 1 AS x) SELECT * FROM a",
        "EXPLAIN SELECT 1",
        "DESCRIBE SELECT 1",
        "SELECT 1;",
        "SELECT * FROM (PIVOT (SELECT 1 a, 2 b) ON a IN (1) USING sum(b))",
        f"SELECT * FROM read_text('{HOSTS}')",  # blocked by lock_down, not here
    ])
    def test_non_admin_reads_pass(self, sql):
        enforce_statement_policy(sql, is_admin=False)

    @pytest.mark.parametrize("is_admin", [False, True])
    @pytest.mark.parametrize("sql", [
        "SELECT 1; SELECT 2",
        "SELECT 1; COPY (SELECT 1) TO '/tmp/x.csv'",
        "COPY (SELECT 1) TO '/tmp/x.csv'",
        "ATTACH '/tmp/x.db' AS x",
        "SET enable_external_access = true",
        "RESET lock_configuration",
        "INSTALL httpfs",
        "LOAD httpfs",
        "PRAGMA enable_profiling",
        "EXPORT DATABASE '/tmp/x'",
        "DETACH x",
        "CREATE TYPE e AS ENUM ('a'); SELECT 1",
        # DuckDB 2.0 parses a dynamic PIVOT as one opaque MULTI statement that
        # can wrap a write; refused for everyone (CAT-289).
        "SELECT * FROM (PIVOT (SELECT 1 a, 2 b) ON a USING sum(b))",
        "COPY (PIVOT (SELECT 1 a, 2 b) ON a USING sum(b)) TO '/tmp/x.csv'",
        "INSERT INTO t SELECT * FROM (PIVOT (SELECT 1 a, 2 b) ON a USING sum(b))",
        "CREATE TABLE z AS PIVOT (SELECT 1 a, 2 b) ON a USING sum(b)",
        "PRAGMA show_tables",  # 1.x rewrote read-only PRAGMAs to SELECT; 2.0 does not
    ])
    def test_forbidden_for_everyone(self, sql, is_admin):
        with pytest.raises(ForbiddenStatement):
            enforce_statement_policy(sql, is_admin=is_admin)

    @pytest.mark.parametrize("sql", [
        "CREATE TABLE t AS SELECT 1",
        "  create table t (id int)",
        "INSERT INTO t VALUES (1)",
        "DROP TABLE t",
        "/* sneaky */ DELETE FROM t",
        "-- x\nUPDATE t SET a = 1",
        "CALL pragma_version()",
    ])
    def test_ddl_dml_blocked_for_non_admin_only(self, sql):
        with pytest.raises(ForbiddenStatement):
            enforce_statement_policy(sql, is_admin=False)
        enforce_statement_policy(sql, is_admin=True)

    def test_syntax_error_is_distinct(self):
        with pytest.raises(SqlSyntaxError):
            require_single_statement("SELEC 1")

    def test_empty_input_rejected(self):
        with pytest.raises(ForbiddenStatement):
            require_single_statement("  ;  ")

    def test_parsing_never_touches_files(self, tmp_path):
        (tmp_path / "schema.sql").write_text("CREATE TABLE leak AS SELECT 1;")
        with pytest.raises(ForbiddenStatement):
            require_single_statement(f"IMPORT DATABASE '{tmp_path}'")


# --------------------------------------------------------------- core paths --

@pytest.fixture
def catalog():
    cat = MagicMock()
    cat.list_namespaces.return_value = []
    with patch("core.query._get_available_views", return_value={}), \
         patch("core.query._get_fusion_identifiers", return_value={}):
        yield cat


ESCAPES = [
    f"SELECT * FROM read_text('{HOSTS}')",
    f"SELECT * FROM read_csv('{HOSTS}')",
    f"SELECT * FROM read_blob('{HOSTS}')",
    "SELECT * FROM glob('/etc/*')",
    f"SELECT count(*) FROM read_parquet('{HOSTS}')",
]


class TestCoreQueryPaths:
    @pytest.mark.parametrize("sql", ESCAPES)
    def test_query_sql_blocks_file_reads(self, catalog, sql):
        from core.query import query_sql

        with pytest.raises(duckdb.PermissionException):
            query_sql(catalog, sql)

    @pytest.mark.parametrize("sql", ESCAPES[:2])
    def test_paginated_blocks_file_reads(self, catalog, sql):
        from core.query import query_sql_paginated

        with pytest.raises(duckdb.PermissionException):
            query_sql_paginated(catalog, sql, limit=10, offset=0)

    def test_column_stats_blocks_file_reads(self, catalog):
        from core.query import query_column_stats

        with pytest.raises(duckdb.PermissionException):
            query_column_stats(catalog, f"SELECT * FROM read_text('{HOSTS}')", "content")

    @pytest.mark.parametrize("analyze", [False, True])
    def test_explain_blocks_file_reads(self, catalog, analyze):
        from api.routes.query import _execute_explain_sync

        with pytest.raises(duckdb.PermissionException):
            _execute_explain_sync(catalog, f"SELECT * FROM read_text('{HOSTS}')", analyze)

    def test_copy_to_rejected_and_writes_nothing(self, catalog, tmp_path):
        from core.query import query_sql

        target = tmp_path / "out.csv"
        with pytest.raises(ForbiddenStatement):
            query_sql(catalog, f"COPY (SELECT 1) TO '{target}'")
        with pytest.raises(ForbiddenStatement):
            query_sql(catalog, f"SELECT 1; COPY (SELECT 1) TO '{target}'")
        assert not target.exists()

    def test_attach_rejected(self, catalog, tmp_path):
        from core.query import query_sql

        with pytest.raises(ForbiddenStatement):
            query_sql(catalog, f"ATTACH '{tmp_path / 'x.db'}' AS x")

    def test_set_cannot_reenable_access(self, catalog):
        from core.query import query_sql

        with pytest.raises(ForbiddenStatement):
            query_sql(catalog, "SET enable_external_access = true")

    def test_view_sql_cannot_smuggle_a_second_statement(self, catalog):
        from core.query import query_sql

        evil = "SELECT 1 AS a) SELECT 1; COPY (SELECT 1) TO '/tmp/pwn.csv'; WITH x AS (SELECT 1"
        with patch("core.query._get_available_views", return_value={"c.n.v": ViewRecord(evil)}):
            with pytest.raises(ForbiddenStatement):
                query_sql(catalog, "SELECT * FROM c.n.v")

    def test_normal_queries_and_ctes_still_work(self, catalog):
        from core.query import query_sql

        assert query_sql(catalog, "SELECT 6 * 7 AS x").to_pydict() == {"x": [42]}
        result = query_sql(catalog, "WITH a AS (SELECT range AS n FROM range(5)) SELECT sum(n) AS s FROM a")
        assert result.to_pydict() == {"s": [10]}

    def test_temp_dir_spilling_still_works(self, catalog, tmp_path):
        from core.query import query_sql

        cfg = SimpleNamespace(
            memory_limit="64MB", threads=1, temp_directory=str(tmp_path),
            max_result_rows=0, streaming_enabled=False,
        )
        with patch("config.settings.get_duckdb_config", return_value=cfg):
            result = query_sql(
                catalog,
                "SELECT count(*) AS n FROM (SELECT range AS r, md5(range::VARCHAR) AS h "
                "FROM range(3000000) ORDER BY h)",
            )
        assert result.to_pydict() == {"n": [3000000]}


# -------------------------------------------------------------- route block --

def _request(super_admin=False):
    user = SimpleNamespace(id="u1", email="a@example.com", is_super_admin=super_admin)
    return SimpleNamespace(state=SimpleNamespace(user=user), client=SimpleNamespace(host="127.0.0.1"))


class TestRouteBlock:
    @pytest.mark.parametrize("super_admin", [False, True])
    def test_multi_statement_rejected(self, super_admin):
        from api.routes.query import _enforce_ddl_block

        with pytest.raises(HTTPException) as exc:
            _enforce_ddl_block("SELECT 1; COPY (SELECT 1) TO '/tmp/x'", _request(super_admin))
        assert exc.value.status_code == 400

    def test_admin_session_ddl_still_allowed(self):
        from api.routes.query import _enforce_ddl_block

        _enforce_ddl_block("CREATE TABLE t AS SELECT 1", _request(super_admin=True))

    def test_non_admin_ddl_behind_comment_rejected(self):
        from api.routes.query import _enforce_ddl_block

        with pytest.raises(HTTPException):
            _enforce_ddl_block("/* hi */ DROP TABLE t", _request())

    def test_view_schema_inference_is_sandboxed(self):
        from core.views_repository import infer_view_schema

        # Unsandboxed, binding read_csv samples the file and returns its columns.
        with patch("core.catalog.Catalog", side_effect=RuntimeError("no catalog")):
            assert infer_view_schema(f"SELECT * FROM read_csv('{HOSTS}')", policy_resolver=None) == []
            assert [f.name for f in infer_view_schema("SELECT 1 AS a", policy_resolver=None)] == ["a"]
