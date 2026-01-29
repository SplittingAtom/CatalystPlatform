"""Unit tests for row-level operations in the Iceberg catalog.

Tests delete_rows and overwrite_filtered methods.
"""

import pytest
from unittest.mock import MagicMock, patch

import pyarrow as pa
from pyiceberg.schema import Schema
from pyiceberg.types import LongType, StringType
from pyiceberg.types import NestedField

from core.catalog import Catalog


class TestDeleteRows:
    """Tests for delete_rows method."""

    def setup_method(self):
        """Set up test fixtures."""
        self.catalog = Catalog()

    def test_delete_rows_with_filter(self):
        """Delete rows with a valid filter expression."""
        mock_snapshot_old = MagicMock()
        mock_snapshot_old.snapshot_id = 1000

        mock_snapshot_new = MagicMock()
        mock_snapshot_new.snapshot_id = 1001

        mock_table = MagicMock()
        mock_table.current_snapshot.return_value = mock_snapshot_old

        mock_table_after = MagicMock()
        mock_table_after.current_snapshot.return_value = mock_snapshot_new

        with patch.object(
            self.catalog, 'get_table', side_effect=[mock_table, mock_table_after]
        ):
            result = self.catalog.delete_rows(
                "test.namespace.table",
                "year < 1950",
            )

        assert result["success"] is True
        assert result["operation"] == "delete_rows"
        assert result["filter"] == "year < 1950"
        assert result["previous_snapshot_id"] == 1000
        assert result["snapshot_id"] == 1001
        mock_table.delete.assert_called_once_with(delete_filter="year < 1950")

    def test_delete_rows_empty_filter_fails(self):
        """Delete with empty filter should fail."""
        with pytest.raises(ValueError, match="Filter expression is required"):
            self.catalog.delete_rows("test.namespace.table", "")

    def test_delete_rows_whitespace_filter_fails(self):
        """Delete with whitespace-only filter should fail."""
        with pytest.raises(ValueError, match="Filter expression is required"):
            self.catalog.delete_rows("test.namespace.table", "   ")

    def test_delete_rows_none_filter_fails(self):
        """Delete with None filter should fail."""
        with pytest.raises(ValueError, match="Filter expression is required"):
            self.catalog.delete_rows("test.namespace.table", None)

    def test_delete_rows_complex_filter(self):
        """Delete rows with complex filter expression."""
        mock_snapshot_old = MagicMock()
        mock_snapshot_old.snapshot_id = 2000

        mock_snapshot_new = MagicMock()
        mock_snapshot_new.snapshot_id = 2001

        mock_table = MagicMock()
        mock_table.current_snapshot.return_value = mock_snapshot_old

        mock_table_after = MagicMock()
        mock_table_after.current_snapshot.return_value = mock_snapshot_new

        complex_filter = "status = 'deleted' AND updated_at < '2020-01-01'"

        with patch.object(
            self.catalog, 'get_table', side_effect=[mock_table, mock_table_after]
        ):
            result = self.catalog.delete_rows(
                "test.namespace.table",
                complex_filter,
            )

        assert result["success"] is True
        assert result["filter"] == complex_filter
        mock_table.delete.assert_called_once_with(delete_filter=complex_filter)

    def test_delete_rows_no_previous_snapshot(self):
        """Delete rows from table with no previous snapshot."""
        mock_snapshot_new = MagicMock()
        mock_snapshot_new.snapshot_id = 3001

        mock_table = MagicMock()
        mock_table.current_snapshot.return_value = None  # No previous snapshot

        mock_table_after = MagicMock()
        mock_table_after.current_snapshot.return_value = mock_snapshot_new

        with patch.object(
            self.catalog, 'get_table', side_effect=[mock_table, mock_table_after]
        ):
            result = self.catalog.delete_rows(
                "test.namespace.table",
                "id = 1",
            )

        assert result["success"] is True
        assert result["previous_snapshot_id"] is None
        assert result["snapshot_id"] == 3001


