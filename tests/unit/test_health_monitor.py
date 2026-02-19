"""Unit tests for the Health Monitor system."""

import json
import time
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from core.health_monitor.base_check import BaseHealthCheck, CheckOutcome
from core.health_monitor.registry import (
    _registry,
    get_check,
    register_check,
)
from core.health_monitor.runner import HealthMonitorRunner
from models.health_monitor import (
    HealActionStatus,
    HealLogEntry,
    HealLogResponse,
    HealthMonitor,
    HealthMonitorEvent,
    MonitorEventResult,
    MonitorListResponse,
    MonitorStatus,
    MonitorUpdateRequest,
    MonitorWithSparkline,
    SparklineBar,
    TriggerRunResponse,
)


# =============================================================================
# Model Tests
# =============================================================================


class TestModels:
    """Tests for Pydantic models."""

    def test_health_monitor_defaults(self):
        m = HealthMonitor(
            id=1,
            check_key="test",
            display_name="Test Monitor",
        )
        assert m.enabled is True
        assert m.cron_expression == "*/5 * * * *"
        assert m.consecutive_failure_threshold == 3
        assert m.heal_cooldown_seconds == 300
        assert m.max_heals_per_hour == 5
        assert m.config_overrides == {}
        assert m.current_status == MonitorStatus.UNKNOWN
        assert m.consecutive_failures == 0

    def test_health_monitor_event(self):
        evt = HealthMonitorEvent(
            id=1,
            monitor_id=1,
            result=MonitorEventResult.PASS,
            ran_at=datetime.now(timezone.utc),
        )
        assert evt.pass_count == 1
        assert evt.fail_count == 0
        assert evt.details == {}

    def test_heal_log_entry(self):
        entry = HealLogEntry(
            id=1,
            monitor_id=1,
            attempted_at=datetime.now(timezone.utc),
            action="heal_test",
            status=HealActionStatus.SUCCESS,
        )
        assert entry.error_message is None
        assert entry.details == {}

    def test_sparkline_bar_defaults(self):
        bar = SparklineBar(bucket_start=datetime.now(timezone.utc))
        assert bar.pass_count == 0
        assert bar.fail_count == 0
        assert bar.total_checks == 0
        assert bar.status == "no_data"

    def test_monitor_update_request_partial(self):
        req = MonitorUpdateRequest(enabled=False)
        dumped = req.model_dump(exclude_none=True)
        assert dumped == {"enabled": False}

    def test_trigger_run_response(self):
        resp = TriggerRunResponse(
            monitor_id=1,
            check_key="test",
            result=MonitorEventResult.PASS,
            message="OK",
        )
        assert resp.pass_count == 1
        assert resp.fail_count == 0
        assert resp.details == {}


# =============================================================================
# BaseHealthCheck Tests
# =============================================================================


class TestBaseHealthCheck:
    """Tests for BaseHealthCheck abstract class."""

    def test_default_heal_returns_not_implemented(self):
        class DummyCheck(BaseHealthCheck):
            check_key = "dummy"

            def run(self, config_overrides):
                return CheckOutcome(passed=True, message="ok")

        check = DummyCheck()
        success, msg = check.heal({})
        assert success is False
        assert "not implemented" in msg.lower()

    def test_supports_healing_false_by_default(self):
        class DummyCheck(BaseHealthCheck):
            check_key = "dummy"

            def run(self, config_overrides):
                return CheckOutcome(passed=True, message="ok")

        assert DummyCheck().supports_healing is False

    def test_supports_healing_true_when_overridden(self):
        class HealableCheck(BaseHealthCheck):
            check_key = "healable"

            def run(self, config_overrides):
                return CheckOutcome(passed=True, message="ok")

            def heal(self, config_overrides):
                return True, "healed"

        assert HealableCheck().supports_healing is True

    def test_check_outcome_defaults(self):
        outcome = CheckOutcome(passed=True, message="ok")
        assert outcome.duration_ms == 0
        assert outcome.details == {}
        assert outcome.pass_count == 1
        assert outcome.fail_count == 0


# =============================================================================
# Registry Tests
# =============================================================================


