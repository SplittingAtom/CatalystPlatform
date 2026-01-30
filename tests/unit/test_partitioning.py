"""Unit tests for Iceberg partitioning support."""

import pytest

from models.catalog import (
    PartitionField,
    PartitionTransform,
    Table,
)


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
        """Create identity partition."""
        pf = PartitionField(source_column="country")
        assert pf.source_column == "country"
        assert pf.transform == PartitionTransform.IDENTITY
        assert pf.transform_arg is None
        assert pf.name == "country"

    def test_year_partition(self):
        """Create year partition."""
        pf = PartitionField(source_column="created_at", transform=PartitionTransform.YEAR)
        assert pf.source_column == "created_at"
        assert pf.transform == PartitionTransform.YEAR
        assert pf.name == "created_at_year"

    def test_month_partition(self):
        """Create month partition."""
        pf = PartitionField(source_column="event_time", transform=PartitionTransform.MONTH)
        assert pf.source_column == "event_time"
        assert pf.transform == PartitionTransform.MONTH
        assert pf.name == "event_time_month"

    def test_day_partition(self):
        """Create day partition."""
        pf = PartitionField(source_column="event_time", transform=PartitionTransform.DAY)
        assert pf.transform == PartitionTransform.DAY
        assert pf.name == "event_time_day"

    def test_hour_partition(self):
        """Create hour partition."""
        pf = PartitionField(source_column="event_time", transform=PartitionTransform.HOUR)
        assert pf.transform == PartitionTransform.HOUR
        assert pf.name == "event_time_hour"

    def test_bucket_partition(self):
        """Create bucket partition with valid arg."""
        pf = PartitionField(
            source_column="user_id",
            transform=PartitionTransform.BUCKET,
            transform_arg=16,
        )
        assert pf.source_column == "user_id"
        assert pf.transform == PartitionTransform.BUCKET
        assert pf.transform_arg == 16
        assert pf.name == "user_id_bucket"

    def test_bucket_partition_requires_arg(self):
        """Bucket partition requires transform_arg."""
        with pytest.raises(ValueError, match="requires a positive integer"):
            PartitionField(source_column="user_id", transform=PartitionTransform.BUCKET)

    def test_bucket_partition_requires_positive_arg(self):
        """Bucket partition requires positive transform_arg."""
        with pytest.raises(ValueError, match="requires a positive integer"):
            PartitionField(
                source_column="user_id",
                transform=PartitionTransform.BUCKET,
                transform_arg=0,
            )

    def test_truncate_partition(self):
        """Create truncate partition with valid arg."""
        pf = PartitionField(
            source_column="zip_code",
            transform=PartitionTransform.TRUNCATE,
            transform_arg=5,
        )
        assert pf.source_column == "zip_code"
        assert pf.transform == PartitionTransform.TRUNCATE
        assert pf.transform_arg == 5
        assert pf.name == "zip_code_truncate"

    def test_truncate_partition_requires_arg(self):
        """Truncate partition requires transform_arg."""
        with pytest.raises(ValueError, match="requires a positive integer"):
            PartitionField(source_column="zip_code", transform=PartitionTransform.TRUNCATE)

    def test_custom_name(self):
        """Custom name overrides default."""
        pf = PartitionField(
            source_column="created_at",
            transform=PartitionTransform.YEAR,
            name="year_partition",
        )
        assert pf.name == "year_partition"


class TestPartitionFieldToSpecString:
    """Tests for PartitionField.to_spec_string()."""

    def test_identity_spec_string(self):
        """Identity partition spec string."""
        pf = PartitionField(source_column="country")
        assert pf.to_spec_string() == "country"

    def test_year_spec_string(self):
        """Year partition spec string."""
        pf = PartitionField(source_column="created_at", transform=PartitionTransform.YEAR)
        assert pf.to_spec_string() == "year(created_at)"

    def test_month_spec_string(self):
        """Month partition spec string."""
        pf = PartitionField(source_column="event_time", transform=PartitionTransform.MONTH)
        assert pf.to_spec_string() == "month(event_time)"

    def test_day_spec_string(self):
        """Day partition spec string."""
        pf = PartitionField(source_column="event_time", transform=PartitionTransform.DAY)
        assert pf.to_spec_string() == "day(event_time)"

    def test_hour_spec_string(self):
        """Hour partition spec string."""
        pf = PartitionField(source_column="event_time", transform=PartitionTransform.HOUR)
        assert pf.to_spec_string() == "hour(event_time)"

    def test_bucket_spec_string(self):
        """Bucket partition spec string."""
        pf = PartitionField(
            source_column="user_id",
            transform=PartitionTransform.BUCKET,
            transform_arg=16,
        )
        assert pf.to_spec_string() == "bucket(16, user_id)"

    def test_truncate_spec_string(self):
        """Truncate partition spec string."""
        pf = PartitionField(
            source_column="zip_code",
            transform=PartitionTransform.TRUNCATE,
            transform_arg=5,
        )
        assert pf.to_spec_string() == "truncate(5, zip_code)"


