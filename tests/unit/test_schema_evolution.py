"""Unit tests for schema evolution operations in the Iceberg catalog.

Tests add_column, drop_column, rename_column, update_column, reorder_column,
and get_schema_history methods.
"""

import pytest
from unittest.mock import MagicMock, patch, PropertyMock

from pyiceberg.schema import Schema
from pyiceberg.types import IntegerType, LongType, StringType, FloatType, DoubleType, BooleanType
from pyiceberg.types import NestedField
from pyiceberg.partitioning import PartitionSpec, PartitionField as IcebergPartitionField
from pyiceberg.transforms import IdentityTransform

from core.catalog import Catalog, ALLOWED_TYPE_WIDENINGS


class TestAllowedTypeWidenings:
    """Tests for the ALLOWED_TYPE_WIDENINGS constant."""

    def test_int_to_long_allowed(self):
        """Int to long widening is allowed."""
        assert ("int", "long") in ALLOWED_TYPE_WIDENINGS
        assert isinstance(ALLOWED_TYPE_WIDENINGS[("int", "long")], LongType)

    def test_integer_to_long_allowed(self):
        """Integer to long widening is allowed."""
        assert ("integer", "long") in ALLOWED_TYPE_WIDENINGS
        assert isinstance(ALLOWED_TYPE_WIDENINGS[("integer", "long")], LongType)

    def test_float_to_double_allowed(self):
        """Float to double widening is allowed."""
        assert ("float", "double") in ALLOWED_TYPE_WIDENINGS
        assert isinstance(ALLOWED_TYPE_WIDENINGS[("float", "double")], DoubleType)


class TestValidateColumnName:
    """Tests for _validate_column_name method."""

    def setup_method(self):
        """Set up test fixtures."""
        self.catalog = Catalog()

    def test_valid_column_names(self):
        """Valid column names should not raise."""
        valid_names = ["foo", "bar123", "my_column", "a", "abc_def_123"]
        for name in valid_names:
            self.catalog._validate_column_name(name)  # Should not raise

    def test_invalid_uppercase(self):
        """Uppercase letters should be rejected."""
        with pytest.raises(ValueError, match="must be lowercase"):
            self.catalog._validate_column_name("Foo")

    def test_invalid_starts_with_number(self):
        """Names starting with numbers should be rejected."""
        with pytest.raises(ValueError, match="start with a letter"):
            self.catalog._validate_column_name("123foo")

    def test_invalid_starts_with_underscore(self):
        """Names starting with underscore should be rejected."""
        with pytest.raises(ValueError, match="start with a letter"):
            self.catalog._validate_column_name("_foo")

    def test_invalid_special_chars(self):
        """Special characters should be rejected."""
        with pytest.raises(ValueError, match="only letters, numbers, and underscores"):
            self.catalog._validate_column_name("foo-bar")

    def test_invalid_spaces(self):
        """Spaces should be rejected."""
        with pytest.raises(ValueError, match="only letters, numbers, and underscores"):
            self.catalog._validate_column_name("foo bar")


class TestAddColumn:
    """Tests for add_column method."""

    def setup_method(self):
        """Set up test fixtures."""
        self.catalog = Catalog()

    def test_add_column_basic(self):
        """Add a basic column to an empty position."""
        # Create mock table with schema
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "name", StringType(), required=False),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        # Mock the update_schema context manager
        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        # After update, return updated schema
        updated_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "name", StringType(), required=False),
            NestedField(3, "email", StringType(), required=False),
        )
        mock_table_updated = MagicMock()
        mock_table_updated.schema.return_value = updated_schema

        with patch.object(self.catalog, 'get_table', side_effect=[mock_table, mock_table_updated]):
            result = self.catalog.add_column(
                "test.namespace.table",
                "email",
                "string",
                nullable=True,
            )

        assert result["success"] is True
        assert result["operation"] == "add_column"
        assert result["column_added"] == "email"
        assert len(result["schema"]) == 3
        mock_update.add_column.assert_called_once()

    def test_add_column_with_position(self):
        """Add a column after a specific position."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "name", StringType(), required=False),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        with patch.object(self.catalog, 'get_table', side_effect=[mock_table, mock_table]):
            result = self.catalog.add_column(
                "test.namespace.table",
                "email",
                "string",
                after="id",
            )

        assert result["success"] is True
        mock_update.add_column.assert_called_once()
        mock_update.move_after.assert_called_once_with("email", "id")

    def test_add_column_duplicate_name_fails(self):
        """Adding a column with duplicate name should fail."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "name", StringType(), required=False),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            with pytest.raises(ValueError, match="already exists"):
                self.catalog.add_column("test.namespace.table", "name", "string")

    def test_add_column_invalid_type_fails(self):
        """Adding a column with invalid type should fail."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            with pytest.raises(ValueError, match="Unknown data type"):
                self.catalog.add_column("test.namespace.table", "foo", "unknown_type")

    def test_add_column_invalid_name_fails(self):
        """Adding a column with invalid name should fail."""
        with pytest.raises(ValueError, match="must be lowercase"):
            self.catalog.add_column("test.namespace.table", "InvalidName", "string")

    def test_add_column_after_nonexistent_fails(self):
        """Adding a column after nonexistent column should fail."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            with pytest.raises(ValueError, match="not found"):
                self.catalog.add_column(
                    "test.namespace.table",
                    "email",
                    "string",
                    after="nonexistent",
                )


