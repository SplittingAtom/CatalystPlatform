"""Unit tests for Fusion Tables Pydantic models."""

import pytest
from datetime import datetime, timezone
from uuid import uuid4

from models.fusion import (
    CompactionHistoryItem,
    CompactionResult,
    CompactionStatus,
    CompactionStrategy,
    FusionTable,
    FusionTableCreate,
    FusionTableListResponse,
    FusionTableUpdate,
    IngestRequest,
    IngestResult,
)


class TestCompactionStrategy:
    """Test CompactionStrategy enum."""

    def test_values(self):
        assert CompactionStrategy.ROW_COUNT.value == "row_count"
        assert CompactionStrategy.TIME_BASED.value == "time_based"
        assert CompactionStrategy.BOTH.value == "both"

    def test_from_string(self):
        assert CompactionStrategy("row_count") == CompactionStrategy.ROW_COUNT
        assert CompactionStrategy("both") == CompactionStrategy.BOTH

    def test_invalid_strategy(self):
        with pytest.raises(ValueError):
            CompactionStrategy("auto")


class TestCompactionStatus:
    """Test CompactionStatus enum."""

    def test_values(self):
        assert CompactionStatus.RUNNING.value == "running"
        assert CompactionStatus.COMPLETED.value == "completed"
        assert CompactionStatus.FAILED.value == "failed"

    def test_from_string(self):
        assert CompactionStatus("running") == CompactionStatus.RUNNING

    def test_invalid_status(self):
        with pytest.raises(ValueError):
            CompactionStatus("pending")


class TestFusionTableCreate:
    """Test FusionTableCreate request model."""

    def test_minimal_required_fields(self):
        req = FusionTableCreate(
            catalog="baseball",
            namespace="mlb",
            table_name="batting",
        )
        assert req.catalog == "baseball"
        assert req.namespace == "mlb"
        assert req.table_name == "batting"
        assert req.compaction_strategy == CompactionStrategy.BOTH
        assert req.row_threshold == 50000
        assert req.time_threshold_hours == 6
        assert req.target_file_size_mb == 128

    def test_all_fields(self):
        req = FusionTableCreate(
            catalog="analytics",
            namespace="events",
            table_name="clicks",
            compaction_strategy=CompactionStrategy.ROW_COUNT,
            row_threshold=10000,
            time_threshold_hours=1,
            target_file_size_mb=64,
        )
        assert req.compaction_strategy == CompactionStrategy.ROW_COUNT
        assert req.row_threshold == 10000
        assert req.time_threshold_hours == 1
        assert req.target_file_size_mb == 64

    def test_identifier_validation_lowercase(self):
        with pytest.raises(Exception):
            FusionTableCreate(
                catalog="Baseball",
                namespace="mlb",
                table_name="batting",
            )

    def test_identifier_validation_starts_with_letter(self):
        with pytest.raises(Exception):
            FusionTableCreate(
                catalog="baseball",
                namespace="123ns",
                table_name="batting",
            )

    def test_identifier_validation_no_special_chars(self):
        with pytest.raises(Exception):
            FusionTableCreate(
                catalog="baseball",
                namespace="mlb",
                table_name="batting-stats",
            )

    def test_identifier_validation_allows_underscores(self):
        req = FusionTableCreate(
            catalog="baseball",
            namespace="mlb_raw",
            table_name="batting_stats",
        )
        assert req.namespace == "mlb_raw"

    def test_row_threshold_min(self):
        with pytest.raises(Exception):
            FusionTableCreate(
                catalog="a", namespace="b", table_name="c",
                row_threshold=50,
            )

    def test_row_threshold_max(self):
        with pytest.raises(Exception):
            FusionTableCreate(
                catalog="a", namespace="b", table_name="c",
                row_threshold=20_000_000,
            )

    def test_time_threshold_min(self):
        with pytest.raises(Exception):
            FusionTableCreate(
                catalog="a", namespace="b", table_name="c",
                time_threshold_hours=0,
            )

    def test_time_threshold_max(self):
        with pytest.raises(Exception):
            FusionTableCreate(
                catalog="a", namespace="b", table_name="c",
                time_threshold_hours=200,
            )

    def test_target_file_size_min(self):
        with pytest.raises(Exception):
            FusionTableCreate(
                catalog="a", namespace="b", table_name="c",
                target_file_size_mb=0,
            )

    def test_target_file_size_max(self):
        with pytest.raises(Exception):
            FusionTableCreate(
                catalog="a", namespace="b", table_name="c",
                target_file_size_mb=2048,
            )

    def test_empty_catalog_rejected(self):
        with pytest.raises(Exception):
            FusionTableCreate(
                catalog="",
                namespace="mlb",
                table_name="batting",
            )


class TestFusionTableUpdate:
    """Test FusionTableUpdate request model."""

    def test_all_none_defaults(self):
        update = FusionTableUpdate()
        assert update.compaction_strategy is None
        assert update.row_threshold is None
        assert update.time_threshold_hours is None
        assert update.target_file_size_mb is None

    def test_partial_update(self):
        update = FusionTableUpdate(row_threshold=25000)
        assert update.row_threshold == 25000
        assert update.compaction_strategy is None

    def test_strategy_update(self):
        update = FusionTableUpdate(compaction_strategy=CompactionStrategy.TIME_BASED)
        assert update.compaction_strategy == CompactionStrategy.TIME_BASED

    def test_row_threshold_validation(self):
        with pytest.raises(Exception):
            FusionTableUpdate(row_threshold=10)


