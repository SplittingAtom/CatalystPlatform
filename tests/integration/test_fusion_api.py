"""Integration tests for Fusion Tables API endpoints."""

import os
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from models.auth import AccessLevel, CurrentUser, PermissionMatrix
from models.fusion import (
    CompactionHistoryItem,
    CompactionResult,
    CompactionStatus,
    CompactionStrategy,
    FusionTable,
    FusionTableListResponse,
    IngestResult,
)


TEST_USER_ID = UUID("22222222-2222-2222-2222-222222222222")

NOW = datetime.now(timezone.utc)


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


def _make_fusion_table(**overrides):
    """Create a FusionTable for testing."""
    defaults = {
        "id": uuid4(),
        "catalog_name": "baseball",
        "namespace": "mlb",
        "table_name": "batting",
        "hot_tier_path": "/tmp/fusion/baseball/mlb/batting",
        "hot_row_count": 0,
        "hot_size_bytes": 0,
        "hot_oldest_timestamp": None,
        "compaction_strategy": CompactionStrategy.BOTH,
        "row_threshold": 50000,
        "time_threshold_hours": 6,
        "target_file_size_mb": 128,
        "last_compaction_at": None,
        "created_by": TEST_USER_ID,
        "created_at": NOW,
        "updated_at": NOW,
    }
    defaults.update(overrides)
    return FusionTable(**defaults)


@pytest.fixture
def api_client():
    """Create a test client."""
    os.environ.setdefault("CATALOG_DB_PATH", ":memory:")
    from api.main import app
    return TestClient(app)


@pytest.fixture
def mock_repository():
    """Mock the fusion repository."""
    with patch("api.routes.fusion.get_repository") as mock_get_repo:
        mock_repo = MagicMock()
        mock_repo.health_check.return_value = True
        mock_get_repo.return_value = mock_repo
        yield mock_repo


@pytest.fixture
def mock_catalog():
    """Mock the fusion catalog."""
    with patch("api.routes.fusion.get_catalog") as mock_get_cat:
        mock_cat = MagicMock()
        mock_get_cat.return_value = mock_cat
        yield mock_cat


@pytest.fixture
def mock_auth():
    """Mock authentication to return a test user."""
    from api.middleware.auth import get_current_user

    test_user = _make_test_user()

    with patch("api.routes.fusion.get_current_user", return_value=test_user):
        from api.main import app
        app.dependency_overrides[get_current_user] = lambda: test_user
        yield test_user
        app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
def mock_fusion_enabled():
    """Mock the fusion_enabled feature flag check."""
    from api.routes.fusion import require_fusion_enabled
    from api.main import app
    app.dependency_overrides[require_fusion_enabled] = lambda: None
    yield
    app.dependency_overrides.pop(require_fusion_enabled, None)


# ============================================================================
# Health
# ============================================================================


class TestHealthEndpoint:
    """Tests for GET /api/fusion/health."""

    def test_health_healthy(self, api_client, mock_repository):
        mock_repository.health_check.return_value = True

        with patch("api.routes.fusion.get_app_db_uri", return_value="postgresql://test"):
            with patch("core.config_repository.ConfigRepository") as MockConfigRepo:
                mock_flag = MagicMock()
                mock_flag.enabled = True
                MockConfigRepo.return_value.get_flag.return_value = mock_flag

                response = api_client.get("/api/fusion/health")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert data["database"] == "connected"

    def test_health_unhealthy(self, api_client, mock_repository):
        mock_repository.health_check.return_value = False

        with patch("api.routes.fusion.get_app_db_uri", return_value=None):
            response = api_client.get("/api/fusion/health")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "unhealthy"


# ============================================================================
# Create
# ============================================================================


