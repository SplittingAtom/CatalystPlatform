"""Unit tests for Iceberg schema evolution support.

Tests add_column, drop_column, rename_column, update_column, reorder_column,
and get_schema_history methods.
"""

from unittest.mock import MagicMock, patch

import pytest


class TestAllowedTypeWidenings:
    """Tests for the ALLOWED_TYPE_WIDENINGS constant."""

    def test_int_to_long_allowed(self):
        """Int to long widening is allowed."""
        from core.catalog import ALLOWED_TYPE_WIDENINGS
        assert ("int", "long") in ALLOWED_TYPE_WIDENINGS

    def test_integer_to_long_allowed(self):
        """Integer to long widening is allowed."""
        from core.catalog import ALLOWED_TYPE_WIDENINGS
        assert ("integer", "long") in ALLOWED_TYPE_WIDENINGS

    def test_float_to_double_allowed(self):
        """Float to double widening is allowed."""
        from core.catalog import ALLOWED_TYPE_WIDENINGS
        assert ("float", "double") in ALLOWED_TYPE_WIDENINGS


class TestValidateColumnName:
    """Tests for _validate_column_name method."""

    def test_valid_column_names(self):
        """Valid column names should not raise."""
        from core.catalog import Catalog
        catalog = Catalog()
        valid_names = ["foo", "bar123", "my_column", "a", "abc_def_123"]
        for name in valid_names:
            catalog._validate_column_name(name)  # Should not raise

    def test_invalid_uppercase(self):
        """Uppercase letters should be rejected."""
        from core.catalog import Catalog
        catalog = Catalog()
        with pytest.raises(ValueError, match="must be lowercase"):
            catalog._validate_column_name("Foo")

    def test_invalid_starts_with_number(self):
        """Names starting with numbers should be rejected."""
        from core.catalog import Catalog
        catalog = Catalog()
        with pytest.raises(ValueError, match="start with a letter"):
            catalog._validate_column_name("123foo")

    def test_invalid_starts_with_underscore(self):
        """Names starting with underscore should be rejected."""
        from core.catalog import Catalog
        catalog = Catalog()
        with pytest.raises(ValueError, match="start with a letter"):
            catalog._validate_column_name("_foo")

    def test_invalid_special_chars(self):
        """Special characters should be rejected."""
        from core.catalog import Catalog
        catalog = Catalog()
        with pytest.raises(ValueError, match="only letters, numbers, and underscores"):
            catalog._validate_column_name("foo-bar")

    def test_invalid_spaces(self):
        """Spaces should be rejected."""
        from core.catalog import Catalog
        catalog = Catalog()
        with pytest.raises(ValueError, match="only letters, numbers, and underscores"):
            catalog._validate_column_name("foo bar")


class TestAddColumn:
    """Tests for Catalog.add_column()."""

    def test_add_column_success(self):
        """Successfully add a new column."""
        from core.catalog import Catalog

        # Create mocks
        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "existing_col"
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with patch.object(
                catalog,
                "get_table_schema",
                return_value=[
                    {"name": "existing_col", "type": "string", "nullable": True, "field_id": 1},
                    {"name": "new_col", "type": "string", "nullable": True, "field_id": 2},
                ],
            ):
                result = catalog.add_column(
                    "test.ns.table",
                    column_name="new_col",
                    data_type="string",
                )

        assert len(result) == 2
        mock_update.add_column.assert_called_once()

    def test_add_column_duplicate_rejected(self):
        """Adding duplicate column name raises error."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "existing_col"
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with pytest.raises(ValueError, match="already exists"):
                catalog.add_column(
                    "test.ns.table",
                    column_name="existing_col",
                    data_type="string",
                )

    def test_add_column_invalid_type(self):
        """Adding column with invalid type raises error."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_schema.fields = []
        mock_table.schema.return_value = mock_schema

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with pytest.raises(ValueError, match="Unknown data type"):
                catalog.add_column(
                    "test.ns.table",
                    column_name="new_col",
                    data_type="invalid_type",
                )

    def test_add_column_with_positioning(self):
        """Add column positioned after another column."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "existing_col"
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with patch.object(catalog, "get_table_schema", return_value=[]):
                catalog.add_column(
                    "test.ns.table",
                    column_name="new_col",
                    data_type="string",
                    after="existing_col",
                )

        mock_update.add_column.assert_called_once()
        mock_update.move_after.assert_called_once_with("new_col", "existing_col")

    def test_add_column_after_nonexistent_rejected(self):
        """Adding column after non-existent column raises error."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "existing_col"
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with pytest.raises(ValueError, match="not found"):
                catalog.add_column(
                    "test.ns.table",
                    column_name="new_col",
                    data_type="string",
                    after="nonexistent_col",
                )

    def test_add_column_invalid_name_format_rejected(self):
        """Adding column with invalid name format raises error."""
        from core.catalog import Catalog

        catalog = Catalog()

        invalid_names = [
            "InvalidCaps",
            "123startswithnumber",
            "_startsunderscore",
            "has-dash",
            "has space",
            "has.dot",
        ]

        for invalid_name in invalid_names:
            with pytest.raises(ValueError, match="Invalid column name"):
                catalog.add_column(
                    "test.ns.table",
                    column_name=invalid_name,
                    data_type="string",
                )