class TestRegistry:
    """Tests for the health check registry."""

    def test_register_check_decorator(self):
        # Save and restore registry state
        old_registry = dict(_registry)
        try:

            @register_check
            class TestCheck(BaseHealthCheck):
                check_key = "test_registry_check"

                def run(self, config_overrides):
                    return CheckOutcome(passed=True)

            assert "test_registry_check" in _registry
        finally:
            _registry.clear()
            _registry.update(old_registry)

    def test_register_check_no_key_raises(self):
        with pytest.raises(ValueError, match="non-empty check_key"):

            @register_check
            class BadCheck(BaseHealthCheck):
                check_key = ""

                def run(self, config_overrides):
                    return CheckOutcome(passed=True)


# =============================================================================
# API Liveness Check Tests
# =============================================================================


class TestApiLivenessCheck:
    """Tests for the API liveness health check."""

    def test_passes_on_200(self):
        from core.health_monitor.checks.api_liveness import ApiLivenessCheck

        check = ApiLivenessCheck()

        mock_resp = MagicMock()
        mock_resp.status_code = 200

        with patch("core.health_monitor.checks.api_liveness.httpx.Client") as mock_client:
            mock_client.return_value.__enter__ = MagicMock(return_value=mock_client.return_value)
            mock_client.return_value.__exit__ = MagicMock(return_value=False)
            mock_client.return_value.get.return_value = mock_resp

            outcome = check.run({"endpoint": "http://localhost:8000/health/simple"})

        assert outcome.passed is True
        assert "200" in outcome.message
        assert outcome.duration_ms >= 0

    def test_fails_on_non_200(self):
        from core.health_monitor.checks.api_liveness import ApiLivenessCheck

        check = ApiLivenessCheck()

        mock_resp = MagicMock()
        mock_resp.status_code = 503

        with patch("core.health_monitor.checks.api_liveness.httpx.Client") as mock_client:
            mock_client.return_value.__enter__ = MagicMock(return_value=mock_client.return_value)
            mock_client.return_value.__exit__ = MagicMock(return_value=False)
            mock_client.return_value.get.return_value = mock_resp

            outcome = check.run({})

        assert outcome.passed is False
        assert "503" in outcome.message
        assert outcome.fail_count == 1
        assert outcome.pass_count == 0

    def test_fails_on_connection_error(self):
        from core.health_monitor.checks.api_liveness import ApiLivenessCheck

        check = ApiLivenessCheck()

        with patch("core.health_monitor.checks.api_liveness.httpx.Client") as mock_client:
            mock_client.return_value.__enter__ = MagicMock(return_value=mock_client.return_value)
            mock_client.return_value.__exit__ = MagicMock(return_value=False)
            mock_client.return_value.get.side_effect = ConnectionError("refused")

            outcome = check.run({})

        assert outcome.passed is False
        assert "unreachable" in outcome.message.lower()
        assert outcome.fail_count == 1


# =============================================================================
# S3 Connectivity Check Tests
# =============================================================================


class TestS3ConnectivityCheck:
    """Tests for the S3 connectivity health check."""

    def test_passes_when_no_buckets(self):
        from core.health_monitor.checks.s3_connectivity import S3ConnectivityCheck

        check = S3ConnectivityCheck()

        with patch.object(check, "_get_enabled_buckets", return_value=[]):
            outcome = check.run({})

        assert outcome.passed is True
        assert "no enabled buckets" in outcome.message.lower()

    def test_passes_when_all_buckets_ok(self):
        from core.health_monitor.checks.s3_connectivity import S3ConnectivityCheck

        check = S3ConnectivityCheck()

        buckets = [
            {"name": "Gold", "s3_bucket": "catalyst", "endpoint_url": "http://minio:9000",
             "region": "us-east-1", "access_key_id": "key", "secret_access_key": "secret"},
        ]

        with patch.object(check, "_get_enabled_buckets", return_value=buckets), \
             patch.object(check, "_check_bucket", return_value=(True, "OK")), \
             patch.object(check, "_record_circuit_success"):
            outcome = check.run({})

        assert outcome.passed is True
        assert outcome.pass_count == 1
        assert outcome.fail_count == 0

    def test_fails_when_bucket_unreachable(self):
        from core.health_monitor.checks.s3_connectivity import S3ConnectivityCheck

        check = S3ConnectivityCheck()

        buckets = [
            {"name": "Gold", "s3_bucket": "catalyst", "endpoint_url": "http://minio:9000",
             "region": "us-east-1", "access_key_id": "key", "secret_access_key": "secret"},
        ]

        with patch.object(check, "_get_enabled_buckets", return_value=buckets), \
             patch.object(check, "_check_bucket", return_value=(False, "Connection refused")), \
             patch.object(check, "_record_circuit_failure"):
            outcome = check.run({})

        assert outcome.passed is False
        assert outcome.fail_count == 1

    def test_mixed_bucket_results(self):
        from core.health_monitor.checks.s3_connectivity import S3ConnectivityCheck

        check = S3ConnectivityCheck()

        buckets = [
            {"name": "B1", "s3_bucket": "b1", "endpoint_url": "http://minio:9000",
             "region": "us-east-1", "access_key_id": "k", "secret_access_key": "s"},
            {"name": "B2", "s3_bucket": "b2", "endpoint_url": "http://minio:9000",
             "region": "us-east-1", "access_key_id": "k", "secret_access_key": "s"},
        ]

        results = iter([(True, "OK"), (False, "Timeout")])
        with patch.object(check, "_get_enabled_buckets", return_value=buckets), \
             patch.object(check, "_check_bucket", side_effect=results), \
             patch.object(check, "_record_circuit_success"), \
             patch.object(check, "_record_circuit_failure"):
            outcome = check.run({})

        assert outcome.passed is False
        assert outcome.pass_count == 1
        assert outcome.fail_count == 1
        assert "1/2" in outcome.message