class TestCreateFusionTable:
    """Tests for POST /api/fusion/tables."""

    def test_create_success(self, api_client, mock_repository, mock_catalog, mock_auth, mock_fusion_enabled):
        table = _make_fusion_table()
        mock_repository.get_by_identifier.return_value = None
        mock_repository.create.return_value = table

        # Mock Iceberg table with schema
        mock_iceberg_table = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "player_id"
        mock_field.field_type = "string"
        mock_iceberg_table.schema.return_value.fields = [mock_field]
        mock_catalog.get_table.return_value = mock_iceberg_table

        with patch("api.routes.fusion.get_fusion_config") as mock_config:
            mock_config.return_value.hot_tier_base_path = "/tmp/fusion"
            with patch("api.routes.fusion.FusionHotTier") as MockHotTier:
                response = api_client.post(
                    "/api/fusion/tables",
                    json={
                        "catalog": "baseball",
                        "namespace": "mlb",
                        "table_name": "batting",
                    },
                )

        assert response.status_code == 201
        data = response.json()
        assert data["catalog_name"] == "baseball"

    def test_create_duplicate(self, api_client, mock_repository, mock_catalog, mock_auth, mock_fusion_enabled):
        mock_repository.get_by_identifier.return_value = _make_fusion_table()

        response = api_client.post(
            "/api/fusion/tables",
            json={
                "catalog": "baseball",
                "namespace": "mlb",
                "table_name": "batting",
            },
        )

        assert response.status_code == 409
        assert "already exists" in response.json()["detail"]

    def test_create_iceberg_not_found(self, api_client, mock_repository, mock_catalog, mock_auth, mock_fusion_enabled):
        mock_repository.get_by_identifier.return_value = None
        mock_catalog.get_table.side_effect = Exception("Table not found")

        response = api_client.post(
            "/api/fusion/tables",
            json={
                "catalog": "baseball",
                "namespace": "mlb",
                "table_name": "nonexistent",
            },
        )

        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()

    def test_create_invalid_identifier(self, api_client, mock_auth, mock_fusion_enabled):
        response = api_client.post(
            "/api/fusion/tables",
            json={
                "catalog": "Baseball",
                "namespace": "mlb",
                "table_name": "batting",
            },
        )

        assert response.status_code == 422

    def test_create_with_custom_settings(self, api_client, mock_repository, mock_catalog, mock_auth, mock_fusion_enabled):
        table = _make_fusion_table(
            compaction_strategy=CompactionStrategy.ROW_COUNT,
            row_threshold=10000,
        )
        mock_repository.get_by_identifier.return_value = None
        mock_repository.create.return_value = table

        mock_iceberg_table = MagicMock()
        mock_iceberg_table.schema.return_value.fields = []
        mock_catalog.get_table.return_value = mock_iceberg_table

        with patch("api.routes.fusion.get_fusion_config") as mock_config:
            mock_config.return_value.hot_tier_base_path = "/tmp/fusion"
            with patch("api.routes.fusion.FusionHotTier") as MockHotTier:
                # Empty schema raises ValueError, so mock create_table
                MockHotTier.return_value.create_table.return_value = None

                response = api_client.post(
                    "/api/fusion/tables",
                    json={
                        "catalog": "baseball",
                        "namespace": "mlb",
                        "table_name": "batting",
                        "compaction_strategy": "row_count",
                        "row_threshold": 10000,
                    },
                )

        assert response.status_code == 201


# ============================================================================
# List
# ============================================================================


