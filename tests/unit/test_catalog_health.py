"""Unit tests for catalog health checks and auto-repair."""

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from models.catalog_health import (
    BucketCheckResult,
    CatalogHealthSummary,
    CatalogIssue,
    CheckResult,
    HealthCheckType,
    HealthRunDetail,
    HealthRunSummary,
    HealthStatus,
    IssueCreate,
    IssueSeverity,
    NamespaceCheckResult,
    RepairResult,
    RepairStatus,
    TableCheckResult,
    TriggerType,
)


class TestCatalogHealthRepository:
    """Tests for CatalogHealthRepository class."""

    @pytest.fixture
    def mock_cursor(self):
        """Create a mock cursor for database operations."""
        cursor = MagicMock()
        cursor.__enter__ = MagicMock(return_value=cursor)
        cursor.__exit__ = MagicMock(return_value=False)
        return cursor

    @pytest.fixture
    def repository(self, mock_cursor):
        """Create CatalogHealthRepository with mocked database."""
        with patch("core.catalog_health_repository.BaseRepository.__init__"):
            from core.catalog_health_repository import CatalogHealthRepository

            repo = CatalogHealthRepository.__new__(CatalogHealthRepository)
            repo._connection_string = "mock://connection"
            repo._use_pool = False
            repo._pool_type = "app_db"
            repo._logger = MagicMock()
            return repo

    def test_create_health_run(self, repository, mock_cursor):
        """create_health_run creates a run and returns its ID."""
        mock_cursor.fetchone.return_value = {"id": 42}

        with patch.object(repository, "_get_cursor", return_value=mock_cursor):
            run_id = repository.create_health_run(
                check_types=[
                    HealthCheckType.DATABASE_CONNECTIVITY,
                    HealthCheckType.BUCKET_CONNECTIVITY,
                ],
                include_expensive_checks=False,
                triggered_by="test",
                trigger_type=TriggerType.MANUAL,
            )

        assert run_id == 42
        mock_cursor.execute.assert_called_once()

    def test_complete_health_run(self, repository, mock_cursor):
        """complete_health_run updates the run with results."""
        with patch.object(repository, "_get_cursor", return_value=mock_cursor):
            repository.complete_health_run(
                run_id=1,
                status=HealthStatus.HEALTHY,
                total_checks=10,
                passed_checks=9,
                warning_checks=1,
                failed_checks=0,
                duration_ms=5000,
                summary={"database_connectivity": {"total": 1, "healthy": 1}},
            )

        mock_cursor.execute.assert_called_once()
        # Verify the status was passed correctly
        call_args = mock_cursor.execute.call_args
        assert "healthy" in str(call_args)

    def test_upsert_issue_creates_new(self, repository, mock_cursor):
        """upsert_issue creates a new issue when key doesn't exist."""
        # First call (UPDATE) returns no result, second call (INSERT) returns new ID
        mock_cursor.fetchone.side_effect = [None, {"id": 1}]

        issue = IssueCreate(
            check_type=HealthCheckType.NAMESPACE_CONSISTENCY,
            severity=IssueSeverity.WARNING,
            resource_type="namespace",
            resource_identifier="test.bronze",
            issue_key="namespace_consistency:namespace:test.bronze",
            title="Missing quality tier property",
        )

        with patch.object(repository, "_get_cursor", return_value=mock_cursor):
            issue_id, is_new = repository.upsert_issue(issue)

        assert issue_id == 1
        assert is_new is True

    def test_upsert_issue_updates_existing(self, repository, mock_cursor):
        """upsert_issue updates existing issue when key exists."""
        mock_cursor.fetchone.return_value = {"id": 5}

        issue = IssueCreate(
            check_type=HealthCheckType.NAMESPACE_CONSISTENCY,
            severity=IssueSeverity.WARNING,
            resource_type="namespace",
            resource_identifier="test.bronze",
            issue_key="namespace_consistency:namespace:test.bronze",
            title="Missing quality tier property",
        )

        with patch.object(repository, "_get_cursor", return_value=mock_cursor):
            issue_id, is_new = repository.upsert_issue(issue)

        assert issue_id == 5
        assert is_new is False

    def test_resolve_issue(self, repository, mock_cursor):
        """resolve_issue marks an issue as resolved."""
        mock_cursor.fetchone.return_value = {"id": 1}

        with patch.object(repository, "_get_cursor", return_value=mock_cursor):
            result = repository.resolve_issue(
                issue_id=1,
                resolved_by="admin",
                resolution_notes="Fixed manually",
            )

        assert result is True

    def test_resolve_issue_not_found(self, repository, mock_cursor):
        """resolve_issue returns False when issue not found."""
        mock_cursor.fetchone.return_value = None

        with patch.object(repository, "_get_cursor", return_value=mock_cursor):
            result = repository.resolve_issue(issue_id=999)

        assert result is False

    def test_get_issue_counts(self, repository, mock_cursor):
        """get_issue_counts returns counts by severity."""
        mock_cursor.fetchall.return_value = [
            {"severity": "critical", "count": 1},
            {"severity": "error", "count": 2},
            {"severity": "warning", "count": 5},
        ]

        with patch.object(repository, "_get_cursor", return_value=mock_cursor):
            counts = repository.get_issue_counts()

        assert counts["critical"] == 1
        assert counts["error"] == 2
        assert counts["warning"] == 5
        assert counts["info"] == 0
        assert counts["total"] == 8