class TestDropColumn:
    """Tests for Catalog.drop_column()."""

    def test_drop_column_success(self):
        """Successfully drop a column."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "col_to_drop"
        mock_field.field_id = 1
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        mock_spec = MagicMock()
        mock_spec.fields = []  # No partitions
        mock_table.spec.return_value = mock_spec

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with patch.object(catalog, "get_table_schema", return_value=[]):
                catalog.drop_column("test.ns.table", "col_to_drop")

        mock_update.delete_column.assert_called_once_with("col_to_drop")

    def test_drop_column_nonexistent_rejected(self):
        """Dropping non-existent column raises error."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_schema.fields = []
        mock_table.schema.return_value = mock_schema

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with pytest.raises(ValueError, match="not found"):
                catalog.drop_column("test.ns.table", "nonexistent_col")

    def test_drop_partition_column_rejected(self):
        """Dropping partition column raises error."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "partition_col"
        mock_field.field_id = 1
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        # Set up partition spec that references this column
        mock_partition_field = MagicMock()
        mock_partition_field.source_id = 1  # Same as partition_col's field_id
        mock_spec = MagicMock()
        mock_spec.fields = [mock_partition_field]
        mock_table.spec.return_value = mock_spec

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with pytest.raises(ValueError, match="partition"):
                catalog.drop_column("test.ns.table", "partition_col")


class TestRenameColumn:
    """Tests for Catalog.rename_column()."""

    def test_rename_column_success(self):
        """Successfully rename a column."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "old_name"
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with patch.object(catalog, "get_table_schema", return_value=[]):
                catalog.rename_column("test.ns.table", "old_name", "new_name")

        mock_update.rename_column.assert_called_once_with("old_name", "new_name")

    def test_rename_column_existing_name_rejected(self):
        """Renaming to existing column name raises error."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field1 = MagicMock()
        mock_field1.name = "old_name"
        mock_field2 = MagicMock()
        mock_field2.name = "existing_name"
        mock_schema.fields = [mock_field1, mock_field2]
        mock_table.schema.return_value = mock_schema

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with pytest.raises(ValueError, match="already exists"):
                catalog.rename_column("test.ns.table", "old_name", "existing_name")

    def test_rename_column_invalid_format_rejected(self):
        """Renaming with invalid name format raises error."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "old_name"
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with pytest.raises(ValueError, match="Invalid column name"):
                catalog.rename_column("test.ns.table", "old_name", "Invalid-Name")


class TestUpdateColumn:
    """Tests for Catalog.update_column()."""

    def test_widen_int_to_long(self):
        """Successfully widen int to long."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "int_col"
        mock_field.field_type = MagicMock()
        mock_field.field_type.__str__ = MagicMock(return_value="int")
        mock_field.required = False
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with patch.object(catalog, "get_table_schema", return_value=[]):
                catalog.update_column("test.ns.table", "int_col", new_type="long")

        mock_update.update_column.assert_called()

    def test_widen_float_to_double(self):
        """Successfully widen float to double."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "float_col"
        mock_field.field_type = MagicMock()
        mock_field.field_type.__str__ = MagicMock(return_value="float")
        mock_field.required = False
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with patch.object(catalog, "get_table_schema", return_value=[]):
                catalog.update_column("test.ns.table", "float_col", new_type="double")

        mock_update.update_column.assert_called()

    def test_narrow_type_rejected(self):
        """Narrowing type (long to int) raises error."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "long_col"
        mock_field.field_type = MagicMock()
        mock_field.field_type.__str__ = MagicMock(return_value="long")
        mock_field.required = False
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with pytest.raises(ValueError, match="Only type widening is allowed"):
                catalog.update_column("test.ns.table", "long_col", new_type="int")

    def test_update_doc(self):
        """Successfully update column documentation."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "col"
        mock_field.required = False
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with patch.object(catalog, "get_table_schema", return_value=[]):
                catalog.update_column("test.ns.table", "col", doc="New documentation")

        mock_update.update_column.assert_called_with("col", doc="New documentation")

    def test_make_optional(self):
        """Successfully make required column optional."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "required_col"
        mock_field.required = True
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with patch.object(catalog, "get_table_schema", return_value=[]):
                catalog.update_column("test.ns.table", "required_col", make_optional=True)

        mock_update.make_column_optional.assert_called_once_with("required_col")

    def test_update_nonexistent_column_rejected(self):
        """Updating non-existent column raises error."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_schema.fields = []
        mock_table.schema.return_value = mock_schema

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with pytest.raises(ValueError, match="not found"):
                catalog.update_column("test.ns.table", "nonexistent", new_type="long")


