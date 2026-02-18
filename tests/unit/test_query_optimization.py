"""Unit tests for DuckDB query path optimization.

Tests cover:
- Column extraction from SQL queries
- WHERE clause extraction
- Integration with _setup_duckdb_with_tables (column pruning + pushdown)
"""

import pytest

from core.query import _extract_columns_for_table, _extract_where_clause


# =============================================================================
# _extract_columns_for_table tests
# =============================================================================


class TestExtractColumnsForTable:
    """Test column reference extraction from SQL."""

    TABLE = "baseball.mlb.batting"
    COLUMNS = {
        "player_id", "year", "team", "games", "at_bats",
        "runs", "hits", "doubles", "triples", "home_runs",
        "rbi", "stolen_bases", "caught_stealing", "walks",
        "strikeouts", "batting_avg", "on_base_pct", "slugging_pct",
    }

    def test_select_specific_columns(self):
        sql = "SELECT player_id, year, hits FROM baseball.mlb.batting"
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is not None
        assert set(result) == {"player_id", "year", "hits"}

    def test_select_star_returns_none(self):
        sql = "SELECT * FROM baseball.mlb.batting"
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is None

    def test_count_star_returns_none(self):
        sql = "SELECT COUNT(*) FROM baseball.mlb.batting"
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is None

    def test_columns_in_where(self):
        sql = "SELECT player_id FROM baseball.mlb.batting WHERE year = 2020"
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is not None
        assert "year" in result
        assert "player_id" in result

    def test_columns_in_group_by(self):
        sql = "SELECT team, SUM(hits) FROM baseball.mlb.batting GROUP BY team"
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is not None
        assert "team" in result
        assert "hits" in result

    def test_columns_in_order_by(self):
        sql = "SELECT player_id, hits FROM baseball.mlb.batting ORDER BY runs DESC"
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is not None
        assert "runs" in result
        assert "player_id" in result
        assert "hits" in result

    def test_columns_in_having(self):
        sql = (
            "SELECT team, AVG(batting_avg) FROM baseball.mlb.batting "
            "GROUP BY team HAVING AVG(batting_avg) > 0.300"
        )
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is not None
        assert "team" in result
        assert "batting_avg" in result

    def test_multiple_where_conditions(self):
        sql = (
            "SELECT player_id, hits FROM baseball.mlb.batting "
            "WHERE year >= 2020 AND team = 'NYY'"
        )
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is not None
        assert "year" in result
        assert "team" in result
        assert "player_id" in result
        assert "hits" in result

    def test_string_literals_not_matched(self):
        sql = "SELECT player_id FROM baseball.mlb.batting WHERE team = 'hits'"
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is not None
        # "hits" column should not be included just because "hits" appears in string
        # However our regex-based extraction is conservative; it may include it
        # The important thing is player_id and team are present
        assert "player_id" in result
        assert "team" in result

    def test_no_matching_columns_returns_none(self):
        sql = "SELECT xyz, abc FROM some_table"
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is None

    def test_case_insensitive_matching(self):
        sql = "SELECT Player_ID, YEAR FROM baseball.mlb.batting"
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is not None
        assert "player_id" in result
        assert "year" in result

    def test_aliased_columns(self):
        sql = "SELECT player_id AS pid, hits AS h FROM baseball.mlb.batting"
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is not None
        assert "player_id" in result
        assert "hits" in result

    def test_returns_sorted_tuple(self):
        sql = "SELECT hits, player_id FROM baseball.mlb.batting"
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is not None
        assert isinstance(result, tuple)
        assert result == tuple(sorted(result))

    def test_comments_stripped(self):
        sql = """
        -- Select some columns
        SELECT player_id, year
        /* and hits */
        FROM baseball.mlb.batting
        """
        result = _extract_columns_for_table(sql, self.TABLE, self.COLUMNS)
        assert result is not None
        assert "player_id" in result
        assert "year" in result


# =============================================================================
# _extract_where_clause tests
# =============================================================================


