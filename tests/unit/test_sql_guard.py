"""CAT-214: SELECT-only classification and the DuckDB read-only sandbox."""

from unittest.mock import MagicMock, patch

import duckdb
import pytest

from core.sql_guard import ReadOnlyViolation, lock_down, require_single_select


class TestRequireSingleSelect:
    @pytest.mark.parametrize("sql", [
        "SELECT 1",
        "select * from mlb.lahman.batting limit 10;",
        "WITH a AS (SELECT 1 AS x) SELECT * FROM a",
        "SELECT 1 UNION ALL SELECT 2",
        "FROM mlb.lahman.batting LIMIT 5",
        "VALUES (1), (2)",
        "DESCRIBE mlb.lahman.batting",
        "SHOW TABLES",
        "SUMMARIZE mlb.lahman.batting",
        "PRAGMA database_list",  # DuckDB rewrites read-only pragmas to SELECT
        "SELECT ';' AS semicolon_in_a_literal",
        "-- a comment\nSELECT 1",
    ])
    def test_allows_read_queries(self, sql):
        require_single_select(sql)

    @pytest.mark.parametrize("sql", [
        "DROP TABLE t",
        "DELETE FROM t",
        "INSERT INTO t VALUES (1)",
        "UPDATE t SET a = 1",
        "CREATE TABLE t AS SELECT 1",
        "WITH a AS (SELECT 1) INSERT INTO t SELECT * FROM a",
        "COPY (SELECT 1) TO 'out.csv'",
        "EXPORT DATABASE 'dir'",
        "ATTACH 'x.db' AS x",
        "INSTALL httpfs",
        "LOAD httpfs",
        "SET enable_external_access = true",
        "CALL pragma_version()",
        "EXPLAIN SELECT 1",
    ])
    def test_rejects_non_select_statements(self, sql):
        with pytest.raises(ReadOnlyViolation, match="Only SELECT"):
            require_single_select(sql)

    @pytest.mark.parametrize("sql", [
        "SELECT 1; DROP TABLE t",
        "SELECT 1; SELECT 2",
        "SELECT * FROM t WHERE 1=1; COPY (SELECT 1) TO 'x.csv'",
        "PIVOT t ON a",  # a dynamic PIVOT expands to CREATE TYPE + SELECT
    ])
    def test_rejects_multiple_statements(self, sql):
        with pytest.raises(ReadOnlyViolation, match="exactly one"):
            require_single_select(sql)

    @pytest.mark.parametrize("sql", ["", "   ", ";", "-- only a comment"])
    def test_rejects_empty(self, sql):
        with pytest.raises(ReadOnlyViolation):
            require_single_select(sql)

    def test_unparseable_sql_is_rejected(self):
        with pytest.raises(ReadOnlyViolation, match="could not be parsed"):
            require_single_select("SELEC 1 FROMM")

    def test_parser_crash_fails_closed(self):
        with patch("core.sql_guard.duckdb.extract_statements", side_effect=RuntimeError("boom")):
            with pytest.raises(ReadOnlyViolation):
                require_single_select("SELECT 1")


class TestLockDown:
    def test_blocks_file_and_network_access_and_cannot_be_undone(self, tmp_path):
        con = duckdb.connect()
        con.execute("CREATE TABLE lake AS SELECT 42 AS answer")
        lock_down(con)

        assert con.execute("SELECT answer FROM lake").fetchone() == (42,)
        for sql in (
            f"SELECT * FROM read_text('{__file__}')",
            f"SELECT * FROM read_csv('{__file__}')",
            f"COPY (SELECT 1) TO '{tmp_path / 'x.csv'}'",
            f"ATTACH '{tmp_path / 'x.db'}' AS x",
        ):
            with pytest.raises(duckdb.PermissionException):
                con.execute(sql)
        with pytest.raises(duckdb.InvalidInputException):
            con.execute("SET enable_external_access = true")
        assert not (tmp_path / "x.csv").exists()


class TestQuerySqlReadOnly:
    """core.query.query_sql(read_only=True) executes on a locked-down connection."""

    @pytest.fixture
    def empty_catalog(self):
        catalog = MagicMock()
        catalog.list_namespaces.return_value = []
        with patch("core.query._get_available_views", return_value={}), \
             patch("core.query._get_fusion_identifiers", return_value={}):
            yield catalog

    def test_read_only_query_cannot_read_files(self, empty_catalog):
        from core.query import query_sql

        with pytest.raises(duckdb.PermissionException):
            query_sql(empty_catalog, f"SELECT * FROM read_text('{__file__}')", read_only=True)

    def test_read_only_query_still_answers(self, empty_catalog):
        from core.query import query_sql

        assert query_sql(empty_catalog, "SELECT 6 * 7 AS x", read_only=True).to_pydict() == {"x": [42]}

    def test_default_path_is_unchanged(self, empty_catalog):
        from core.query import query_sql

        result = query_sql(empty_catalog, f"SELECT count(*) AS n FROM read_text('{__file__}')")
        assert result.to_pydict() == {"n": [1]}


class TestReadOnlyReviewFixes:
    """Security review of CAT-214: re-check after view expansion; no retry when blocked."""

    @pytest.fixture
    def catalog(self):
        catalog = MagicMock()
        catalog.list_namespaces.return_value = []
        return catalog

    def test_view_text_cannot_smuggle_statements(self, catalog):
        from core.query import query_sql

        evil = ("SELECT 1 AS a) SELECT 1; CREATE TABLE pwn AS SELECT 99 AS a; "
                "WITH c_n_v AS (SELECT * FROM pwn")
        with patch("core.query._get_available_views", return_value={"c.n.v": evil}), \
             patch("core.query._get_fusion_identifiers", return_value={}):
            with pytest.raises(ReadOnlyViolation):
                query_sql(catalog, "SELECT * FROM c.n.v", read_only=True)

    def test_blocked_read_only_query_is_not_retried(self, catalog):
        import core.query as q

        with patch("core.query._get_available_views", return_value={}), \
             patch("core.query._get_fusion_identifiers", return_value={}), \
             patch.object(q, "_setup_duckdb_with_tables", wraps=q._setup_duckdb_with_tables) as setup:
            with pytest.raises(duckdb.PermissionException):
                q.query_sql(catalog, f"SELECT * FROM read_text('{__file__}')", read_only=True)
        assert setup.call_count == 1
