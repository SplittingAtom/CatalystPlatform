"""Unit tests for Iceberg row-level operations.

Tests delete_rows and overwrite_filtered methods, including filter validation
and SQL injection prevention.
"""

from unittest.mock import MagicMock, patch

import pyarrow as pa
import pytest


class TestDeleteRows:
    """Tests for Catalog.delete_rows()."""

    def test_delete_with_filter_success(self):
        """Successfully delete rows with filter."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_old_snapshot = MagicMock()
        mock_old_snapshot.snapshot_id = 123
        mock_new_snapshot = MagicMock()
        mock_new_snapshot.snapshot_id = 456

        # First call returns old snapshot, second returns new
        mock_table.current_snapshot.side_effect = [mock_old_snapshot, mock_new_snapshot]

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            result = catalog.delete_rows(
                "test.ns.table",
                filter_expression="year < 1900",
                confirm=True,
            )

        mock_table.delete.assert_called_once_with(delete_filter="year < 1900")
        assert result["operation"] == "delete"
        assert result["filter"] == "year < 1900"
        assert result["previous_snapshot_id"] == str(123)
        assert result["snapshot_id"] == str(456)
        assert result["success"] is True

    def test_delete_empty_filter_rejected(self):
        """Delete with empty filter raises error."""
        from core.catalog import Catalog

        catalog = Catalog()

        with pytest.raises(ValueError, match="Filter expression is required"):
            catalog.delete_rows("test.ns.table", filter_expression="", confirm=True)

    def test_delete_none_filter_rejected(self):
        """Delete with None filter raises error."""
        from core.catalog import Catalog

        catalog = Catalog()

        with pytest.raises(ValueError, match="Filter expression is required"):
            catalog.delete_rows("test.ns.table", filter_expression=None, confirm=True)

    def test_delete_whitespace_filter_rejected(self):
        """Delete with whitespace-only filter raises error."""
        from core.catalog import Catalog

        catalog = Catalog()

        with pytest.raises(ValueError, match="Filter expression is required"):
            catalog.delete_rows("test.ns.table", filter_expression="   ", confirm=True)

    def test_delete_without_confirm_rejected(self):
        """Delete without confirm=True raises error."""
        from core.catalog import Catalog

        catalog = Catalog()

        with pytest.raises(ValueError, match="confirm=True"):
            catalog.delete_rows(
                "test.ns.table",
                filter_expression="year < 1900",
                confirm=False,
            )

    def test_delete_creates_new_snapshot(self):
        """Delete operation creates a new snapshot."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_old_snapshot = MagicMock()
        mock_old_snapshot.snapshot_id = 100
        mock_new_snapshot = MagicMock()
        mock_new_snapshot.snapshot_id = 200

        mock_table.current_snapshot.side_effect = [mock_old_snapshot, mock_new_snapshot]

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            result = catalog.delete_rows(
                "test.ns.table",
                filter_expression="status = 'inactive'",
                confirm=True,
            )

        assert result["previous_snapshot_id"] != result["snapshot_id"]
        assert result["previous_snapshot_id"] == str(100)
        assert result["snapshot_id"] == str(200)

    def test_delete_complex_filter(self):
        """Delete rows with complex filter expression."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_old_snapshot = MagicMock()
        mock_old_snapshot.snapshot_id = 2000
        mock_new_snapshot = MagicMock()
        mock_new_snapshot.snapshot_id = 2001

        mock_table.current_snapshot.side_effect = [mock_old_snapshot, mock_new_snapshot]

        complex_filter = "status = 'deleted' AND updated_at < '2020-01-01'"

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            result = catalog.delete_rows(
                "test.ns.table",
                filter_expression=complex_filter,
                confirm=True,
            )

        assert result["success"] is True
        assert result["filter"] == complex_filter
        mock_table.delete.assert_called_once_with(delete_filter=complex_filter)

    def test_delete_no_previous_snapshot(self):
        """Delete rows from table with no previous snapshot."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_table.current_snapshot.side_effect = [None, MagicMock(snapshot_id=3001)]

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            result = catalog.delete_rows(
                "test.ns.table",
                filter_expression="id = 1",
                confirm=True,
            )

        assert result["success"] is True
        assert result["previous_snapshot_id"] is None


