"""Unit tests for QueryHistoryRepository."""

import json
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from core.query_history_repository import QueryHistoryRepository
from models.query_history import (
    QueryHistoryCreate,
    QueryHistoryListFilters,
    QueryStatus,
)


@pytest.fixture
def mock_cursor():
    """Create a mock database cursor."""
    cursor = MagicMock()
    cursor.__enter__ = MagicMock(return_value=cursor)
    cursor.__exit__ = MagicMock(return_value=False)
    return cursor


@pytest.fixture
def repo(mock_cursor):
    """Create a repository with mocked database connection."""
    with patch.object(QueryHistoryRepository, "__init__", lambda self, *a: None):
        repository = QueryHistoryRepository.__new__(QueryHistoryRepository)
        repository._get_cursor = MagicMock(return_value=mock_cursor)
        return repository


@pytest.fixture
def user_id():
    return uuid4()


@pytest.fixture
def sample_row():
    """A sample database row dict."""
    now = datetime.now(timezone.utc)
    return {
        "id": uuid4(),
        "user_id": uuid4(),
        "sql": "SELECT * FROM baseball.mlb.batting LIMIT 10",
        "status": "success",
        "row_count": 10,
        "duration_ms": 42,
        "error_message": None,
        "backend": "duckdb",
        "tables_referenced": ["baseball.mlb.batting"],
        "executed_at": now,
        "created_at": now,
    }


class TestCreate:
    """Tests for create() method."""

    def test_create_success(self, repo, mock_cursor, user_id, sample_row):
        mock_cursor.fetchone.return_value = sample_row

        item = QueryHistoryCreate(
            sql="SELECT * FROM baseball.mlb.batting LIMIT 10",
            status=QueryStatus.SUCCESS,
            row_count=10,
            duration_ms=42,
            backend="duckdb",
            tables_referenced=["baseball.mlb.batting"],
        )

        result = repo.create(item, user_id)

        assert result.sql == sample_row["sql"]
        assert result.row_count == 10
        assert result.duration_ms == 42
        mock_cursor.execute.assert_called_once()
        call_args = mock_cursor.execute.call_args
        assert "INSERT INTO query_history" in call_args[0][0]

    def test_create_passes_user_id(self, repo, mock_cursor, user_id, sample_row):
        mock_cursor.fetchone.return_value = sample_row

        item = QueryHistoryCreate(sql="SELECT 1")
        repo.create(item, user_id)

        call_params = mock_cursor.execute.call_args[0][1]
        assert call_params[0] == str(user_id)

    def test_create_error_entry(self, repo, mock_cursor, user_id):
        now = datetime.now(timezone.utc)
        error_row = {
            "id": uuid4(),
            "user_id": user_id,
            "sql": "INVALID SQL",
            "status": "error",
            "row_count": None,
            "duration_ms": 5,
            "error_message": "Syntax error near 'INVALID'",
            "backend": "duckdb",
            "tables_referenced": [],
            "executed_at": now,
            "created_at": now,
        }
        mock_cursor.fetchone.return_value = error_row

        item = QueryHistoryCreate(
            sql="INVALID SQL",
            status=QueryStatus.ERROR,
            duration_ms=5,
            error_message="Syntax error near 'INVALID'",
        )

        result = repo.create(item, user_id)
        assert result.status == "error"
        assert result.error_message == "Syntax error near 'INVALID'"

    def test_create_with_executed_at(self, repo, mock_cursor, user_id, sample_row):
        mock_cursor.fetchone.return_value = sample_row
        executed = datetime(2026, 1, 15, 10, 0, 0, tzinfo=timezone.utc)

        item = QueryHistoryCreate(sql="SELECT 1", executed_at=executed)
        repo.create(item, user_id)

        call_params = mock_cursor.execute.call_args[0][1]
        # executed_at is the last param
        assert call_params[-1] == executed.isoformat()

    def test_create_tables_referenced_serialized(self, repo, mock_cursor, user_id, sample_row):
        mock_cursor.fetchone.return_value = sample_row
        tables = ["baseball.mlb.batting", "baseball.mlb.pitching"]

        item = QueryHistoryCreate(sql="SELECT 1", tables_referenced=tables)
        repo.create(item, user_id)

        call_params = mock_cursor.execute.call_args[0][1]
        # tables_referenced is serialized as JSON
        assert json.dumps(tables) in [str(p) for p in call_params]