class TestDropColumn:
    """Tests for drop_column method."""

    def setup_method(self):
        """Set up test fixtures."""
        self.catalog = Catalog()

    def test_drop_column_basic(self):
        """Drop a basic column."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "name", StringType(), required=False),
            NestedField(3, "email", StringType(), required=False),
        )
        mock_spec = PartitionSpec()  # Empty partition spec
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema
        mock_table.spec.return_value = mock_spec

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        # After update, return schema without dropped column
        updated_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "name", StringType(), required=False),
        )
        mock_table_updated = MagicMock()
        mock_table_updated.schema.return_value = updated_schema

        with patch.object(self.catalog, 'get_table', side_effect=[mock_table, mock_table_updated]):
            result = self.catalog.drop_column("test.namespace.table", "email")

        assert result["success"] is True
        assert result["operation"] == "drop_column"
        assert result["column_dropped"] == "email"
        mock_update.delete_column.assert_called_once_with("email")

    def test_drop_column_not_found_fails(self):
        """Dropping nonexistent column should fail."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            with pytest.raises(ValueError, match="not found"):
                self.catalog.drop_column("test.namespace.table", "nonexistent")

    def test_drop_partition_column_fails(self):
        """Dropping a partition column should fail."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "country", StringType(), required=False),
        )
        # Create partition spec that uses field ID 2 (country)
        mock_spec = PartitionSpec(
            IcebergPartitionField(
                source_id=2,
                field_id=1000,
                transform=IdentityTransform(),
                name="country",
            )
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema
        mock_table.spec.return_value = mock_spec

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            with pytest.raises(ValueError, match="used in partitioning"):
                self.catalog.drop_column("test.namespace.table", "country")


class TestRenameColumn:
    """Tests for rename_column method."""

    def setup_method(self):
        """Set up test fixtures."""
        self.catalog = Catalog()

    def test_rename_column_basic(self):
        """Rename a column successfully."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "name", StringType(), required=False),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        # After update
        updated_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "full_name", StringType(), required=False),
        )
        mock_table_updated = MagicMock()
        mock_table_updated.schema.return_value = updated_schema

        with patch.object(self.catalog, 'get_table', side_effect=[mock_table, mock_table_updated]):
            result = self.catalog.rename_column(
                "test.namespace.table",
                "name",
                "full_name",
            )

        assert result["success"] is True
        assert result["operation"] == "rename_column"
        assert result["old_name"] == "name"
        assert result["new_name"] == "full_name"
        mock_update.rename_column.assert_called_once_with("name", "full_name")

    def test_rename_column_not_found_fails(self):
        """Renaming nonexistent column should fail."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            with pytest.raises(ValueError, match="not found"):
                self.catalog.rename_column(
                    "test.namespace.table",
                    "nonexistent",
                    "new_name",
                )

    def test_rename_column_duplicate_name_fails(self):
        """Renaming to existing column name should fail."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "name", StringType(), required=False),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            with pytest.raises(ValueError, match="already exists"):
                self.catalog.rename_column("test.namespace.table", "name", "id")

    def test_rename_column_invalid_name_fails(self):
        """Renaming to invalid name should fail."""
        with pytest.raises(ValueError, match="must be lowercase"):
            self.catalog.rename_column(
                "test.namespace.table",
                "name",
                "InvalidName",
            )