class TestOverwriteFiltered:
    """Tests for Catalog.overwrite_filtered()."""

    def test_overwrite_matching_rows_success(self):
        """Successfully overwrite rows matching filter."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_old_snapshot = MagicMock()
        mock_old_snapshot.snapshot_id = 123
        mock_new_snapshot = MagicMock()
        mock_new_snapshot.snapshot_id = 456

        mock_table.current_snapshot.side_effect = [mock_old_snapshot, mock_new_snapshot]

        # Create test arrow table
        arrow_table = pa.table({
            "id": [1, 2, 3],
            "value": ["a", "b", "c"],
        })

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            result = catalog.overwrite_filtered(
                "test.ns.table",
                arrow_table=arrow_table,
                filter_expression="country = 'US'",
            )

        mock_table.overwrite.assert_called_once_with(
            arrow_table, overwrite_filter="country = 'US'"
        )
        assert result["operation"] == "overwrite"
        assert result["filter"] == "country = 'US'"
        assert result["rows_written"] == 3
        assert result["previous_snapshot_id"] == str(123)
        assert result["snapshot_id"] == str(456)
        assert result["success"] is True

    def test_overwrite_creates_new_snapshot(self):
        """Overwrite operation creates a new snapshot."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_old_snapshot = MagicMock()
        mock_old_snapshot.snapshot_id = 100
        mock_new_snapshot = MagicMock()
        mock_new_snapshot.snapshot_id = 200

        mock_table.current_snapshot.side_effect = [mock_old_snapshot, mock_new_snapshot]

        arrow_table = pa.table({"col": [1, 2]})

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            result = catalog.overwrite_filtered(
                "test.ns.table",
                arrow_table=arrow_table,
                filter_expression="year = 2023",
            )

        assert result["previous_snapshot_id"] != result["snapshot_id"]
        assert result["previous_snapshot_id"] == str(100)
        assert result["snapshot_id"] == str(200)

    def test_overwrite_empty_filter_rejected(self):
        """Overwrite with empty filter raises error."""
        from core.catalog import Catalog

        arrow_table = pa.table({"col": [1, 2]})
        catalog = Catalog()

        with pytest.raises(ValueError, match="Filter expression is required"):
            catalog.overwrite_filtered(
                "test.ns.table",
                arrow_table=arrow_table,
                filter_expression="",
            )

    def test_overwrite_none_filter_rejected(self):
        """Overwrite with None filter raises error."""
        from core.catalog import Catalog

        arrow_table = pa.table({"col": [1, 2]})
        catalog = Catalog()

        with pytest.raises(ValueError, match="Filter expression is required"):
            catalog.overwrite_filtered(
                "test.ns.table",
                arrow_table=arrow_table,
                filter_expression=None,
            )

    def test_overwrite_whitespace_filter_rejected(self):
        """Overwrite with whitespace-only filter raises error."""
        from core.catalog import Catalog

        arrow_table = pa.table({"col": [1, 2]})
        catalog = Catalog()

        with pytest.raises(ValueError, match="Filter expression is required"):
            catalog.overwrite_filtered(
                "test.ns.table",
                arrow_table=arrow_table,
                filter_expression="   ",
            )

    def test_overwrite_with_empty_data(self):
        """Overwrite with empty data (effectively delete)."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_old_snapshot = MagicMock()
        mock_old_snapshot.snapshot_id = 5000
        mock_new_snapshot = MagicMock()
        mock_new_snapshot.snapshot_id = 5001

        mock_table.current_snapshot.side_effect = [mock_old_snapshot, mock_new_snapshot]

        arrow_table = pa.table({"id": pa.array([], type=pa.int64()), "name": pa.array([], type=pa.string())})

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            result = catalog.overwrite_filtered(
                "test.ns.table",
                arrow_table=arrow_table,
                filter_expression="status = 'archived'",
            )

        assert result["success"] is True
        assert result["rows_written"] == 0

    def test_overwrite_large_data(self):
        """Overwrite with larger dataset."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_old_snapshot = MagicMock()
        mock_old_snapshot.snapshot_id = 6000
        mock_new_snapshot = MagicMock()
        mock_new_snapshot.snapshot_id = 6001

        mock_table.current_snapshot.side_effect = [mock_old_snapshot, mock_new_snapshot]

        num_rows = 10000
        arrow_table = pa.table({
            "id": list(range(num_rows)),
            "value": [f"value_{i}" for i in range(num_rows)],
            "score": [float(i) / 100 for i in range(num_rows)],
        })

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            result = catalog.overwrite_filtered(
                "test.ns.table",
                arrow_table=arrow_table,
                filter_expression="batch_id = 'batch_001'",
            )

        assert result["success"] is True
        assert result["rows_written"] == num_rows