class TestBulkCreate:
    """Tests for bulk_create() method."""

    def test_bulk_create_multiple(self, repo, mock_cursor, user_id):
        mock_cursor.rowcount = 3
        items = [QueryHistoryCreate(sql=f"SELECT {i}") for i in range(3)]

        count = repo.bulk_create(items, user_id)

        assert count == 3
        mock_cursor.execute.assert_called_once()
        call_sql = mock_cursor.execute.call_args[0][0]
        assert "INSERT INTO query_history" in call_sql

    def test_bulk_create_empty_list(self, repo, user_id):
        count = repo.bulk_create([], user_id)
        assert count == 0

    def test_bulk_create_single_item(self, repo, mock_cursor, user_id):
        mock_cursor.rowcount = 1
        items = [QueryHistoryCreate(sql="SELECT 1")]

        count = repo.bulk_create(items, user_id)
        assert count == 1


class TestList:
    """Tests for list() method."""

    def test_list_basic(self, repo, mock_cursor, user_id, sample_row):
        # First call returns count, second returns rows
        mock_cursor.fetchone.return_value = {"count": 1}
        mock_cursor.fetchall.return_value = [sample_row]

        filters = QueryHistoryListFilters()
        result = repo.list(filters, user_id)

        assert result.total == 1
        assert len(result.items) == 1
        assert result.page == 1
        assert result.has_more is False

    def test_list_with_pagination(self, repo, mock_cursor, user_id, sample_row):
        mock_cursor.fetchone.return_value = {"count": 100}
        mock_cursor.fetchall.return_value = [sample_row] * 10

        filters = QueryHistoryListFilters(page=2, limit=10)
        result = repo.list(filters, user_id)

        assert result.total == 100
        assert result.page == 2
        assert result.limit == 10
        assert result.has_more is True
        # Verify OFFSET is (page-1)*limit = 10
        list_call = mock_cursor.execute.call_args_list[1]
        assert 10 in list_call[0][1]  # offset param

    def test_list_has_more_false_on_last_page(self, repo, mock_cursor, user_id, sample_row):
        mock_cursor.fetchone.return_value = {"count": 15}
        mock_cursor.fetchall.return_value = [sample_row] * 5

        filters = QueryHistoryListFilters(page=2, limit=10)
        result = repo.list(filters, user_id)

        assert result.has_more is False

    def test_list_with_status_filter(self, repo, mock_cursor, user_id):
        mock_cursor.fetchone.return_value = {"count": 0}
        mock_cursor.fetchall.return_value = []

        filters = QueryHistoryListFilters(status=QueryStatus.ERROR)
        repo.list(filters, user_id)

        count_call = mock_cursor.execute.call_args_list[0]
        assert "status = %s" in count_call[0][0]
        assert "error" in count_call[0][1]

    def test_list_with_search_filter(self, repo, mock_cursor, user_id):
        mock_cursor.fetchone.return_value = {"count": 0}
        mock_cursor.fetchall.return_value = []

        filters = QueryHistoryListFilters(search="batting")
        repo.list(filters, user_id)

        count_call = mock_cursor.execute.call_args_list[0]
        assert "to_tsvector" in count_call[0][0]
        assert "batting" in count_call[0][1]

    def test_list_with_duration_filter(self, repo, mock_cursor, user_id):
        mock_cursor.fetchone.return_value = {"count": 0}
        mock_cursor.fetchall.return_value = []

        filters = QueryHistoryListFilters(min_duration_ms=100, max_duration_ms=5000)
        repo.list(filters, user_id)

        count_call = mock_cursor.execute.call_args_list[0]
        assert "duration_ms >= %s" in count_call[0][0]
        assert "duration_ms <= %s" in count_call[0][0]

    def test_list_with_backend_filter(self, repo, mock_cursor, user_id):
        mock_cursor.fetchone.return_value = {"count": 0}
        mock_cursor.fetchall.return_value = []

        filters = QueryHistoryListFilters(backend="datafusion")
        repo.list(filters, user_id)

        count_call = mock_cursor.execute.call_args_list[0]
        assert "backend = %s" in count_call[0][0]
        assert "datafusion" in count_call[0][1]

    def test_list_with_table_filter(self, repo, mock_cursor, user_id):
        mock_cursor.fetchone.return_value = {"count": 0}
        mock_cursor.fetchall.return_value = []

        filters = QueryHistoryListFilters(table_filter="baseball.mlb.batting")
        repo.list(filters, user_id)

        count_call = mock_cursor.execute.call_args_list[0]
        assert "tables_referenced @>" in count_call[0][0]

    def test_list_sort_order_validated(self, repo, mock_cursor, user_id):
        mock_cursor.fetchone.return_value = {"count": 0}
        mock_cursor.fetchall.return_value = []

        filters = QueryHistoryListFilters(sort_by="duration_ms", sort_order="asc")
        repo.list(filters, user_id)

        list_call = mock_cursor.execute.call_args_list[1]
        assert "duration_ms ASC" in list_call[0][0]

    def test_list_invalid_sort_by_defaults_to_executed_at(self, repo, mock_cursor, user_id):
        mock_cursor.fetchone.return_value = {"count": 0}
        mock_cursor.fetchall.return_value = []

        filters = QueryHistoryListFilters(sort_by="malicious_column")
        repo.list(filters, user_id)

        list_call = mock_cursor.execute.call_args_list[1]
        assert "executed_at" in list_call[0][0]
        assert "malicious_column" not in list_call[0][0]

    def test_list_empty_result(self, repo, mock_cursor, user_id):
        mock_cursor.fetchone.return_value = {"count": 0}
        mock_cursor.fetchall.return_value = []

        filters = QueryHistoryListFilters()
        result = repo.list(filters, user_id)

        assert result.total == 0
        assert result.items == []
        assert result.has_more is False


