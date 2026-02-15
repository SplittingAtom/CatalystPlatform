"""Integration tests for Fusion Tables query integration.

Tests hot-data endpoint, catalog tree fusionTables, and query merge logic.
"""

import os
import tempfile
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pyarrow as pa
import pytest
from fastapi.testclient import TestClient

from models.auth import AccessLevel, CurrentUser, PermissionMatrix
from models.fusion import CompactionStrategy, FusionTable


TEST_USER_ID = UUID("22222222-2222-2222-2222-222222222222")
NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def disable_auth():
    """Disable auth middleware for all tests in this module."""
    with patch("api.middleware.auth.is_auth_enabled", return_value=False):
        yield


def _make_test_user(**overrides):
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
    defaults = {
        "id": uuid4(),
        "catalog_name": "baseball",
        "namespace": "mlb",
        "table_name": "batting",
        "hot_tier_path": "/tmp/fusion/baseball/mlb/batting",
        "hot_row_count": 5,
        "hot_size_bytes": 1024,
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
    os.environ.setdefault("CATALOG_DB_PATH", ":memory:")
    from api.main import app

    return TestClient(app)


@pytest.fixture
def mock_repository():
    with patch("api.routes.fusion.get_repository") as mock_get_repo:
        mock_repo = MagicMock()
        mock_repo.health_check.return_value = True
        mock_get_repo.return_value = mock_repo
        yield mock_repo


@pytest.fixture
def mock_auth():
    from api.middleware.auth import get_current_user

    test_user = _make_test_user()
    with patch("api.routes.fusion.get_current_user", return_value=test_user):
        from api.main import app

        app.dependency_overrides[get_current_user] = lambda: test_user
        yield test_user
        app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
def mock_fusion_enabled():
    from api.routes.fusion import require_fusion_enabled
    from api.main import app

    app.dependency_overrides[require_fusion_enabled] = lambda: None
    yield
    app.dependency_overrides.pop(require_fusion_enabled, None)


# ============================================================================
# Hot-Data Endpoint
# ============================================================================


class TestHotDataEndpoint:
    """Tests for GET /api/fusion/tables/{catalog}/{namespace}/{table}/hot-data."""

    def test_returns_arrow_ipc(
        self, api_client, mock_repository, mock_auth, mock_fusion_enabled
    ):
        """Hot-data endpoint returns Arrow IPC bytes with row count header."""
        with tempfile.TemporaryDirectory() as tmpdir:
            hot_path = os.path.join(tmpdir, "hot_tier")
            fusion_table = _make_fusion_table(hot_tier_path=hot_path)
            mock_repository.get_by_identifier.return_value = fusion_table

            # Create a real hot tier with data
            from core.fusion_hot_tier import FusionHotTier

            ht = FusionHotTier(hot_path)
            ht.create_table([
                {"name": "id", "type": "long"},
                {"name": "name", "type": "string"},
            ])
            ht.insert_rows(pa.table({"id": [1, 2, 3], "name": ["a", "b", "c"]}))

            resp = api_client.get("/api/fusion/tables/baseball/mlb/batting/hot-data")

            assert resp.status_code == 200
            assert resp.headers["content-type"] == "application/vnd.apache.arrow.stream"
            assert resp.headers["x-arrow-row-count"] == "3"

            # Verify Arrow IPC is valid
            reader = pa.ipc.open_stream(resp.content)
            result = reader.read_all()
            assert result.num_rows == 3
            assert "id" in result.column_names

    def test_204_for_empty_hot_tier(
        self, api_client, mock_repository, mock_auth, mock_fusion_enabled
    ):
        """Returns 204 when hot tier is empty."""
        with tempfile.TemporaryDirectory() as tmpdir:
            hot_path = os.path.join(tmpdir, "hot_tier")
            fusion_table = _make_fusion_table(hot_tier_path=hot_path, hot_row_count=0)
            mock_repository.get_by_identifier.return_value = fusion_table

            from core.fusion_hot_tier import FusionHotTier

            ht = FusionHotTier(hot_path)
            ht.create_table([{"name": "id", "type": "long"}])

            resp = api_client.get("/api/fusion/tables/baseball/mlb/batting/hot-data")

            assert resp.status_code == 204

    def test_404_for_non_fusion_table(
        self, api_client, mock_repository, mock_auth, mock_fusion_enabled
    ):
        """Returns 404 when table is not a fusion table."""
        mock_repository.get_by_identifier.return_value = None

        resp = api_client.get("/api/fusion/tables/baseball/mlb/batting/hot-data")

        assert resp.status_code == 404


# ============================================================================
# Catalog Tree
# ============================================================================


class TestCatalogTreeFusionAnnotation:
    """Tests for fusionTables annotation in get_catalog_tree()."""

    @patch("config.settings.get_catalog_db_uri")
    @patch("core.fusion_repository.FusionRepository.list_all_identifiers")
    def test_fusion_tables_annotated(self, mock_list, mock_uri):
        """fusionTables array is populated for namespaces with fusion tables."""
        mock_uri.return_value = "postgresql://test"
        mock_list.return_value = {
            "baseball.mlb.batting": "/data/hot/baseball/mlb/batting",
        }

        # Create a mock catalog
        from core.catalog import Catalog

        catalog = Catalog.__new__(Catalog)
        catalog._catalog = MagicMock()
        catalog.catalog_name = "catalyst"
        catalog._operation_metrics = {}
        catalog._operation_lock = MagicMock()

        # Mock list_namespaces and list_tables
        with patch.object(catalog, "list_namespaces", return_value=["baseball.mlb"]):
            with patch.object(catalog, "list_tables", return_value=["batting", "pitching"]):
                with patch.object(catalog, "get_namespace_properties", return_value={"quality": "gold"}):
                    tree = catalog.get_catalog_tree()

        assert "baseball" in tree
        assert "mlb" in tree["baseball"]["namespaces"]
        ns = tree["baseball"]["namespaces"]["mlb"]
        assert "fusionTables" in ns
        assert "batting" in ns["fusionTables"]
        assert "pitching" not in ns["fusionTables"]

    @patch("config.settings.get_catalog_db_uri")
    @patch("core.fusion_repository.FusionRepository.list_all_identifiers")
    def test_fusion_tables_empty_when_none(self, mock_list, mock_uri):
        """fusionTables is empty when no fusion tables exist."""
        mock_uri.return_value = "postgresql://test"
        mock_list.return_value = {}

        from core.catalog import Catalog

        catalog = Catalog.__new__(Catalog)
        catalog._catalog = MagicMock()
        catalog.catalog_name = "catalyst"
        catalog._operation_metrics = {}
        catalog._operation_lock = MagicMock()

        with patch.object(catalog, "list_namespaces", return_value=["baseball.mlb"]):
            with patch.object(catalog, "list_tables", return_value=["batting"]):
                with patch.object(catalog, "get_namespace_properties", return_value={"quality": "gold"}):
                    tree = catalog.get_catalog_tree()

        ns = tree["baseball"]["namespaces"]["mlb"]
        assert ns["fusionTables"] == []


# ============================================================================
# Query Merge (DuckDB hot + cold tier)
# ============================================================================


class TestQueryMerge:
    """Test that _setup_duckdb_with_tables merges hot tier data."""

    def test_union_hot_and_cold(self):
        """Verify cold tier + hot tier rows are combined via UNION ALL."""
        with tempfile.TemporaryDirectory() as tmpdir:
            hot_path = os.path.join(tmpdir, "hot_tier")

            # Create hot tier with data
            from core.fusion_hot_tier import FusionHotTier

            ht = FusionHotTier(hot_path)
            ht.create_table([
                {"name": "id", "type": "long"},
                {"name": "value", "type": "string"},
            ])
            ht.insert_rows(pa.table({"id": [100, 200], "value": ["hot1", "hot2"]}))

            # Mock the catalog
            mock_catalog = MagicMock()
            mock_catalog.list_namespaces.return_value = ["test.ns"]
            mock_catalog.list_tables.return_value = ["data"]

            # Create a mock Iceberg table with matching schema
            mock_iceberg_table = MagicMock()
            mock_schema = MagicMock()
            mock_field_id = MagicMock()
            mock_field_id.name = "id"
            mock_field_value = MagicMock()
            mock_field_value.name = "value"
            mock_schema.fields = [mock_field_id, mock_field_value]
            mock_iceberg_table.schema.return_value = mock_schema

            cold_arrow = pa.table({"id": [1, 2, 3], "value": ["cold1", "cold2", "cold3"]})
            mock_scan = MagicMock()
            mock_scan.to_arrow.return_value = cold_arrow
            mock_iceberg_table.scan.return_value = mock_scan
            mock_catalog.get_table.return_value = mock_iceberg_table

            fusion_ids = {"test.ns.data": hot_path}

            with patch("core.query._get_available_views", return_value={}):
                with patch("core.query._get_fusion_identifiers", return_value=fusion_ids):
                    from core.query import _setup_duckdb_with_tables

                    con, sql = _setup_duckdb_with_tables(
                        mock_catalog, "SELECT * FROM test.ns.data"
                    )

            try:
                result = con.execute("SELECT * FROM test.ns.data").fetch_arrow_table()
                assert result.num_rows == 5  # 3 cold + 2 hot
                values = sorted(result.column("value").to_pylist())
                assert values == ["cold1", "cold2", "cold3", "hot1", "hot2"]
            finally:
                con.close()

    def test_cold_only_when_no_fusion(self):
        """Tables without fusion entry are loaded cold-only (no merge)."""
        mock_catalog = MagicMock()
        mock_catalog.list_namespaces.return_value = ["test.ns"]
        mock_catalog.list_tables.return_value = ["plain"]

        mock_iceberg_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "col"
        mock_schema.fields = [mock_field]
        mock_iceberg_table.schema.return_value = mock_schema

        cold_arrow = pa.table({"col": [1, 2]})
        mock_scan = MagicMock()
        mock_scan.to_arrow.return_value = cold_arrow
        mock_iceberg_table.scan.return_value = mock_scan
        mock_catalog.get_table.return_value = mock_iceberg_table

        with patch("core.query._get_available_views", return_value={}):
            with patch("core.query._get_fusion_identifiers", return_value={}):
                from core.query import _setup_duckdb_with_tables

                con, sql = _setup_duckdb_with_tables(
                    mock_catalog, "SELECT * FROM test.ns.plain"
                )

        try:
            result = con.execute("SELECT * FROM test.ns.plain").fetch_arrow_table()
            assert result.num_rows == 2
        finally:
            con.close()

    def test_hot_tier_failure_falls_back_to_cold(self):
        """If hot tier read fails, query still works with cold data only."""
        mock_catalog = MagicMock()
        mock_catalog.list_namespaces.return_value = ["test.ns"]
        mock_catalog.list_tables.return_value = ["data"]

        mock_iceberg_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "id"
        mock_schema.fields = [mock_field]
        mock_iceberg_table.schema.return_value = mock_schema

        cold_arrow = pa.table({"id": [1, 2, 3]})
        mock_scan = MagicMock()
        mock_scan.to_arrow.return_value = cold_arrow
        mock_iceberg_table.scan.return_value = mock_scan
        mock_catalog.get_table.return_value = mock_iceberg_table

        # Point to a nonexistent hot tier path — read will fail
        fusion_ids = {"test.ns.data": "/nonexistent/path"}

        with patch("core.query._get_available_views", return_value={}):
            with patch("core.query._get_fusion_identifiers", return_value=fusion_ids):
                from core.query import _setup_duckdb_with_tables

                con, sql = _setup_duckdb_with_tables(
                    mock_catalog, "SELECT * FROM test.ns.data"
                )

        try:
            result = con.execute("SELECT * FROM test.ns.data").fetch_arrow_table()
            # Should still have cold data despite hot tier failure
            assert result.num_rows == 3
        finally:
            con.close()
