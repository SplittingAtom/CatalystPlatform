"""Integration tests for scheduler ingestion API endpoints."""

import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def disable_auth():
    """Disable auth middleware for all tests in this module."""
    with patch("api.middleware.auth.is_auth_enabled", return_value=False):
        yield


@pytest.fixture
def api_client():
    """Create a test client for the API."""
    # Set required env vars before import
    os.environ.setdefault("CATALOG_DB_PATH", ":memory:")

    from api.main import app
    return TestClient(app)


@pytest.fixture
def mock_scheduler_enabled():
    """Treat the scheduler feature flag as enabled.

    Must go through ``dependency_overrides``, NOT a patch of the module
    attribute: FastAPI captures the callable inside ``Depends(...)`` when the
    route is declared, so rebinding the name afterwards leaves the real
    dependency wired in — it then reaches for the config DB and every request
    comes back 500 "Application database not configured".
    """
    from api.main import app
    from api.routes.scheduler import require_scheduler_enabled

    app.dependency_overrides[require_scheduler_enabled] = lambda: None
    try:
        yield
    finally:
        app.dependency_overrides.pop(require_scheduler_enabled, None)


@pytest.fixture
def temp_dir():
    """A temporary directory INSIDE an allowlisted ingestion root.

    The executor refuses any source path outside ALLOWED_INGESTION_PATHS — a
    real security control, so the test bends rather than the guard. The default
    tempdir happens to satisfy it on Linux (/tmp) but not on macOS, where
    TMPDIR is under /var/folders; these tests passed on CI and failed locally
    for that reason alone.
    """
    from core.scheduler.executors import ALLOWED_INGESTION_PATHS

    root = next(
        (p.strip() for p in ALLOWED_INGESTION_PATHS
         if os.path.isdir(p.strip()) and os.access(p.strip(), os.W_OK)),
        None,
    )
    if root is None:
        pytest.skip(f"no writable ingestion root among {ALLOWED_INGESTION_PATHS}")
    with tempfile.TemporaryDirectory(dir=root) as tmpdir:
        yield tmpdir


class TestValidateIngestionConfig:
    """Tests for POST /scheduler/jobs/ingestion/validate endpoint."""

    def test_validate_valid_api_config(self, api_client, mock_scheduler_enabled):
        """Should validate a correct API config."""
        config = {
            "source_type": "api",
            "source_url": "https://api.example.com/data",
            "target_table": "catalog.namespace.table",
            "write_mode": "append",
        }

        response = api_client.post("/scheduler/jobs/ingestion/validate", json=config)
        assert response.status_code == 200

        data = response.json()
        assert data["valid"] is True
        assert data["config"]["source_type"] == "api"
        assert data["config"]["source_url"] == "https://api.example.com/data"
        assert data["errors"] is None

    def test_validate_valid_directory_config(self, api_client, mock_scheduler_enabled):
        """Should validate a correct directory config."""
        config = {
            "source_type": "directory",
            "source_path": "/path/to/data",
            "file_pattern": "*.csv",
            "recursive": True,
            "target_table": "catalog.namespace.table",
            "write_mode": "append",
        }

        response = api_client.post("/scheduler/jobs/ingestion/validate", json=config)
        assert response.status_code == 200

        data = response.json()
        assert data["valid"] is True
        assert data["config"]["source_type"] == "directory"
        assert data["config"]["file_pattern"] == "*.csv"
        assert data["config"]["recursive"] is True

    def test_validate_missing_source_url(self, api_client, mock_scheduler_enabled):
        """Should return validation error for missing source_url."""
        config = {
            "source_type": "api",
            "target_table": "catalog.namespace.table",
            "write_mode": "append",
        }

        response = api_client.post("/scheduler/jobs/ingestion/validate", json=config)
        assert response.status_code == 200

        data = response.json()
        assert data["valid"] is False
        assert data["errors"] is not None
        assert len(data["errors"]) > 0

    def test_validate_invalid_target_table_format(self, api_client, mock_scheduler_enabled):
        """Should return validation error for invalid target table format."""
        config = {
            "source_type": "api",
            "source_url": "https://api.example.com/data",
            "target_table": "invalid_table",
            "write_mode": "append",
        }

        response = api_client.post("/scheduler/jobs/ingestion/validate", json=config)
        assert response.status_code == 200

        data = response.json()
        assert data["valid"] is False
        assert data["errors"] is not None

    def test_validate_with_optional_fields(self, api_client, mock_scheduler_enabled):
        """Should validate config with all optional fields."""
        config = {
            "source_type": "api",
            "source_url": "https://api.example.com/data",
            "headers": {"Authorization": "Bearer token123"},
            "json_path": "data.items",
            "timeout": 60,
            "target_table": "catalog.namespace.table",
            "write_mode": "overwrite",
            "create_table": True,
            "normalize_columns": False,
        }

        response = api_client.post("/scheduler/jobs/ingestion/validate", json=config)
        assert response.status_code == 200

        data = response.json()
        assert data["valid"] is True
        assert data["config"]["headers"] == {"Authorization": "Bearer token123"}
        assert data["config"]["json_path"] == "data.items"
        assert data["config"]["timeout"] == 60
        assert data["config"]["write_mode"] == "overwrite"
        assert data["config"]["create_table"] is True
        assert data["config"]["normalize_columns"] is False


