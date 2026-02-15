"""Unit tests for Fusion Tables query integration.

Tests schema alignment, fusion identifier loading, and list_all_identifiers.
"""

from unittest.mock import MagicMock, patch

import pyarrow as pa
import pytest

from core.query import _align_arrow_schema, _get_fusion_identifiers


class TestAlignArrowSchema:
    """Test _align_arrow_schema hot→cold alignment."""

    def test_matching_schemas(self):
        """When schemas match exactly, table is returned unchanged."""
        schema = pa.schema([
            pa.field("id", pa.int64()),
            pa.field("name", pa.string()),
        ])
        hot = pa.table({"id": [1, 2], "name": ["a", "b"]}, schema=schema)

        result = _align_arrow_schema(hot, schema)

        assert result.schema == schema
        assert result.num_rows == 2
        assert result.column("id").to_pylist() == [1, 2]
        assert result.column("name").to_pylist() == ["a", "b"]

    def test_missing_columns_filled_with_nulls(self):
        """Columns in target but not in hot are filled with nulls."""
        target = pa.schema([
            pa.field("id", pa.int64()),
            pa.field("name", pa.string()),
            pa.field("score", pa.float64()),
        ])
        hot = pa.table({"id": [1, 2], "name": ["a", "b"]})

        result = _align_arrow_schema(hot, target)

        assert result.schema == target
        assert result.num_rows == 2
        assert result.column("score").to_pylist() == [None, None]

    def test_extra_columns_ignored(self):
        """Columns in hot but not in target are dropped."""
        target = pa.schema([
            pa.field("id", pa.int64()),
        ])
        hot = pa.table({"id": [1, 2], "extra": ["x", "y"]})

        result = _align_arrow_schema(hot, target)

        assert result.schema == target
        assert result.num_rows == 2
        assert result.column_names == ["id"]

    def test_column_reordering(self):
        """Columns are reordered to match target schema."""
        target = pa.schema([
            pa.field("name", pa.string()),
            pa.field("id", pa.int64()),
        ])
        hot = pa.table({"id": [1, 2], "name": ["a", "b"]})

        result = _align_arrow_schema(hot, target)

        assert result.schema == target
        assert result.column_names == ["name", "id"]

    def test_type_casting(self):
        """Types are cast to match the target schema."""
        target = pa.schema([
            pa.field("value", pa.float64()),
        ])
        hot = pa.table({"value": pa.array([1, 2, 3], type=pa.int64())})

        result = _align_arrow_schema(hot, target)

        assert result.schema == target
        assert result.column("value").to_pylist() == [1.0, 2.0, 3.0]

    def test_incompatible_cast_fills_nulls(self):
        """When casting fails, column is filled with nulls."""
        target = pa.schema([
            pa.field("ts", pa.timestamp("us")),
        ])
        hot = pa.table({"ts": ["not-a-timestamp", "also-not"]})

        result = _align_arrow_schema(hot, target)

        assert result.schema == target
        assert result.column("ts").to_pylist() == [None, None]

    def test_empty_hot_table(self):
        """Empty hot table produces empty result with target schema."""
        target = pa.schema([
            pa.field("id", pa.int64()),
            pa.field("name", pa.string()),
        ])
        hot = pa.table({"id": pa.array([], type=pa.int64())})

        result = _align_arrow_schema(hot, target)

        assert result.schema == target
        assert result.num_rows == 0


class TestGetFusionIdentifiers:
    """Test _get_fusion_identifiers() helper."""

    @patch("config.settings.is_feature_enabled", return_value=False)
    def test_feature_flag_off(self, mock_flag):
        """Returns empty dict when fusion_enabled is off."""
        result = _get_fusion_identifiers()
        assert result == {}

    @patch("config.settings.is_feature_enabled", return_value=True)
    @patch("config.settings.get_catalog_db_uri", return_value=None)
    def test_no_db_uri(self, mock_uri, mock_flag):
        """Returns empty dict when catalog DB URI is not configured."""
        result = _get_fusion_identifiers()
        assert result == {}

    @patch("config.settings.is_feature_enabled", return_value=True)
    @patch("config.settings.get_catalog_db_uri", return_value="postgresql://test")
    @patch("core.fusion_repository.FusionRepository.list_all_identifiers")
    def test_normal_operation(self, mock_list, mock_uri, mock_flag):
        """Returns lowercased identifiers from repository."""
        mock_list.return_value = {
            "Baseball.MLB.batting": "/data/hot/baseball/mlb/batting",
            "Sales.Q1.orders": "/data/hot/sales/q1/orders",
        }

        result = _get_fusion_identifiers()

        assert "baseball.mlb.batting" in result
        assert "sales.q1.orders" in result
        assert result["baseball.mlb.batting"] == "/data/hot/baseball/mlb/batting"

    @patch("config.settings.is_feature_enabled", side_effect=Exception("DB down"))
    def test_exception_returns_empty(self, mock_flag):
        """Returns empty dict on any exception (fail-safe)."""
        result = _get_fusion_identifiers()
        assert result == {}


class TestListAllIdentifiers:
    """Test FusionRepository.list_all_identifiers()."""

    def test_returns_correct_mapping(self):
        """Verify the method constructs catalog.namespace.table keys."""
        from core.fusion_repository import FusionRepository

        repo = FusionRepository.__new__(FusionRepository)

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            {
                "catalog_name": "baseball",
                "namespace": "mlb",
                "table_name": "batting",
                "hot_tier_path": "/data/hot/baseball/mlb/batting",
            },
            {
                "catalog_name": "sales",
                "namespace": "q1",
                "table_name": "orders",
                "hot_tier_path": "/data/hot/sales/q1/orders",
            },
        ]
        mock_cursor.__enter__ = MagicMock(return_value=mock_cursor)
        mock_cursor.__exit__ = MagicMock(return_value=False)

        with patch.object(repo, "_get_cursor", return_value=mock_cursor):
            result = repo.list_all_identifiers()

        assert result == {
            "baseball.mlb.batting": "/data/hot/baseball/mlb/batting",
            "sales.q1.orders": "/data/hot/sales/q1/orders",
        }

    def test_empty_table(self):
        """Returns empty dict when no fusion tables exist."""
        from core.fusion_repository import FusionRepository

        repo = FusionRepository.__new__(FusionRepository)

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_cursor.__enter__ = MagicMock(return_value=mock_cursor)
        mock_cursor.__exit__ = MagicMock(return_value=False)

        with patch.object(repo, "_get_cursor", return_value=mock_cursor):
            result = repo.list_all_identifiers()

        assert result == {}