class TestGet:
    """Tests for get() method."""

    def test_get_existing(self, repo, mock_cursor, user_id, sample_row):
        entry_id = sample_row["id"]
        mock_cursor.fetchone.return_value = sample_row

        result = repo.get(entry_id, user_id)

        assert result is not None
        assert result.id == entry_id
        mock_cursor.execute.assert_called_once()

    def test_get_nonexistent(self, repo, mock_cursor, user_id):
        mock_cursor.fetchone.return_value = None

        result = repo.get(uuid4(), user_id)

        assert result is None

    def test_get_checks_user_id(self, repo, mock_cursor, user_id):
        mock_cursor.fetchone.return_value = None

        repo.get(uuid4(), user_id)

        call_params = mock_cursor.execute.call_args[0][1]
        assert str(user_id) in call_params


class TestDelete:
    """Tests for delete() method."""

    def test_delete_existing(self, repo, mock_cursor, user_id):
        mock_cursor.rowcount = 1
        entry_id = uuid4()

        result = repo.delete(entry_id, user_id)

        assert result is True
        call_sql = mock_cursor.execute.call_args[0][0]
        assert "DELETE FROM query_history" in call_sql

    def test_delete_nonexistent(self, repo, mock_cursor, user_id):
        mock_cursor.rowcount = 0

        result = repo.delete(uuid4(), user_id)

        assert result is False

    def test_delete_scoped_to_user(self, repo, mock_cursor, user_id):
        mock_cursor.rowcount = 1

        repo.delete(uuid4(), user_id)

        call_sql = mock_cursor.execute.call_args[0][0]
        assert "user_id = %s" in call_sql


class TestClearAll:
    """Tests for clear_all() method."""

    def test_clear_all(self, repo, mock_cursor, user_id):
        mock_cursor.rowcount = 25

        count = repo.clear_all(user_id)

        assert count == 25
        call_sql = mock_cursor.execute.call_args[0][0]
        assert "DELETE FROM query_history" in call_sql
        assert "user_id = %s" in call_sql

    def test_clear_all_empty(self, repo, mock_cursor, user_id):
        mock_cursor.rowcount = 0

        count = repo.clear_all(user_id)

        assert count == 0


class TestGetAnalytics:
    """Tests for get_analytics() method."""

    def test_analytics_basic(self, repo, mock_cursor, user_id):
        now = datetime.now(timezone.utc)
        # Stats query
        mock_cursor.fetchone.return_value = {
            "total": 100,
            "success_count": 90,
            "error_count": 10,
            "avg_duration": 42.5,
        }
        # Frequent queries, slowest queries, daily counts
        mock_cursor.fetchall.side_effect = [
            [
                {
                    "sql": "SELECT 1",
                    "execution_count": 50,
                    "last_executed": now,
                    "avg_duration_ms": 5.0,
                }
            ],
            [
                {
                    "id": uuid4(),
                    "user_id": user_id,
                    "sql": "SELECT * FROM big_table",
                    "status": "success",
                    "row_count": 10000,
                    "duration_ms": 5000,
                    "error_message": None,
                    "backend": "duckdb",
                    "tables_referenced": [],
                    "executed_at": now,
                    "created_at": now,
                }
            ],
            [{"date": "2026-01-15", "count": 42}],
        ]

        result = repo.get_analytics(user_id, days=30)

        assert result.total_queries == 100
        assert result.success_count == 90
        assert result.error_count == 10
        assert result.avg_duration_ms == 42.5
        assert len(result.most_frequent) == 1
        assert result.most_frequent[0].execution_count == 50
        assert len(result.slowest) == 1
        assert result.slowest[0].duration_ms == 5000
        assert len(result.queries_per_day) == 1

    def test_analytics_null_avg_duration(self, repo, mock_cursor, user_id):
        mock_cursor.fetchone.return_value = {
            "total": 0,
            "success_count": 0,
            "error_count": 0,
            "avg_duration": None,
        }
        mock_cursor.fetchall.side_effect = [[], [], []]

        result = repo.get_analytics(user_id)

        assert result.avg_duration_ms is None
        assert result.most_frequent == []

    def test_analytics_uses_days_param(self, repo, mock_cursor, user_id):
        mock_cursor.fetchone.return_value = {
            "total": 0, "success_count": 0, "error_count": 0, "avg_duration": None,
        }
        mock_cursor.fetchall.side_effect = [[], [], []]

        repo.get_analytics(user_id, days=7)

        # All 4 queries should use the days parameter
        for call in mock_cursor.execute.call_args_list:
            if "INTERVAL" in call[0][0]:
                assert 7 in call[0][1]