class TestUpdateColumn:
    """Tests for update_column method."""

    def setup_method(self):
        """Set up test fixtures."""
        self.catalog = Catalog()

    def test_update_column_widen_int_to_long(self):
        """Widen int column to long."""
        mock_schema = Schema(
            NestedField(1, "id", IntegerType(), required=True),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        # After update
        updated_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
        )
        mock_table_updated = MagicMock()
        mock_table_updated.schema.return_value = updated_schema

        with patch.object(self.catalog, 'get_table', side_effect=[mock_table, mock_table_updated]):
            result = self.catalog.update_column(
                "test.namespace.table",
                "id",
                new_type="long",
            )

        assert result["success"] is True
        # IntegerType() stringifies to "int"
        assert "type: int → long" in result["changes"]
        mock_update.update_column.assert_called()

    def test_update_column_widen_float_to_double(self):
        """Widen float column to double."""
        mock_schema = Schema(
            NestedField(1, "value", FloatType(), required=False),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        with patch.object(self.catalog, 'get_table', side_effect=[mock_table, mock_table]):
            result = self.catalog.update_column(
                "test.namespace.table",
                "value",
                new_type="double",
            )

        assert result["success"] is True
        assert "type: float → double" in result["changes"]

    def test_update_column_invalid_type_change_fails(self):
        """Invalid type change should fail."""
        mock_schema = Schema(
            NestedField(1, "name", StringType(), required=False),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            with pytest.raises(ValueError, match="Only widening is allowed"):
                self.catalog.update_column(
                    "test.namespace.table",
                    "name",
                    new_type="long",
                )

    def test_update_column_narrowing_fails(self):
        """Narrowing type change should fail."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            with pytest.raises(ValueError, match="Only widening is allowed"):
                self.catalog.update_column(
                    "test.namespace.table",
                    "id",
                    new_type="int",
                )

    def test_update_column_not_found_fails(self):
        """Updating nonexistent column should fail."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            with pytest.raises(ValueError, match="not found"):
                self.catalog.update_column(
                    "test.namespace.table",
                    "nonexistent",
                    new_type="long",
                )

    def test_update_column_make_optional(self):
        """Make a required column optional."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        with patch.object(self.catalog, 'get_table', side_effect=[mock_table, mock_table]):
            result = self.catalog.update_column(
                "test.namespace.table",
                "id",
                make_optional=True,
            )

        assert result["success"] is True
        assert "made optional" in result["changes"]
        mock_update.make_column_optional.assert_called_once_with("id")


class TestReorderColumn:
    """Tests for reorder_column method."""

    def setup_method(self):
        """Set up test fixtures."""
        self.catalog = Catalog()

    def test_reorder_column_first(self):
        """Move column to first position."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "name", StringType(), required=False),
            NestedField(3, "email", StringType(), required=False),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        with patch.object(self.catalog, 'get_table', side_effect=[mock_table, mock_table]):
            result = self.catalog.reorder_column(
                "test.namespace.table",
                "email",
                "first",
            )

        assert result["success"] is True
        assert result["operation"] == "reorder_column"
        assert result["position"] == "first"
        mock_update.move_first.assert_called_once_with("email")

    def test_reorder_column_after(self):
        """Move column after another column."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "name", StringType(), required=False),
            NestedField(3, "email", StringType(), required=False),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        with patch.object(self.catalog, 'get_table', side_effect=[mock_table, mock_table]):
            result = self.catalog.reorder_column(
                "test.namespace.table",
                "email",
                "id",
            )

        assert result["success"] is True
        mock_update.move_after.assert_called_once_with("email", "id")

    def test_reorder_column_not_found_fails(self):
        """Reordering nonexistent column should fail."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            with pytest.raises(ValueError, match="not found"):
                self.catalog.reorder_column(
                    "test.namespace.table",
                    "nonexistent",
                    "first",
                )

    def test_reorder_column_invalid_position_fails(self):
        """Reordering to invalid position should fail."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "name", StringType(), required=False),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            with pytest.raises(ValueError, match="Invalid position"):
                self.catalog.reorder_column(
                    "test.namespace.table",
                    "name",
                    "nonexistent_column",
                )

    def test_reorder_column_after_self_fails(self):
        """Moving column after itself should fail."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "name", StringType(), required=False),
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            with pytest.raises(ValueError, match="Cannot move column after itself"):
                self.catalog.reorder_column(
                    "test.namespace.table",
                    "name",
                    "name",
                )


class TestGetSchemaHistory:
    """Tests for get_schema_history method."""

    def setup_method(self):
        """Set up test fixtures."""
        self.catalog = Catalog()

    def test_schema_history(self):
        """Get schema history returns current schema."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True),
            NestedField(2, "name", StringType(), required=False),
            schema_id=1,
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            result = self.catalog.get_schema_history("test.namespace.table")

        assert result["table"] == "test.namespace.table"
        assert result["current_schema_id"] == 1
        assert len(result["schema_versions"]) >= 1

        # Current schema should be marked
        current = [s for s in result["schema_versions"] if s.get("is_current")]
        assert len(current) == 1
        assert len(current[0]["fields"]) == 2

    def test_schema_history_includes_field_details(self):
        """Schema history includes complete field information."""
        mock_schema = Schema(
            NestedField(1, "id", LongType(), required=True, doc="Primary key"),
            NestedField(2, "name", StringType(), required=False),
            schema_id=2,
        )
        mock_table = MagicMock()
        mock_table.schema.return_value = mock_schema
        mock_table.metadata = MagicMock()
        mock_table.metadata.schemas = []

        with patch.object(self.catalog, 'get_table', return_value=mock_table):
            result = self.catalog.get_schema_history("test.namespace.table")

        current = result["schema_versions"][0]
        assert current["fields"][0]["field_id"] == 1
        assert current["fields"][0]["name"] == "id"
        assert current["fields"][0]["type"] == "long"
        assert current["fields"][0]["nullable"] is False
        assert current["fields"][0]["doc"] == "Primary key"
