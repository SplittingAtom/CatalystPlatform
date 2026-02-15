"""Integration tests for Fusion Tables auto-compaction (Phase 3).

Tests:
- POST /api/fusion/compaction/setup creates a job and is idempotent
- execute_job_by_type routes FUSION_COMPACTION correctly
"""

import os
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from models.auth import AccessLevel, CurrentUser, PermissionMatrix
from models.fusion import CompactionStrategy, FusionTable
from models.scheduler import (
    ExecutionMode,
    Job,
    JobListResponse,
    JobStatus,
    JobSummary,
    JobType,
)


TEST_USER_ID = UUID("22222222-2222-2222-2222-222222222222")
NOW = datetime.now(timezone.utc)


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


def _make_job_summary(**overrides):
    """Create a JobSummary for testing."""
    defaults = {
        "id": uuid4(),
        "name": "Fusion Auto-Compaction",
        "description": "Auto-compaction scan job",
        "job_type": JobType.FUSION_COMPACTION,
        "cron_expression": "*/5 * * * *",
        "timezone": "UTC",
        "status": JobStatus.ENABLED,
        "tags": ["fusion_auto_compaction"],
        "owner_id": TEST_USER_ID,
        "execution_mode": ExecutionMode.LOCAL,
        "next_run_at": NOW,
        "last_run_at": None,
        "last_run_status": None,
        "run_count": 0,
        "success_count": 0,
        "failure_count": 0,
        "created_at": NOW,
        "updated_at": NOW,
    }
    defaults.update(overrides)
    return JobSummary(**defaults)


def _make_job(**overrides):
    """Create a full Job for testing."""
    defaults = {
        "id": uuid4(),
        "name": "Fusion Auto-Compaction",
        "description": "Periodically scans all fusion tables and compacts those meeting thresholds.",
        "job_type": JobType.FUSION_COMPACTION,
        "cron_expression": "*/5 * * * *",
        "timezone": "UTC",
        "config": {},
        "status": JobStatus.ENABLED,
        "max_runtime_seconds": 1800,
        "retry_count": 1,
        "retry_delay_seconds": 120,
        "timeout_seconds": 3600,
        "tags": ["fusion_auto_compaction"],
        "owner_id": TEST_USER_ID,
        "execution_mode": ExecutionMode.LOCAL,
        "next_run_at": NOW,
        "last_run_at": None,
        "last_run_status": None,
        "run_count": 0,
        "success_count": 0,
        "failure_count": 0,
        "created_at": NOW,
        "updated_at": NOW,
    }
    defaults.update(overrides)
    return Job(**defaults)


@pytest.fixture
def api_client():
    """Create a test client."""
    os.environ.setdefault("CATALOG_DB_PATH", ":memory:")
    from api.main import app

    return TestClient(app)


@pytest.fixture(autouse=True)
def disable_auth():
    """Disable auth middleware for all tests in this module."""
    with patch("api.middleware.auth.is_auth_enabled", return_value=False):
        yield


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
# Setup Endpoint
# ============================================================================