class TestOverwriteFiltered:
    """Tests for overwrite_filtered method."""

    def setup_method(self):
        """Set up test fixtures."""
        self.catalog = Catalog()

    def test_overwrite_filtered_basic(self):
        """Overwrite rows with new data."""
        mock_snapshot_old = MagicMock()
        mock_snapshot_old.snapshot_id = 4000

        mock_snapshot_new = MagicMock()
        mock_snapshot_new.snapshot_id = 4001

        mock_table = MagicMock()
        mock_table.current_snapshot.return_value = mock_snapshot_old

        mock_table_after = MagicMock()
        mock_table_after.current_snapshot.return_value = mock_snapshot_new

        # Create test data
        arrow_data = pa.Table.from_pydict({
            "id": [1, 2, 3],
            "name": ["Alice", "Bob", "Charlie"],
        })

        with patch.object(
            self.catalog, 'get_table', side_effect=[mock_table, mock_table_after]
        ):
            result = self.catalog.overwrite_filtered(
                "test.namespace.table",
                arrow_data,
                "region = 'us-west'",
            )

        assert result["success"] is True
        assert result["operation"] == "overwrite_filtered"
        assert result["filter"] == "region = 'us-west'"
        assert result["rows_written"] == 3
        assert result["previous_snapshot_id"] == 4000
        assert result["snapshot_id"] == 4001
        mock_table.overwrite.assert_called_once()

    def test_overwrite_empty_filter_fails(self):
        """Overwrite with empty filter should fail."""
        arrow_data = pa.Table.from_pydict({"id": [1]})

        with pytest.raises(ValueError, match="Filter expression is required"):
            self.catalog.overwrite_filtered(
                "test.namespace.table",
                arrow_data,
                "",
            )

    def test_overwrite_whitespace_filter_fails(self):
        """Overwrite with whitespace-only filter should fail."""
        arrow_data = pa.Table.from_pydict({"id": [1]})

        with pytest.raises(ValueError, match="Filter expression is required"):
            self.catalog.overwrite_filtered(
                "test.namespace.table",
                arrow_data,
                "   ",
            )

    def test_overwrite_filtered_with_empty_data(self):
        """Overwrite with empty data (effectively delete)."""
        mock_snapshot_old = MagicMock()
        mock_snapshot_old.snapshot_id = 5000

        mock_snapshot_new = MagicMock()
        mock_snapshot_new.snapshot_id = 5001

        mock_table = MagicMock()
        mock_table.current_snapshot.return_value = mock_snapshot_old

        mock_table_after = MagicMock()
        mock_table_after.current_snapshot.return_value = mock_snapshot_new

        # Empty data table
        arrow_data = pa.Table.from_pydict({
            "id": [],
            "name": [],
        })

        with patch.object(
            self.catalog, 'get_table', side_effect=[mock_table, mock_table_after]
        ):
            result = self.catalog.overwrite_filtered(
                "test.namespace.table",
                arrow_data,
                "status = 'archived'",
            )

        assert result["success"] is True
        assert result["rows_written"] == 0

    def test_overwrite_filtered_large_data(self):
        """Overwrite with larger dataset."""
        mock_snapshot_old = MagicMock()
        mock_snapshot_old.snapshot_id = 6000

        mock_snapshot_new = MagicMock()
        mock_snapshot_new.snapshot_id = 6001

        mock_table = MagicMock()
        mock_table.current_snapshot.return_value = mock_snapshot_old

        mock_table_after = MagicMock()
        mock_table_after.current_snapshot.return_value = mock_snapshot_new

        # Create larger test data
        num_rows = 10000
        arrow_data = pa.Table.from_pydict({
            "id": list(range(num_rows)),
            "value": [f"value_{i}" for i in range(num_rows)],
            "score": [float(i) / 100 for i in range(num_rows)],
        })

        with patch.object(
            self.catalog, 'get_table', side_effect=[mock_table, mock_table_after]
        ):
            result = self.catalog.overwrite_filtered(
                "test.namespace.table",
                arrow_data,
                "batch_id = 'batch_001'",
            )

        assert result["success"] is True
        assert result["rows_written"] == num_rows


class TestRowOperationsIntegration:
    """Integration-style tests for row operations (still mocked but testing flows)."""

    def setup_method(self):
        """Set up test fixtures."""
        self.catalog = Catalog()

    def test_delete_then_overwrite_flow(self):
        """Test typical delete-then-insert workflow."""
        # First delete
        mock_snapshot_1 = MagicMock()
        mock_snapshot_1.snapshot_id = 7000

        mock_snapshot_2 = MagicMock()
        mock_snapshot_2.snapshot_id = 7001

        mock_table_1 = MagicMock()
        mock_table_1.current_snapshot.return_value = mock_snapshot_1

        mock_table_2 = MagicMock()
        mock_table_2.current_snapshot.return_value = mock_snapshot_2

        with patch.object(
            self.catalog, 'get_table', side_effect=[mock_table_1, mock_table_2]
        ):
            delete_result = self.catalog.delete_rows(
                "test.namespace.table",
                "date = '2024-01-01'",
            )

        assert delete_result["success"] is True
        assert delete_result["previous_snapshot_id"] == 7000
        assert delete_result["snapshot_id"] == 7001

        # Then overwrite with new data
        mock_snapshot_3 = MagicMock()
        mock_snapshot_3.snapshot_id = 7002

        mock_table_3 = MagicMock()
        mock_table_3.current_snapshot.return_value = mock_snapshot_2

        mock_table_4 = MagicMock()
        mock_table_4.current_snapshot.return_value = mock_snapshot_3

        arrow_data = pa.Table.from_pydict({
            "id": [100, 101, 102],
            "date": ["2024-01-01", "2024-01-01", "2024-01-01"],
            "value": [10, 20, 30],
        })

        with patch.object(
            self.catalog, 'get_table', side_effect=[mock_table_3, mock_table_4]
        ):
            overwrite_result = self.catalog.overwrite_filtered(
                "test.namespace.table",
                arrow_data,
                "date = '2024-01-01'",
            )

        assert overwrite_result["success"] is True
        assert overwrite_result["rows_written"] == 3
        assert overwrite_result["snapshot_id"] == 7002