class TestCatalogHealthChecker:
    """Tests for CatalogHealthChecker class."""

    @pytest.fixture
    def mock_repository(self):
        """Create a mock repository."""
        repo = MagicMock()
        repo.create_health_run.return_value = 1
        repo.get_issue_counts.return_value = {
            "critical": 0,
            "error": 0,
            "warning": 0,
            "info": 0,
            "total": 0,
        }
        return repo

    @pytest.fixture
    def checker(self, mock_repository):
        """Create CatalogHealthChecker with mocked dependencies."""
        from core.catalog_health import CatalogHealthChecker

        checker = CatalogHealthChecker(repository=mock_repository)
        return checker

    def test_check_database_connectivity_success(self, checker):
        """check_database_connectivity returns healthy when connected."""
        mock_catalog = MagicMock()
        mock_catalog.list_namespaces.return_value = ["catalog.bronze", "catalog.silver"]

        checker._catalog = mock_catalog

        result = checker.check_database_connectivity()

        assert result.check_type == HealthCheckType.DATABASE_CONNECTIVITY
        assert result.status == HealthStatus.HEALTHY
        assert "2 namespaces" in result.message

    def test_check_database_connectivity_failure(self, checker):
        """check_database_connectivity returns error on failure."""
        mock_catalog = MagicMock()
        mock_catalog.list_namespaces.side_effect = Exception("Connection failed")

        checker._catalog = mock_catalog

        result = checker.check_database_connectivity()

        assert result.check_type == HealthCheckType.DATABASE_CONNECTIVITY
        assert result.status == HealthStatus.ERROR
        assert "Connection failed" in result.message

    def test_check_namespace_consistency_with_quality(self, checker):
        """check_namespace_consistency returns healthy for namespaces with quality tier."""
        mock_catalog = MagicMock()
        mock_catalog.list_namespaces.return_value = ["catalog.bronze"]
        mock_catalog.get_namespace_properties.return_value = {"quality": "bronze"}
        mock_catalog.list_tables.return_value = ["table1", "table2"]

        checker._catalog = mock_catalog

        results = checker.check_namespace_consistency()

        assert len(results) == 1
        assert results[0].status == HealthStatus.HEALTHY
        assert results[0].has_quality_tier is True
        assert results[0].quality_tier == "bronze"

    def test_check_namespace_consistency_missing_quality(self, checker):
        """check_namespace_consistency returns warning for namespaces without quality tier."""
        mock_catalog = MagicMock()
        mock_catalog.list_namespaces.return_value = ["catalog.data"]
        mock_catalog.get_namespace_properties.return_value = {}
        mock_catalog.list_tables.return_value = []

        checker._catalog = mock_catalog

        results = checker.check_namespace_consistency()

        assert len(results) == 1
        assert results[0].status == HealthStatus.WARNING
        assert results[0].has_quality_tier is False
        assert "missing quality tier" in results[0].message.lower()

    def test_check_table_accessibility_success(self, checker):
        """check_table_accessibility returns healthy for accessible tables."""
        mock_catalog = MagicMock()
        mock_catalog.list_namespaces.return_value = ["catalog.bronze"]
        mock_catalog.list_tables.return_value = ["table1"]

        mock_table = MagicMock()
        mock_table.current_snapshot.return_value = MagicMock()
        mock_table.snapshots.return_value = [MagicMock()]
        mock_table.schema.return_value = MagicMock(fields=[MagicMock(), MagicMock()])
        mock_catalog.get_table.return_value = mock_table

        checker._catalog = mock_catalog

        results = checker.check_table_accessibility()

        assert len(results) == 1
        assert results[0].status == HealthStatus.HEALTHY
        assert results[0].has_current_snapshot is True

    def test_check_table_accessibility_no_snapshot(self, checker):
        """check_table_accessibility returns warning for tables without snapshots."""
        mock_catalog = MagicMock()
        mock_catalog.list_namespaces.return_value = ["catalog.bronze"]
        mock_catalog.list_tables.return_value = ["empty_table"]

        mock_table = MagicMock()
        mock_table.current_snapshot.return_value = None
        mock_table.snapshots.return_value = []
        mock_table.schema.return_value = MagicMock(fields=[])
        mock_catalog.get_table.return_value = mock_table

        checker._catalog = mock_catalog

        results = checker.check_table_accessibility()

        assert len(results) == 1
        assert results[0].status == HealthStatus.WARNING
        assert results[0].has_current_snapshot is False

    def test_run_health_checks_orchestrates_all_checks(self, checker, mock_repository):
        """run_health_checks runs all specified checks and aggregates results."""
        mock_catalog = MagicMock()
        mock_catalog.list_namespaces.return_value = []
        checker._catalog = mock_catalog
        checker._storage_repo = None

        # Run with only database check
        result = checker.run_health_checks(
            check_types=[HealthCheckType.DATABASE_CONNECTIVITY],
            triggered_by="test",
            trigger_type=TriggerType.API,
        )

        assert isinstance(result, HealthRunDetail)
        assert result.total_checks >= 1
        mock_repository.create_health_run.assert_called_once()
        mock_repository.complete_health_run.assert_called_once()

    def test_generate_issue_key(self, checker):
        """_generate_issue_key creates unique keys for issues."""
        result = CheckResult(
            check_type=HealthCheckType.NAMESPACE_CONSISTENCY,
            status=HealthStatus.WARNING,
            message="Test",
            resource_type="namespace",
            resource_identifier="catalog.bronze",
        )

        key = checker._generate_issue_key(result)

        assert key == "namespace_consistency:namespace:catalog.bronze"

    def test_get_health_summary(self, checker, mock_repository):
        """get_health_summary returns correct summary."""
        mock_repository.get_last_run.return_value = HealthRunSummary(
            id=1,
            started_at=datetime.utcnow(),
            completed_at=datetime.utcnow(),
            status=HealthStatus.HEALTHY,
            triggered_by="test",
            trigger_type=TriggerType.SCHEDULED,
            total_checks=5,
            passed_checks=5,
            warning_checks=0,
            failed_checks=0,
        )
        mock_repository.get_issue_counts.return_value = {
            "critical": 0,
            "error": 0,
            "warning": 1,
            "info": 0,
            "total": 1,
        }

        summary = checker.get_health_summary()

        assert isinstance(summary, CatalogHealthSummary)
        assert summary.status == HealthStatus.WARNING  # Has warning issues
        assert summary.open_issues_count == 1


