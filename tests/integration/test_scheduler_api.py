"""Integration tests for scheduler API endpoints."""

import os
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from models.scheduler import (
    ExecutionMode,
    ExecutionStatus,
    Job,
    JobExecution,
    JobStatus,
    JobType,
    TriggerType,
)


@pytest.fixture(autouse=True)
def disable_auth():
    """Disable auth middleware for all tests in this module."""
    with patch("api.middleware.auth.is_auth_enabled", return_value=False):
        yield


@pytest.fixture
def api_client():
    """Create a test client for the API."""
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
def mock_repository():
    """Mock the scheduler repository."""
    with patch("api.routes.scheduler.get_repository") as mock_get_repo:
        mock_repo = MagicMock()
        mock_get_repo.return_value = mock_repo
        yield mock_repo


def _make_job(**overrides):
    """Helper to create a Job model for tests."""
    now = datetime.now(timezone.utc)
    defaults = {
        "id": uuid4(),
        "name": "Test Job",
        "description": "A test job",
        "job_type": JobType.QUERY,
        "cron_expression": "*/5 * * * *",
        "timezone": "UTC",
        "config": {"sql": "SELECT 1"},
        "status": JobStatus.ENABLED,
        "max_runtime_seconds": 3600,
        "retry_count": 0,
        "retry_delay_seconds": 60,
        "timeout_seconds": 3600,
        "tags": [],
        "owner_id": None,
        "owner_name": None,
        "owner_email": None,
        "worker_pool_id": None,
        "worker_pool_name": None,
        "execution_mode": ExecutionMode.LOCAL,
        "next_run_at": now,
        "last_run_at": None,
        "last_run_status": None,
        "run_count": 0,
        "success_count": 0,
        "failure_count": 0,
        "created_at": now,
        "updated_at": now,
    }
    defaults.update(overrides)
    return Job(**defaults)


def _make_execution(job_id=None, **overrides):
    """Helper to create a JobExecution model for tests."""
    now = datetime.now(timezone.utc)
    defaults = {
        "id": uuid4(),
        "job_id": job_id or uuid4(),
        "job_name": "Test Job",
        "status": ExecutionStatus.PENDING,
        "trigger_type": TriggerType.MANUAL,
        "triggered_by": None,
        "triggered_by_name": None,
        "started_at": None,
        "completed_at": None,
        "duration_ms": None,
        "output": {},
        "error_message": None,
        "logs": None,
        "retry_attempt": 0,
        "created_at": now,
    }
    defaults.update(overrides)
    return JobExecution(**defaults)


class TestSchedulerHealth:
    """Tests for GET /scheduler/health."""

    def test_health_returns_200(self, api_client):
        """Health endpoint works even without scheduler enabled."""
        with patch("api.routes.scheduler.get_repository") as mock_get_repo, \
             patch("api.routes.scheduler.get_config_repository") as mock_get_config:
            mock_repo = MagicMock()
            mock_repo.health_check.return_value = True
            mock_repo.get_scheduler_state.return_value = MagicMock(is_paused=False)
            mock_repo.get_stats.return_value = {
                "jobs": {"total_jobs": 5, "enabled_jobs": 3},
                "executions_24h": {"pending_executions": 1},
            }
            mock_repo.get_queue_depth.return_value = 2
            mock_repo.get_active_worker_count.return_value = 1
            mock_repo.get_jobs_completed_last_hour.return_value = 10
            mock_get_repo.return_value = mock_repo

            mock_config_repo = MagicMock()
            mock_flag = MagicMock()
            mock_flag.enabled = True
            mock_config_repo.get_flag.return_value = mock_flag
            mock_get_config.return_value = mock_config_repo

            response = api_client.get("/scheduler/health")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert data["total_jobs"] == 5
        assert "cron_scheduler_running" in data

    def test_health_unhealthy_db(self, api_client):
        """Health reports unhealthy when DB is down."""
        with patch("api.routes.scheduler.get_repository") as mock_get_repo, \
             patch("api.routes.scheduler.get_config_repository") as mock_get_config:
            mock_repo = MagicMock()
            mock_repo.health_check.return_value = False
            mock_repo.get_scheduler_state.return_value = MagicMock(is_paused=False)
            mock_repo.get_stats.return_value = {
                "jobs": {"total_jobs": 0, "enabled_jobs": 0},
                "executions_24h": {"pending_executions": 0},
            }
            mock_repo.get_queue_depth.return_value = 0
            mock_repo.get_active_worker_count.return_value = 0
            mock_repo.get_jobs_completed_last_hour.return_value = 0
            mock_get_repo.return_value = mock_repo

            mock_config_repo = MagicMock()
            mock_config_repo.get_flag.return_value = None
            mock_get_config.return_value = mock_config_repo

            response = api_client.get("/scheduler/health")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "unhealthy"