class TestTestIngestionSource:
    """Tests for POST /scheduler/jobs/ingestion/test endpoint."""

    def test_test_file_source(self, api_client, mock_scheduler_enabled, temp_dir):
        """Should test file source and return preview."""
        # Create test CSV file
        csv_path = Path(temp_dir) / "test.csv"
        csv_path.write_text("name,age,score\nalice,25,95.5\nbob,30,87.3\n")

        config = {
            "source_type": "file",
            "source_path": str(csv_path),
            "target_table": "catalog.namespace.table",
            "write_mode": "append",
        }

        response = api_client.post("/scheduler/jobs/ingestion/test?limit=10", json=config)
        assert response.status_code == 200

        data = response.json()
        assert data["success"] is True
        assert data["source_type"] == "file"
        assert data["row_count"] == 2
        assert set(data["columns"]) == {"name", "age", "score"}
        assert data["preview_data"] is not None

    def test_test_directory_source(self, api_client, mock_scheduler_enabled, temp_dir):
        """Should test directory source and list matching files."""
        # Create test CSV files
        (Path(temp_dir) / "data1.csv").write_text("id,value\n1,10\n")
        (Path(temp_dir) / "data2.csv").write_text("id,value\n2,20\n")
        (Path(temp_dir) / "other.txt").write_text("not a csv")

        config = {
            "source_type": "directory",
            "source_path": temp_dir,
            "file_pattern": "*.csv",
            "target_table": "catalog.namespace.table",
            "write_mode": "append",
        }

        response = api_client.post("/scheduler/jobs/ingestion/test?limit=10", json=config)
        assert response.status_code == 200

        data = response.json()
        assert data["success"] is True
        assert data["source_type"] == "directory"
        assert data["files_found"] is not None
        assert len(data["files_found"]) == 2
        assert all("csv" in f for f in data["files_found"])

    def test_test_directory_source_no_matches(self, api_client, mock_scheduler_enabled, temp_dir):
        """Should return error when no files match pattern."""
        config = {
            "source_type": "directory",
            "source_path": temp_dir,
            "file_pattern": "*.nonexistent",
            "target_table": "catalog.namespace.table",
            "write_mode": "append",
        }

        response = api_client.post("/scheduler/jobs/ingestion/test?limit=10", json=config)
        assert response.status_code == 200

        data = response.json()
        assert data["success"] is False
        assert "No files matching" in data["error"]

    def test_test_directory_not_found(self, api_client, mock_scheduler_enabled):
        """Should return error for non-existent directory outside allowed paths."""
        config = {
            "source_type": "directory",
            "source_path": "/nonexistent/path",
            "file_pattern": "*.csv",
            "target_table": "catalog.namespace.table",
            "write_mode": "append",
        }

        response = api_client.post("/scheduler/jobs/ingestion/test?limit=10", json=config)
        assert response.status_code == 200

        data = response.json()
        assert data["success"] is False
        # Path outside allowed directories is rejected by security validation
        assert "denied" in data["error"].lower() or "not found" in data["error"].lower()

    def test_test_invalid_config(self, api_client, mock_scheduler_enabled):
        """Should return validation error for invalid config."""
        config = {
            "source_type": "api",
            # Missing source_url
            "target_table": "catalog.namespace.table",
            "write_mode": "append",
        }

        response = api_client.post("/scheduler/jobs/ingestion/test?limit=10", json=config)
        assert response.status_code == 200

        data = response.json()
        assert data["success"] is False
        assert data["error"] is not None

    def test_test_respects_limit_param(self, api_client, mock_scheduler_enabled, temp_dir):
        """Should respect the limit parameter for preview rows."""
        # Create test CSV file with many rows
        rows = ["id,value"] + [f"{i},{i*10}" for i in range(100)]
        csv_path = Path(temp_dir) / "test.csv"
        csv_path.write_text("\n".join(rows))

        config = {
            "source_type": "file",
            "source_path": str(csv_path),
            "target_table": "catalog.namespace.table",
            "write_mode": "append",
        }

        response = api_client.post("/scheduler/jobs/ingestion/test?limit=5", json=config)
        assert response.status_code == 200

        data = response.json()
        assert data["success"] is True
        # Preview data should be limited
        if data["preview_data"]:
            assert len(data["preview_data"]["id"]) <= 5


class TestIngestionJobExecution:
    """Tests for ingestion job execution through scheduler."""

    def test_execute_ingestion_job_with_directory(self, temp_dir):
        """Should execute ingestion job with directory source."""
        from unittest.mock import MagicMock, patch
        from core.scheduler.executors import execute_ingestion_job

        # Create test files
        (Path(temp_dir) / "data1.csv").write_text("name,value\nalice,10\n")
        (Path(temp_dir) / "data2.csv").write_text("name,value\nbob,20\n")

        # Create mock job
        mock_job = MagicMock()
        mock_job.id = "test-job-id"
        mock_job.name = "Test Ingestion Job"
        mock_job.config = {
            "source_type": "directory",
            "source_path": temp_dir,
            "file_pattern": "*.csv",
            "target_table": "catalog.namespace.table",
            "write_mode": "append",
            "normalize_columns": True,
        }

        # Catalog is imported locally inside execute_ingestion_job,
        # so patch it at the source module
        with patch("core.catalog.Catalog") as MockCatalog:
            mock_catalog = MagicMock()
            MockCatalog.return_value = mock_catalog

            # First call in _write_results_to_table raises "not found" to trigger create,
            # second call after create_table_from_arrow succeeds
            mock_created_table = MagicMock()
            mock_catalog.get_table.side_effect = [
                Exception("Table not found"),
                mock_created_table,
            ]
            mock_catalog.create_table_from_arrow = MagicMock()

            result = execute_ingestion_job(mock_job)

            assert result.success is True
            assert result.output["rows_ingested"] == 2
            assert result.output["source_type"] == "directory"
            assert "name" in result.output["columns"]
            assert "value" in result.output["columns"]
