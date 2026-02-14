"""Unit tests for Query History Pydantic models."""

import pytest
from datetime import datetime, timezone
from uuid import uuid4

from models.query_history import (
    DailyQueryCount,
    QueryAnalytics,
    QueryFrequencyItem,
    QueryHistoryBulkCreate,
    QueryHistoryCreate,
    QueryHistoryListFilters,
    QueryHistoryListResponse,
    QueryHistoryResponse,
    QueryStatus,
)


class TestQueryStatus:
    """Test QueryStatus enum."""

    def test_success_value(self):
        assert QueryStatus.SUCCESS.value == "success"

    def test_error_value(self):
        assert QueryStatus.ERROR.value == "error"

    def test_from_string(self):
        assert QueryStatus("success") == QueryStatus.SUCCESS
        assert QueryStatus("error") == QueryStatus.ERROR

    def test_invalid_status(self):
        with pytest.raises(ValueError):
            QueryStatus("pending")


class TestQueryHistoryCreate:
    """Test QueryHistoryCreate model."""

    def test_minimal_required_fields(self):
        item = QueryHistoryCreate(sql="SELECT 1")
        assert item.sql == "SELECT 1"
        assert item.status == QueryStatus.SUCCESS
        assert item.row_count is None
        assert item.duration_ms is None
        assert item.error_message is None
        assert item.backend == "duckdb"
        assert item.tables_referenced == []
        assert item.executed_at is None

    def test_all_fields(self):
        now = datetime.now(timezone.utc)
        item = QueryHistoryCreate(
            sql="SELECT * FROM baseball.mlb.batting",
            status=QueryStatus.ERROR,
            row_count=100,
            duration_ms=250,
            error_message="Table not found",
            backend="datafusion",
            tables_referenced=["baseball.mlb.batting"],
            executed_at=now,
        )
        assert item.sql == "SELECT * FROM baseball.mlb.batting"
        assert item.status == QueryStatus.ERROR
        assert item.row_count == 100
        assert item.duration_ms == 250
        assert item.error_message == "Table not found"
        assert item.backend == "datafusion"
        assert item.tables_referenced == ["baseball.mlb.batting"]
        assert item.executed_at == now

    def test_camel_case_aliases(self):
        """Test that camelCase aliases work for frontend compatibility."""
        item = QueryHistoryCreate(
            sql="SELECT 1",
            rowCount=42,
            durationMs=100,
            errorMessage="oops",
            tablesReferenced=["t1"],
            executedAt="2026-01-15T10:00:00Z",
        )
        assert item.row_count == 42
        assert item.duration_ms == 100
        assert item.error_message == "oops"
        assert item.tables_referenced == ["t1"]

    def test_empty_sql_rejected(self):
        with pytest.raises(Exception):
            QueryHistoryCreate(sql="")

    def test_status_defaults_to_success(self):
        item = QueryHistoryCreate(sql="SELECT 1")
        assert item.status == QueryStatus.SUCCESS

    def test_backend_defaults_to_duckdb(self):
        item = QueryHistoryCreate(sql="SELECT 1")
        assert item.backend == "duckdb"


class TestQueryHistoryResponse:
    """Test QueryHistoryResponse model."""

    def test_full_response(self):
        now = datetime.now(timezone.utc)
        entry_id = uuid4()
        user_id = uuid4()
        resp = QueryHistoryResponse(
            id=entry_id,
            user_id=user_id,
            sql="SELECT 1",
            status=QueryStatus.SUCCESS,
            row_count=1,
            duration_ms=5,
            backend="duckdb",
            tables_referenced=[],
            executed_at=now,
            created_at=now,
        )
        assert resp.id == entry_id
        assert resp.user_id == user_id
        assert resp.sql == "SELECT 1"
        assert resp.status == QueryStatus.SUCCESS
        assert resp.row_count == 1
        assert resp.duration_ms == 5

    def test_optional_fields_default_none(self):
        now = datetime.now(timezone.utc)
        resp = QueryHistoryResponse(
            id=uuid4(),
            user_id=uuid4(),
            sql="SELECT 1",
            status=QueryStatus.SUCCESS,
            executed_at=now,
            created_at=now,
        )
        assert resp.row_count is None
        assert resp.duration_ms is None
        assert resp.error_message is None

    def test_error_response(self):
        now = datetime.now(timezone.utc)
        resp = QueryHistoryResponse(
            id=uuid4(),
            user_id=uuid4(),
            sql="INVALID SQL",
            status=QueryStatus.ERROR,
            error_message="Syntax error",
            executed_at=now,
            created_at=now,
        )
        assert resp.status == QueryStatus.ERROR
        assert resp.error_message == "Syntax error"