class TestPartitionFieldFromString:
    """Tests for PartitionField.from_string()."""

    def test_parse_identity(self):
        """Parse simple column name as identity."""
        pf = PartitionField.from_string("country")
        assert pf.source_column == "country"
        assert pf.transform == PartitionTransform.IDENTITY

    def test_parse_year(self):
        """Parse year transform."""
        pf = PartitionField.from_string("year(created_at)")
        assert pf.source_column == "created_at"
        assert pf.transform == PartitionTransform.YEAR

    def test_parse_month(self):
        """Parse month transform."""
        pf = PartitionField.from_string("month(created_at)")
        assert pf.source_column == "created_at"
        assert pf.transform == PartitionTransform.MONTH

    def test_parse_day(self):
        """Parse day transform."""
        pf = PartitionField.from_string("day(event_time)")
        assert pf.source_column == "event_time"
        assert pf.transform == PartitionTransform.DAY

    def test_parse_hour(self):
        """Parse hour transform."""
        pf = PartitionField.from_string("hour(event_time)")
        assert pf.source_column == "event_time"
        assert pf.transform == PartitionTransform.HOUR

    def test_parse_bucket(self):
        """Parse bucket transform with arg."""
        pf = PartitionField.from_string("bucket(16, user_id)")
        assert pf.source_column == "user_id"
        assert pf.transform == PartitionTransform.BUCKET
        assert pf.transform_arg == 16

    def test_parse_truncate(self):
        """Parse truncate transform with arg."""
        pf = PartitionField.from_string("truncate(5, zip_code)")
        assert pf.source_column == "zip_code"
        assert pf.transform == PartitionTransform.TRUNCATE
        assert pf.transform_arg == 5

    def test_parse_with_whitespace(self):
        """Parse with extra whitespace."""
        pf = PartitionField.from_string("  year( created_at )  ")
        assert pf.source_column == "created_at"
        assert pf.transform == PartitionTransform.YEAR

    def test_parse_bucket_with_whitespace(self):
        """Parse bucket with extra whitespace."""
        pf = PartitionField.from_string("bucket( 16 , user_id )")
        assert pf.source_column == "user_id"
        assert pf.transform == PartitionTransform.BUCKET
        assert pf.transform_arg == 16

    def test_parse_unknown_transform(self):
        """Unknown transform raises error."""
        with pytest.raises(ValueError, match="Unknown partition transform"):
            PartitionField.from_string("unknown(column)")

    def test_parse_bucket_invalid_format(self):
        """Bucket with invalid format raises error."""
        with pytest.raises(ValueError, match="requires format"):
            PartitionField.from_string("bucket(user_id)")

    def test_parse_bucket_non_integer(self):
        """Bucket with non-integer arg raises error."""
        with pytest.raises(ValueError, match="must be an integer"):
            PartitionField.from_string("bucket(abc, user_id)")


class TestTableWithPartitions:
    """Tests for Table model with partitions."""

    def test_table_without_partitions(self):
        """Table without partitions."""
        table = Table(name="users")
        assert table.partition_by == []

    def test_table_with_partition_fields(self):
        """Table with PartitionField objects."""
        partitions = [
            PartitionField(source_column="country"),
            PartitionField(source_column="created_at", transform=PartitionTransform.YEAR),
        ]
        table = Table(name="events", partition_by=partitions)
        assert len(table.partition_by) == 2
        assert table.partition_by[0].source_column == "country"
        assert table.partition_by[1].transform == PartitionTransform.YEAR

    def test_table_with_string_partitions(self):
        """Table with string partition specs (auto-converted)."""
        table = Table(
            name="events",
            partition_by=["country", "year(created_at)", "bucket(16, user_id)"],
        )
        assert len(table.partition_by) == 3

        # Check first partition (identity)
        assert table.partition_by[0].source_column == "country"
        assert table.partition_by[0].transform == PartitionTransform.IDENTITY

        # Check second partition (year)
        assert table.partition_by[1].source_column == "created_at"
        assert table.partition_by[1].transform == PartitionTransform.YEAR

        # Check third partition (bucket)
        assert table.partition_by[2].source_column == "user_id"
        assert table.partition_by[2].transform == PartitionTransform.BUCKET
        assert table.partition_by[2].transform_arg == 16

    def test_table_with_dict_partitions(self):
        """Table with dict partition specs (from API)."""
        table = Table(
            name="events",
            partition_by=[
                {"source_column": "country"},
                {"source_column": "created_at", "transform": "year"},
                {"source_column": "user_id", "transform": "bucket", "transform_arg": 16},
            ],
        )
        assert len(table.partition_by) == 3
        assert table.partition_by[0].source_column == "country"
        assert table.partition_by[1].transform == PartitionTransform.YEAR
        assert table.partition_by[2].transform_arg == 16

    def test_table_with_mixed_partitions(self):
        """Table with mixed partition types."""
        table = Table(
            name="events",
            partition_by=[
                "country",  # string
                PartitionField(source_column="created_at", transform=PartitionTransform.DAY),
            ],
        )
        assert len(table.partition_by) == 2
        assert all(isinstance(p, PartitionField) for p in table.partition_by)
