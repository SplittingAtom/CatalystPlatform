"""Unit tests for domain models."""

import pytest

from models.domain import Database, Domain, Field, Quality, Table, validate_name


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

    def test_create_field_with_all_options(self):
        """Create a field with all options."""
        field = Field(
            name="score",
            data_type="double",
            nullable=False,
            description="Player score",
        )
        assert field.name == "score"
        assert field.data_type == "double"
        assert field.nullable is False
        assert field.description == "Player score"

    def test_invalid_field_name(self):
        """Invalid field names should raise."""
        with pytest.raises(ValueError):
            Field(name="Invalid", data_type="string")


class TestTable:
    """Tests for Table model."""

    def test_create_table(self):
        """Create a simple table."""
        table = Table(name="users")
        assert table.name == "users"
        assert table.fields == []
        assert table.field_names == []

    def test_add_field(self):
        """Add fields to a table."""
        table = Table(name="users")
        table.add_field("name", "string")
        table.add_field("age", "long", nullable=False)

        assert len(table.fields) == 2
        assert table.field_names == ["name", "age"]
        assert table.fields[0].name == "name"
        assert table.fields[1].nullable is False

    def test_add_field_chaining(self):
        """Field addition should support chaining."""
        table = (
            Table(name="users")
            .add_field("name", "string")
            .add_field("age", "long")
            .add_field("active", "boolean")
        )
        assert len(table.fields) == 3

    def test_invalid_table_name(self):
        """Invalid table names should raise."""
        with pytest.raises(ValueError):
            Table(name="Users")


class TestDatabase:
    """Tests for Database model."""

    def test_create_database(self):
        """Create a simple database."""
        db = Database(name="bronze", quality=Quality.BRONZE)
        assert db.name == "bronze"
        assert db.quality == Quality.BRONZE
        assert db.tables == {}

    def test_add_table(self):
        """Add tables to a database."""
        db = Database(name="bronze", quality=Quality.BRONZE)
        table = Table(name="users")
        db.add_table(table)

        assert "users" in db.tables
        assert db.get_table("users") is table
        assert db.table_names == ["users"]

    def test_get_nonexistent_table(self):
        """Getting nonexistent table returns None."""
        db = Database(name="bronze", quality=Quality.BRONZE)
        assert db.get_table("nonexistent") is None

    def test_invalid_database_name(self):
        """Invalid database names should raise."""
        with pytest.raises(ValueError):
            Database(name="Bronze", quality=Quality.BRONZE)


class TestDomain:
    """Tests for Domain model."""

    def test_create_domain(self):
        """Create a simple domain."""
        domain = Domain(name="sales")
        assert domain.name == "sales"
        assert domain.databases == {}

    def test_add_database(self):
        """Add databases to a domain."""
        domain = Domain(name="sales")
        db = Database(name="bronze", quality=Quality.BRONZE)
        domain.add_database(db)

        assert "bronze" in domain.databases
        assert domain.get_database("bronze") is db
        assert domain.database_names == ["bronze"]

    def test_full_table_path(self):
        """Get full table path."""
        domain = Domain(name="sales")
        path = domain.get_full_table_path("bronze", "orders")
        assert path == "sales.bronze.orders"

    def test_invalid_domain_name(self):
        """Invalid domain names should raise."""
        with pytest.raises(ValueError):
            Domain(name="Sales")


class TestQuality:
    """Tests for Quality enum."""

    def test_quality_values(self):
        """Quality enum should have correct values."""
        assert Quality.BRONZE.value == "bronze"
        assert Quality.SILVER.value == "silver"
        assert Quality.GOLD.value == "gold"
