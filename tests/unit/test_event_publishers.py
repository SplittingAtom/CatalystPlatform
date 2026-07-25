"""Unit tests for core/event_publishers.py — module-specific publish helpers."""

from unittest.mock import MagicMock, patch

import pytest

from models.events import ActorType


# ===========================================================================
# _build_envelope
# ===========================================================================


class TestBuildEnvelope:
    def test_user_actor_type(self):
        from core.event_publishers import _build_envelope

        env = _build_envelope(
            event_type="table.created",
            source="catalog-service",
            subject_type="table",
            subject_identifier="baseball.mlb.batting",
            user_id="user-123",
            user_email="alice@test.com",
        )
        assert env.actor.type == ActorType.USER
        assert env.actor.id == "user-123"

    def test_system_actor_type(self):
        from core.event_publishers import _build_envelope

        env = _build_envelope(
            event_type="table.created",
            source="catalog-service",
            subject_type="table",
            subject_identifier="test",
            user_id="system",
        )
        assert env.actor.type == ActorType.SYSTEM

    def test_module_and_subject(self):
        from core.event_publishers import _build_envelope

        env = _build_envelope(
            event_type="table.created",
            source="catalog-service",
            subject_type="table",
            subject_identifier="baseball.mlb.batting",
            module="ingestion",
            subject_catalog="baseball",
            subject_namespace="mlb",
        )
        assert env.metadata.module == "ingestion"
        assert env.subject.catalog == "baseball"
        assert env.subject.namespace == "mlb"


# ===========================================================================
# publish_query_event
# ===========================================================================


class TestPublishQueryEvent:
    @patch("core.event_publisher.publish_and_fanout")
    def test_calls_safe_publish_with_correct_stream(self, mock_publish):
        from core.event_publishers import publish_query_event

        publish_query_event(
            event_type="query.executed",
            sql="SELECT * FROM test",
            duration_ms=42.5,
            row_count=10,
        )
        mock_publish.assert_called_once()
        args = mock_publish.call_args
        assert args[0][0] == "events:query"

    @patch("core.event_publisher.publish_and_fanout")
    def test_truncates_sql_to_200(self, mock_publish):
        from core.event_publishers import publish_query_event

        long_sql = "SELECT " + "x" * 300
        publish_query_event(event_type="query.executed", sql=long_sql)
        envelope = mock_publish.call_args[0][1]
        assert len(envelope.data["sql_preview"]) == 200

    @patch("core.event_publisher.publish_and_fanout")
    def test_includes_duration_and_row_count(self, mock_publish):
        from core.event_publishers import publish_query_event

        publish_query_event(
            event_type="query.executed",
            sql="SELECT 1",
            duration_ms=99.999,
            row_count=5,
        )
        envelope = mock_publish.call_args[0][1]
        assert envelope.data["duration_ms"] == 100.0
        assert envelope.data["row_count"] == 5

    @patch("core.event_publisher.publish_and_fanout")
    def test_includes_error(self, mock_publish):
        from core.event_publishers import publish_query_event

        publish_query_event(
            event_type="query.failed",
            sql="BAD SQL",
            error="syntax error",
        )
        envelope = mock_publish.call_args[0][1]
        assert envelope.data["error"] == "syntax error"


# ===========================================================================
# publish_ingestion_event
# ===========================================================================


class TestPublishIngestionEvent:
    @patch("core.event_publisher.publish_and_fanout")
    def test_correct_stream(self, mock_publish):
        from core.event_publishers import publish_ingestion_event

        publish_ingestion_event(
            event_type="ingestion.completed",
            table_identifier="baseball.mlb.batting",
        )
        assert mock_publish.call_args[0][0] == "events:ingestion"

    @patch("core.event_publisher.publish_and_fanout")
    def test_parses_table_identifier(self, mock_publish):
        from core.event_publishers import publish_ingestion_event

        publish_ingestion_event(
            event_type="ingestion.completed",
            table_identifier="baseball.mlb.batting",
        )
        envelope = mock_publish.call_args[0][1]
        assert envelope.subject.catalog == "baseball"
        assert envelope.subject.namespace == "mlb"


# ===========================================================================
# publish_config_event
# ===========================================================================


