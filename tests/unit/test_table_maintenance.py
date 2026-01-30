"""Unit tests for Iceberg table maintenance."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from models.table_maintenance import (
    CatalogHealthSummary,
    FileMetrics,
    ImprovementTag,
    ImprovementTagType,
    MaintenanceHistoryItem,
    MaintenanceOperationType,
    MaintenanceRequest,
    MaintenanceStatus,
    MaintenanceTriggerType,
    SnapshotExpirationOptions,
    SnapshotMetrics,
    TableHealthReport,
    TableMetrics,
)


class TestTableHealthAnalyzer:
    """Tests for TableHealthAnalyzer class."""

    @pytest.fixture
    def analyzer(self):
        """Create a TableHealthAnalyzer instance."""
        from core.table_health_analyzer import TableHealthAnalyzer

        return TableHealthAnalyzer()

    @pytest.fixture
    def mock_table(self):
        """Create a mock Iceberg table."""
        table = MagicMock()

        # Mock schema
        schema = MagicMock()
        schema.fields = [MagicMock(), MagicMock(), MagicMock()]  # 3 fields
        table.schema.return_value = schema

        # Mock spec
        spec = MagicMock()
        spec.spec_id = 0
        table.spec.return_value = spec

        # Mock metadata
        table.metadata.format_version = 2

        return table

    @pytest.fixture
    def mock_snapshots(self):
        """Create mock snapshots."""
        now_ms = datetime.now(timezone.utc).timestamp() * 1000
        day_ms = 24 * 60 * 60 * 1000

        snapshots = []
        for i in range(10):
            snap = MagicMock()
            snap.snapshot_id = 1000 + i
            snap.timestamp_ms = now_ms - (i * day_ms)  # One per day going back
            snap.summary = None
            snapshots.append(snap)

        return snapshots

    def test_analyze_healthy_table(self, analyzer, mock_table, mock_snapshots):
        """analyze() returns healthy report for table with few snapshots."""
        # Only 5 snapshots
        mock_table.snapshots.return_value = mock_snapshots[:5]
        mock_table.current_snapshot.return_value = mock_snapshots[0]

        report = analyzer.analyze(mock_table, "test.bronze.healthy_table")

        assert report.table_identifier == "test.bronze.healthy_table"
        assert report.namespace == "test.bronze"
        assert report.table_name == "healthy_table"
        assert report.health_score >= 80  # Should be healthy
        assert report.metrics.snapshots.count == 5

    def test_analyze_warns_on_many_snapshots(self, analyzer, mock_table):
        """analyze() generates warning tag for many snapshots."""
        # Create 60 snapshots (above warning threshold of 50)
        now_ms = datetime.now(timezone.utc).timestamp() * 1000
        snapshots = []
        for i in range(60):
            snap = MagicMock()
            snap.snapshot_id = 1000 + i
            snap.timestamp_ms = now_ms - (i * 1000)  # 1 second apart
            snap.summary = None
            snapshots.append(snap)

        mock_table.snapshots.return_value = snapshots
        mock_table.current_snapshot.return_value = snapshots[0]

        report = analyzer.analyze(mock_table, "test.bronze.many_snapshots")

        assert report.metrics.snapshots.count == 60
        assert any(
            tag.tag_type == ImprovementTagType.SNAPSHOT_COUNT_WARNING
            for tag in report.tags
        )
        assert report.health_score < 100

    def test_analyze_critical_on_excessive_snapshots(self, analyzer, mock_table):
        """analyze() generates critical tag for excessive snapshots."""
        # Create 250 snapshots (above critical threshold of 200)
        now_ms = datetime.now(timezone.utc).timestamp() * 1000
        snapshots = []
        for i in range(250):
            snap = MagicMock()
            snap.snapshot_id = 1000 + i
            snap.timestamp_ms = now_ms - (i * 1000)
            snap.summary = None
            snapshots.append(snap)

        mock_table.snapshots.return_value = snapshots
        mock_table.current_snapshot.return_value = snapshots[0]

        report = analyzer.analyze(mock_table, "test.bronze.many_snapshots")

        assert report.metrics.snapshots.count == 250
        assert any(
            tag.tag_type == ImprovementTagType.SNAPSHOT_COUNT_CRITICAL
            for tag in report.tags
        )
        assert any(
            tag.tag_type == ImprovementTagType.NEEDS_SNAPSHOT_EXPIRATION
            for tag in report.tags
        )
        assert report.health_score < 70  # Critical issues reduce score significantly

    def test_analyze_warns_on_old_snapshots(self, analyzer, mock_table):
        """analyze() generates warning for old snapshots."""
        now_ms = datetime.now(timezone.utc).timestamp() * 1000
        day_ms = 24 * 60 * 60 * 1000

        # Create snapshots with oldest being 40 days old (above 30 day critical threshold)
        snapshots = []
        for i in range(5):
            snap = MagicMock()
            snap.snapshot_id = 1000 + i
            snap.timestamp_ms = now_ms - (40 * day_ms) + (i * day_ms)
            snap.summary = None
            snapshots.append(snap)

        mock_table.snapshots.return_value = snapshots
        mock_table.current_snapshot.return_value = snapshots[-1]

        report = analyzer.analyze(mock_table, "test.bronze.old_snapshots")

        assert report.metrics.snapshots.oldest_age_days >= 30
        assert any(
            tag.tag_type == ImprovementTagType.OLD_SNAPSHOTS
            for tag in report.tags
        )

    def test_analyze_with_custom_thresholds(self, mock_table, mock_snapshots):
        """analyze() uses custom thresholds when provided."""
        from core.table_health_analyzer import TableHealthAnalyzer

        # Custom thresholds with lower warning level
        analyzer = TableHealthAnalyzer(thresholds={"snapshot_count_warning": 8})

        mock_table.snapshots.return_value = mock_snapshots[:10]  # 10 snapshots
        mock_table.current_snapshot.return_value = mock_snapshots[0]

        report = analyzer.analyze(mock_table, "test.bronze.custom_threshold")

        # Should warn at 10 snapshots with threshold of 8
        assert any(
            tag.tag_type == ImprovementTagType.SNAPSHOT_COUNT_WARNING
            for tag in report.tags
        )

    def test_get_recommended_operations(self, analyzer):
        """get_recommended_operations() extracts operations from tags."""
        report = TableHealthReport(
            table_identifier="test.bronze.table",
            namespace="test.bronze",
            table_name="table",
            metrics=TableMetrics(
                table_identifier="test.bronze.table",
                namespace="test.bronze",
                table_name="table",
            ),
            tags=[
                ImprovementTag(
                    tag_type=ImprovementTagType.NEEDS_SNAPSHOT_EXPIRATION,
                    severity="warning",
                    message="Test",
                    actionable=True,
                    operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                ),
            ],
            health_score=80,
        )

        operations = analyzer.get_recommended_operations(report)

        assert MaintenanceOperationType.SNAPSHOT_EXPIRATION in operations


class TestTableMaintenanceRepository:
    """Tests for TableMaintenanceRepository class."""

    @pytest.fixture
    def mock_cursor(self):
        """Create a mock cursor for database operations."""
        cursor = MagicMock()
        cursor.__enter__ = MagicMock(return_value=cursor)
        cursor.__exit__ = MagicMock(return_value=False)
        return cursor

    @pytest.fixture
    def repository(self, mock_cursor):
        """Create TableMaintenanceRepository with mocked database."""
        with patch("core.table_maintenance_repository.BaseRepository.__init__"):
            from core.table_maintenance_repository import TableMaintenanceRepository

            repo = TableMaintenanceRepository.__new__(TableMaintenanceRepository)
            repo._connection_string = "mock://connection"
            repo._use_pool = False
            repo._pool_type = "app_db"
            repo._logger = MagicMock()
            return repo

    def test_create_operation(self, repository, mock_cursor):
        """create_operation creates a record and returns its ID."""
        mock_cursor.fetchone.return_value = {"id": 42}

        with patch.object(repository, "_get_cursor", return_value=mock_cursor):
            op_id = repository.create_operation(
                table_identifier="test.bronze.batting",
                namespace="test.bronze",
                table_name="batting",
                operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                triggered_by=MaintenanceTriggerType.API,
                dry_run=True,
            )

        assert op_id == 42
        mock_cursor.execute.assert_called_once()

    def test_complete_operation(self, repository, mock_cursor):
        """complete_operation updates the record with results."""
        with patch.object(repository, "_get_cursor", return_value=mock_cursor):
            repository.complete_operation(
                operation_id=1,
                status=MaintenanceStatus.COMPLETED,
                duration_ms=5000,
                snapshots_expired=10,
            )

        mock_cursor.execute.assert_called_once()

    def test_fail_operation(self, repository, mock_cursor):
        """fail_operation marks the record as failed."""
        with patch.object(repository, "_get_cursor", return_value=mock_cursor):
            repository.fail_operation(
                operation_id=1,
                error_message="Something went wrong",
                duration_ms=1000,
            )

        mock_cursor.execute.assert_called_once()
        call_args = mock_cursor.execute.call_args
        assert "failed" in str(call_args)

    def test_get_history(self, repository, mock_cursor):
        """get_history returns paginated history items."""
        mock_cursor.fetchone.return_value = {"count": 5}
        mock_cursor.fetchall.return_value = [
            {
                "id": 1,
                "table_identifier": "test.bronze.batting",
                "namespace": "test.bronze",
                "table_name": "batting",
                "operation_type": "snapshot_expiration",
                "status": "completed",
                "metrics_before": None,
                "metrics_after": None,
                "started_at": datetime.now(timezone.utc),
                "completed_at": datetime.now(timezone.utc),
                "duration_ms": 1000,
                "error_message": None,
                "snapshots_expired": 5,
                "files_rewritten": 0,
                "files_deleted": 0,
                "bytes_reclaimed": 0,
                "triggered_by": "api",
                "triggered_by_user_id": None,
                "dry_run": False,
            }
        ]

        with patch.object(repository, "_get_cursor", return_value=mock_cursor):
            history, total = repository.get_history(
                table_identifier="test.bronze.batting", limit=10
            )

        assert total == 5
        assert len(history) == 1
        assert history[0].table_identifier == "test.bronze.batting"


class TestTableMaintenanceService:
    """Tests for TableMaintenanceService class."""

    @pytest.fixture
    def mock_catalog(self):
        """Create a mock catalog."""
        return MagicMock()

    @pytest.fixture
    def mock_repository(self):
        """Create a mock repository."""
        repo = MagicMock()
        repo.create_operation.return_value = 1
        return repo

    @pytest.fixture
    def mock_analyzer(self):
        """Create a mock analyzer."""
        analyzer = MagicMock()
        analyzer.analyze.return_value = TableHealthReport(
            table_identifier="test.bronze.batting",
            namespace="test.bronze",
            table_name="batting",
            metrics=TableMetrics(
                table_identifier="test.bronze.batting",
                namespace="test.bronze",
                table_name="batting",
                snapshots=SnapshotMetrics(count=10),
            ),
            tags=[],
            health_score=100,
        )
        return analyzer

    @pytest.fixture
    def service(self, mock_catalog, mock_repository, mock_analyzer):
        """Create a TableMaintenanceService with mocked dependencies."""
        from core.table_maintenance import TableMaintenanceService

        svc = TableMaintenanceService(
            repository=mock_repository,
            analyzer=mock_analyzer,
        )
        svc._catalog = mock_catalog
        return svc

    def test_get_table_health(self, service, mock_catalog, mock_analyzer):
        """get_table_health returns health report."""
        mock_table = MagicMock()
        mock_catalog.get_table.return_value = mock_table

        report = service.get_table_health("test.bronze.batting")

        assert report.table_identifier == "test.bronze.batting"
        mock_catalog.get_table.assert_called_once_with("test.bronze.batting")
        mock_analyzer.analyze.assert_called_once()

    def test_run_maintenance_dry_run(self, service, mock_catalog):
        """run_maintenance with dry_run=True simulates but doesn't execute."""
        mock_table = MagicMock()
        mock_table.snapshots.return_value = []
        mock_table.current_snapshot.return_value = None
        mock_catalog.get_table.return_value = mock_table

        request = MaintenanceRequest(
            operations=[MaintenanceOperationType.SNAPSHOT_EXPIRATION],
            dry_run=True,
            snapshot_expiration=SnapshotExpirationOptions(max_age_days=7, min_to_keep=5),
        )

        result = service.run_maintenance("test.bronze.batting", request)

        assert result.dry_run is True
        assert result.table_identifier == "test.bronze.batting"

    def test_run_maintenance_skips_unsupported(self, service, mock_catalog):
        """run_maintenance skips unsupported operations."""
        mock_table = MagicMock()
        mock_catalog.get_table.return_value = mock_table

        request = MaintenanceRequest(
            operations=[MaintenanceOperationType.COMPACTION],
            dry_run=True,
        )

        result = service.run_maintenance("test.bronze.batting", request)

        assert result.skipped_operations == 1
        assert result.operations[0].status == MaintenanceStatus.SKIPPED

    def test_parse_table_identifier_three_parts(self, service):
        """_parse_table_identifier handles three-part identifiers."""
        namespace, table = service._parse_table_identifier("catalog.namespace.table")
        assert namespace == "catalog.namespace"
        assert table == "table"

    def test_parse_table_identifier_two_parts(self, service):
        """_parse_table_identifier handles two-part identifiers."""
        namespace, table = service._parse_table_identifier("namespace.table")
        assert namespace == "namespace"
        assert table == "table"


