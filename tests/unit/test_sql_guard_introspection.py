"""L6 (security review wave 1): lake queries cannot read the connection's
settings (spill paths, allowed_directories, memory limits).

``lock_configuration`` stops a query from *changing* settings but not from
reading them, so the functions and catalog views that expose them are refused
by the statement validator, from DuckDB's parsed AST.
"""

from unittest.mock import MagicMock, patch

import pytest

from core.sql_guard import ForbiddenStatement, require_no_settings_introspection


@pytest.mark.parametrize("sql", [
    "SELECT current_setting('temp_directory')",
    "SELECT \"current_setting\"('temp_directory')",
    "SELECT system.main.current_setting('memory_limit')",
    "SELECT CURRENT_SETTING('temp_directory')",
    "SELECT * FROM duckdb_settings()",
    "FROM duckdb_settings()",
    "SELECT value FROM duckdb_settings() WHERE name = 'allowed_directories'",
    "SELECT * FROM duckdb_temporary_files()",
    "SELECT * FROM duckdb_extensions()",
    "SELECT * FROM duckdb_databases",
    "SELECT * FROM duckdb_profiling_settings()",
    "SELECT * FROM pg_settings",
    "SELECT * FROM pg_catalog.pg_settings",
    "SELECT * FROM pragma_database_size()",
    "SELECT * FROM which_secret('s3://x', 's3')",
    "SELECT * FROM query('SELECT current_setting(''temp_directory'')')",
    "WITH s AS (SELECT current_setting('temp_directory') AS d) SELECT * FROM s",
    "SELECT 1 WHERE (SELECT current_setting('threads')) IS NOT NULL",
    "SELECT list_transform([1], x -> current_setting('temp_directory'))",
    "SUMMARIZE SELECT current_setting('temp_directory')",
    "EXPLAIN SELECT current_setting('temp_directory')",
    "PIVOT (SELECT current_setting('temp_directory') AS a, 1 AS b) ON a USING sum(b)",
    "CREATE TABLE t AS SELECT current_setting('temp_directory') AS d",
])
def test_settings_introspection_is_refused(sql):
    with pytest.raises(ForbiddenStatement):
        require_no_settings_introspection(sql)


@pytest.mark.parametrize("sql", [
    "SELECT 1",
    "SELECT query, setting FROM c.n.t",
    "SELECT * FROM c.n.duckdb_notes",
    "SELECT count(*) FROM c.n.t WHERE name = 'current_setting'",
    "SELECT * FROM duckdb_tables()",
    "SELECT table_name FROM duckdb_columns() WHERE column_name = 'x'",
    "SELECT * FROM information_schema.tables",
    "SHOW TABLES",
    "DESCRIBE SELECT 1 AS a",
    "EXPLAIN SELECT 1",
    "SELECT * FROM (PIVOT (SELECT 1 a, 2 b) ON a USING sum(b))",
    "SELECT list_transform([1, 2], x -> x * 2) AS l",
    "SELECT * FROM range(3)",
])
def test_normal_sql_is_allowed(sql):
    require_no_settings_introspection(sql)


def test_query_sql_refuses_current_setting():
    from core.query import query_sql

    with patch("core.query._get_available_views", return_value={}), \
         patch("core.query._get_fusion_identifiers", return_value={}):
        with pytest.raises(ForbiddenStatement):
            query_sql(MagicMock(), "SELECT current_setting('temp_directory') AS d")


def test_query_sql_refuses_introspection_spliced_in_by_a_view():
    from core.query import query_sql
    from core.view_access import ViewRecord

    views = {"c.n.v": ViewRecord("SELECT value FROM duckdb_settings()")}
    with patch("core.query._get_available_views", return_value=views), \
         patch("core.query._get_fusion_identifiers", return_value={}):
        with pytest.raises(ForbiddenStatement):
            query_sql(MagicMock(), "SELECT * FROM c.n.v")


def test_route_error_code_is_forbidden_statement():
    from api.query_errors import classify

    with pytest.raises(ForbiddenStatement) as exc:
        require_no_settings_introspection("SELECT current_setting('temp_directory')")
    status, code, detail = classify(exc.value)
    assert (status, code) == (400, "FORBIDDEN_STATEMENT")
    assert "current_setting" in detail