class TestPublishConfigEvent:
    @patch("core.event_publisher.publish_and_fanout")
    def test_correct_stream(self, mock_publish):
        from core.event_publishers import publish_config_event

        publish_config_event(event_type="config.updated", config_key="my_key")
        assert mock_publish.call_args[0][0] == "events:config"

    @patch("core.event_publisher.publish_and_fanout")
    def test_truncates_values_to_200(self, mock_publish):
        from core.event_publishers import publish_config_event

        publish_config_event(
            event_type="config.updated",
            config_key="my_key",
            old_value="x" * 300,
            new_value="y" * 300,
        )
        envelope = mock_publish.call_args[0][1]
        assert len(envelope.data["old_value"]) == 200
        assert len(envelope.data["new_value"]) == 200


# ===========================================================================
# publish_auth_event
# ===========================================================================


class TestPublishAuthEvent:
    @patch("core.event_publisher.publish_and_fanout")
    def test_correct_stream(self, mock_publish):
        from core.event_publishers import publish_auth_event

        publish_auth_event(event_type="login.success")
        assert mock_publish.call_args[0][0] == "events:auth"

    @patch("core.event_publisher.publish_and_fanout")
    def test_includes_target_fields(self, mock_publish):
        from core.event_publishers import publish_auth_event

        publish_auth_event(
            event_type="user.updated",
            target_user_id="target-123",
            target_email="target@test.com",
        )
        envelope = mock_publish.call_args[0][1]
        assert envelope.data["target_user_id"] == "target-123"
        assert envelope.data["target_email"] == "target@test.com"


# ===========================================================================
# _safe_publish
# ===========================================================================


class TestSafePublish:
    @patch("core.event_publisher.publish_and_fanout", side_effect=RuntimeError("boom"))
    def test_swallows_exceptions(self, mock_publish):
        from core.event_publishers import _safe_publish

        # Should not raise
        _safe_publish("events:catalog", MagicMock())

    @patch("core.event_publisher.publish_and_fanout", side_effect=RuntimeError("boom"))
    def test_logs_warning(self, mock_publish, caplog):
        import logging
        from core.event_publishers import _safe_publish

        with caplog.at_level(logging.WARNING):
            _safe_publish("events:catalog", MagicMock())
        assert "Event publish error" in caplog.text


# ===========================================================================
# publish_scheduler_event
# ===========================================================================


class TestPublishSchedulerEvent:
    @patch("core.event_publisher.publish_and_fanout")
    def test_publishes_to_scheduler_stream(self, mock_publish):
        from core.event_publishers import publish_scheduler_event

        publish_scheduler_event(
            "job.completed",
            job_id="job-1",
            job_name="nightly-etl",
            execution_id="exec-1",
            duration_ms=1234.567,
        )
        assert mock_publish.call_args[0][0] == "events:scheduler"
        envelope = mock_publish.call_args[0][1]
        assert envelope.event_type == "job.completed"
        assert envelope.subject.type == "job"
        assert envelope.subject.identifier == "nightly-etl"
        assert envelope.metadata.module == "scheduler"
        assert envelope.data["job_id"] == "job-1"
        assert envelope.data["execution_id"] == "exec-1"
        assert envelope.data["duration_ms"] == 1234.57

    @patch("core.event_publisher.publish_and_fanout")
    def test_error_truncated(self, mock_publish):
        from core.event_publishers import publish_scheduler_event

        publish_scheduler_event(
            "job.failed", job_id="j", job_name="n", error="x" * 1000,
        )
        envelope = mock_publish.call_args[0][1]
        assert len(envelope.data["error"]) == 500


# ===========================================================================
# publish_workload_event
# ===========================================================================


class TestPublishWorkloadEvent:
    @patch("core.event_publisher.publish_and_fanout")
    def test_publishes_to_workloads_stream(self, mock_publish):
        from core.event_publishers import publish_workload_event

        publish_workload_event(
            "workload.dispatched",
            workload_id="wl-1",
            job_type="query",
            reactor_id="r-1",
            reactor_name="reactor-east",
        )
        assert mock_publish.call_args[0][0] == "events:workloads"
        envelope = mock_publish.call_args[0][1]
        assert envelope.event_type == "workload.dispatched"
        assert envelope.subject.type == "workload"
        assert envelope.subject.identifier == "wl-1"
        assert envelope.metadata.module == "scheduler"
        assert envelope.data["reactor_name"] == "reactor-east"

    @patch("core.event_publisher.publish_and_fanout")
    def test_optional_fields_omitted(self, mock_publish):
        from core.event_publishers import publish_workload_event

        publish_workload_event("workload.dispatch_failed", workload_id="wl-2")
        envelope = mock_publish.call_args[0][1]
        assert envelope.data == {"workload_id": "wl-2"}