class TestQueryHistoryListFilters:
    """Test QueryHistoryListFilters model."""

    def test_defaults(self):
        filters = QueryHistoryListFilters()
        assert filters.search is None
        assert filters.status is None
        assert filters.date_from is None
        assert filters.date_to is None
        assert filters.min_duration_ms is None
        assert filters.max_duration_ms is None
        assert filters.table_filter is None
        assert filters.backend is None
        assert filters.page == 1
        assert filters.limit == 50
        assert filters.sort_by == "executed_at"
        assert filters.sort_order == "desc"

    def test_all_filters(self):
        now = datetime.now(timezone.utc)
        filters = QueryHistoryListFilters(
            search="batting",
            status=QueryStatus.SUCCESS,
            date_from=now,
            date_to=now,
            min_duration_ms=10,
            max_duration_ms=5000,
            table_filter="baseball.mlb.batting",
            backend="duckdb",
            page=3,
            limit=100,
            sort_by="duration_ms",
            sort_order="asc",
        )
        assert filters.search == "batting"
        assert filters.status == QueryStatus.SUCCESS
        assert filters.page == 3
        assert filters.limit == 100
        assert filters.sort_by == "duration_ms"
        assert filters.sort_order == "asc"

    def test_camel_case_aliases(self):
        filters = QueryHistoryListFilters(
            dateFrom="2026-01-01T00:00:00Z",
            dateTo="2026-01-31T23:59:59Z",
            minDurationMs=100,
            maxDurationMs=5000,
            tableFilter="t1",
            sortBy="duration_ms",
            sortOrder="asc",
        )
        assert filters.min_duration_ms == 100
        assert filters.max_duration_ms == 5000
        assert filters.table_filter == "t1"
        assert filters.sort_by == "duration_ms"

    def test_page_min_value(self):
        with pytest.raises(Exception):
            QueryHistoryListFilters(page=0)

    def test_limit_max_value(self):
        with pytest.raises(Exception):
            QueryHistoryListFilters(limit=201)

    def test_limit_min_value(self):
        with pytest.raises(Exception):
            QueryHistoryListFilters(limit=0)


class TestQueryHistoryListResponse:
    """Test QueryHistoryListResponse model."""

    def test_empty_response(self):
        resp = QueryHistoryListResponse(
            items=[], total=0, page=1, limit=50, has_more=False
        )
        assert resp.items == []
        assert resp.total == 0
        assert resp.has_more is False

    def test_paginated_response(self):
        now = datetime.now(timezone.utc)
        items = [
            QueryHistoryResponse(
                id=uuid4(),
                user_id=uuid4(),
                sql=f"SELECT {i}",
                status=QueryStatus.SUCCESS,
                executed_at=now,
                created_at=now,
            )
            for i in range(3)
        ]
        resp = QueryHistoryListResponse(
            items=items, total=10, page=1, limit=3, has_more=True
        )
        assert len(resp.items) == 3
        assert resp.total == 10
        assert resp.has_more is True


class TestQueryHistoryBulkCreate:
    """Test QueryHistoryBulkCreate model."""

    def test_valid_bulk(self):
        items = [QueryHistoryCreate(sql=f"SELECT {i}") for i in range(5)]
        bulk = QueryHistoryBulkCreate(items=items)
        assert len(bulk.items) == 5

    def test_empty_items_allowed(self):
        bulk = QueryHistoryBulkCreate(items=[])
        assert len(bulk.items) == 0

    def test_max_items_enforced(self):
        items = [QueryHistoryCreate(sql=f"SELECT {i}") for i in range(201)]
        with pytest.raises(Exception):
            QueryHistoryBulkCreate(items=items)


class TestQueryFrequencyItem:
    """Test QueryFrequencyItem model."""

    def test_frequency_item(self):
        now = datetime.now(timezone.utc)
        item = QueryFrequencyItem(
            sql="SELECT 1",
            execution_count=47,
            last_executed=now,
            avg_duration_ms=35.2,
        )
        assert item.execution_count == 47
        assert item.avg_duration_ms == 35.2

    def test_no_avg_duration(self):
        now = datetime.now(timezone.utc)
        item = QueryFrequencyItem(
            sql="SELECT 1", execution_count=1, last_executed=now
        )
        assert item.avg_duration_ms is None


class TestDailyQueryCount:
    """Test DailyQueryCount model."""

    def test_daily_count(self):
        item = DailyQueryCount(date="2026-01-15", count=42)
        assert item.date == "2026-01-15"
        assert item.count == 42


class TestQueryAnalytics:
    """Test QueryAnalytics model."""

    def test_empty_analytics(self):
        analytics = QueryAnalytics(
            total_queries=0, success_count=0, error_count=0
        )
        assert analytics.total_queries == 0
        assert analytics.avg_duration_ms is None
        assert analytics.most_frequent == []
        assert analytics.slowest == []
        assert analytics.queries_per_day == []

    def test_full_analytics(self):
        now = datetime.now(timezone.utc)
        analytics = QueryAnalytics(
            total_queries=1000,
            success_count=950,
            error_count=50,
            avg_duration_ms=42.5,
            most_frequent=[
                QueryFrequencyItem(
                    sql="SELECT 1",
                    execution_count=100,
                    last_executed=now,
                    avg_duration_ms=5.0,
                )
            ],
            slowest=[
                QueryHistoryResponse(
                    id=uuid4(),
                    user_id=uuid4(),
                    sql="SELECT * FROM big_table",
                    status=QueryStatus.SUCCESS,
                    duration_ms=5000,
                    executed_at=now,
                    created_at=now,
                )
            ],
            queries_per_day=[
                DailyQueryCount(date="2026-01-15", count=42),
            ],
        )
        assert analytics.total_queries == 1000
        assert analytics.success_count == 950
        assert analytics.error_count == 50
        assert analytics.avg_duration_ms == 42.5
        assert len(analytics.most_frequent) == 1
        assert len(analytics.slowest) == 1
        assert len(analytics.queries_per_day) == 1
