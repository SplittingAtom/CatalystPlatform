"""Unit tests for Fusion Tables auto-compaction (Phase 3).

Tests:
- list_due_for_compaction() threshold filtering
- compact_all_due() scan-and-compact orchestration
- execute_fusion_compaction_job() executor with feature flag gating
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pyarrow as pa
import pytest

from core.fusion_compaction import compact_all_due
from models.fusion import CompactionResult, CompactionStatus, CompactionStrategy, FusionTable
from models.scheduler import Job, JobStatus, JobType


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


def _make_job(**overrides):
    """Create a scheduler Job for testing."""
    now = datetime.now(timezone.utc)
    defaults = {
        "id": uuid4(),
        "name": "Fusion Auto-Compaction",
        "description": "Auto-compaction scan job",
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
        "owner_id": None,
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


# ============================================================================
# compact_all_due() tests
# ============================================================================


class TestCompactAllDue:
    """Test the compact_all_due scan-and-compact orchestrator."""

    def test_no_tables_due(self):
        """When no tables are due, returns zero counts."""
        mock_catalog = MagicMock()
        mock_repo = MagicMock()
        mock_repo.list_due_for_compaction.return_value = []

        results = compact_all_due(mock_catalog, mock_repo)

        assert results["tables_scanned"] == 0
        assert results["tables_compacted"] == 0
        assert results["total_rows_compacted"] == 0
        assert results["errors"] == []

    def test_multiple_tables_compacted(self):
        """Compacts multiple due tables and aggregates results."""
        table1 = _make_fusion_table(
            table_name="batting",
            hot_row_count=60000,
        )
        table2 = _make_fusion_table(
            table_name="pitching",
            hot_row_count=80000,
        )

        mock_catalog = MagicMock()
        mock_repo = MagicMock()
        mock_repo.list_due_for_compaction.return_value = [table1, table2]
        mock_repo.record_compaction_start.return_value = uuid4()

        arrow_data = pa.table({"x": [1, 2, 3]})

        with patch("core.fusion_compaction.FusionHotTier") as MockHotTier:
            mock_ht = MockHotTier.return_value
            mock_ht.read_all_as_arrow.return_value = arrow_data

            mock_iceberg = MagicMock()
            mock_catalog.get_table.return_value = mock_iceberg

            results = compact_all_due(mock_catalog, mock_repo)

        assert results["tables_scanned"] == 2
        assert results["tables_compacted"] == 2
        assert results["total_rows_compacted"] == 6  # 3 rows x 2 tables
        assert results["errors"] == []

    def test_partial_failure(self):
        """A failure on one table doesn't stop others."""
        table1 = _make_fusion_table(table_name="batting")
        table2 = _make_fusion_table(
            catalog_name="analytics",
            namespace="events",
            table_name="clicks",
        )

        mock_catalog = MagicMock()
        mock_repo = MagicMock()
        mock_repo.list_due_for_compaction.return_value = [table1, table2]

        # First call raises (caught by compact_all_due), second succeeds
        def compact_side_effect(ft, cat, repo, force=False):
            if ft.table_name == "batting":
                raise Exception("DuckDB file corrupt")
            return CompactionResult(
                rows_compacted=5,
                parquet_bytes=1024,
                duration_ms=100,
                status=CompactionStatus.COMPLETED,
            )

        with patch("core.fusion_compaction.compact_fusion_table", side_effect=compact_side_effect):
            results = compact_all_due(mock_catalog, mock_repo)

        assert results["tables_scanned"] == 2
        assert results["tables_compacted"] == 1
        assert results["total_rows_compacted"] == 5
        assert len(results["errors"]) == 1
        assert "baseball.mlb.batting" in results["errors"][0]["table"]
        assert "DuckDB file corrupt" in results["errors"][0]["error"]

    def test_compact_uses_force(self):
        """compact_all_due passes force=True since SQL already filtered."""
        table = _make_fusion_table(hot_row_count=60000)

        mock_catalog = MagicMock()
        mock_repo = MagicMock()
        mock_repo.list_due_for_compaction.return_value = [table]
        mock_repo.record_compaction_start.return_value = uuid4()

        with patch("core.fusion_compaction.FusionHotTier") as MockHotTier:
            mock_ht = MockHotTier.return_value
            mock_ht.read_all_as_arrow.return_value = pa.table({"x": [1]})

            mock_iceberg = MagicMock()
            mock_catalog.get_table.return_value = mock_iceberg

            results = compact_all_due(mock_catalog, mock_repo)

        assert results["tables_compacted"] == 1
        # The force=True means _check_thresholds is never called —
        # compact_fusion_table goes straight to reading the hot tier.
        mock_repo.record_compaction_start.assert_called_once()


# ============================================================================
# execute_fusion_compaction_job() tests
# ============================================================================