class TestExportAll:
    """Tests for export_all() method."""

    def test_export_returns_dicts(self, repo, mock_cursor, user_id):
        now = datetime.now(timezone.utc)
        mock_cursor.fetchall.return_value = [
            {
                "id": uuid4(),
                "sql": "SELECT 1",
                "status": "success",
                "row_count": 1,
                "duration_ms": 5,
                "error_message": None,
                "backend": "duckdb",
                "tables_referenced": [],
                "executed_at": now,
                "created_at": now,
            }
        ]

        filters = QueryHistoryListFilters()
        result = repo.export_all(filters, user_id)

        assert isinstance(result, list)
        assert len(result) == 1
        assert isinstance(result[0], dict)

    def test_export_applies_filters(self, repo, mock_cursor, user_id):
        mock_cursor.fetchall.return_value = []

        filters = QueryHistoryListFilters(status=QueryStatus.ERROR)
        repo.export_all(filters, user_id)

        call_sql = mock_cursor.execute.call_args[0][0]
        assert "status = %s" in call_sql

    def test_export_no_pagination(self, repo, mock_cursor, user_id):
        mock_cursor.fetchall.return_value = []

        filters = QueryHistoryListFilters(page=5, limit=10)
        repo.export_all(filters, user_id)

        call_sql = mock_cursor.execute.call_args[0][0]
        assert "LIMIT" not in call_sql
        assert "OFFSET" not in call_sql


class TestRowToResponse:
    """Tests for _row_to_response() static method."""

    def test_converts_row_dict(self):
        now = datetime.now(timezone.utc)
        row = {
            "id": uuid4(),
            "user_id": uuid4(),
            "sql": "SELECT 1",
            "status": "success",
            "row_count": 1,
            "duration_ms": 5,
            "error_message": None,
            "backend": "duckdb",
            "tables_referenced": ["t1"],
            "executed_at": now,
            "created_at": now,
        }

        result = QueryHistoryRepository._row_to_response(row)

        assert result.sql == "SELECT 1"
        assert result.tables_referenced == ["t1"]

    def test_handles_string_tables_referenced(self):
        now = datetime.now(timezone.utc)
        row = {
            "id": uuid4(),
            "user_id": uuid4(),
            "sql": "SELECT 1",
            "status": "success",
            "row_count": None,
            "duration_ms": None,
            "error_message": None,
            "backend": "duckdb",
            "tables_referenced": '["t1", "t2"]',
            "executed_at": now,
            "created_at": now,
        }

        result = QueryHistoryRepository._row_to_response(row)

        assert result.tables_referenced == ["t1", "t2"]

    def test_handles_null_tables_referenced(self):
        now = datetime.now(timezone.utc)
        row = {
            "id": uuid4(),
            "user_id": uuid4(),
            "sql": "SELECT 1",
            "status": "success",
            "executed_at": now,
            "created_at": now,
        }

        result = QueryHistoryRepository._row_to_response(row)

        assert result.tables_referenced == []

    def test_defaults_backend_to_duckdb(self):
        now = datetime.now(timezone.utc)
        row = {
            "id": uuid4(),
            "user_id": uuid4(),
            "sql": "SELECT 1",
            "status": "success",
            "executed_at": now,
            "created_at": now,
        }

        result = QueryHistoryRepository._row_to_response(row)

        assert result.backend == "duckdb"