class TestIngestRequest:
    """Test IngestRequest model."""

    def test_single_row(self):
        req = IngestRequest(rows=[{"name": "alice", "age": 25}])
        assert len(req.rows) == 1

    def test_multiple_rows(self):
        rows = [{"id": i} for i in range(100)]
        req = IngestRequest(rows=rows)
        assert len(req.rows) == 100

    def test_empty_rows_rejected(self):
        with pytest.raises(Exception):
            IngestRequest(rows=[])

    def test_max_rows_enforced(self):
        rows = [{"id": i} for i in range(10_001)]
        with pytest.raises(Exception):
            IngestRequest(rows=rows)

    def test_max_rows_at_limit(self):
        rows = [{"id": i} for i in range(10_000)]
        req = IngestRequest(rows=rows)
        assert len(req.rows) == 10_000


class TestFusionTable:
    """Test FusionTable response model."""

    def test_full_response(self):
        now = datetime.now(timezone.utc)
        table_id = uuid4()
        table = FusionTable(
            id=table_id,
            catalog_name="baseball",
            namespace="mlb",
            table_name="batting",
            hot_tier_path="data/fusion/baseball/mlb/batting",
            hot_row_count=1000,
            hot_size_bytes=524288,
            hot_oldest_timestamp=now,
            compaction_strategy=CompactionStrategy.BOTH,
            row_threshold=50000,
            time_threshold_hours=6,
            target_file_size_mb=128,
            last_compaction_at=now,
            created_by=uuid4(),
            created_at=now,
            updated_at=now,
        )
        assert table.id == table_id
        assert table.catalog_name == "baseball"
        assert table.hot_row_count == 1000

    def test_optional_fields_default_none(self):
        now = datetime.now(timezone.utc)
        table = FusionTable(
            id=uuid4(),
            catalog_name="a",
            namespace="b",
            table_name="c",
            hot_tier_path="/tmp/hot",
            hot_row_count=0,
            hot_size_bytes=0,
            compaction_strategy=CompactionStrategy.BOTH,
            row_threshold=50000,
            time_threshold_hours=6,
            target_file_size_mb=128,
            created_at=now,
            updated_at=now,
        )
        assert table.hot_oldest_timestamp is None
        assert table.last_compaction_at is None
        assert table.created_by is None


class TestFusionTableListResponse:
    """Test FusionTableListResponse model."""

    def test_empty_list(self):
        resp = FusionTableListResponse(
            tables=[], total=0, page=1, limit=20, has_more=False
        )
        assert resp.tables == []
        assert resp.total == 0
        assert resp.has_more is False

    def test_paginated_response(self):
        now = datetime.now(timezone.utc)
        tables = [
            FusionTable(
                id=uuid4(),
                catalog_name="a",
                namespace="b",
                table_name=f"t{i}",
                hot_tier_path=f"/tmp/{i}",
                hot_row_count=0,
                hot_size_bytes=0,
                compaction_strategy=CompactionStrategy.BOTH,
                row_threshold=50000,
                time_threshold_hours=6,
                target_file_size_mb=128,
                created_at=now,
                updated_at=now,
            )
            for i in range(3)
        ]
        resp = FusionTableListResponse(
            tables=tables, total=10, page=1, limit=3, has_more=True
        )
        assert len(resp.tables) == 3
        assert resp.total == 10
        assert resp.has_more is True


class TestIngestResult:
    """Test IngestResult model."""

    def test_result(self):
        result = IngestResult(
            rows_ingested=100,
            hot_row_count=500,
            hot_size_bytes=1048576,
        )
        assert result.rows_ingested == 100
        assert result.hot_row_count == 500


class TestCompactionResult:
    """Test CompactionResult model."""

    def test_successful_compaction(self):
        result = CompactionResult(
            rows_compacted=5000,
            parquet_bytes=1048576,
            duration_ms=1234,
            status=CompactionStatus.COMPLETED,
        )
        assert result.rows_compacted == 5000
        assert result.status == CompactionStatus.COMPLETED

    def test_failed_compaction(self):
        result = CompactionResult(
            rows_compacted=0,
            parquet_bytes=0,
            duration_ms=50,
            status=CompactionStatus.FAILED,
        )
        assert result.status == CompactionStatus.FAILED

    def test_empty_compaction(self):
        result = CompactionResult(
            rows_compacted=0,
            parquet_bytes=0,
            duration_ms=5,
            status=CompactionStatus.COMPLETED,
        )
        assert result.rows_compacted == 0
        assert result.status == CompactionStatus.COMPLETED


class TestCompactionHistoryItem:
    """Test CompactionHistoryItem model."""

    def test_completed_item(self):
        now = datetime.now(timezone.utc)
        item = CompactionHistoryItem(
            id=uuid4(),
            fusion_table_id=uuid4(),
            started_at=now,
            completed_at=now,
            status=CompactionStatus.COMPLETED,
            rows_compacted=1000,
            parquet_bytes=524288,
            parquet_path="s3://bucket/path/file.parquet",
            duration_ms=500,
        )
        assert item.status == CompactionStatus.COMPLETED
        assert item.rows_compacted == 1000
        assert item.error_message is None

    def test_failed_item(self):
        now = datetime.now(timezone.utc)
        item = CompactionHistoryItem(
            id=uuid4(),
            fusion_table_id=uuid4(),
            started_at=now,
            completed_at=now,
            status=CompactionStatus.FAILED,
            error_message="Connection refused",
            duration_ms=100,
        )
        assert item.status == CompactionStatus.FAILED
        assert item.error_message == "Connection refused"
        assert item.rows_compacted is None

    def test_running_item(self):
        now = datetime.now(timezone.utc)
        item = CompactionHistoryItem(
            id=uuid4(),
            fusion_table_id=uuid4(),
            started_at=now,
            status=CompactionStatus.RUNNING,
        )
        assert item.completed_at is None
        assert item.duration_ms is None