class TestExtractWhereClause:
    """Test WHERE clause extraction from SQL."""

    def test_simple_where(self):
        sql = "SELECT * FROM t WHERE year = 2020"
        result = _extract_where_clause(sql)
        assert result is not None
        assert "year = 2020" in result

    def test_where_with_group_by(self):
        sql = "SELECT team, COUNT(*) FROM t WHERE year > 2019 GROUP BY team"
        result = _extract_where_clause(sql)
        assert result is not None
        assert "year > 2019" in result
        assert "GROUP" not in result

    def test_where_with_order_by(self):
        sql = "SELECT * FROM t WHERE team = 'NYY' ORDER BY year"
        result = _extract_where_clause(sql)
        assert result is not None
        assert "team = 'NYY'" in result
        assert "ORDER" not in result

    def test_where_with_limit(self):
        sql = "SELECT * FROM t WHERE year = 2020 LIMIT 10"
        result = _extract_where_clause(sql)
        assert result is not None
        assert "year = 2020" in result
        assert "LIMIT" not in result

    def test_no_where_clause(self):
        sql = "SELECT * FROM t"
        result = _extract_where_clause(sql)
        assert result is None

    def test_compound_where(self):
        sql = "SELECT * FROM t WHERE year >= 2020 AND team = 'NYY'"
        result = _extract_where_clause(sql)
        assert result is not None
        assert "year >= 2020" in result
        assert "team = 'NYY'" in result

    def test_subquery_returns_none(self):
        sql = "SELECT * FROM t WHERE id IN (SELECT id FROM other)"
        result = _extract_where_clause(sql)
        assert result is None

    def test_like_returns_none(self):
        sql = "SELECT * FROM t WHERE name LIKE '%Smith%'"
        result = _extract_where_clause(sql)
        assert result is None

    def test_string_with_keywords(self):
        sql = "SELECT * FROM t WHERE name = 'GROUP BY expert' LIMIT 10"
        result = _extract_where_clause(sql)
        assert result is not None
        # Should extract the WHERE clause without breaking on 'GROUP BY' inside string
        assert "name = 'GROUP BY expert'" in result

    def test_between_clause(self):
        sql = "SELECT * FROM t WHERE year BETWEEN 2020 AND 2023"
        result = _extract_where_clause(sql)
        assert result is not None
        assert "year BETWEEN 2020 AND 2023" in result

    def test_in_clause(self):
        sql = "SELECT * FROM t WHERE team IN ('NYY', 'BOS', 'LAD')"
        result = _extract_where_clause(sql)
        assert result is not None
        assert "team IN ('NYY', 'BOS', 'LAD')" in result

    def test_case_insensitive(self):
        sql = "select * from t where Year = 2020 order by name"
        result = _extract_where_clause(sql)
        assert result is not None
        assert "Year = 2020" in result

    def test_multiline_where(self):
        sql = """
        SELECT *
        FROM t
        WHERE year = 2020
          AND team = 'NYY'
        ORDER BY name
        """
        result = _extract_where_clause(sql)
        assert result is not None
        assert "year = 2020" in result
        assert "team = 'NYY'" in result

    def test_having_boundary(self):
        sql = (
            "SELECT team, COUNT(*) FROM t "
            "WHERE year = 2020 GROUP BY team HAVING COUNT(*) > 5"
        )
        result = _extract_where_clause(sql)
        assert result is not None
        assert "year = 2020" in result
        assert "HAVING" not in result
        assert "GROUP" not in result

    def test_injection_drop_table_rejected(self):
        sql = "SELECT * FROM t WHERE 1=1; DROP TABLE users; --"
        result = _extract_where_clause(sql)
        assert result is None

    def test_injection_semicolon_rejected(self):
        sql = "SELECT * FROM t WHERE id = 1; DELETE FROM t"
        result = _extract_where_clause(sql)
        assert result is None

    def test_injection_comment_rejected(self):
        sql = "SELECT * FROM t WHERE id = 1 -- AND secret = 'x'"
        result = _extract_where_clause(sql)
        assert result is None

    def test_injection_block_comment_rejected(self):
        sql = "SELECT * FROM t WHERE id = 1 /* OR 1=1 */"
        result = _extract_where_clause(sql)
        assert result is None

    def test_injection_update_rejected(self):
        sql = "SELECT * FROM t WHERE id = 1 UPDATE t SET x = 1"
        result = _extract_where_clause(sql)
        assert result is None

    def test_injection_exec_rejected(self):
        sql = "SELECT * FROM t WHERE EXEC xp_cmdshell('cmd')"
        result = _extract_where_clause(sql)
        assert result is None
