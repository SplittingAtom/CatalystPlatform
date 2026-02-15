"""Integration tests for Query History API endpoints."""

import os
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from models.auth import AccessLevel, CurrentUser, PermissionMatrix
from models.query_history import (
    QueryAnalytics,
    QueryHistoryListResponse,
    QueryHistoryResponse,
    QueryStatus,
)


TEST_USER_ID = UUID("11111111-1111-1111-1111-111111111111")


@pytest.fixture(autouse=True)
def disable_auth():
    """Disable auth middleware for all tests in this module."""
    with patch("api.middleware.auth.is_auth_enabled", return_value=False):
        yield


def _make_test_user(**overrides):
    """Create a test CurrentUser."""
    defaults = {
        "id": TEST_USER_ID,
        "supabase_id": uuid4(),
        "email": "test@catalyst.local",
        "display_name": "Test User",
        "role": None,
        "groups": [],
        "is_super_admin": True,
        "effective_permissions": PermissionMatrix(
            catalog=AccessLevel.CONTRIBUTOR,
            ingestion=AccessLevel.CONTRIBUTOR,
            wrangling=AccessLevel.CONTRIBUTOR,
            query=AccessLevel.CONTRIBUTOR,
            bi=AccessLevel.CONTRIBUTOR,
            logs=AccessLevel.CONTRIBUTOR,
            scheduler=AccessLevel.CONTRIBUTOR,
            configurations=AccessLevel.CONTRIBUTOR,
            user_management=AccessLevel.CONTRIBUTOR,
        ),
        "is_service_account": False,
    }
    defaults.update(overrides)
    return CurrentUser(**defaults)


@pytest.fixture
def api_client():
    """Create a test client with auth disabled."""
    os.environ.setdefault("CATALOG_DB_PATH", ":memory:")
    from api.main import app
    return TestClient(app)


@pytest.fixture
def mock_repository():
    """Mock the query history repository."""
    with patch("api.routes.query_history.get_repository") as mock_get_repo:
        mock_repo = MagicMock()
        mock_get_repo.return_value = mock_repo
        yield mock_repo


@pytest.fixture
def mock_auth():
    """Mock authentication to return a test user."""
    from api.middleware.auth import get_current_user

    test_user = _make_test_user()

    with patch("api.routes.query_history.get_current_user", return_value=test_user):
        from api.main import app
        app.dependency_overrides[get_current_user] = lambda: test_user
        yield test_user
        app.dependency_overrides.clear()


def _make_response(**overrides):
    """Create a QueryHistoryResponse for testing."""
    now = datetime.now(timezone.utc)
    defaults = {
        "id": uuid4(),
        "user_id": TEST_USER_ID,
        "sql": "SELECT * FROM baseball.mlb.batting LIMIT 10",
        "status": QueryStatus.SUCCESS,
        "row_count": 10,
        "duration_ms": 42,
        "error_message": None,
        "backend": "duckdb",
        "tables_referenced": ["baseball.mlb.batting"],
        "executed_at": now,
        "created_at": now,
    }
    defaults.update(overrides)
    return QueryHistoryResponse(**defaults)


class TestHealthEndpoint:
    """Tests for GET /query-history/health."""

    def test_health_healthy(self, api_client, mock_repository, mock_auth):
        mock_repository.health_check.return_value = True

        response = api_client.get("/query-history/health")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert data["database"] == "connected"

    def test_health_unhealthy(self, api_client, mock_repository, mock_auth):
        mock_repository.health_check.return_value = False

        response = api_client.get("/query-history/health")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "unhealthy"
        assert data["database"] == "disconnected"


class TestRecordQuery:
    """Tests for POST /query-history."""

    def test_record_success(self, api_client, mock_repository, mock_auth):
        entry = _make_response()
        mock_repository.create.return_value = entry

        response = api_client.post(
            "/query-history",
            json={
                "sql": "SELECT 1",
                "status": "success",
                "rowCount": 1,
                "durationMs": 5,
                "backend": "duckdb",
                "tablesReferenced": [],
            },
        )

        assert response.status_code == 201
        data = response.json()
        assert data["sql"] == entry.sql
        mock_repository.create.assert_called_once()

    def test_record_error_query(self, api_client, mock_repository, mock_auth):
        entry = _make_response(
            status=QueryStatus.ERROR,
            error_message="Syntax error",
            row_count=None,
        )
        mock_repository.create.return_value = entry

        response = api_client.post(
            "/query-history",
            json={
                "sql": "INVALID SQL",
                "status": "error",
                "errorMessage": "Syntax error",
                "durationMs": 2,
            },
        )

        assert response.status_code == 201

    def test_record_minimal_body(self, api_client, mock_repository, mock_auth):
        entry = _make_response(sql="SELECT 1")
        mock_repository.create.return_value = entry

        response = api_client.post(
            "/query-history",
            json={"sql": "SELECT 1"},
        )

        assert response.status_code == 201

    def test_record_missing_sql(self, api_client, mock_repository, mock_auth):
        response = api_client.post(
            "/query-history",
            json={"status": "success"},
        )

        assert response.status_code == 422

    def test_record_empty_sql(self, api_client, mock_repository, mock_auth):
        response = api_client.post(
            "/query-history",
            json={"sql": ""},
        )

        assert response.status_code == 422