@pytest.fixture
def real_cron_repository():
    """A repository that answers cron questions for real.

    validate_cron/describe_cron are pure (croniter + cron_descriptor) and touch
    no database, so the endpoint can be tested against the actual behaviour
    instead of a mock that would only ever agree with itself. Constructed via
    __new__ to skip __init__, which would want a connection string.
    """
    from core.scheduler_repository import SchedulerRepository

    repo = SchedulerRepository.__new__(SchedulerRepository)
    with patch("api.routes.scheduler.get_repository", return_value=repo):
        yield repo


class TestCronValidation:
    """Tests for cron validation endpoint."""

    def test_validate_valid_cron(self, api_client, mock_scheduler_enabled, real_cron_repository):
        """Valid cron expression passes validation."""
        response = api_client.get(
            "/scheduler/cron/validate",
            params={"expression": "*/5 * * * *"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["valid"] is True

    def test_validate_invalid_cron(self, api_client, mock_scheduler_enabled, real_cron_repository):
        """Invalid cron expression fails validation."""
        response = api_client.get(
            "/scheduler/cron/validate",
            params={"expression": "bad cron"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["valid"] is False


class TestJobCRUD:
    """Tests for job CRUD operations."""

    def test_create_job(self, api_client, mock_scheduler_enabled, mock_repository):
        """Create a scheduled job."""
        job = _make_job()
        mock_repository.validate_cron.return_value = (True, None)
        mock_repository.create_job.return_value = job

        with patch("api.routes.scheduler.is_auth_enabled", return_value=False):
            response = api_client.post(
                "/scheduler/jobs",
                json={
                    "name": "Test Job",
                    "job_type": "query",
                    "cron_expression": "*/5 * * * *",
                    "config": {"sql": "SELECT 1"},
                },
            )

        assert response.status_code == 201
        mock_repository.create_job.assert_called_once()

    def test_list_jobs(self, api_client, mock_scheduler_enabled, mock_repository):
        """List scheduled jobs."""
        mock_repository.list_jobs.return_value = MagicMock(
            jobs=[], total=0, page=1, limit=20, has_more=False
        )

        response = api_client.get("/scheduler/jobs")
        assert response.status_code == 200

    def test_get_job_not_found(self, api_client, mock_scheduler_enabled, mock_repository):
        """Get non-existent job returns 404."""
        mock_repository.get_job.return_value = None

        response = api_client.get(f"/scheduler/jobs/{uuid4()}")
        assert response.status_code == 404

    def test_delete_job(self, api_client, mock_scheduler_enabled, mock_repository):
        """Delete a job."""
        mock_repository.delete_job.return_value = True

        response = api_client.delete(f"/scheduler/jobs/{uuid4()}")
        assert response.status_code == 200


class TestJobActions:
    """Tests for job pause/enable/trigger."""

    def test_pause_job(self, api_client, mock_scheduler_enabled, mock_repository):
        """Pause a running job."""
        job = _make_job(status=JobStatus.PAUSED)
        mock_repository.pause_job.return_value = job

        response = api_client.post(f"/scheduler/jobs/{job.id}/pause")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "paused"

    def test_enable_job(self, api_client, mock_scheduler_enabled, mock_repository):
        """Enable a paused job."""
        job = _make_job(status=JobStatus.ENABLED)
        mock_repository.enable_job.return_value = job

        response = api_client.post(f"/scheduler/jobs/{job.id}/enable")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "enabled"

    def test_trigger_job(self, api_client, mock_scheduler_enabled, mock_repository):
        """Trigger manual job execution."""
        job = _make_job()
        execution = _make_execution(job_id=job.id)
        mock_repository.get_job.return_value = job
        mock_repository.create_execution.return_value = execution

        with patch("api.routes.scheduler.is_auth_enabled", return_value=False), \
             patch("core.scheduler.tasks.queue_job", return_value="msg-123"):
            response = api_client.post(f"/scheduler/jobs/{job.id}/trigger")

        assert response.status_code == 200

    def test_trigger_job_not_found(self, api_client, mock_scheduler_enabled, mock_repository):
        """Trigger nonexistent job returns 404."""
        mock_repository.get_job.return_value = None

        response = api_client.post(f"/scheduler/jobs/{uuid4()}/trigger")
        assert response.status_code == 404


class TestWorkerPools:
    """Tests for worker pool endpoints."""

    def test_list_worker_pools(self, api_client, mock_scheduler_enabled, mock_repository):
        """List worker pools."""
        mock_repository.list_worker_pools.return_value = []

        response = api_client.get("/scheduler/pools")
        assert response.status_code == 200
