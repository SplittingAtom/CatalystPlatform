"""Unit tests for the CronScheduler."""

from unittest.mock import MagicMock, patch, PropertyMock
from uuid import uuid4

import pytest

from core.scheduler.cron_scheduler import (
    CronScheduler,
    get_cron_scheduler,
    start_cron_scheduler,
    stop_cron_scheduler,
)


class TestCronSchedulerLifecycle:
    """Tests for scheduler start/stop lifecycle."""

    def test_start_stop(self):
        """Scheduler starts and stops cleanly."""
        scheduler = CronScheduler(check_interval=300)
        scheduler.start()
        assert scheduler.is_running()

        scheduler.stop()
        assert not scheduler.is_running()

    def test_double_start_is_noop(self):
        """Starting an already-running scheduler does not crash."""
        scheduler = CronScheduler(check_interval=300)
        scheduler.start()
        scheduler.start()  # Should log warning but not crash
        assert scheduler.is_running()
        scheduler.stop()

    def test_stop_when_not_running(self):
        """Stopping a non-running scheduler is safe."""
        scheduler = CronScheduler(check_interval=300)
        scheduler.stop()  # Should not crash
        assert not scheduler.is_running()

    def test_is_running_false_by_default(self):
        """New scheduler is not running."""
        scheduler = CronScheduler()
        assert not scheduler.is_running()


class TestCronSchedulerPolling:
    """Tests for the poll loop."""

    @patch("core.scheduler.cron_scheduler.get_app_db_uri")
    def test_poll_no_db_connection(self, mock_uri):
        """Poll gracefully handles missing DB connection."""
        mock_uri.return_value = None
        scheduler = CronScheduler()
        # Should not raise
        scheduler._poll_due_jobs()

    @patch("core.scheduler.cron_scheduler.get_app_db_uri")
    def test_poll_no_due_jobs(self, mock_uri):
        """Poll with no due jobs does nothing."""
        mock_uri.return_value = "postgresql://test"

        with patch("core.scheduler_repository.SchedulerRepository") as MockRepo, \
             patch("core.scheduler.broker.get_broker") as mock_broker:
            mock_repo_instance = MockRepo.return_value
            mock_repo_instance.get_due_jobs.return_value = []

            scheduler = CronScheduler()
            scheduler._poll_due_jobs()

            mock_repo_instance.get_due_jobs.assert_called_once_with(limit=100)
            mock_broker.return_value.enqueue.assert_not_called()

    @patch("core.scheduler.cron_scheduler.get_app_db_uri")
    def test_poll_queues_due_job(self, mock_uri):
        """Poll enqueues a due job."""
        mock_uri.return_value = "postgresql://test"

        mock_job = MagicMock()
        mock_job.id = uuid4()
        mock_job.name = "Test Job"

        with patch("core.scheduler_repository.SchedulerRepository") as MockRepo, \
             patch("core.scheduler.broker.get_broker") as mock_get_broker:
            mock_repo_instance = MockRepo.return_value
            mock_repo_instance.get_due_jobs.return_value = [mock_job]

            # No active executions
            mock_repo_instance.has_active_execution.return_value = False

            mock_broker = mock_get_broker.return_value

            scheduler = CronScheduler()
            scheduler._poll_due_jobs()

            # Should enqueue first, then advance next_run
            mock_broker.enqueue.assert_called_once()
            call_args = mock_broker.enqueue.call_args
            assert call_args[1]["queue_name"] == "scheduler"
            assert call_args[1]["message_data"]["job_id"] == str(mock_job.id)
            mock_repo_instance.update_next_run.assert_called_once_with(mock_job.id)

    @patch("core.scheduler.cron_scheduler.get_app_db_uri")
    def test_poll_skips_active_execution(self, mock_uri):
        """Poll skips a job that has an active execution."""
        mock_uri.return_value = "postgresql://test"

        mock_job = MagicMock()
        mock_job.id = uuid4()
        mock_job.name = "Active Job"

        with patch("core.scheduler_repository.SchedulerRepository") as MockRepo, \
             patch("core.scheduler.broker.get_broker") as mock_get_broker:
            mock_repo_instance = MockRepo.return_value
            mock_repo_instance.get_due_jobs.return_value = [mock_job]

            # Has an active execution
            mock_repo_instance.has_active_execution.return_value = True

            mock_broker = mock_get_broker.return_value

            scheduler = CronScheduler()
            scheduler._poll_due_jobs()

            # Should NOT enqueue
            mock_broker.enqueue.assert_not_called()
            # Should NOT advance next_run
            mock_repo_instance.update_next_run.assert_not_called()

    @patch("core.scheduler.cron_scheduler.get_app_db_uri")
    def test_poll_handles_exception(self, mock_uri):
        """Poll handles exceptions gracefully."""
        mock_uri.return_value = "postgresql://test"

        with patch("core.scheduler_repository.SchedulerRepository") as MockRepo:
            MockRepo.side_effect = Exception("DB down")

            scheduler = CronScheduler()
            # Should not raise
            scheduler._poll_due_jobs()


class TestCronSchedulerCleanup:
    """Tests for cleanup methods."""

    @patch("core.scheduler.cron_scheduler.get_app_db_uri")
    def test_cleanup_old_messages(self, mock_uri):
        """Cleanup old messages calls broker."""
        with patch("core.scheduler.broker.get_broker") as mock_get_broker:
            mock_broker = mock_get_broker.return_value
            mock_broker.cleanup_old_messages.return_value = 5

            scheduler = CronScheduler()
            scheduler._cleanup_old_messages()

            mock_broker.cleanup_old_messages.assert_called_once_with(days=7)

    @patch("core.scheduler.cron_scheduler.get_app_db_uri")
    def test_cleanup_stale_workers(self, mock_uri):
        """Cleanup stale workers calls repository."""
        mock_uri.return_value = "postgresql://test"

        with patch("core.scheduler_repository.SchedulerRepository") as MockRepo:
            mock_repo = MockRepo.return_value
            mock_repo.cleanup_stale_workers.return_value = 2

            scheduler = CronScheduler()
            scheduler._cleanup_stale_workers()

            mock_repo.cleanup_stale_workers.assert_called_once_with(stale_minutes=5)


class TestCronSchedulerGlobalHelpers:
    """Tests for module-level global helpers."""

    def test_get_returns_none_initially(self):
        """get_cron_scheduler returns None before start."""
        # Reset global state
        import core.scheduler.cron_scheduler as mod
        original = mod._global_scheduler
        mod._global_scheduler = None
        try:
            assert get_cron_scheduler() is None
        finally:
            mod._global_scheduler = original

    def test_start_and_stop_global(self):
        """start/stop_cron_scheduler manage global instance."""
        scheduler = start_cron_scheduler(check_interval=300)
        assert scheduler.is_running()
        assert get_cron_scheduler() is scheduler

        stop_cron_scheduler()
        assert get_cron_scheduler() is None