class TestBulkImport:
    """Tests for POST /query-history/bulk."""

    def test_bulk_import(self, api_client, mock_repository, mock_auth):
        mock_repository.bulk_create.return_value = 3

        response = api_client.post(
            "/query-history/bulk",
            json={
                "items": [
                    {"sql": "SELECT 1"},
                    {"sql": "SELECT 2"},
                    {"sql": "SELECT 3"},
                ]
            },
        )

        assert response.status_code == 201
        data = response.json()
        assert data["success"] is True
        assert data["imported"] == 3

    def test_bulk_import_empty(self, api_client, mock_repository, mock_auth):
        mock_repository.bulk_create.return_value = 0

        response = api_client.post(
            "/query-history/bulk",
            json={"items": []},
        )

        assert response.status_code == 201
        assert response.json()["imported"] == 0


class TestListHistory:
    """Tests for GET /query-history."""

    def test_list_default_params(self, api_client, mock_repository, mock_auth):
        list_response = QueryHistoryListResponse(
            items=[_make_response()],
            total=1,
            page=1,
            limit=50,
            has_more=False,
        )
        mock_repository.list.return_value = list_response

        response = api_client.get("/query-history")

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert len(data["items"]) == 1
        assert data["has_more"] is False

    def test_list_with_filters(self, api_client, mock_repository, mock_auth):
        list_response = QueryHistoryListResponse(
            items=[], total=0, page=1, limit=50, has_more=False
        )
        mock_repository.list.return_value = list_response

        response = api_client.get(
            "/query-history",
            params={
                "status": "error",
                "minDurationMs": 100,
                "maxDurationMs": 5000,
                "backend": "datafusion",
                "page": 2,
                "limit": 10,
                "sortBy": "duration_ms",
                "sortOrder": "asc",
            },
        )

        assert response.status_code == 200
        call_args = mock_repository.list.call_args
        filters = call_args[0][0]
        assert filters.status == QueryStatus.ERROR
        assert filters.min_duration_ms == 100
        assert filters.max_duration_ms == 5000
        assert filters.backend == "datafusion"
        assert filters.page == 2
        assert filters.limit == 10

    def test_list_with_search(self, api_client, mock_repository, mock_auth):
        list_response = QueryHistoryListResponse(
            items=[], total=0, page=1, limit=50, has_more=False
        )
        mock_repository.list.return_value = list_response

        response = api_client.get(
            "/query-history", params={"search": "batting"}
        )

        assert response.status_code == 200

    def test_list_empty(self, api_client, mock_repository, mock_auth):
        list_response = QueryHistoryListResponse(
            items=[], total=0, page=1, limit=50, has_more=False
        )
        mock_repository.list.return_value = list_response

        response = api_client.get("/query-history")

        assert response.status_code == 200
        assert response.json()["items"] == []


class TestGetEntry:
    """Tests for GET /query-history/{id}."""

    def test_get_existing(self, api_client, mock_repository, mock_auth):
        entry = _make_response()
        mock_repository.get.return_value = entry

        response = api_client.get(f"/query-history/{entry.id}")

        assert response.status_code == 200
        data = response.json()
        assert data["sql"] == entry.sql

    def test_get_not_found(self, api_client, mock_repository, mock_auth):
        mock_repository.get.return_value = None
        fake_id = uuid4()

        response = api_client.get(f"/query-history/{fake_id}")

        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()

    def test_get_invalid_uuid(self, api_client, mock_repository, mock_auth):
        response = api_client.get("/query-history/not-a-uuid")

        assert response.status_code == 422


class TestDeleteEntry:
    """Tests for DELETE /query-history/{id}."""

    def test_delete_existing(self, api_client, mock_repository, mock_auth):
        entry_id = uuid4()
        mock_repository.delete.return_value = True

        response = api_client.delete(f"/query-history/{entry_id}")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True

    def test_delete_not_found(self, api_client, mock_repository, mock_auth):
        mock_repository.delete.return_value = False

        response = api_client.delete(f"/query-history/{uuid4()}")

        assert response.status_code == 404


