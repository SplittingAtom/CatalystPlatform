"""Unit tests for catalog hierarchy models: Catalog -> Namespace -> Table -> Field."""

import pytest

from models.catalog import Catalog, Namespace, Field, Quality, Table, validate_name


class TestValidateName:
    """Tests for name validation."""

    def test_valid_names(self):
        """Valid names should not raise."""
        valid_names = ["foo", "bar123", "my_table", "a", "abc_def_123"]
        for name in valid_names:
            validate_name(name, "Test")  # Should not raise

    def test_invalid_uppercase(self):
        """Uppercase letters should be rejected."""
        with pytest.raises(ValueError, match="must be lowercase"):
            validate_name("Foo", "Test")

    def test_invalid_starts_with_number(self):
        """Names starting with numbers should be rejected."""
        with pytest.raises(ValueError, match="start with a letter"):
            validate_name("123foo", "Test")

    def test_invalid_starts_with_underscore(self):
        """Names starting with underscore should be rejected."""
        with pytest.raises(ValueError, match="start with a letter"):
            validate_name("_foo", "Test")

    def test_invalid_special_chars(self):
        """Special characters should be rejected."""
        with pytest.raises(ValueError, match="only letters, numbers, and underscores"):
            validate_name("foo-bar", "Test")

    def test_invalid_spaces(self):
        """Spaces should be rejected."""
        with pytest.raises(ValueError, match="only letters, numbers, and underscores"):
            validate_name("foo bar", "Test")


class TestField:
    """Tests for Field model."""

    def test_create_field(self):
        """Create a simple field."""
        field = Field(name="age", data_type="long")
        assert field.name == "age"
        assert field.data_type == "long"
        assert field.nullable is True
        assert field.description is None

    def test_create_field_with_options(self):
        """Create a field with all options."""
        field = Field(name="status", data_type="string", nullable=False, description="User status")
        assert field.name == "status"
        assert field.data_type == "string"
        assert field.nullable is False
        assert field.description == "User status"

    def test_invalid_field_name(self):
        """Invalid field names should raise."""
        with pytest.raises(ValueError):
            Field(name="Invalid", data_type="string")


class TestTable:
    """Tests for Table model."""

    def test_create_empty_table(self):
        """Create a table with no fields."""
        table = Table(name="users")
        assert table.name == "users"
        assert table.fields == []
        assert table.field_names == []

    def test_add_fields(self):
        """Add fields to a table using fluent API."""
        table = (
            Table(name="users")
            .add_field("id", "long", nullable=False)
            .add_field("name", "string")
            .add_field("active", "boolean", nullable=False, description="Is user active")
        )
        assert len(table.fields) == 3
        assert table.field_names == ["id", "name", "active"]

    def test_invalid_table_name(self):
        """Invalid table names should raise."""
        with pytest.raises(ValueError):
            Table(name="UPPERCASE")


class TestNamespace:
    """Tests for Namespace model."""

    def test_create_namespace(self):
        """Create a namespace with a quality tier."""
        namespace = Namespace(name="bronze", quality=Quality.BRONZE)
        assert namespace.name == "bronze"
        assert namespace.quality == Quality.BRONZE
        assert namespace.tables == {}

    def test_add_table(self):
        """Add a table to a namespace."""
        namespace = Namespace(name="silver", quality=Quality.SILVER)
        table = Table(name="users")
        namespace.add_table(table)

        assert "users" in namespace.tables
        assert namespace.get_table("users") == table
        assert namespace.table_names == ["users"]

    def test_invalid_namespace_name(self):
        """Invalid namespace names should raise."""
        with pytest.raises(ValueError):
            Namespace(name="123invalid", quality=Quality.BRONZE)


class TestCatalog:
    """Tests for Catalog model."""

    def test_create_catalog(self):
        """Create an empty catalog."""
        catalog = Catalog(name="baseball")
        assert catalog.name == "baseball"
        assert catalog.namespaces == {}

    def test_add_namespace(self):
        """Add a namespace to a catalog."""
        catalog = Catalog(name="baseball")
        namespace = Namespace(name="bronze", quality=Quality.BRONZE)
        catalog.add_namespace(namespace)

        assert "bronze" in catalog.namespaces
        assert catalog.get_namespace("bronze") == namespace
        assert catalog.namespace_names == ["bronze"]

    def test_invalid_catalog_name(self):
        """Invalid catalog names should raise."""
        with pytest.raises(ValueError):
            Catalog(name="INVALID-NAME")

    def test_full_table_path(self):
        """Get full table path."""
        catalog = Catalog(name="baseball")
        path = catalog.get_full_table_path("bronze", "batting")
        assert path == "baseball.bronze.batting"


class TestQuality:
    """Tests for Quality enum."""

    def test_quality_values(self):
        """Quality enum has expected values."""
        assert Quality.BRONZE.value == "bronze"
        assert Quality.SILVER.value == "silver"
        assert Quality.GOLD.value == "gold"

    def test_quality_from_string(self):
        """Can create Quality from string."""
        assert Quality("bronze") == Quality.BRONZE
        assert Quality("silver") == Quality.SILVER
        assert Quality("gold") == Quality.GOLD


class TestBackwardCompatibility:
    """Tests for backward compatibility aliases."""

    def test_domain_alias(self):
        """Domain should be an alias for Catalog."""
        from models import Domain, Catalog

        assert Domain is Catalog

    def test_database_alias(self):
        """Database should be an alias for Namespace."""
        from models import Database, Namespace

        assert Database is Namespace