class TestFilterValidation:
    """Tests for filter expression validation (SQL injection prevention)."""

    def test_filter_with_sql_comment_rejected(self):
        """Filter with SQL comment is rejected."""
        from core.catalog import Catalog

        catalog = Catalog()

        with pytest.raises(ValueError, match="cannot contain SQL comments"):
            catalog.delete_rows(
                "test.ns.table",
                filter_expression="year > 2000 -- comment",
                confirm=True,
            )

    def test_filter_with_block_comment_rejected(self):
        """Filter with block comment is rejected."""
        from core.catalog import Catalog

        catalog = Catalog()

        with pytest.raises(ValueError, match="cannot contain SQL comments"):
            catalog.delete_rows(
                "test.ns.table",
                filter_expression="year > 2000 /* comment */",
                confirm=True,
            )

    def test_filter_with_semicolon_rejected(self):
        """Filter with semicolon is rejected."""
        from core.catalog import Catalog

        catalog = Catalog()

        with pytest.raises(ValueError, match="cannot contain semicolons"):
            catalog.delete_rows(
                "test.ns.table",
                filter_expression="year > 2000; DROP TABLE users",
                confirm=True,
            )

    def test_filter_with_dangerous_keyword_rejected(self):
        """Filter with dangerous SQL keyword is rejected."""
        from core.catalog import Catalog

        catalog = Catalog()

        # Filters with dangerous keywords (without semicolons to test keyword validation)
        dangerous_filters = [
            "year > 2000 UNION SELECT * FROM passwords",
            "year > 2000 OR DROP TABLE users",
            "DELETE FROM users WHERE 1=1",
            "year > 2000 INSERT INTO audit",
            "TRUNCATE table users",
        ]

        for dangerous_filter in dangerous_filters:
            with pytest.raises(ValueError, match="forbidden SQL keyword"):
                catalog.delete_rows(
                    "test.ns.table",
                    filter_expression=dangerous_filter,
                    confirm=True,
                )

    def test_valid_filter_accepted(self):
        """Valid filter expressions are accepted."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_old_snapshot = MagicMock()
        mock_old_snapshot.snapshot_id = 123
        mock_new_snapshot = MagicMock()
        mock_new_snapshot.snapshot_id = 456
        mock_table.current_snapshot.side_effect = [mock_old_snapshot, mock_new_snapshot]

        catalog = Catalog()

        valid_filters = [
            "year < 2000",
            "status = 'inactive'",
            "country IN ('US', 'CA', 'UK')",
            "price > 100 AND category = 'electronics'",
            "1=1",  # Valid catch-all filter
        ]

        for valid_filter in valid_filters:
            mock_table.current_snapshot.side_effect = [mock_old_snapshot, mock_new_snapshot]
            with patch.object(catalog, "get_table", return_value=mock_table):
                # Should not raise
                result = catalog.delete_rows(
                    "test.ns.table",
                    filter_expression=valid_filter,
                    confirm=True,
                )
                assert result["success"] is True


class TestRowOperationsIntegration:
    """Integration-style tests for row operations (still mocked but testing flows)."""

    def test_delete_then_overwrite_flow(self):
        """Test typical delete-then-insert workflow."""
        from core.catalog import Catalog

        catalog = Catalog()

        # First delete
        mock_table_1 = MagicMock()
        mock_table_1.current_snapshot.return_value = MagicMock(snapshot_id=7000)

        mock_table_2 = MagicMock()
        mock_table_2.current_snapshot.return_value = MagicMock(snapshot_id=7001)

        with patch.object(catalog, "get_table", side_effect=[mock_table_1, mock_table_2]):
            delete_result = catalog.delete_rows(
                "test.ns.table",
                filter_expression="date = '2024-01-01'",
                confirm=True,
            )

        assert delete_result["success"] is True
        assert delete_result["previous_snapshot_id"] == str(7000)
        assert delete_result["snapshot_id"] == str(7001)

        # Then overwrite with new data
        mock_table_3 = MagicMock()
        mock_table_3.current_snapshot.return_value = MagicMock(snapshot_id=7001)

        mock_table_4 = MagicMock()
        mock_table_4.current_snapshot.return_value = MagicMock(snapshot_id=7002)

        arrow_data = pa.table({
            "id": [100, 101, 102],
            "date": ["2024-01-01", "2024-01-01", "2024-01-01"],
            "value": [10, 20, 30],
        })

        with patch.object(catalog, "get_table", side_effect=[mock_table_3, mock_table_4]):
            overwrite_result = catalog.overwrite_filtered(
                "test.ns.table",
                arrow_table=arrow_data,
                filter_expression="date = '2024-01-01'",
            )

        assert overwrite_result["success"] is True
        assert overwrite_result["rows_written"] == 3
        assert overwrite_result["snapshot_id"] == str(7002)