class TestClearAll:
    """Tests for DELETE /query-history."""

    def test_clear_with_confirm(self, api_client, mock_repository, mock_auth):
        mock_repository.clear_all.return_value = 50

        response = api_client.delete(
            "/query-history", params={"confirm": "true"}
        )

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["deleted"] == 50

    def test_clear_without_confirm(self, api_client, mock_repository, mock_auth):
        response = api_client.delete("/query-history")

        assert response.status_code == 400
        assert "confirm" in response.json()["detail"].lower()
        mock_repository.clear_all.assert_not_called()

    def test_clear_confirm_false(self, api_client, mock_repository, mock_auth):
        response = api_client.delete(
            "/query-history", params={"confirm": "false"}
        )

        assert response.status_code == 400
        mock_repository.clear_all.assert_not_called()


class TestAnalytics:
    """Tests for GET /query-history/analytics."""

    def test_analytics_default_days(self, api_client, mock_repository, mock_auth):
        analytics = QueryAnalytics(
            total_queries=100,
            success_count=90,
            error_count=10,
            avg_duration_ms=42.5,
        )
        mock_repository.get_analytics.return_value = analytics

        response = api_client.get("/query-history/analytics")

        assert response.status_code == 200
        data = response.json()
        assert data["total_queries"] == 100
        assert data["success_count"] == 90
        assert data["error_count"] == 10
        mock_repository.get_analytics.assert_called_once_with(
            mock_auth.id, 30
        )

    def test_analytics_custom_days(self, api_client, mock_repository, mock_auth):
        analytics = QueryAnalytics(
            total_queries=0, success_count=0, error_count=0
        )
        mock_repository.get_analytics.return_value = analytics

        response = api_client.get(
            "/query-history/analytics", params={"days": 7}
        )

        assert response.status_code == 200
        mock_repository.get_analytics.assert_called_once_with(
            mock_auth.id, 7
        )

    def test_analytics_invalid_days(self, api_client, mock_repository, mock_auth):
        response = api_client.get(
            "/query-history/analytics", params={"days": 0}
        )

        assert response.status_code == 422


class TestExport:
    """Tests for GET /query-history/export."""

    def test_export_csv(self, api_client, mock_repository, mock_auth):
        now = datetime.now(timezone.utc)
        mock_repository.export_all.return_value = [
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

        response = api_client.get(
            "/query-history/export", params={"format": "csv"}
        )

        assert response.status_code == 200
        assert "text/csv" in response.headers["content-type"]
        assert "attachment" in response.headers["content-disposition"]
        assert "query-history.csv" in response.headers["content-disposition"]
        content = response.text
        assert "sql" in content  # header row
        assert "SELECT 1" in content

    def test_export_json(self, api_client, mock_repository, mock_auth):
        now = datetime.now(timezone.utc)
        mock_repository.export_all.return_value = [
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

        response = api_client.get(
            "/query-history/export", params={"format": "json"}
        )

        assert response.status_code == 200
        assert "application/json" in response.headers["content-type"]
        assert "query-history.json" in response.headers["content-disposition"]

    def test_export_empty(self, api_client, mock_repository, mock_auth):
        mock_repository.export_all.return_value = []

        response = api_client.get(
            "/query-history/export", params={"format": "csv"}
        )

        assert response.status_code == 200

    def test_export_with_filters(self, api_client, mock_repository, mock_auth):
        mock_repository.export_all.return_value = []

        response = api_client.get(
            "/query-history/export",
            params={
                "format": "csv",
                "status": "error",
                "backend": "datafusion",
            },
        )

        assert response.status_code == 200
        mock_repository.export_all.assert_called_once()


class TestRouteOrdering:
    """Test that static routes don't conflict with /{id} parameter."""

    def test_health_not_treated_as_id(self, api_client, mock_repository, mock_auth):
        mock_repository.health_check.return_value = True

        response = api_client.get("/query-history/health")

        assert response.status_code == 200
        assert "status" in response.json()
        mock_repository.get.assert_not_called()

    def test_analytics_not_treated_as_id(self, api_client, mock_repository, mock_auth):
        analytics = QueryAnalytics(
            total_queries=0, success_count=0, error_count=0
        )
        mock_repository.get_analytics.return_value = analytics

        response = api_client.get("/query-history/analytics")

        assert response.status_code == 200
        mock_repository.get.assert_not_called()

    def test_export_not_treated_as_id(self, api_client, mock_repository, mock_auth):
        mock_repository.export_all.return_value = []

        response = api_client.get("/query-history/export")

        assert response.status_code == 200
        mock_repository.get.assert_not_called()
