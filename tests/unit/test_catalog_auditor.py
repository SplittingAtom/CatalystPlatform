"""Unit tests for catalog audit logging."""

import time
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from models.audit import (
    AuditLogEntry,
    AuditStatistics,
    AuditStatus,
    CatalogOperationType,
    CatalogResourceType,
)


class TestCatalogAuditor:
    """Tests for CatalogAuditor class."""

    @pytest.fixture
    def mock_cursor(self):
        """Create a mock cursor for database operations."""
        cursor = MagicMock()
        cursor.__enter__ = MagicMock(return_value=cursor)
        cursor.__exit__ = MagicMock(return_value=False)
        return cursor

    @pytest.fixture
    def auditor(self, mock_cursor):
        """Create CatalogAuditor with mocked database."""
        with patch("core.catalog_auditor.BaseRepository.__init__"):
            from core.catalog_auditor import CatalogAuditor

            auditor = CatalogAuditor.__new__(CatalogAuditor)
            auditor._connection_string = "mock://connection"
            auditor._use_pool = False
            auditor._pool_type = "app_db"
            auditor._logger = MagicMock()
            return auditor

    def test_log_operation_success(self, auditor, mock_cursor):
        """log_operation returns entry ID on successful insert."""
        mock_cursor.fetchone.return_value = {"id": 42}

        with patch.object(auditor, "_get_cursor", return_value=mock_cursor):
            result = auditor.log_operation(
                operation=CatalogOperationType.CREATE_TABLE,
                resource_type=CatalogResourceType.TABLE,
                resource_id="baseball.bronze.batting",
                user_id="user-123",
                user_email="test@example.com",
                status=AuditStatus.SUCCESS,
                metadata={"field_count": 5},
                duration_ms=150,
            )

        assert result == 42
        mock_cursor.execute.assert_called_once()

    def test_log_operation_error_returns_negative_one(self, auditor, mock_cursor):
        """log_operation returns -1 and logs error on database failure."""
        mock_cursor.execute.side_effect = Exception("Database error")

        with patch.object(auditor, "_get_cursor", return_value=mock_cursor):
            with patch("core.catalog_auditor.logger") as mock_logger:
                result = auditor.log_operation(
                    operation=CatalogOperationType.DROP_TABLE,
                    resource_type=CatalogResourceType.TABLE,
                    resource_id="baseball.bronze.batting",
                )

        assert result == -1
        mock_logger.error.assert_called_once()

    def test_log_operation_does_not_raise(self, auditor, mock_cursor):
        """log_operation never raises, even on database errors."""
        mock_cursor.execute.side_effect = Exception("Critical failure")

        with patch.object(auditor, "_get_cursor", return_value=mock_cursor):
            # Should not raise
            result = auditor.log_operation(
                operation=CatalogOperationType.CREATE_NAMESPACE,
                resource_type=CatalogResourceType.NAMESPACE,
                resource_id="baseball.bronze",
            )

        assert result == -1

    def test_get_audit_trail_no_filters(self, auditor, mock_cursor):
        """get_audit_trail returns all entries when no filters provided."""
        mock_cursor.fetchone.return_value = {"count": 2}
        mock_cursor.fetchall.return_value = [
            {
                "id": 1,
                "timestamp": datetime.utcnow(),
                "user_id": "user-1",
                "user_email": "a@test.com",
                "operation": "create_table",
                "resource_type": "table",
                "resource_identifier": "baseball.bronze.batting",
                "status": "success",
                "error_message": None,
                "metadata": {},
                "ip_address": "127.0.0.1",
                "user_agent": "test",
                "duration_ms": 100,
            },
            {
                "id": 2,
                "timestamp": datetime.utcnow(),
                "user_id": "user-2",
                "user_email": "b@test.com",
                "operation": "drop_table",
                "resource_type": "table",
                "resource_identifier": "baseball.bronze.old_table",
                "status": "success",
                "error_message": None,
                "metadata": {},
                "ip_address": None,
                "user_agent": None,
                "duration_ms": 50,
            },
        ]

        with patch.object(auditor, "_get_cursor", return_value=mock_cursor):
            entries, total = auditor.get_audit_trail()

        assert total == 2
        assert len(entries) == 2
        assert all(isinstance(e, AuditLogEntry) for e in entries)

    def test_get_audit_trail_with_filters(self, auditor, mock_cursor):
        """get_audit_trail applies filters correctly."""
        mock_cursor.fetchone.return_value = {"count": 1}
        mock_cursor.fetchall.return_value = [
            {
                "id": 1,
                "timestamp": datetime.utcnow(),
                "user_id": "user-1",
                "user_email": "test@test.com",
                "operation": "create_table",
                "resource_type": "table",
                "resource_identifier": "baseball.bronze.batting",
                "status": "success",
                "error_message": None,
                "metadata": {},
                "ip_address": None,
                "user_agent": None,
                "duration_ms": 100,
            },
        ]

        with patch.object(auditor, "_get_cursor", return_value=mock_cursor):
            entries, total = auditor.get_audit_trail(
                resource_id="baseball.bronze.batting",
                operation=CatalogOperationType.CREATE_TABLE,
                status=AuditStatus.SUCCESS,
            )

        assert total == 1
        assert len(entries) == 1
        # Verify filters were applied in query
        call_args = mock_cursor.execute.call_args_list
        assert len(call_args) == 2  # count query + select query

    def test_get_resource_history(self, auditor):
        """get_resource_history delegates to get_audit_trail."""
        with patch.object(
            auditor, "get_audit_trail", return_value=([], 0)
        ) as mock_trail:
            auditor.get_resource_history("baseball.bronze.batting", limit=25)
            mock_trail.assert_called_once_with(
                resource_id="baseball.bronze.batting", limit=25
            )

    def test_get_user_activity(self, auditor):
        """get_user_activity delegates to get_audit_trail."""
        with patch.object(
            auditor, "get_audit_trail", return_value=([], 0)
        ) as mock_trail:
            auditor.get_user_activity("user-123", limit=50)
            mock_trail.assert_called_once_with(user_id="user-123", limit=50)

    def test_get_recent_errors(self, auditor):
        """get_recent_errors filters by error status."""
        with patch.object(
            auditor, "get_audit_trail", return_value=([], 0)
        ) as mock_trail:
            auditor.get_recent_errors(limit=10)
            mock_trail.assert_called_once_with(status=AuditStatus.ERROR, limit=10)

    def test_get_statistics(self, auditor, mock_cursor):
        """get_statistics returns correct counts and breakdown."""
        mock_cursor.fetchone.return_value = {
            "total_operations": 100,
            "unique_users": 5,
            "success_count": 95,
            "error_count": 5,
        }
        mock_cursor.fetchall.return_value = [
            {"operation": "create_table", "count": 50},
            {"operation": "drop_table", "count": 30},
            {"operation": "add_column", "count": 20},
        ]

        with patch.object(auditor, "_get_cursor", return_value=mock_cursor):
            stats = auditor.get_statistics()

        assert isinstance(stats, AuditStatistics)
        assert stats.total_operations == 100
        assert stats.unique_users == 5
        assert stats.success_count == 95
        assert stats.error_count == 5
        assert len(stats.operations_by_type) == 3

    def test_get_statistics_with_time_range(self, auditor, mock_cursor):
        """get_statistics respects time range filters."""
        mock_cursor.fetchone.return_value = {
            "total_operations": 10,
            "unique_users": 2,
            "success_count": 10,
            "error_count": 0,
        }
        mock_cursor.fetchall.return_value = []

        start = datetime.utcnow() - timedelta(days=7)
        end = datetime.utcnow()

        with patch.object(auditor, "_get_cursor", return_value=mock_cursor):
            stats = auditor.get_statistics(start_time=start, end_time=end)

        assert stats.period_start == start
        assert stats.period_end == end

    def test_row_to_entry_handles_json_metadata(self, auditor):
        """_row_to_entry correctly parses metadata."""
        row = {
            "id": 1,
            "timestamp": datetime.utcnow(),
            "user_id": "user-1",
            "user_email": "test@test.com",
            "operation": "create_table",
            "resource_type": "table",
            "resource_identifier": "baseball.bronze.batting",
            "status": "success",
            "error_message": None,
            "metadata": {"field_count": 10, "partitioned": True},
            "ip_address": "192.168.1.1",
            "user_agent": "Mozilla/5.0",
            "duration_ms": 250,
        }

        entry = auditor._row_to_entry(row)

        assert isinstance(entry, AuditLogEntry)
        assert entry.id == 1
        assert entry.metadata == {"field_count": 10, "partitioned": True}
        assert entry.operation == CatalogOperationType.CREATE_TABLE
        assert entry.resource_type == CatalogResourceType.TABLE
        assert entry.status == AuditStatus.SUCCESS

    def test_row_to_entry_handles_string_metadata(self, auditor):
        """_row_to_entry parses JSON string metadata."""
        row = {
            "id": 1,
            "timestamp": datetime.utcnow(),
            "user_id": None,
            "user_email": None,
            "operation": "drop_table",
            "resource_type": "table",
            "resource_identifier": "test.bronze.table",
            "status": "error",
            "error_message": "Table not found",
            "metadata": '{"reason": "cleanup"}',
            "ip_address": None,
            "user_agent": None,
            "duration_ms": None,
        }

        entry = auditor._row_to_entry(row)

        assert entry.metadata == {"reason": "cleanup"}