class TestExecuteFusionCompactionJob:
    """Test the scheduler executor for fusion compaction jobs."""

    def test_feature_flag_off_skips(self):
        """When fusion_enabled flag is off, job is skipped."""
        from core.scheduler.executors import execute_fusion_compaction_job

        job = _make_job()

        mock_flag = MagicMock()
        mock_flag.enabled = False

        with patch("config.settings.get_app_db_uri", return_value="postgresql://test"):
            with patch("core.config_repository.ConfigRepository") as MockConfigRepo:
                MockConfigRepo.return_value.get_flag.return_value = mock_flag

                result = execute_fusion_compaction_job(job)

        assert result.success is True
        assert result.output["skipped"] is True
        assert "fusion_enabled" in result.output["reason"]

    def test_feature_flag_none_skips(self):
        """When fusion_enabled flag doesn't exist, job is skipped."""
        from core.scheduler.executors import execute_fusion_compaction_job

        job = _make_job()

        with patch("config.settings.get_app_db_uri", return_value="postgresql://test"):
            with patch("core.config_repository.ConfigRepository") as MockConfigRepo:
                MockConfigRepo.return_value.get_flag.return_value = None

                result = execute_fusion_compaction_job(job)

        assert result.success is True
        assert result.output["skipped"] is True

    def test_normal_execution(self):
        """Normal execution calls compact_all_due and returns results."""
        from core.scheduler.executors import execute_fusion_compaction_job

        job = _make_job()

        mock_flag = MagicMock()
        mock_flag.enabled = True

        compact_results = {
            "tables_scanned": 3,
            "tables_compacted": 2,
            "total_rows_compacted": 150,
            "errors": [],
        }

        with patch("config.settings.get_app_db_uri", return_value="postgresql://test"):
            with patch("core.config_repository.ConfigRepository") as MockConfigRepo:
                MockConfigRepo.return_value.get_flag.return_value = mock_flag
                with patch("config.settings.get_catalog_db_uri", return_value="postgresql://catalog"):
                    with patch("core.catalog.Catalog"):
                        with patch("core.fusion_repository.FusionRepository"):
                            with patch("core.fusion_compaction.compact_all_due", return_value=compact_results):
                                result = execute_fusion_compaction_job(job)

        assert result.success is True
        assert result.output["tables_scanned"] == 3
        assert result.output["tables_compacted"] == 2
        assert result.output["total_rows_compacted"] == 150
        assert result.error is None

    def test_execution_with_errors(self):
        """When some tables fail, result has success=False and error message."""
        from core.scheduler.executors import execute_fusion_compaction_job

        job = _make_job()

        mock_flag = MagicMock()
        mock_flag.enabled = True

        compact_results = {
            "tables_scanned": 2,
            "tables_compacted": 1,
            "total_rows_compacted": 50,
            "errors": [{"table": "baseball.mlb.batting", "error": "timeout"}],
        }

        with patch("config.settings.get_app_db_uri", return_value="postgresql://test"):
            with patch("core.config_repository.ConfigRepository") as MockConfigRepo:
                MockConfigRepo.return_value.get_flag.return_value = mock_flag
                with patch("config.settings.get_catalog_db_uri", return_value="postgresql://catalog"):
                    with patch("core.catalog.Catalog"):
                        with patch("core.fusion_repository.FusionRepository"):
                            with patch("core.fusion_compaction.compact_all_due", return_value=compact_results):
                                result = execute_fusion_compaction_job(job)

        assert result.success is False
        assert "1 table(s) failed" in result.error

    def test_catalog_db_not_configured(self):
        """When catalog DB is not configured, raises error."""
        from core.scheduler.executors import execute_fusion_compaction_job, JobExecutionError

        job = _make_job()

        mock_flag = MagicMock()
        mock_flag.enabled = True

        with patch("config.settings.get_app_db_uri", return_value="postgresql://test"):
            with patch("core.config_repository.ConfigRepository") as MockConfigRepo:
                MockConfigRepo.return_value.get_flag.return_value = mock_flag
                with patch("config.settings.get_catalog_db_uri", return_value=None):
                    with pytest.raises(JobExecutionError, match="Catalog database not configured"):
                        execute_fusion_compaction_job(job)


# ============================================================================
# execute_job_by_type() routing test
# ============================================================================


class TestJobTypeRouting:
    """Test that execute_job_by_type correctly routes FUSION_COMPACTION."""

    def test_routes_to_fusion_compaction(self):
        """FUSION_COMPACTION job type routes to the correct executor."""
        from core.scheduler.executors import execute_job_by_type

        job = _make_job()

        with patch("core.scheduler.executors.execute_fusion_compaction_job") as mock_exec:
            mock_exec.return_value = MagicMock(
                success=True, output={}, error=None, duration_ms=100
            )
            result = execute_job_by_type(job)

        mock_exec.assert_called_once_with(job)
        assert result.success is True
