"""Per-path ingestion event publication tests (CAT-153).

Every ingest path must publish ingestion.completed / ingestion.failed —
write-stage events come from the write_dataframe() choke point (covered in
test_write_dataframe.py); these tests cover the pre-write failure call sites
and the paths that don't commit through the choke point (fusion hot tier).
"""

import asyncio
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import polars as pl
import pyarrow as pa
import pytest

from models.scheduler import ExecutionStatus, Job, JobStatus, JobType


def _make_job(config: dict) -> Job:
    now = datetime.now(timezone.utc)
    return Job(
        id=uuid4(),
        name="test-job",
        description=None,
        job_type=JobType.INGESTION,
        cron_expression="0 * * * *",
        timezone="UTC",
        config=config,
        status=JobStatus.ENABLED,
        max_runtime_seconds=3600,
        retry_count=0,
        retry_delay_seconds=60,
        timeout_seconds=3600,
        tags=[],
        owner_id=None,
        next_run_at=None,
        last_run_at=None,
        last_run_status=None,
        run_count=0,
        success_count=0,
        failure_count=0,
        created_at=now,
        updated_at=now,
    )


class TestScheduledIngestionEvents:
    @patch("core.event_publishers.publish_ingestion_event")
    @patch("core.scheduler.executors._ingest_from_api")
    def test_prewrite_failure_publishes_failed_event(self, mock_ingest, mock_pub):
        from core.scheduler.executors import execute_ingestion_job

        mock_ingest.side_effect = RuntimeError("connection refused")
        job = _make_job({
            "source_type": "api",
            "source_url": "https://example.com/data",
            "target_table": "cat.ns.t",
        })
        with pytest.raises(RuntimeError):
            execute_ingestion_job(job)

        mock_pub.assert_called_once()
        args, kwargs = mock_pub.call_args
        assert "failed" in args[0]
        assert args[1] == "cat.ns.t"
        assert kwargs["source_type"] == "scheduled"
        assert kwargs["job_id"] == str(job.id)
        assert "connection refused" in kwargs["error"]

    @patch("core.ingestion.publish_ingestion_event")
    @patch("core.scheduler.executors._ingest_from_api")
    def test_success_publishes_completed_with_job_id(self, mock_ingest, mock_pub):
        from core.scheduler.executors import execute_ingestion_job

        mock_ingest.return_value = pl.DataFrame({"id": [1, 2]})
        job = _make_job({
            "source_type": "api",
            "source_url": "https://example.com/data",
            "target_table": "cat.ns.t",
            "write_mode": "append",
        })
        with patch("core.catalog.Catalog") as mock_catalog_cls:
            mock_catalog_cls.return_value = MagicMock()
            result = execute_ingestion_job(job)

        assert result.success is True
        mock_pub.assert_called_once()
        args, kwargs = mock_pub.call_args
        assert "completed" in args[0]
        assert kwargs["source_type"] == "scheduled"
        assert kwargs["job_id"] == str(job.id)
        assert kwargs["rows"] == 2

    @patch("core.event_publishers.publish_ingestion_event")
    @patch("core.ingestion.publish_ingestion_event")
    @patch("core.scheduler.executors._ingest_from_api")
    def test_write_failure_not_double_published(
        self, mock_ingest, mock_choke_pub, mock_route_pub
    ):
        from core.scheduler.executors import execute_ingestion_job

        mock_ingest.return_value = pl.DataFrame({"id": [1]})
        job = _make_job({
            "source_type": "api",
            "source_url": "https://example.com/data",
            "target_table": "cat.ns.t",
            "write_mode": "append",
        })
        with patch("core.catalog.Catalog") as mock_catalog_cls:
            catalog = MagicMock()
            catalog.get_table.return_value.append.side_effect = RuntimeError("boom")
            mock_catalog_cls.return_value = catalog
            with pytest.raises(RuntimeError):
                execute_ingestion_job(job)

        # choke point published the failure; pre-write helper must not repeat it
        assert mock_choke_pub.call_count == 1
        mock_route_pub.assert_not_called()