# ===========================================================================
# publish_system_event
# ===========================================================================


class TestPublishSystemEvent:
    @patch("core.event_publisher.publish_and_fanout")
    def test_publishes_to_system_stream_as_system_actor(self, mock_publish):
        from core.event_publishers import publish_system_event

        publish_system_event("system.started", component="api")
        assert mock_publish.call_args[0][0] == "events:system"
        envelope = mock_publish.call_args[0][1]
        assert envelope.event_type == "system.started"
        assert envelope.actor.type == ActorType.SYSTEM
        assert envelope.subject.type == "system"
        assert envelope.subject.identifier == "api"
        assert envelope.metadata.module == "configurations"


# ===========================================================================
# Producer call sites (scheduler / dispatcher / reactors)
# ===========================================================================


class TestSchedulerCallSites:
    def _run_job(self, mock_publish, result=None, raises=None, timeout=False):
        from types import SimpleNamespace
        from uuid import uuid4

        from core.scheduler.tasks import _execute_locally

        job = SimpleNamespace(id=uuid4(), name="nightly-etl", timeout_seconds=1 if timeout else 3600)
        execution = SimpleNamespace(id=uuid4())
        repo = MagicMock()
        repo.start_execution.return_value = execution
        repo.complete_execution.return_value = execution

        if raises is not None:
            with patch("core.scheduler.tasks.execute_job_by_type", side_effect=raises):
                return _execute_locally(job, execution, repo)
        if timeout:
            import time as _time
            with patch("core.scheduler.tasks.execute_job_by_type", side_effect=lambda j: _time.sleep(5)):
                return _execute_locally(job, execution, repo)
        with patch("core.scheduler.tasks.execute_job_by_type", return_value=result):
            return _execute_locally(job, execution, repo)

    @patch("core.scheduler.tasks.publish_scheduler_event")
    def test_success_emits_started_and_completed(self, mock_publish):
        from types import SimpleNamespace

        result = SimpleNamespace(success=True, output="ok", error=None, duration_ms=12.5)
        self._run_job(mock_publish, result=result)

        emitted = [c[0][0] for c in mock_publish.call_args_list]
        assert emitted == ["job.started", "job.completed"]

    @patch("core.scheduler.tasks.publish_scheduler_event")
    def test_failure_emits_failed(self, mock_publish):
        from types import SimpleNamespace

        result = SimpleNamespace(success=False, output=None, error="boom", duration_ms=3.0)
        self._run_job(mock_publish, result=result)

        emitted = [c[0][0] for c in mock_publish.call_args_list]
        assert emitted == ["job.started", "job.failed"]

    @patch("core.scheduler.tasks.publish_scheduler_event")
    def test_exception_emits_failed(self, mock_publish):
        self._run_job(mock_publish, raises=RuntimeError("explode"))

        emitted = [c[0][0] for c in mock_publish.call_args_list]
        assert emitted == ["job.started", "job.failed"]

    @patch("core.scheduler.tasks.publish_scheduler_event")
    def test_timeout_emits_timed_out(self, mock_publish):
        self._run_job(mock_publish, timeout=True)

        emitted = [c[0][0] for c in mock_publish.call_args_list]
        assert emitted == ["job.started", "job.timed_out"]


class TestDispatcherCallSites:
    def _make_workload(self):
        from types import SimpleNamespace

        return SimpleNamespace(workload_id="wl-1", job_type="query", execution_id=None)

    @patch("core.dispatcher.publish_workload_event")
    def test_no_reactor_emits_dispatch_failed(self, mock_publish):
        import asyncio

        from core.dispatcher import NoReactorAvailableError, WorkloadDispatcher

        dispatcher = WorkloadDispatcher(repository=MagicMock())
        with patch.object(dispatcher, "select_reactor", return_value=None):
            with pytest.raises(NoReactorAvailableError):
                # asyncio.run, not get_event_loop().run_until_complete: since
                # 3.12 get_event_loop() raises when no loop is current instead
                # of making one, so this passed alone and failed in a suite
                # depending on whether an earlier test left a loop behind.
                asyncio.run(dispatcher.dispatch(self._make_workload()))

        assert mock_publish.call_args[0][0] == "workload.dispatch_failed"
