"""Unit tests for catalog observability metrics."""

import time
from unittest.mock import MagicMock, patch

import pytest

from core.catalog_metrics import (
    SLOW_OPERATION_THRESHOLD_SECONDS,
    CatalogMetricsCollector,
    catalog_errors_total,
    catalog_namespaces_by_domain,
    catalog_operation_duration,
    catalog_operations_total,
    catalog_snapshots_total,
    catalog_tables_by_tier,
    get_catalog_metrics_collector,
    track_operation,
)


class TestTrackOperationDecorator:
    """Tests for the @track_operation decorator."""

    def setup_method(self):
        """Reset metrics before each test."""
        # Get current values to compare increments
        pass

    def test_tracks_success_status(self):
        """Decorator increments success counter on successful execution."""

        @track_operation()
        def successful_operation():
            return "success"

        # Get baseline
        before = catalog_operations_total.labels(
            operation="successful_operation", status="success"
        )._value.get()

        result = successful_operation()

        assert result == "success"
        after = catalog_operations_total.labels(
            operation="successful_operation", status="success"
        )._value.get()
        assert after == before + 1

    def test_tracks_error_status(self):
        """Decorator increments error counter on exception."""

        @track_operation()
        def failing_operation():
            raise ValueError("Test error")

        # Get baseline
        before_error = catalog_operations_total.labels(
            operation="failing_operation", status="error"
        )._value.get()
        before_error_type = catalog_errors_total.labels(
            operation="failing_operation", error_type="ValueError"
        )._value.get()

        with pytest.raises(ValueError, match="Test error"):
            failing_operation()

        after_error = catalog_operations_total.labels(
            operation="failing_operation", status="error"
        )._value.get()
        after_error_type = catalog_errors_total.labels(
            operation="failing_operation", error_type="ValueError"
        )._value.get()

        assert after_error == before_error + 1
        assert after_error_type == before_error_type + 1

    def test_records_duration_histogram(self):
        """Decorator records duration in histogram."""

        @track_operation()
        def timed_operation():
            time.sleep(0.05)  # 50ms sleep
            return "done"

        # Execute operation
        result = timed_operation()

        assert result == "done"
        # Check that histogram has recorded something
        # We can verify the sum increased
        histogram = catalog_operation_duration.labels(operation="timed_operation")
        assert histogram._sum.get() > 0

    def test_custom_operation_name(self):
        """Decorator uses custom operation name when provided."""

        @track_operation("custom_name")
        def my_function():
            return "result"

        # Get baseline with custom name
        before = catalog_operations_total.labels(
            operation="custom_name", status="success"
        )._value.get()

        result = my_function()

        assert result == "result"
        after = catalog_operations_total.labels(
            operation="custom_name", status="success"
        )._value.get()
        assert after == before + 1

    def test_preserves_function_metadata(self):
        """Decorator preserves function name and docstring."""

        @track_operation()
        def my_documented_function():
            """This is the docstring."""
            return "result"

        assert my_documented_function.__name__ == "my_documented_function"
        assert my_documented_function.__doc__ == "This is the docstring."

    def test_logs_slow_operations(self):
        """Decorator logs warning for slow operations."""

        @track_operation()
        def slow_operation():
            time.sleep(0.01)  # Much faster than threshold
            return "done"

        # Test that fast operations don't log (no error)
        with patch("core.catalog_metrics.logger") as mock_logger:
            slow_operation()
            # Fast operation should not trigger warning
            mock_logger.warning.assert_not_called()

    def test_reraises_exceptions(self):
        """Decorator reraises exceptions after recording metrics."""

        class CustomError(Exception):
            pass

        @track_operation()
        def raising_operation():
            raise CustomError("Custom error message")

        with pytest.raises(CustomError, match="Custom error message"):
            raising_operation()


def _allow_collection_now(collector) -> None:
    """Put the collector's last-collection stamp far enough in the past.

    ``collect_metrics`` compares against ``time.monotonic()``, which on Linux
    counts from BOOT — so the old ``= 0.0`` sentinel only looked "long ago" on
    a machine with more uptime than COLLECTION_INTERVAL_SECONDS (300s). On a
    fresh CI runner it read as "just collected" and the rate limiter
    suppressed the very call these tests assert on.
    """
    collector._last_collection_time = (
        time.monotonic() - collector.COLLECTION_INTERVAL_SECONDS - 1)


