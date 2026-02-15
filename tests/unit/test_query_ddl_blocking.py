"""Unit tests for DDL/DML blocking in /query/sql endpoint."""

import pytest
from pydantic import ValidationError

from api.routes.query import BLOCKED_SQL_KEYWORDS, MAX_QUERY_LENGTH, SQLQueryRequest


class TestSQLQueryRequestValidation:
    """Test Pydantic model-level validation."""

    def test_max_length_enforced(self):
        """SQL field rejects strings exceeding 100KB."""
        long_sql = "SELECT " + "x" * 100_001
        with pytest.raises(ValidationError):
            SQLQueryRequest(sql=long_sql)

    def test_valid_select_accepted(self):
        req = SQLQueryRequest(sql="SELECT * FROM test")
        assert req.sql == "SELECT * FROM test"

    def test_empty_string_accepted_by_model(self):
        """Model accepts empty string; endpoint rejects it."""
        req = SQLQueryRequest(sql="   ")
        assert req.sql == "   "


class TestBlockedKeywords:
    """Test that BLOCKED_SQL_KEYWORDS contains the expected set."""

    @pytest.mark.parametrize("keyword", [
        "DROP", "DELETE", "TRUNCATE", "ALTER", "CREATE",
        "INSERT", "UPDATE", "GRANT", "REVOKE", "VACUUM",
    ])
    def test_keyword_is_blocked(self, keyword):
        assert keyword in BLOCKED_SQL_KEYWORDS

    def test_select_not_blocked(self):
        assert "SELECT" not in BLOCKED_SQL_KEYWORDS

    def test_with_not_blocked(self):
        assert "WITH" not in BLOCKED_SQL_KEYWORDS


class TestDDLBlockingLogic:
    """Test the DDL/DML detection logic used in execute_sql_query."""

    @staticmethod
    def _check_blocked(sql: str) -> bool:
        """Replicate the blocking logic from execute_sql_query."""
        stripped = sql.strip()
        if not stripped:
            return False
        first_word = stripped.upper().split()[0] if stripped.split() else ""
        return first_word in BLOCKED_SQL_KEYWORDS

    @pytest.mark.parametrize("sql", [
        "DROP TABLE test",
        "  drop table test",
        "DELETE FROM test",
        "TRUNCATE TABLE test",
        "ALTER TABLE test ADD COLUMN x INT",
        "CREATE TABLE test (id INT)",
        "INSERT INTO test VALUES (1)",
        "UPDATE test SET x = 1",
        "GRANT ALL ON test TO user",
        "REVOKE SELECT ON test FROM user",
        "VACUUM test",
    ])
    def test_ddl_dml_blocked(self, sql):
        assert self._check_blocked(sql) is True

    @pytest.mark.parametrize("sql", [
        "SELECT * FROM test",
        "  select 1",
        "WITH cte AS (SELECT 1) SELECT * FROM cte",
        "EXPLAIN SELECT * FROM test",
    ])
    def test_select_queries_allowed(self, sql):
        assert self._check_blocked(sql) is False

    def test_max_query_length_value(self):
        assert MAX_QUERY_LENGTH == 100_000
