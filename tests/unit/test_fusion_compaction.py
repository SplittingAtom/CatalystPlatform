"""Unit tests for Fusion Tables compaction logic."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pyarrow as pa
import pytest

from core.fusion_compaction import _check_thresholds, compact_fusion_table
from models.fusion import CompactionStatus, CompactionStrategy, FusionTable


def _make_fusion_table(**overrides):
    """Create a FusionTable for testing."""
    now = datetime.now(timezone.utc)
    defaults = {
        "id": uuid4(),
        "catalog_name": "baseball",
        "namespace": "mlb",
        "table_name": "batting",
        "hot_tier_path": "/tmp/test_hot",
        "hot_row_count": 0,
        "hot_size_bytes": 0,
        "hot_oldest_timestamp": None,
        "compaction_strategy": CompactionStrategy.BOTH,
        "row_threshold": 50000,
        "time_threshold_hours": 6,
        "target_file_size_mb": 128,
        "last_compaction_at": None,
        "created_by": None,
        "created_at": now,
        "updated_at": now,
    }
    defaults.update(overrides)
    return FusionTable(**defaults)


class TestCheckThresholds:
    """Test compaction threshold checking."""

    def test_both_strategy_row_met(self):
        table = _make_fusion_table(
            compaction_strategy=CompactionStrategy.BOTH,
            hot_row_count=60000,
            row_threshold=50000,
        )
        assert _check_thresholds(table) is True

    def test_both_strategy_time_met(self):
        old_ts = datetime.now(timezone.utc) - timedelta(hours=7)
        table = _make_fusion_table(
            compaction_strategy=CompactionStrategy.BOTH,
            hot_row_count=100,
            row_threshold=50000,
            time_threshold_hours=6,
            hot_oldest_timestamp=old_ts,
        )
        assert _check_thresholds(table) is True

    def test_both_strategy_neither_met(self):
        recent_ts = datetime.now(timezone.utc) - timedelta(hours=1)
        table = _make_fusion_table(
            compaction_strategy=CompactionStrategy.BOTH,
            hot_row_count=100,
            row_threshold=50000,
            time_threshold_hours=6,
            hot_oldest_timestamp=recent_ts,
        )
        assert _check_thresholds(table) is False

    def test_row_count_strategy_met(self):
        table = _make_fusion_table(
            compaction_strategy=CompactionStrategy.ROW_COUNT,
            hot_row_count=50000,
            row_threshold=50000,
        )
        assert _check_thresholds(table) is True

    def test_row_count_strategy_not_met(self):
        table = _make_fusion_table(
            compaction_strategy=CompactionStrategy.ROW_COUNT,
            hot_row_count=49999,
            row_threshold=50000,
        )
        assert _check_thresholds(table) is False

    def test_time_based_strategy_met(self):
        old_ts = datetime.now(timezone.utc) - timedelta(hours=7)
        table = _make_fusion_table(
            compaction_strategy=CompactionStrategy.TIME_BASED,
            time_threshold_hours=6,
            hot_oldest_timestamp=old_ts,
        )
        assert _check_thresholds(table) is True

    def test_time_based_strategy_not_met(self):
        recent_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        table = _make_fusion_table(
            compaction_strategy=CompactionStrategy.TIME_BASED,
            time_threshold_hours=6,
            hot_oldest_timestamp=recent_ts,
        )
        assert _check_thresholds(table) is False

    def test_time_based_no_timestamp(self):
        table = _make_fusion_table(
            compaction_strategy=CompactionStrategy.TIME_BASED,
            time_threshold_hours=6,
            hot_oldest_timestamp=None,
        )
        assert _check_thresholds(table) is False

    def test_both_strategy_no_timestamp_row_met(self):
        table = _make_fusion_table(
            compaction_strategy=CompactionStrategy.BOTH,
            hot_row_count=60000,
            row_threshold=50000,
            hot_oldest_timestamp=None,
        )
        assert _check_thresholds(table) is True


class TestCompactFusionTable:
    """Test the compact_fusion_table function."""

    def test_force_compaction_empty(self):
        """Force compaction with no data returns completed with 0 rows."""
        table = _make_fusion_table()
        mock_catalog = MagicMock()
        mock_repo = MagicMock()
        mock_repo.record_compaction_start.return_value = uuid4()

        with patch("core.fusion_compaction.FusionHotTier") as MockHotTier:
            mock_ht = MockHotTier.return_value
            mock_ht.read_all_as_arrow.return_value = pa.table({"x": pa.array([], type=pa.int64())})

            result = compact_fusion_table(table, mock_catalog, mock_repo, force=True)

        assert result.status == CompactionStatus.COMPLETED
        assert result.rows_compacted == 0
        mock_repo.record_compaction_start.assert_called_once()
        mock_repo.record_compaction_end.assert_called_once()

    def test_force_compaction_with_data(self):
        """Force compaction with data appends to Iceberg and clears hot tier."""
        table = _make_fusion_table(hot_row_count=100)
        mock_catalog = MagicMock()
        mock_iceberg_table = MagicMock()
        mock_catalog.get_table.return_value = mock_iceberg_table
        mock_repo = MagicMock()
        mock_repo.record_compaction_start.return_value = uuid4()

        arrow_data = pa.table({"x": [1, 2, 3], "y": ["a", "b", "c"]})

        with patch("core.fusion_compaction.FusionHotTier") as MockHotTier:
            mock_ht = MockHotTier.return_value
            mock_ht.read_all_as_arrow.return_value = arrow_data

            result = compact_fusion_table(table, mock_catalog, mock_repo, force=True)

        assert result.status == CompactionStatus.COMPLETED
        assert result.rows_compacted == 3
        assert result.duration_ms >= 0
        mock_iceberg_table.append.assert_called_once_with(arrow_data)
        mock_ht.delete_all_rows.assert_called_once()
        mock_repo.reset_hot_metrics.assert_called_once_with(table.id)

    def test_skip_when_thresholds_not_met(self):
        """Without force, skip compaction when thresholds aren't met."""
        table = _make_fusion_table(
            hot_row_count=10,
            row_threshold=50000,
        )
        mock_catalog = MagicMock()
        mock_repo = MagicMock()

        result = compact_fusion_table(table, mock_catalog, mock_repo, force=False)

        assert result.status == CompactionStatus.COMPLETED
        assert result.rows_compacted == 0
        mock_repo.record_compaction_start.assert_not_called()

    def test_compaction_failure_preserves_hot_tier(self):
        """On Iceberg append failure, hot tier data is preserved."""
        table = _make_fusion_table(hot_row_count=100)
        mock_catalog = MagicMock()
        mock_catalog.get_table.side_effect = Exception("Catalog unavailable")
        mock_repo = MagicMock()
        mock_repo.record_compaction_start.return_value = uuid4()

        arrow_data = pa.table({"x": [1, 2, 3]})

        with patch("core.fusion_compaction.FusionHotTier") as MockHotTier:
            mock_ht = MockHotTier.return_value
            mock_ht.read_all_as_arrow.return_value = arrow_data

            result = compact_fusion_table(table, mock_catalog, mock_repo, force=True)

        assert result.status == CompactionStatus.FAILED
        assert result.rows_compacted == 0
        mock_ht.delete_all_rows.assert_not_called()
        mock_repo.reset_hot_metrics.assert_not_called()

        # Verify failure was recorded
        end_call = mock_repo.record_compaction_end.call_args
        assert end_call.kwargs["status"] == CompactionStatus.FAILED
        assert "Catalog unavailable" in end_call.kwargs["error_message"]

    def test_compaction_records_history(self):
        """Compaction records start and end in history."""
        table = _make_fusion_table()
        compaction_id = uuid4()
        mock_catalog = MagicMock()
        mock_iceberg_table = MagicMock()
        mock_catalog.get_table.return_value = mock_iceberg_table
        mock_repo = MagicMock()
        mock_repo.record_compaction_start.return_value = compaction_id

        arrow_data = pa.table({"x": [1]})

        with patch("core.fusion_compaction.FusionHotTier") as MockHotTier:
            mock_ht = MockHotTier.return_value
            mock_ht.read_all_as_arrow.return_value = arrow_data

            compact_fusion_table(table, mock_catalog, mock_repo, force=True)

        mock_repo.record_compaction_start.assert_called_once_with(table.id)
        end_call = mock_repo.record_compaction_end.call_args
        assert end_call.kwargs["status"] == CompactionStatus.COMPLETED
        assert end_call.kwargs["rows_compacted"] == 1

    def test_correct_table_identifier(self):
        """Compaction uses the correct catalog.namespace.table identifier."""
        table = _make_fusion_table(
            catalog_name="analytics",
            namespace="events",
            table_name="clicks",
        )
        mock_catalog = MagicMock()
        mock_iceberg_table = MagicMock()
        mock_catalog.get_table.return_value = mock_iceberg_table
        mock_repo = MagicMock()
        mock_repo.record_compaction_start.return_value = uuid4()

        arrow_data = pa.table({"x": [1]})

        with patch("core.fusion_compaction.FusionHotTier") as MockHotTier:
            mock_ht = MockHotTier.return_value
            mock_ht.read_all_as_arrow.return_value = arrow_data

            compact_fusion_table(table, mock_catalog, mock_repo, force=True)

        mock_catalog.get_table.assert_called_once_with("analytics.events.clicks")