class TestFusionCompactionEvents:
    @patch("core.event_publishers.publish_ingestion_event")
    def test_hot_tier_read_failure_publishes_failed_event(self, mock_pub):
        from core.fusion_compaction import compact_fusion_table
        from models.fusion import CompactionStrategy, FusionTable

        now = datetime.now(timezone.utc)
        fusion_table = FusionTable(
            id=uuid4(),
            catalog_name="cat",
            namespace="ns",
            table_name="t",
            hot_tier_path="/tmp/nonexistent-fusion-test",
            hot_row_count=0,
            hot_size_bytes=0,
            hot_oldest_timestamp=None,
            compaction_strategy=CompactionStrategy.BOTH,
            row_threshold=1,
            time_threshold_hours=1,
            target_file_size_mb=128,
            last_compaction_at=None,
            created_by=None,
            created_at=now,
            updated_at=now,
        )
        repository = MagicMock()
        repository.record_compaction_start.return_value = uuid4()
        catalog = MagicMock()

        with patch("core.fusion_compaction.FusionHotTier") as mock_ht:
            mock_ht.return_value.read_all_as_arrow.side_effect = RuntimeError(
                "wal corrupt"
            )
            result = compact_fusion_table(
                fusion_table, catalog, repository, force=True
            )

        mock_pub.assert_called_once()
        args, kwargs = mock_pub.call_args
        assert "failed" in args[0]
        assert args[1] == "cat.ns.t"
        assert kwargs["source_type"] == "fusion_compaction"
        assert "wal corrupt" in kwargs["error"]


class TestFusionIngestEvents:
    @patch("core.event_publishers.publish_ingestion_event")
    def test_success_event(self, mock_pub):
        from api.routes.fusion import _publish_fusion_ingest_event

        _publish_fusion_ingest_event("cat.ns.t", rows=5)
        args, kwargs = mock_pub.call_args
        assert "completed" in args[0]
        assert kwargs["rows"] == 5
        assert kwargs["source_type"] == "fusion"

    @patch("core.event_publishers.publish_ingestion_event")
    def test_failure_event(self, mock_pub):
        from api.routes.fusion import _publish_fusion_ingest_event

        _publish_fusion_ingest_event("cat.ns.t", error="bad rows")
        args, kwargs = mock_pub.call_args
        assert "failed" in args[0]
        assert kwargs["error"] == "bad rows"

    @patch(
        "core.event_publishers.publish_ingestion_event",
        side_effect=RuntimeError("hub down"),
    )
    def test_publish_is_fail_safe(self, mock_pub):
        from api.routes.fusion import _publish_fusion_ingest_event

        _publish_fusion_ingest_event("cat.ns.t", rows=1)  # must not raise


class TestRouteFailureHelper:
    @patch("core.event_publishers.publish_ingestion_event")
    def test_records_prewrite_failure(self, mock_pub):
        from api.routes.ingestion import _record_ingestion_failure

        _record_ingestion_failure(ValueError("parse error"), "cat.ns.t", "csv")
        args, kwargs = mock_pub.call_args
        assert "failed" in args[0]
        assert kwargs["source_type"] == "csv"
        assert "parse error" in kwargs["error"]

    @patch("core.event_publishers.publish_ingestion_event")
    def test_skips_already_published_exceptions(self, mock_pub):
        from api.routes.ingestion import _record_ingestion_failure

        exc = ValueError("write failed")
        exc._ingestion_event_published = True
        _record_ingestion_failure(exc, "cat.ns.t", "csv")
        mock_pub.assert_not_called()


class TestApiRouteEvents:
    @patch("core.event_publishers.publish_ingestion_event")
    def test_api_prewrite_failure_publishes_failed_event(self, mock_pub):
        from api.routes.ingestion import APIIngestRequest, ingest_from_api

        with patch(
            "api.routes.ingestion._ingest_from_api_impl",
            side_effect=RuntimeError("upstream 500"),
        ):
            with pytest.raises(RuntimeError, match="upstream 500"):
                asyncio.run(
                    ingest_from_api(
                        "cat.ns", "t",
                        APIIngestRequest(url="https://example.com/data"),
                    )
                )
        args, kwargs = mock_pub.call_args
        assert "failed" in args[0]
        assert args[1] == "cat.ns.t"
        assert kwargs["source_type"] == "api"