class TestReorderColumn:
    """Tests for Catalog.reorder_column()."""

    def test_move_first(self):
        """Successfully move column to first position."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field1 = MagicMock()
        mock_field1.name = "col1"
        mock_field2 = MagicMock()
        mock_field2.name = "col2"
        mock_schema.fields = [mock_field1, mock_field2]
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with patch.object(catalog, "get_table_schema", return_value=[]):
                catalog.reorder_column("test.ns.table", "col2", "first")

        mock_update.move_first.assert_called_once_with("col2")

    def test_move_after(self):
        """Successfully move column after another column."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field1 = MagicMock()
        mock_field1.name = "col1"
        mock_field2 = MagicMock()
        mock_field2.name = "col2"
        mock_field3 = MagicMock()
        mock_field3.name = "col3"
        mock_schema.fields = [mock_field1, mock_field2, mock_field3]
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with patch.object(catalog, "get_table_schema", return_value=[]):
                catalog.reorder_column("test.ns.table", "col1", "after:col2")

        mock_update.move_after.assert_called_once_with("col1", "col2")

    def test_move_after_nonexistent_rejected(self):
        """Moving after non-existent column raises error."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_schema = MagicMock()
        mock_field = MagicMock()
        mock_field.name = "col1"
        mock_schema.fields = [mock_field]
        mock_table.schema.return_value = mock_schema

        mock_update = MagicMock()
        mock_table.update_schema.return_value.__enter__ = MagicMock(return_value=mock_update)
        mock_table.update_schema.return_value.__exit__ = MagicMock(return_value=False)

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            with pytest.raises(ValueError, match="not found"):
                catalog.reorder_column("test.ns.table", "col1", "after:nonexistent")


class TestSchemaHistory:
    """Tests for Catalog.get_schema_history()."""

    def test_initial_schema_version(self):
        """Get schema history with single version."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_metadata = MagicMock()

        mock_field = MagicMock()
        mock_field.field_id = 1
        mock_field.name = "col1"
        mock_field.field_type = MagicMock()
        mock_field.field_type.__str__ = MagicMock(return_value="string")
        mock_field.required = False
        mock_field.doc = None

        mock_schema = MagicMock()
        mock_schema.schema_id = 0
        mock_schema.fields = [mock_field]

        mock_metadata.schemas = [mock_schema]
        mock_table.metadata = mock_metadata

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            result = catalog.get_schema_history("test.ns.table")

        assert len(result) == 1
        assert result[0]["schema_id"] == 0
        assert result[0]["field_count"] == 1
        assert result[0]["fields"][0]["name"] == "col1"

    def test_multiple_schema_versions(self):
        """Get schema history after evolution."""
        from core.catalog import Catalog

        mock_table = MagicMock()
        mock_metadata = MagicMock()

        mock_field1 = MagicMock()
        mock_field1.field_id = 1
        mock_field1.name = "col1"
        mock_field1.field_type = MagicMock()
        mock_field1.field_type.__str__ = MagicMock(return_value="string")
        mock_field1.required = False
        mock_field1.doc = None

        mock_field2 = MagicMock()
        mock_field2.field_id = 2
        mock_field2.name = "col2"
        mock_field2.field_type = MagicMock()
        mock_field2.field_type.__str__ = MagicMock(return_value="long")
        mock_field2.required = False
        mock_field2.doc = "Added later"

        mock_schema1 = MagicMock()
        mock_schema1.schema_id = 0
        mock_schema1.fields = [mock_field1]

        mock_schema2 = MagicMock()
        mock_schema2.schema_id = 1
        mock_schema2.fields = [mock_field1, mock_field2]

        mock_metadata.schemas = [mock_schema1, mock_schema2]
        mock_table.metadata = mock_metadata

        catalog = Catalog()

        with patch.object(catalog, "get_table", return_value=mock_table):
            result = catalog.get_schema_history("test.ns.table")

        assert len(result) == 2
        assert result[0]["schema_id"] == 0
        assert result[0]["field_count"] == 1
        assert result[1]["schema_id"] == 1
        assert result[1]["field_count"] == 2
        assert result[1]["fields"][1]["doc"] == "Added later"