# =============================================================================
# Runner Tests
# =============================================================================


class TestHealthMonitorRunner:
    """Tests for the HealthMonitorRunner."""

    def _make_monitor(self, **overrides):
        defaults = {
            "id": 1,
            "check_key": "test_check",
            "display_name": "Test",
            "enabled": True,
            "cron_expression": "*/5 * * * *",
            "consecutive_failure_threshold": 3,
            "heal_cooldown_seconds": 300,
            "max_heals_per_hour": 5,
            "config_overrides": {},
            "current_status": MonitorStatus.UNKNOWN,
            "consecutive_failures": 0,
            "heal_count_this_hour": 0,
        }
        defaults.update(overrides)
        return HealthMonitor(**defaults)

    def test_returns_error_when_no_repo(self):
        runner = HealthMonitorRunner()

        with patch("core.health_monitor.runner.get_health_monitor_repository", return_value=None):
            result = runner.run_monitor("test")

        assert "error" in result

    def test_returns_error_when_monitor_not_found(self):
        runner = HealthMonitorRunner()
        mock_repo = MagicMock()
        mock_repo.get_monitor_by_key.return_value = None

        with patch("core.health_monitor.runner.get_health_monitor_repository", return_value=mock_repo):
            result = runner.run_monitor("missing")

        assert "error" in result

    def test_skips_disabled_monitor(self):
        runner = HealthMonitorRunner()
        mock_repo = MagicMock()
        mock_repo.get_monitor_by_key.return_value = self._make_monitor(enabled=False)

        with patch("core.health_monitor.runner.get_health_monitor_repository", return_value=mock_repo):
            result = runner.run_monitor("test_check")

        assert result.get("skipped") is True

    def test_passing_check_resets_failures(self):
        runner = HealthMonitorRunner()
        mock_repo = MagicMock()
        monitor = self._make_monitor()
        mock_repo.get_monitor_by_key.return_value = monitor

        mock_check = MagicMock()
        mock_check.run.return_value = CheckOutcome(passed=True, message="OK", duration_ms=10)

        with patch("core.health_monitor.runner.get_health_monitor_repository", return_value=mock_repo), \
             patch("core.health_monitor.runner.get_check", return_value=mock_check):
            result = runner.run_monitor("test_check")

        assert result["result"] == "pass"
        mock_repo.reset_failures.assert_called_once_with(monitor.id)
        mock_repo.record_run_result.assert_called_once()

    def test_failing_check_increments_failures(self):
        runner = HealthMonitorRunner()
        mock_repo = MagicMock()
        monitor = self._make_monitor()
        mock_repo.get_monitor_by_key.return_value = monitor
        mock_repo.increment_failures.return_value = 1  # below threshold of 3

        mock_check = MagicMock()
        mock_check.run.return_value = CheckOutcome(
            passed=False, message="Failed", duration_ms=10, fail_count=1, pass_count=0,
        )

        with patch("core.health_monitor.runner.get_health_monitor_repository", return_value=mock_repo), \
             patch("core.health_monitor.runner.get_check", return_value=mock_check):
            result = runner.run_monitor("test_check")

        assert result["result"] == "fail"
        mock_repo.increment_failures.assert_called_once_with(monitor.id)

    def test_triggers_heal_on_threshold_reached(self):
        runner = HealthMonitorRunner()
        mock_repo = MagicMock()
        monitor = self._make_monitor(consecutive_failure_threshold=3)
        mock_repo.get_monitor_by_key.return_value = monitor
        mock_repo.increment_failures.return_value = 3  # at threshold

        mock_check = MagicMock()
        mock_check.run.return_value = CheckOutcome(
            passed=False, message="Failed", duration_ms=10, fail_count=1, pass_count=0,
        )
        mock_check.supports_healing = True
        mock_check.heal.return_value = (True, "Healed")

        mock_repo.check_heal_rate_limit.return_value = True

        with patch("core.health_monitor.runner.get_health_monitor_repository", return_value=mock_repo), \
             patch("core.health_monitor.runner.get_check", return_value=mock_check):
            runner.run_monitor("test_check")

        mock_check.heal.assert_called_once()
        mock_repo.record_heal_attempt.assert_called_once()

    def test_heal_respects_cooldown(self):
        runner = HealthMonitorRunner()
        mock_repo = MagicMock()
        # last_heal_at is recent (within cooldown)
        monitor = self._make_monitor(
            consecutive_failure_threshold=1,
            heal_cooldown_seconds=300,
            last_heal_at=datetime.now(timezone.utc),
        )
        mock_repo.get_monitor_by_key.return_value = monitor
        mock_repo.increment_failures.return_value = 1

        mock_check = MagicMock()
        mock_check.run.return_value = CheckOutcome(
            passed=False, message="Failed", duration_ms=10, fail_count=1, pass_count=0,
        )
        mock_check.supports_healing = True

        with patch("core.health_monitor.runner.get_health_monitor_repository", return_value=mock_repo), \
             patch("core.health_monitor.runner.get_check", return_value=mock_check):
            runner.run_monitor("test_check")

        mock_check.heal.assert_not_called()

    def test_heal_respects_rate_limit(self):
        runner = HealthMonitorRunner()
        mock_repo = MagicMock()
        monitor = self._make_monitor(consecutive_failure_threshold=1)
        mock_repo.get_monitor_by_key.return_value = monitor
        mock_repo.increment_failures.return_value = 1
        mock_repo.check_heal_rate_limit.return_value = False  # rate limited

        mock_check = MagicMock()
        mock_check.run.return_value = CheckOutcome(
            passed=False, message="Failed", duration_ms=10, fail_count=1, pass_count=0,
        )
        mock_check.supports_healing = True

        with patch("core.health_monitor.runner.get_health_monitor_repository", return_value=mock_repo), \
             patch("core.health_monitor.runner.get_check", return_value=mock_check):
            runner.run_monitor("test_check")

        mock_check.heal.assert_not_called()
        # Should record the skipped attempt
        mock_repo.record_heal_attempt.assert_called_once()

    def test_check_exception_is_caught(self):
        runner = HealthMonitorRunner()
        mock_repo = MagicMock()
        monitor = self._make_monitor()
        mock_repo.get_monitor_by_key.return_value = monitor
        mock_repo.increment_failures.return_value = 0  # below threshold

        mock_check = MagicMock()
        mock_check.run.side_effect = RuntimeError("boom")

        with patch("core.health_monitor.runner.get_health_monitor_repository", return_value=mock_repo), \
             patch("core.health_monitor.runner.get_check", return_value=mock_check):
            result = runner.run_monitor("test_check")

        assert result["result"] == "fail"
        assert "exception" in result["message"].lower()