class TestCatalogHealthScheduler:
    """Tests for CatalogHealthScheduler class."""

    @pytest.fixture(autouse=True)
    def check_apscheduler(self):
        """Skip tests if APScheduler is not installed."""
        pytest.importorskip("apscheduler")

    def test_scheduler_starts_and_stops(self):
        """Scheduler can start and stop without errors."""
        from core.catalog_health_scheduler import CatalogHealthScheduler

        scheduler = CatalogHealthScheduler(hour=2, minute=0)

        assert not scheduler.is_running()

        scheduler.start()
        assert scheduler.is_running()
        assert scheduler.get_next_run_time() is not None

        scheduler.stop()
        assert not scheduler.is_running()

    def test_global_scheduler_functions(self):
        """Global scheduler functions work correctly."""
        from core.catalog_health_scheduler import (
            get_health_scheduler,
            start_health_scheduler,
            stop_health_scheduler,
        )

        # Initially no scheduler
        import core.catalog_health_scheduler as module
        module._global_scheduler = None

        assert get_health_scheduler() is None

        # Start scheduler
        scheduler = start_health_scheduler(hour=3, minute=30)
        assert scheduler is not None
        assert scheduler.is_running()
        assert get_health_scheduler() is scheduler

        # Stop scheduler
        stop_health_scheduler()
        assert get_health_scheduler() is None


