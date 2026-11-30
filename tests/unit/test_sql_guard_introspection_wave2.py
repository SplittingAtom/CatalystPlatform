"""Wave-2 review L1 + L4: deny-list bypasses closed, lexer fallback only checks call/relation positions."""

import pytest

from core.sql_guard import ForbiddenStatement, require_no_settings_introspection


@pytest.mark.parametrize("sql", [
    "SELECT * FROM query_table('pg_catalog.pg_settings')",
    "SELECT * FROM query_table(['pg_settings'])",
    "SELECT * FROM json_execute_serialized_sql(json_serialize_sql('SELECT current_setting(''temp_directory'')'))",
    "SELECT json_deserialize_sql(json_serialize_sql('SELECT 1'))",
    "SELECT json_serialize_sql('SELECT 1')",
])
def test_bypass_functions_refused(sql):
    with pytest.raises(ForbiddenStatement):
        require_no_settings_introspection(sql)


@pytest.mark.parametrize("sql", [
    # lexer fallback (top-level PIVOT / EXPLAIN / DDL) with look-alike names in column positions
    "PIVOT (SELECT 1 AS duckdb_a, 2 AS b) ON duckdb_a USING sum(b)",
    "EXPLAIN SELECT duckdb_x, pragma_y AS pragma_z FROM c.n.t WHERE duckdb_x = 1",
    "EXPLAIN SELECT 1 AS duckdb_alias",
    "EXPLAIN SELECT * FROM c.n.t AS duckdb_t",
    # CTE named like a catalog function (AST path)
    "WITH duckdb_x AS (SELECT 1 AS a) SELECT * FROM duckdb_x",
])
def test_lookalike_names_outside_call_or_relation_positions_allowed(sql):
    require_no_settings_introspection(sql)


@pytest.mark.parametrize("sql", [
    "EXPLAIN SELECT * FROM duckdb_settings()",
    "EXPLAIN SELECT * FROM duckdb_databases",
    "EXPLAIN SELECT * FROM t, duckdb_databases",
    "EXPLAIN SELECT * FROM x JOIN system.main.duckdb_databases ON true",
    "EXPLAIN SELECT * FROM pg_settings",
    "PIVOT duckdb_databases ON a USING sum(b)",
    "EXPLAIN SELECT duckdb_x FROM pragma_database_size()",
    # CTE scope: only the body sees the CTE name, the definition does not shadow itself
    "WITH duckdb_databases AS (SELECT * FROM duckdb_databases) SELECT * FROM duckdb_databases",
    "SELECT * FROM (WITH duckdb_databases AS (SELECT 1) SELECT * FROM duckdb_databases), duckdb_databases",
])
def test_real_relation_or_call_positions_still_refused(sql):
    with pytest.raises(ForbiddenStatement):
        require_no_settings_introspection(sql)
