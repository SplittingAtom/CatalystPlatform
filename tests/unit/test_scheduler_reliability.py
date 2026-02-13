"""Unit tests for scheduler reliability features."""

from concurrent.futures import TimeoutError as FuturesTimeoutError
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from models.scheduler import ExecutionMode, ExecutionStatus


class TestTimeoutEnforcement:
    """Tests for job timeout enforcement in _execute_locally."""

    def _make_job(self, timeout=10):
        job = MagicMock()
        job.id = uuid4()
        job.name = "Timeout Test Job"
        job.timeout_seconds = timeout
        job.execution_mode = ExecutionMode.LOCAL
        return job

    def _make_execution(self):
        execution = MagicMock()
        execution.id = uuid4()
        return execution

    @patch("core.scheduler.tasks.execute_job_by_type")
    def test_successful_execution_within_timeout(self, mock_execute):
        """Job that completes within timeout succeeds."""
        from core.scheduler.tasks import _execute_locally

        mock_result = MagicMock()
        mock_result.success = True
        mock_result.output = {"rows": 10}
        mock_result.error = None
        mock_result.duration_ms = 500
        mock_execute.return_value = mock_result

        job = self._make_job(timeout=60)
        execution = self._make_execution()
        repo = MagicMock()
        repo.start_execution.return_value = execution
        repo.complete_execution.return_value = execution

        result = _execute_locally(job, execution, repo)

        assert result["success"] is True
        repo.complete_execution.assert_called_once()
        call_args = repo.complete_execution.call_args
        assert call_args[0][1] == ExecutionStatus.SUCCESS

    @patch("core.scheduler.tasks.execute_job_by_type")
    def test_failed_execution(self, mock_execute):
        """Failed job is recorded as failed."""
        from core.scheduler.tasks import _execute_locally

        mock_result = MagicMock()
        mock_result.success = False
        mock_result.output = {}
        mock_result.error = "Something went wrong"
        mock_result.duration_ms = 100
        mock_execute.return_value = mock_result

        job = self._make_job()
        execution = self._make_execution()
        repo = MagicMock()
        repo.start_execution.return_value = execution
        repo.complete_execution.return_value = execution

        result = _execute_locally(job, execution, repo)

        assert result["success"] is False
        call_args = repo.complete_execution.call_args
        assert call_args[0][1] == ExecutionStatus.FAILED

    @patch("core.scheduler.tasks.execute_job_by_type")
    def test_exception_in_executor(self, mock_execute):
        """Unexpected exception is caught and recorded."""
        from core.scheduler.tasks import _execute_locally

        mock_execute.side_effect = RuntimeError("Unexpected crash")

        job = self._make_job()
        execution = self._make_execution()
        repo = MagicMock()
        repo.start_execution.return_value = execution

        result = _execute_locally(job, execution, repo)

        assert result["success"] is False
        assert "Unexpected crash" in result["error"]
        repo.complete_execution.assert_called_once()
        call_args = repo.complete_execution.call_args
        assert call_args[0][1] == ExecutionStatus.FAILED


class TestStuckExecutionRecovery:
    """Tests for stuck execution recovery."""

    def test_recover_stuck_executions(self):
        """recover_stuck_executions marks old running executions as failed."""
        mock_cursor = MagicMock()
        mock_cursor.__enter__ = MagicMock(return_value=mock_cursor)
        mock_cursor.__exit__ = MagicMock(return_value=False)
        mock_cursor.rowcount = 3

        with patch("core.scheduler_repository.SchedulerRepository._get_cursor") as mock_get_cursor:
            mock_get_cursor.return_value = mock_cursor

            from core.scheduler_repository import SchedulerRepository
            repo = SchedulerRepository.__new__(SchedulerRepository)
            count = repo.recover_stuck_executions(stuck_minutes=60)

            assert count == 3
            mock_cursor.execute.assert_called_once()
            sql = mock_cursor.execute.call_args[0][0]
            assert "running" in sql.lower()
            assert "failed" in sql.lower()

    def test_recover_stuck_zero_results(self):
        """recover_stuck_executions returns 0 when nothing is stuck."""
        mock_cursor = MagicMock()
        mock_cursor.__enter__ = MagicMock(return_value=mock_cursor)
        mock_cursor.__exit__ = MagicMock(return_value=False)
        mock_cursor.rowcount = 0

        with patch("core.scheduler_repository.SchedulerRepository._get_cursor") as mock_get_cursor:
            mock_get_cursor.return_value = mock_cursor

            from core.scheduler_repository import SchedulerRepository
            repo = SchedulerRepository.__new__(SchedulerRepository)
            count = repo.recover_stuck_executions(stuck_minutes=60)

            assert count == 0


class TestActiveExecutionDetection:
    """Tests for active execution detection in CronScheduler."""

    @patch("core.scheduler.cron_scheduler.get_app_db_uri")
    def test_has_active_execution_true(self, mock_uri):
        """Detects when a job has a running execution."""
        from core.scheduler.cron_scheduler import CronScheduler

        mock_repo = MagicMock()
        mock_repo.has_active_execution.return_value = True

        scheduler = CronScheduler()
        assert scheduler._has_active_execution(mock_repo, uuid4()) is True

    @patch("core.scheduler.cron_scheduler.get_app_db_uri")
    def test_has_active_execution_false(self, mock_uri):
        """Returns False when no active executions exist."""
        from core.scheduler.cron_scheduler import CronScheduler

        mock_repo = MagicMock()
        mock_repo.has_active_execution.return_value = False

        scheduler = CronScheduler()
        assert scheduler._has_active_execution(mock_repo, uuid4()) is False

    @patch("core.scheduler.cron_scheduler.get_app_db_uri")
    def test_has_active_execution_on_error(self, mock_uri):
        """Returns False (don't skip) when checking fails."""
        from core.scheduler.cron_scheduler import CronScheduler

        mock_repo = MagicMock()
        mock_repo.has_active_execution.side_effect = Exception("DB error")

        scheduler = CronScheduler()
        assert scheduler._has_active_execution(mock_repo, uuid4()) is False
