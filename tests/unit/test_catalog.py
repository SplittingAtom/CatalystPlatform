"""Unit tests for catalog hierarchy models: Catalog -> Namespace -> Table -> Field."""

import pytest

from models.catalog import (
    Catalog,
    Namespace,
    Field,
    PartitionField,
    PartitionTransform,
    Quality,
    Table,
    validate_name,
)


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


class TestPartitionTransform:
    """Tests for PartitionTransform enum."""

    def test_transform_values(self):
        """PartitionTransform enum has expected values."""
        assert PartitionTransform.IDENTITY.value == "identity"
        assert PartitionTransform.YEAR.value == "year"
        assert PartitionTransform.MONTH.value == "month"
        assert PartitionTransform.DAY.value == "day"
        assert PartitionTransform.HOUR.value == "hour"
        assert PartitionTransform.BUCKET.value == "bucket"
        assert PartitionTransform.TRUNCATE.value == "truncate"

    def test_transform_from_string(self):
        """Can create PartitionTransform from string."""
        assert PartitionTransform("identity") == PartitionTransform.IDENTITY
        assert PartitionTransform("year") == PartitionTransform.YEAR
        assert PartitionTransform("bucket") == PartitionTransform.BUCKET


class TestPartitionField:
    """Tests for PartitionField dataclass."""

    def test_identity_partition(self):
        """Create identity partition on column."""
        pf = PartitionField(source_column="country")
        assert pf.source_column == "country"
        assert pf.transform == PartitionTransform.IDENTITY
        assert pf.transform_arg is None
        assert pf.name == "country"

    def test_temporal_partition(self):
        """Create year partition on timestamp column."""
        pf = PartitionField(source_column="created_at", transform=PartitionTransform.YEAR)
        assert pf.source_column == "created_at"
        assert pf.transform == PartitionTransform.YEAR
        assert pf.name == "created_at_year"

    def test_bucket_partition(self):
        """Create bucket partition with N buckets."""
        pf = PartitionField(
            source_column="user_id",
            transform=PartitionTransform.BUCKET,
            transform_arg=16,
        )
        assert pf.source_column == "user_id"
        assert pf.transform == PartitionTransform.BUCKET
        assert pf.transform_arg == 16
        assert pf.name == "user_id_bucket"

    def test_truncate_partition(self):
        """Create truncate partition with width W."""
        pf = PartitionField(
            source_column="zip_code",
            transform=PartitionTransform.TRUNCATE,
            transform_arg=3,
        )
        assert pf.source_column == "zip_code"
        assert pf.transform == PartitionTransform.TRUNCATE
        assert pf.transform_arg == 3
        assert pf.name == "zip_code_truncate"

    def test_bucket_requires_arg(self):
        """Bucket transform requires transform_arg."""
        with pytest.raises(ValueError, match="requires a positive integer"):
            PartitionField(source_column="user_id", transform=PartitionTransform.BUCKET)

    def test_truncate_requires_arg(self):
        """Truncate transform requires transform_arg."""
        with pytest.raises(ValueError, match="requires a positive integer"):
            PartitionField(source_column="zip_code", transform=PartitionTransform.TRUNCATE)

    def test_bucket_requires_positive_arg(self):
        """Bucket transform requires positive transform_arg."""
        with pytest.raises(ValueError, match="requires a positive integer"):
            PartitionField(
                source_column="user_id",
                transform=PartitionTransform.BUCKET,
                transform_arg=0,
            )

    def test_custom_name(self):
        """Custom partition field name."""
        pf = PartitionField(
            source_column="created_at",
            transform=PartitionTransform.YEAR,
            name="year_partition",
        )
        assert pf.name == "year_partition"

    def test_string_transform_conversion(self):
        """String transform is converted to enum."""
        pf = PartitionField(source_column="created_at", transform="month")
        assert pf.transform == PartitionTransform.MONTH


class TestPartitionFieldFromString:
    """Tests for PartitionField.from_string() class method."""

    def test_simple_column(self):
        """Parse simple column name (identity transform)."""
        pf = PartitionField.from_string("country")
        assert pf.source_column == "country"
        assert pf.transform == PartitionTransform.IDENTITY

    def test_year_transform(self):
        """Parse year(column) syntax."""
        pf = PartitionField.from_string("year(created_at)")
        assert pf.source_column == "created_at"
        assert pf.transform == PartitionTransform.YEAR

    def test_month_transform(self):
        """Parse month(column) syntax."""
        pf = PartitionField.from_string("month(event_date)")
        assert pf.source_column == "event_date"
        assert pf.transform == PartitionTransform.MONTH

    def test_day_transform(self):
        """Parse day(column) syntax."""
        pf = PartitionField.from_string("day(timestamp)")
        assert pf.source_column == "timestamp"
        assert pf.transform == PartitionTransform.DAY

    def test_hour_transform(self):
        """Parse hour(column) syntax."""
        pf = PartitionField.from_string("hour(event_time)")
        assert pf.source_column == "event_time"
        assert pf.transform == PartitionTransform.HOUR

    def test_bucket_transform(self):
        """Parse bucket(N, column) syntax."""
        pf = PartitionField.from_string("bucket(16, user_id)")
        assert pf.source_column == "user_id"
        assert pf.transform == PartitionTransform.BUCKET
        assert pf.transform_arg == 16

    def test_truncate_transform(self):
        """Parse truncate(W, column) syntax."""
        pf = PartitionField.from_string("truncate(5, zip_code)")
        assert pf.source_column == "zip_code"
        assert pf.transform == PartitionTransform.TRUNCATE
        assert pf.transform_arg == 5

    def test_whitespace_handling(self):
        """Whitespace is handled correctly."""
        pf = PartitionField.from_string("  bucket( 8 , product_id )  ")
        assert pf.source_column == "product_id"
        assert pf.transform == PartitionTransform.BUCKET
        assert pf.transform_arg == 8

    def test_unknown_transform(self):
        """Unknown transform raises ValueError."""
        with pytest.raises(ValueError, match="Unknown partition transform"):
            PartitionField.from_string("unknown(column)")

    def test_bucket_missing_arg(self):
        """Bucket with missing arg raises ValueError."""
        with pytest.raises(ValueError, match="bucket requires format"):
            PartitionField.from_string("bucket(user_id)")

    def test_bucket_invalid_arg(self):
        """Bucket with non-integer arg raises ValueError."""
        with pytest.raises(ValueError, match="must be an integer"):
            PartitionField.from_string("bucket(abc, user_id)")