class TestModels:
    """Tests for Pydantic models."""

    def test_snapshot_metrics_defaults(self):
        """SnapshotMetrics has sensible defaults."""
        metrics = SnapshotMetrics()
        assert metrics.count == 0
        assert metrics.oldest_timestamp_ms is None

    def test_table_metrics_serialization(self):
        """TableMetrics can be serialized to dict."""
        metrics = TableMetrics(
            table_identifier="test.bronze.batting",
            namespace="test.bronze",
            table_name="batting",
            snapshots=SnapshotMetrics(count=5),
        )

        data = metrics.model_dump()
        assert data["table_identifier"] == "test.bronze.batting"
        assert data["snapshots"]["count"] == 5

    def test_maintenance_request_defaults(self):
        """MaintenanceRequest has sensible defaults."""
        request = MaintenanceRequest()
        assert request.dry_run is True
        assert MaintenanceOperationType.SNAPSHOT_EXPIRATION in request.operations

    def test_improvement_tag_with_operation(self):
        """ImprovementTag can specify an operation type."""
        tag = ImprovementTag(
            tag_type=ImprovementTagType.NEEDS_SNAPSHOT_EXPIRATION,
            severity="warning",
            message="Test",
            operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
        )
        assert tag.operation_type == MaintenanceOperationType.SNAPSHOT_EXPIRATION
        assert tag.actionable is True

    def test_snapshot_expiration_options_validation(self):
        """SnapshotExpirationOptions validates ranges."""
        # Valid options
        options = SnapshotExpirationOptions(max_age_days=30, min_to_keep=10)
        assert options.max_age_days == 30
        assert options.min_to_keep == 10

        # Invalid options should raise validation error
        with pytest.raises(ValueError):
            SnapshotExpirationOptions(max_age_days=0)  # Below minimum

        with pytest.raises(ValueError):
            SnapshotExpirationOptions(min_to_keep=0)  # Below minimum