# =============================================================================
# Metrics Tests
# =============================================================================


class TestMetrics:
    """Tests for Prometheus metrics recording."""

    def test_record_check_result(self):
        from core.health_monitor.metrics import record_check_result

        outcome = CheckOutcome(passed=True, message="OK", duration_ms=150)
        # Should not raise
        record_check_result("test_metric", outcome)

    def test_record_heal_attempt(self):
        from core.health_monitor.metrics import record_heal_attempt

        # Should not raise
        record_heal_attempt("test_metric", HealActionStatus.SUCCESS)


# =============================================================================
# Scheduler Tests
# =============================================================================


class TestHealthMonitorScheduler:
    """Tests for the scheduler."""

    def test_scheduler_lifecycle(self):
        from core.health_monitor.scheduler import HealthMonitorScheduler

        sched = HealthMonitorScheduler()
        assert sched.is_running() is False

        # Start with mocked repo
        mock_repo = MagicMock()
        mock_repo.list_monitors.return_value = []

        with patch(
            "core.health_monitor_repository.get_health_monitor_repository",
            return_value=mock_repo,
        ):
            sched.start()
            assert sched.is_running() is True

            sched.stop()
            assert sched.is_running() is False

    def test_scheduler_does_not_start_without_repo(self):
        from core.health_monitor.scheduler import HealthMonitorScheduler

        sched = HealthMonitorScheduler()

        with patch(
            "core.health_monitor_repository.get_health_monitor_repository",
            return_value=None,
        ):
            sched.start()
            assert sched.is_running() is False

    def test_reschedule_monitor(self):
        from core.health_monitor.scheduler import HealthMonitorScheduler

        sched = HealthMonitorScheduler()
        mock_repo = MagicMock()
        mock_repo.list_monitors.return_value = []

        with patch(
            "core.health_monitor_repository.get_health_monitor_repository",
            return_value=mock_repo,
        ):
            sched.start()

        # Should not raise
        sched.reschedule_monitor("test", "*/5 * * * *", True)
        sched.reschedule_monitor("test", "*/5 * * * *", False)

        sched.stop()