class TestPartitionFieldToSpecString:
    """Tests for PartitionField.to_spec_string() method."""

    def test_identity_spec_string(self):
        """Identity partition outputs column name."""
        pf = PartitionField(source_column="country")
        assert pf.to_spec_string() == "country"

    def test_year_spec_string(self):
        """Year transform outputs year(column)."""
        pf = PartitionField(source_column="created_at", transform=PartitionTransform.YEAR)
        assert pf.to_spec_string() == "year(created_at)"

    def test_bucket_spec_string(self):
        """Bucket transform outputs bucket(N, column)."""
        pf = PartitionField(
            source_column="user_id",
            transform=PartitionTransform.BUCKET,
            transform_arg=16,
        )
        assert pf.to_spec_string() == "bucket(16, user_id)"

    def test_truncate_spec_string(self):
        """Truncate transform outputs truncate(W, column)."""
        pf = PartitionField(
            source_column="zip_code",
            transform=PartitionTransform.TRUNCATE,
            transform_arg=3,
        )
        assert pf.to_spec_string() == "truncate(3, zip_code)"

    def test_roundtrip(self):
        """Spec string can be parsed back to equivalent PartitionField."""
        original = PartitionField(
            source_column="user_id",
            transform=PartitionTransform.BUCKET,
            transform_arg=32,
        )
        spec_str = original.to_spec_string()
        parsed = PartitionField.from_string(spec_str)
        assert parsed.source_column == original.source_column
        assert parsed.transform == original.transform
        assert parsed.transform_arg == original.transform_arg


class TestTableWithPartitions:
    """Tests for Table model with partitioning."""

    def test_table_with_partition_fields(self):
        """Create table with PartitionField objects."""
        table = Table(
            name="events",
            partition_by=[
                PartitionField(source_column="country"),
                PartitionField(source_column="created_at", transform=PartitionTransform.YEAR),
            ],
        )
        assert len(table.partition_by) == 2
        assert table.partition_by[0].source_column == "country"
        assert table.partition_by[1].transform == PartitionTransform.YEAR

    def test_table_with_string_partitions(self):
        """Create table with string partition specs (backward compatible)."""
        table = Table(
            name="events",
            partition_by=["country", "year(created_at)"],
        )
        assert len(table.partition_by) == 2
        assert table.partition_by[0].source_column == "country"
        assert table.partition_by[0].transform == PartitionTransform.IDENTITY
        assert table.partition_by[1].source_column == "created_at"
        assert table.partition_by[1].transform == PartitionTransform.YEAR

    def test_table_with_mixed_partitions(self):
        """Create table with mixed partition definitions."""
        table = Table(
            name="events",
            partition_by=[
                "country",
                PartitionField(source_column="user_id", transform=PartitionTransform.BUCKET, transform_arg=16),
            ],
        )
        assert len(table.partition_by) == 2
        assert table.partition_by[0].transform == PartitionTransform.IDENTITY
        assert table.partition_by[1].transform == PartitionTransform.BUCKET

    def test_table_with_dict_partitions(self):
        """Create table with dict partition definitions (API input)."""
        table = Table(
            name="events",
            partition_by=[
                {"source_column": "country"},
                {"source_column": "created_at", "transform": "month"},
                {"source_column": "user_id", "transform": "bucket", "transform_arg": 8},
            ],
        )
        assert len(table.partition_by) == 3
        assert table.partition_by[0].transform == PartitionTransform.IDENTITY
        assert table.partition_by[1].transform == PartitionTransform.MONTH
        assert table.partition_by[2].transform == PartitionTransform.BUCKET
        assert table.partition_by[2].transform_arg == 8


class TestPartitionFieldToDict:
    """Tests for PartitionField.to_dict() method."""

    def test_identity_to_dict(self):
        """Identity partition to dict."""
        pf = PartitionField(source_column="country")
        d = pf.to_dict()
        assert d["source_column"] == "country"
        assert d["transform"] == "identity"
        assert d["name"] == "country"
        assert "transform_arg" not in d

    def test_bucket_to_dict(self):
        """Bucket partition to dict includes transform_arg."""
        pf = PartitionField(
            source_column="user_id",
            transform=PartitionTransform.BUCKET,
            transform_arg=16,
        )
        d = pf.to_dict()
        assert d["source_column"] == "user_id"
        assert d["transform"] == "bucket"
        assert d["transform_arg"] == 16
        assert d["name"] == "user_id_bucket"