class TestCompactionSetupEndpoint:
    """Tests for POST /api/fusion/compaction/setup."""

    def test_creates_job(self, api_client, mock_auth, mock_fusion_enabled):
        """Setup endpoint creates a new auto-compaction job."""
        created_job = _make_job()

        with patch("api.routes.fusion.get_app_db_uri", return_value="postgresql://test"):
            with patch("core.scheduler_repository.SchedulerRepository") as MockSchedulerRepo:
                mock_sched = MockSchedulerRepo.return_value
                mock_sched.list_jobs.return_value = JobListResponse(
                    jobs=[], total=0, page=1, limit=1, has_more=False
                )
                mock_sched.create_job.return_value = created_job

                response = api_client.post("/api/fusion/compaction/setup")

        assert response.status_code == 200
        data = response.json()
        assert data["created"] is True
        assert data["message"] == "Auto-compaction job created"
        assert data["job"]["job_type"] == "fusion_compaction"

        # Verify create_job was called with correct params
        create_call = mock_sched.create_job.call_args
        job_create_arg = create_call.args[0]
        assert job_create_arg.job_type == JobType.FUSION_COMPACTION
        assert job_create_arg.name == "Fusion Auto-Compaction"
        assert "fusion_auto_compaction" in job_create_arg.tags

    def test_idempotent_returns_existing(self, api_client, mock_auth, mock_fusion_enabled):
        """Setup endpoint returns existing job if one already exists."""
        existing_summary = _make_job_summary()

        with patch("api.routes.fusion.get_app_db_uri", return_value="postgresql://test"):
            with patch("core.scheduler_repository.SchedulerRepository") as MockSchedulerRepo:
                mock_sched = MockSchedulerRepo.return_value
                mock_sched.list_jobs.return_value = JobListResponse(
                    jobs=[existing_summary],
                    total=1,
                    page=1,
                    limit=1,
                    has_more=False,
                )

                response = api_client.post("/api/fusion/compaction/setup")

        assert response.status_code == 200
        data = response.json()
        assert data["created"] is False
        assert data["message"] == "Auto-compaction job already exists"
        mock_sched.create_job.assert_not_called()

    def test_custom_cron(self, api_client, mock_auth, mock_fusion_enabled):
        """Setup endpoint accepts a custom cron expression."""
        created_job = _make_job(cron_expression="0 */6 * * *")

        with patch("api.routes.fusion.get_app_db_uri", return_value="postgresql://test"):
            with patch("core.scheduler_repository.SchedulerRepository") as MockSchedulerRepo:
                mock_sched = MockSchedulerRepo.return_value
                mock_sched.list_jobs.return_value = JobListResponse(
                    jobs=[], total=0, page=1, limit=1, has_more=False
                )
                mock_sched.create_job.return_value = created_job

                response = api_client.post(
                    "/api/fusion/compaction/setup",
                    params={"cron_expression": "0 */6 * * *"},
                )

        assert response.status_code == 200
        create_call = mock_sched.create_job.call_args
        assert create_call.args[0].cron_expression == "0 */6 * * *"

    def test_requires_fusion_enabled(self, api_client, mock_auth):
        """Setup endpoint requires fusion_enabled feature flag."""
        # Don't use mock_fusion_enabled fixture — let the real check happen
        with patch("api.routes.fusion.get_app_db_uri", return_value="postgresql://test"):
            with patch("core.config_repository.ConfigRepository") as MockConfigRepo:
                mock_flag = MagicMock()
                mock_flag.enabled = False
                MockConfigRepo.return_value.get_flag.return_value = mock_flag

                response = api_client.post("/api/fusion/compaction/setup")

        assert response.status_code == 404
        assert "not enabled" in response.json()["detail"]

    def test_app_db_not_configured(self, api_client, mock_auth, mock_fusion_enabled):
        """Setup endpoint returns 500 when app DB is not configured."""
        with patch("api.routes.fusion.get_app_db_uri", return_value=None):
            response = api_client.post("/api/fusion/compaction/setup")

        assert response.status_code == 500
        assert "not configured" in response.json()["detail"]


# ============================================================================
# Executor Routing
# ============================================================================


class TestExecutorRouting:
    """Test that execute_job_by_type routes FUSION_COMPACTION."""

    def test_routes_fusion_compaction(self):
        """FUSION_COMPACTION routes to the correct executor function."""
        from core.scheduler.executors import execute_job_by_type

        job = _make_job()

        with patch("core.scheduler.executors.execute_fusion_compaction_job") as mock_exec:
            mock_exec.return_value = MagicMock(
                success=True, output={"tables_compacted": 1}, error=None, duration_ms=500
            )
            result = execute_job_by_type(job)

        mock_exec.assert_called_once_with(job)
        assert result.success is True