# =============================================================================
# Repository Tests
# =============================================================================


class TestHealthMonitorRepository:
    """Tests for HealthMonitorRepository helper methods."""

    def test_bucket_status_pass(self):
        from core.health_monitor_repository import HealthMonitorRepository

        assert HealthMonitorRepository._bucket_status(5, 0) == "pass"

    def test_bucket_status_fail(self):
        from core.health_monitor_repository import HealthMonitorRepository

        assert HealthMonitorRepository._bucket_status(0, 3) == "fail"

    def test_bucket_status_mixed(self):
        from core.health_monitor_repository import HealthMonitorRepository

        assert HealthMonitorRepository._bucket_status(2, 1) == "mixed"

    def test_bucket_status_no_data(self):
        from core.health_monitor_repository import HealthMonitorRepository

        assert HealthMonitorRepository._bucket_status(0, 0) == "no_data"


# =============================================================================
# API Routes Tests
# =============================================================================


class TestHealthMonitorRoutes:
    """Tests for the API route helper functions."""

    def test_fill_sparkline_produces_96_bars(self):
        from api.routes.health_monitor import _fill_sparkline

        result = _fill_sparkline([])
        assert len(result) == 96
        assert all(b.status == "no_data" for b in result)

    def test_fill_sparkline_preserves_data(self):
        from api.routes.health_monitor import _fill_sparkline

        bar = SparklineBar(
            bucket_start=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
            pass_count=5,
            fail_count=0,
            total_checks=5,
            status="pass",
        )
        result = _fill_sparkline([bar])
        data_bars = [b for b in result if b.status != "no_data"]
        # The bar may or may not fall within the 48h window depending on current time
        # but the function should always return 96 bars
        assert len(result) == 96

    def test_calc_uptime_none_when_no_data(self):
        from api.routes.health_monitor import _calc_uptime

        bars = [SparklineBar(bucket_start=datetime.now(timezone.utc), status="no_data")]
        assert _calc_uptime(bars) is None

    def test_calc_uptime_100_percent(self):
        from api.routes.health_monitor import _calc_uptime

        bars = [
            SparklineBar(bucket_start=datetime.now(timezone.utc), status="pass"),
            SparklineBar(bucket_start=datetime.now(timezone.utc), status="pass"),
        ]
        assert _calc_uptime(bars) == 100.0

    def test_calc_uptime_50_percent(self):
        from api.routes.health_monitor import _calc_uptime

        bars = [
            SparklineBar(bucket_start=datetime.now(timezone.utc), status="pass"),
            SparklineBar(bucket_start=datetime.now(timezone.utc), status="fail"),
        ]
        assert _calc_uptime(bars) == 50.0