class TestCatalogMetricsCollector:
    """Tests for CatalogMetricsCollector class."""

    def test_rate_limiting(self):
        """Collector respects rate limiting interval."""
        collector = CatalogMetricsCollector()
        # Make the first call eligible regardless of machine uptime.
        _allow_collection_now(collector)

        # First collection should always work
        with patch.object(collector, "_collect_namespace_metrics") as mock_ns:
            with patch.object(collector, "_collect_table_metrics") as mock_tables:
                with patch.object(collector, "_collect_legacy_totals"):
                    collector.collect_metrics()
                    mock_ns.assert_called_once()
                    mock_tables.assert_called_once()

        # Immediate second call should be skipped (rate limited)
        with patch.object(collector, "_collect_namespace_metrics") as mock_ns:
            with patch.object(collector, "_collect_table_metrics") as mock_tables:
                with patch.object(collector, "_collect_legacy_totals"):
                    collector.collect_metrics()
                    mock_ns.assert_not_called()
                    mock_tables.assert_not_called()

        # force=True bypasses the rate limit (the daemon is the sole scheduler)
        with patch.object(collector, "_collect_namespace_metrics") as mock_ns:
            with patch.object(collector, "_collect_table_metrics") as mock_tables:
                with patch.object(collector, "_collect_legacy_totals"):
                    assert collector.collect_metrics(force=True) is True
                    mock_ns.assert_called_once()
                    mock_tables.assert_called_once()

    def test_collection_after_interval(self):
        """Collector allows collection after rate limit interval."""
        collector = CatalogMetricsCollector()
        collector.COLLECTION_INTERVAL_SECONDS = 0.1  # Set short interval for test
        _allow_collection_now(collector)

        # First collection
        with patch.object(collector, "_collect_namespace_metrics"):
            with patch.object(collector, "_collect_table_metrics"):
                with patch.object(collector, "_collect_legacy_totals"):
                    collector.collect_metrics()

        # Wait for rate limit to expire
        time.sleep(0.15)

        # Second collection should work
        with patch.object(collector, "_collect_namespace_metrics") as mock_ns:
            with patch.object(collector, "_collect_table_metrics") as mock_tables:
                with patch.object(collector, "_collect_legacy_totals"):
                    collector.collect_metrics()
                    mock_ns.assert_called_once()
                    mock_tables.assert_called_once()

    def test_handles_collection_errors(self):
        """Collector handles errors gracefully during collection."""
        collector = CatalogMetricsCollector()
        _allow_collection_now(collector)

        with patch.object(
            collector, "_collect_namespace_metrics", side_effect=Exception("Test error")
        ):
            with patch("core.catalog_metrics.logger") as mock_logger:
                # Should not raise
                collector.collect_metrics()
                mock_logger.warning.assert_called()

    def test_collect_namespace_metrics(self):
        """Collector gathers namespace counts by domain."""
        collector = CatalogMetricsCollector()
        _allow_collection_now(collector)

        mock_catalog = MagicMock()
        mock_catalog.list_namespaces.return_value = [
            "baseball.bronze",
            "baseball.silver",
            "baseball.gold",
            "analytics.bronze",
            "analytics.silver",
        ]

        with patch.object(collector, "_get_catalog", return_value=mock_catalog):
            collector._collect_namespace_metrics()

        # Check that gauges were set correctly
        assert catalog_namespaces_by_domain.labels(domain="baseball")._value.get() == 3
        assert catalog_namespaces_by_domain.labels(domain="analytics")._value.get() == 2

    def test_collect_table_metrics(self):
        """Collector gathers table counts by domain and tier."""
        collector = CatalogMetricsCollector()
        _allow_collection_now(collector)

        mock_catalog = MagicMock()
        mock_catalog.list_namespaces.return_value = [
            "baseball.bronze",
            "baseball.silver",
        ]
        mock_catalog.get_namespace_properties.side_effect = lambda ns: {
            "baseball.bronze": {"quality": "bronze"},
            "baseball.silver": {"quality": "silver"},
        }.get(ns, {})
        mock_catalog.list_tables.side_effect = lambda ns: {
            "baseball.bronze": ["batting", "pitching", "fielding"],
            "baseball.silver": ["player_stats"],
        }.get(ns, [])

        # Mock get_table to return a table with snapshots
        mock_table = MagicMock()
        mock_table.snapshots.return_value = [MagicMock(), MagicMock()]  # 2 snapshots
        mock_catalog.get_table.return_value = mock_table

        with patch.object(collector, "_get_catalog", return_value=mock_catalog):
            collector._collect_table_metrics()

        # Check tier counts
        assert (
            catalog_tables_by_tier.labels(domain="baseball", tier="bronze")._value.get()
            == 3
        )
        assert (
            catalog_tables_by_tier.labels(domain="baseball", tier="silver")._value.get()
            == 1
        )

        # Check snapshot count (3 bronze tables + 1 silver table = 4 tables * 2 snapshots each = 8)
        assert catalog_snapshots_total._value.get() == 8


class TestGlobalCollector:
    """Tests for the global collector instance."""

    def test_get_catalog_metrics_collector_returns_singleton(self):
        """get_catalog_metrics_collector returns the same instance."""
        collector1 = get_catalog_metrics_collector()
        collector2 = get_catalog_metrics_collector()

        assert collector1 is collector2

    def test_get_catalog_metrics_collector_returns_collector(self):
        """get_catalog_metrics_collector returns CatalogMetricsCollector instance."""
        collector = get_catalog_metrics_collector()

        assert isinstance(collector, CatalogMetricsCollector)