class TestCatalogHealthModels:
    """Tests for catalog health Pydantic models."""

    def test_check_result_serialization(self):
        """CheckResult serializes correctly."""
        result = CheckResult(
            check_type=HealthCheckType.DATABASE_CONNECTIVITY,
            status=HealthStatus.HEALTHY,
            message="Database connected",
            resource_type="database",
            resource_identifier="catalog_db",
            details={"namespace_count": 5},
            duration_ms=100,
        )

        data = result.model_dump()

        assert data["check_type"] == "database_connectivity"
        assert data["status"] == "healthy"
        assert data["details"]["namespace_count"] == 5

    def test_bucket_check_result_extends_check_result(self):
        """BucketCheckResult includes bucket-specific fields."""
        result = BucketCheckResult(
            check_type=HealthCheckType.BUCKET_CONNECTIVITY,
            status=HealthStatus.HEALTHY,
            message="Bucket accessible",
            bucket_id="123",
            bucket_name="catalyst",
            can_read=True,
            can_write=True,
            latency_ms=50.5,
        )

        assert result.bucket_name == "catalyst"
        assert result.can_read is True

    def test_catalog_issue_serialization(self):
        """CatalogIssue serializes with all fields."""
        issue = CatalogIssue(
            id=1,
            first_detected_at=datetime.utcnow(),
            last_detected_at=datetime.utcnow(),
            check_type=HealthCheckType.NAMESPACE_CONSISTENCY,
            severity=IssueSeverity.WARNING,
            issue_key="test:key",
            title="Test Issue",
            detection_count=3,
            is_resolved=False,
        )

        data = issue.model_dump()

        assert data["id"] == 1
        assert data["severity"] == "warning"
        assert data["detection_count"] == 3

    def test_repair_result_serialization(self):
        """RepairResult serializes correctly."""
        result = RepairResult(
            issue_id=1,
            repair_action="refresh_namespace_properties",
            status=RepairStatus.COMPLETED,
            resource_type="namespace",
            resource_identifier="catalog.bronze",
            before_state={"properties": {}},
            after_state={"properties": {"quality": "bronze"}},
            dry_run=False,
            duration_ms=250,
        )

        data = result.model_dump()

        assert data["status"] == "completed"
        assert data["dry_run"] is False
        assert data["before_state"]["properties"] == {}