class TestListFusionTables:
    """Tests for GET /api/fusion/tables."""

    def test_list_empty(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        mock_repository.list.return_value = FusionTableListResponse(
            tables=[], total=0, page=1, limit=20, has_more=False
        )

        response = api_client.get("/api/fusion/tables")

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 0
        assert data["tables"] == []

    def test_list_with_results(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        tables = [_make_fusion_table(), _make_fusion_table(table_name="pitching")]
        mock_repository.list.return_value = FusionTableListResponse(
            tables=tables, total=2, page=1, limit=20, has_more=False
        )

        response = api_client.get("/api/fusion/tables")

        assert response.status_code == 200
        assert response.json()["total"] == 2
        assert len(response.json()["tables"]) == 2

    def test_list_with_filters(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        mock_repository.list.return_value = FusionTableListResponse(
            tables=[], total=0, page=1, limit=10, has_more=False
        )

        response = api_client.get(
            "/api/fusion/tables",
            params={"catalog": "baseball", "namespace": "mlb", "page": 2, "limit": 10},
        )

        assert response.status_code == 200
        mock_repository.list.assert_called_once_with(
            catalog="baseball", namespace="mlb", page=2, limit=10
        )


# ============================================================================
# Get
# ============================================================================


class TestGetFusionTable:
    """Tests for GET /api/fusion/tables/{id}."""

    def test_get_existing(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        table = _make_fusion_table()
        mock_repository.get.return_value = table

        response = api_client.get(f"/api/fusion/tables/{table.id}")

        assert response.status_code == 200
        assert response.json()["catalog_name"] == "baseball"

    def test_get_not_found(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        mock_repository.get.return_value = None
        fake_id = uuid4()

        response = api_client.get(f"/api/fusion/tables/{fake_id}")

        assert response.status_code == 404

    def test_get_invalid_uuid(self, api_client, mock_auth, mock_fusion_enabled):
        response = api_client.get("/api/fusion/tables/not-a-uuid")

        assert response.status_code == 422


# ============================================================================
# Update
# ============================================================================


class TestUpdateFusionTable:
    """Tests for PATCH /api/fusion/tables/{id}."""

    def test_update_success(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        updated = _make_fusion_table(row_threshold=25000)
        mock_repository.update.return_value = updated

        response = api_client.patch(
            f"/api/fusion/tables/{updated.id}",
            json={"row_threshold": 25000},
        )

        assert response.status_code == 200
        assert response.json()["row_threshold"] == 25000

    def test_update_not_found(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        mock_repository.update.return_value = None
        fake_id = uuid4()

        response = api_client.patch(
            f"/api/fusion/tables/{fake_id}",
            json={"row_threshold": 25000},
        )

        assert response.status_code == 404

    def test_update_strategy(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        updated = _make_fusion_table(compaction_strategy=CompactionStrategy.TIME_BASED)
        mock_repository.update.return_value = updated

        response = api_client.patch(
            f"/api/fusion/tables/{updated.id}",
            json={"compaction_strategy": "time_based"},
        )

        assert response.status_code == 200

    def test_update_invalid_threshold(self, api_client, mock_auth, mock_fusion_enabled):
        response = api_client.patch(
            f"/api/fusion/tables/{uuid4()}",
            json={"row_threshold": 10},
        )

        assert response.status_code == 422


# ============================================================================
# Delete
# ============================================================================


class TestDeleteFusionTable:
    """Tests for DELETE /api/fusion/tables/{id}."""

    def test_delete_success(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        table = _make_fusion_table()
        mock_repository.get.return_value = table
        mock_repository.delete.return_value = True

        with patch("api.routes.fusion.FusionHotTier") as MockHotTier:
            response = api_client.delete(f"/api/fusion/tables/{table.id}")

        assert response.status_code == 200
        assert response.json()["success"] is True
        MockHotTier.return_value.destroy.assert_called_once()

    def test_delete_not_found(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        mock_repository.get.return_value = None

        response = api_client.delete(f"/api/fusion/tables/{uuid4()}")

        assert response.status_code == 404


# ============================================================================
# Ingest
# ============================================================================


class TestIngestRows:
    """Tests for POST /api/fusion/tables/{id}/ingest."""

    def test_ingest_success(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        table = _make_fusion_table()
        mock_repository.get.return_value = table
        updated_table = _make_fusion_table(hot_row_count=3, hot_size_bytes=1024)
        # First call returns original, second call (after metrics update) returns updated
        mock_repository.get.side_effect = [table, updated_table]

        with patch("api.routes.fusion.FusionHotTier") as MockHotTier:
            mock_ht = MockHotTier.return_value
            mock_ht.insert_rows.return_value = 3
            mock_ht.get_size_bytes.return_value = 1024

            response = api_client.post(
                f"/api/fusion/tables/{table.id}/ingest",
                json={
                    "rows": [
                        {"player_id": "p001", "year": 2025},
                        {"player_id": "p002", "year": 2025},
                        {"player_id": "p003", "year": 2025},
                    ]
                },
            )

        assert response.status_code == 200
        data = response.json()
        assert data["rows_ingested"] == 3

    def test_ingest_not_found(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        mock_repository.get.return_value = None

        response = api_client.post(
            f"/api/fusion/tables/{uuid4()}/ingest",
            json={"rows": [{"x": 1}]},
        )

        assert response.status_code == 404

    def test_ingest_empty_rows(self, api_client, mock_auth, mock_fusion_enabled):
        response = api_client.post(
            f"/api/fusion/tables/{uuid4()}/ingest",
            json={"rows": []},
        )

        assert response.status_code == 422

    def test_ingest_single_row(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        table = _make_fusion_table()
        mock_repository.get.return_value = table

        with patch("api.routes.fusion.FusionHotTier") as MockHotTier:
            mock_ht = MockHotTier.return_value
            mock_ht.insert_rows.return_value = 1
            mock_ht.get_size_bytes.return_value = 512

            response = api_client.post(
                f"/api/fusion/tables/{table.id}/ingest",
                json={"rows": [{"x": 1}]},
            )

        assert response.status_code == 200
        assert response.json()["rows_ingested"] == 1


# ============================================================================
# Compact
# ============================================================================


class TestCompactTable:
    """Tests for POST /api/fusion/tables/{id}/compact."""

    def test_compact_success(self, api_client, mock_repository, mock_catalog, mock_auth, mock_fusion_enabled):
        table = _make_fusion_table()
        mock_repository.get.return_value = table

        with patch("core.fusion_compaction.compact_fusion_table") as mock_compact:
            mock_compact.return_value = CompactionResult(
                rows_compacted=100,
                parquet_bytes=1048576,
                duration_ms=500,
                status=CompactionStatus.COMPLETED,
            )

            response = api_client.post(
                f"/api/fusion/tables/{table.id}/compact",
                params={"force": "true"},
            )

        assert response.status_code == 200
        data = response.json()
        assert data["rows_compacted"] == 100
        assert data["status"] == "completed"

    def test_compact_not_found(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        mock_repository.get.return_value = None

        response = api_client.post(f"/api/fusion/tables/{uuid4()}/compact")

        assert response.status_code == 404

    def test_compact_without_force(self, api_client, mock_repository, mock_catalog, mock_auth, mock_fusion_enabled):
        table = _make_fusion_table()
        mock_repository.get.return_value = table

        with patch("core.fusion_compaction.compact_fusion_table") as mock_compact:
            mock_compact.return_value = CompactionResult(
                rows_compacted=0,
                parquet_bytes=0,
                duration_ms=1,
                status=CompactionStatus.COMPLETED,
            )

            response = api_client.post(f"/api/fusion/tables/{table.id}/compact")

        assert response.status_code == 200
        assert response.json()["rows_compacted"] == 0


# ============================================================================
# Compaction History
# ============================================================================


class TestCompactionHistory:
    """Tests for GET /api/fusion/tables/{id}/compactions."""

    def test_history_success(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        table = _make_fusion_table()
        mock_repository.get.return_value = table
        mock_repository.get_compaction_history.return_value = [
            CompactionHistoryItem(
                id=uuid4(),
                fusion_table_id=table.id,
                started_at=NOW,
                completed_at=NOW,
                status=CompactionStatus.COMPLETED,
                rows_compacted=500,
                parquet_bytes=262144,
                duration_ms=200,
            ),
        ]

        response = api_client.get(f"/api/fusion/tables/{table.id}/compactions")

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["status"] == "completed"
        assert data[0]["rows_compacted"] == 500

    def test_history_empty(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        table = _make_fusion_table()
        mock_repository.get.return_value = table
        mock_repository.get_compaction_history.return_value = []

        response = api_client.get(f"/api/fusion/tables/{table.id}/compactions")

        assert response.status_code == 200
        assert response.json() == []

    def test_history_not_found(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        mock_repository.get.return_value = None

        response = api_client.get(f"/api/fusion/tables/{uuid4()}/compactions")

        assert response.status_code == 404

    def test_history_with_limit(self, api_client, mock_repository, mock_auth, mock_fusion_enabled):
        table = _make_fusion_table()
        mock_repository.get.return_value = table
        mock_repository.get_compaction_history.return_value = []

        response = api_client.get(
            f"/api/fusion/tables/{table.id}/compactions",
            params={"limit": 5},
        )

        assert response.status_code == 200
        mock_repository.get_compaction_history.assert_called_once_with(table.id, 5)


# ============================================================================
# Feature Flag
# ============================================================================


class TestFeatureFlag:
    """Test that endpoints require fusion_enabled feature flag."""

    def test_list_requires_feature_flag(self, api_client, mock_repository, mock_auth):
        """When fusion is disabled, endpoints return 404."""
        from fastapi import HTTPException
        from api.main import app
        from api.routes.fusion import require_fusion_enabled

        def _raise_disabled():
            raise HTTPException(status_code=404, detail="Fusion Tables feature is not enabled")

        app.dependency_overrides[require_fusion_enabled] = _raise_disabled

        response = api_client.get("/api/fusion/tables")

        app.dependency_overrides.pop(require_fusion_enabled, None)

        assert response.status_code == 404
        assert "not enabled" in response.json()["detail"]


# ============================================================================
# Route Ordering
# ============================================================================


class TestRouteOrdering:
    """Test that /health doesn't conflict with /{fusion_id}."""

    def test_health_not_treated_as_id(self, api_client, mock_repository):
        mock_repository.health_check.return_value = True

        with patch("api.routes.fusion.get_app_db_uri", return_value=None):
            response = api_client.get("/api/fusion/health")

        assert response.status_code == 200
        assert "status" in response.json()
        mock_repository.get.assert_not_called()