class TestAuditOperationContextManager:
    """Tests for audit_operation context manager."""

    def test_records_success_on_normal_exit(self):
        """Context manager records success when no exception occurs."""
        from core.catalog_auditor import audit_operation

        mock_auditor = MagicMock()

        with audit_operation(
            mock_auditor,
            CatalogOperationType.CREATE_TABLE,
            CatalogResourceType.TABLE,
            "baseball.bronze.batting",
            user_id="user-123",
        ) as ctx:
            ctx["metadata"]["extra"] = "value"

        mock_auditor.log_operation.assert_called_once()
        call_kwargs = mock_auditor.log_operation.call_args.kwargs
        assert call_kwargs["status"] == AuditStatus.SUCCESS
        assert call_kwargs["error_message"] is None
        assert call_kwargs["metadata"]["extra"] == "value"
        assert call_kwargs["duration_ms"] is not None

    def test_records_error_on_exception(self):
        """Context manager records error when exception occurs."""
        from core.catalog_auditor import audit_operation

        mock_auditor = MagicMock()

        with pytest.raises(ValueError, match="Test error"):
            with audit_operation(
                mock_auditor,
                CatalogOperationType.DROP_TABLE,
                CatalogResourceType.TABLE,
                "baseball.bronze.batting",
            ):
                raise ValueError("Test error")

        mock_auditor.log_operation.assert_called_once()
        call_kwargs = mock_auditor.log_operation.call_args.kwargs
        assert call_kwargs["status"] == AuditStatus.ERROR
        assert call_kwargs["error_message"] == "Test error"

    def test_tracks_duration(self):
        """Context manager records operation duration."""
        from core.catalog_auditor import audit_operation

        mock_auditor = MagicMock()

        with audit_operation(
            mock_auditor,
            CatalogOperationType.ADD_COLUMN,
            CatalogResourceType.COLUMN,
            "baseball.bronze.batting.new_col",
        ):
            time.sleep(0.05)  # 50ms

        call_kwargs = mock_auditor.log_operation.call_args.kwargs
        # Duration should be at least 50ms
        assert call_kwargs["duration_ms"] >= 50

    def test_passes_user_context(self):
        """Context manager passes user information to auditor."""
        from core.catalog_auditor import audit_operation

        mock_auditor = MagicMock()

        with audit_operation(
            mock_auditor,
            CatalogOperationType.RENAME_COLUMN,
            CatalogResourceType.COLUMN,
            "baseball.bronze.batting.old_col",
            user_id="user-456",
            user_email="test@example.com",
            ip_address="10.0.0.1",
            user_agent="TestAgent/1.0",
        ):
            pass

        call_kwargs = mock_auditor.log_operation.call_args.kwargs
        assert call_kwargs["user_id"] == "user-456"
        assert call_kwargs["user_email"] == "test@example.com"
        assert call_kwargs["ip_address"] == "10.0.0.1"
        assert call_kwargs["user_agent"] == "TestAgent/1.0"


class TestGlobalAuditor:
    """Tests for the global auditor instance getter."""

    def test_get_catalog_auditor_returns_none_without_db(self):
        """get_catalog_auditor returns None when database not configured."""
        from core.catalog_auditor import get_catalog_auditor

        with patch("core.catalog_auditor.get_app_db_uri", return_value=None):
            # Reset global auditor
            import core.catalog_auditor

            core.catalog_auditor._global_auditor = None

            auditor = get_catalog_auditor()

        assert auditor is None

    def test_get_catalog_auditor_handles_init_errors(self):
        """get_catalog_auditor returns None on initialization errors."""
        from core.catalog_auditor import get_catalog_auditor

        with patch(
            "core.catalog_auditor.get_app_db_uri",
            return_value="postgresql://test",
        ):
            with patch(
                "core.catalog_auditor.CatalogAuditor",
                side_effect=Exception("Init failed"),
            ):
                # Reset global auditor
                import core.catalog_auditor

                core.catalog_auditor._global_auditor = None

                auditor = get_catalog_auditor()

        assert auditor is None
