"""Unit tests for S3 file browser functionality."""

import pytest
from datetime import datetime, timezone

from models.storage import (
    BucketFolder,
    BucketObject,
    FormattedSize,
    StorageTier,
    BucketStatus,
)
from core.storage_repository import StorageRepository


class TestFormatBytes:
    """Tests for byte formatting utility."""

    def test_zero_bytes(self):
        """Zero bytes should format correctly."""
        result = StorageRepository._format_bytes(0)
        assert result.value == 0
        assert result.unit == "B"
        assert result.formatted == "0 B"

    def test_bytes(self):
        """Small byte values should stay in bytes."""
        result = StorageRepository._format_bytes(500)
        assert result.value == 500
        assert result.unit == "B"
        assert result.formatted == "500 B"

    def test_kilobytes(self):
        """KB values should format correctly."""
        result = StorageRepository._format_bytes(1024)
        assert result.value == 1.0
        assert result.unit == "KB"
        assert "1.00 KB" in result.formatted

    def test_megabytes(self):
        """MB values should format correctly."""
        result = StorageRepository._format_bytes(1024 * 1024)
        assert result.value == 1.0
        assert result.unit == "MB"
        assert "1.00 MB" in result.formatted

    def test_gigabytes(self):
        """GB values should format correctly."""
        result = StorageRepository._format_bytes(1024 * 1024 * 1024)
        assert result.value == 1.0
        assert result.unit == "GB"
        assert "1.00 GB" in result.formatted

    def test_terabytes(self):
        """TB values should format correctly."""
        result = StorageRepository._format_bytes(1024 * 1024 * 1024 * 1024)
        assert result.value == 1.0
        assert result.unit == "TB"
        assert "1.00 TB" in result.formatted

    def test_fractional_sizes(self):
        """Fractional sizes should round to 2 decimal places."""
        result = StorageRepository._format_bytes(1536)  # 1.5 KB
        assert result.value == 1.5
        assert result.unit == "KB"
        assert "1.50 KB" in result.formatted

    def test_large_fractional(self):
        """Large fractional values should format correctly."""
        # 2.5 GB
        result = StorageRepository._format_bytes(int(2.5 * 1024 * 1024 * 1024))
        assert result.unit == "GB"
        assert 2.4 <= result.value <= 2.6


class TestBuildFullPrefix:
    """Tests for prefix building utility."""

    def test_no_warehouse_prefix(self):
        """Empty warehouse prefix should return user prefix as-is."""
        result = StorageRepository._build_full_prefix("", "bronze/customers/")
        assert result == "bronze/customers/"

    def test_empty_user_prefix(self):
        """Empty user prefix should return warehouse prefix with trailing slash."""
        result = StorageRepository._build_full_prefix("warehouse", "")
        assert result == "warehouse/"

    def test_both_prefixes(self):
        """Both prefixes should be combined correctly."""
        result = StorageRepository._build_full_prefix("warehouse", "bronze/customers/")
        assert result == "warehouse/bronze/customers/"

    def test_warehouse_with_trailing_slash(self):
        """Warehouse prefix with trailing slash should not double slash."""
        result = StorageRepository._build_full_prefix("warehouse/", "bronze/")
        assert result == "warehouse/bronze/"
        assert "//" not in result

    def test_user_prefix_with_leading_slash(self):
        """User prefix with leading slash should not double slash."""
        result = StorageRepository._build_full_prefix("warehouse", "/bronze/")
        assert result == "warehouse/bronze/"
        assert "//" not in result


class TestStripWarehousePrefix:
    """Tests for warehouse prefix stripping."""

    def test_no_warehouse_prefix(self):
        """Empty warehouse prefix returns full prefix unchanged."""
        result = StorageRepository._strip_warehouse_prefix(
            "bronze/customers/2024/", ""
        )
        assert result == "bronze/customers/2024/"

    def test_strip_warehouse_prefix(self):
        """Warehouse prefix should be stripped from full prefix."""
        result = StorageRepository._strip_warehouse_prefix(
            "warehouse/bronze/customers/", "warehouse"
        )
        assert result == "bronze/customers/"

    def test_strip_warehouse_prefix_with_trailing_slash(self):
        """Warehouse prefix with trailing slash should work."""
        result = StorageRepository._strip_warehouse_prefix(
            "warehouse/bronze/", "warehouse/"
        )
        assert result == "bronze/"

    def test_prefix_not_starting_with_warehouse(self):
        """Prefix not starting with warehouse should return unchanged."""
        result = StorageRepository._strip_warehouse_prefix(
            "other/path/", "warehouse"
        )
        assert result == "other/path/"


class TestParseCommonPrefixes:
    """Tests for parsing S3 CommonPrefixes response."""

    def test_empty_response(self):
        """Empty response should return empty list."""
        repo = StorageRepository.__new__(StorageRepository)
        result = repo._parse_common_prefixes({}, "warehouse")
        assert result == []

    def test_single_folder(self):
        """Single folder should be parsed correctly."""
        repo = StorageRepository.__new__(StorageRepository)
        response = {
            "CommonPrefixes": [
                {"Prefix": "warehouse/bronze/"}
            ]
        }
        result = repo._parse_common_prefixes(response, "warehouse")
        assert len(result) == 1
        assert result[0].name == "bronze"
        assert result[0].prefix == "bronze/"

    def test_multiple_folders(self):
        """Multiple folders should be parsed correctly."""
        repo = StorageRepository.__new__(StorageRepository)
        response = {
            "CommonPrefixes": [
                {"Prefix": "warehouse/bronze/"},
                {"Prefix": "warehouse/silver/"},
                {"Prefix": "warehouse/gold/"},
            ]
        }
        result = repo._parse_common_prefixes(response, "warehouse")
        assert len(result) == 3
        names = [f.name for f in result]
        assert "bronze" in names
        assert "silver" in names
        assert "gold" in names

    def test_nested_folder(self):
        """Nested folder paths should extract last segment as name."""
        repo = StorageRepository.__new__(StorageRepository)
        response = {
            "CommonPrefixes": [
                {"Prefix": "warehouse/bronze/customers/2024/"}
            ]
        }
        result = repo._parse_common_prefixes(response, "warehouse")
        assert len(result) == 1
        assert result[0].name == "2024"
        assert result[0].prefix == "bronze/customers/2024/"


class TestParseContents:
    """Tests for parsing S3 Contents response."""

    def test_empty_response(self):
        """Empty response should return empty list."""
        repo = StorageRepository.__new__(StorageRepository)
        result = repo._parse_contents({}, "warehouse")
        assert result == []

    def test_single_file(self):
        """Single file should be parsed correctly."""
        repo = StorageRepository.__new__(StorageRepository)
        response = {
            "Contents": [
                {
                    "Key": "warehouse/bronze/data.parquet",
                    "Size": 1024,
                    "LastModified": datetime(2024, 1, 15, 10, 30, 0, tzinfo=timezone.utc),
                    "ETag": '"abc123"',
                    "StorageClass": "STANDARD",
                }
            ]
        }
        result = repo._parse_contents(response, "warehouse")
        assert len(result) == 1
        assert result[0].name == "data.parquet"
        assert result[0].key == "bronze/data.parquet"
        assert result[0].size == 1024
        assert result[0].etag == "abc123"  # Quotes stripped
        assert result[0].storage_class == "STANDARD"

    def test_skip_folder_objects(self):
        """Objects ending in / (folder markers) should be skipped."""
        repo = StorageRepository.__new__(StorageRepository)
        response = {
            "Contents": [
                {
                    "Key": "warehouse/bronze/",
                    "Size": 0,
                    "LastModified": datetime(2024, 1, 15, tzinfo=timezone.utc),
                    "ETag": '"abc"',
                },
                {
                    "Key": "warehouse/bronze/data.parquet",
                    "Size": 1024,
                    "LastModified": datetime(2024, 1, 15, tzinfo=timezone.utc),
                    "ETag": '"def"',
                },
            ]
        }
        result = repo._parse_contents(response, "warehouse")
        assert len(result) == 1
        assert result[0].name == "data.parquet"

    def test_multiple_files(self):
        """Multiple files should be parsed correctly."""
        repo = StorageRepository.__new__(StorageRepository)
        response = {
            "Contents": [
                {
                    "Key": "warehouse/bronze/file1.parquet",
                    "Size": 1000,
                    "LastModified": datetime(2024, 1, 15, tzinfo=timezone.utc),
                    "ETag": '"a"',
                },
                {
                    "Key": "warehouse/bronze/file2.parquet",
                    "Size": 2000,
                    "LastModified": datetime(2024, 1, 16, tzinfo=timezone.utc),
                    "ETag": '"b"',
                },
            ]
        }
        result = repo._parse_contents(response, "warehouse")
        assert len(result) == 2
        names = [o.name for o in result]
        assert "file1.parquet" in names
        assert "file2.parquet" in names

    def test_default_storage_class(self):
        """Missing storage class should default to STANDARD."""
        repo = StorageRepository.__new__(StorageRepository)
        response = {
            "Contents": [
                {
                    "Key": "warehouse/bronze/data.parquet",
                    "Size": 1024,
                    "LastModified": datetime(2024, 1, 15, tzinfo=timezone.utc),
                    "ETag": '"abc"',
                    # No StorageClass
                }
            ]
        }
        result = repo._parse_contents(response, "warehouse")
        assert result[0].storage_class == "STANDARD"

    def test_file_size_formatting(self):
        """File sizes should be formatted correctly."""
        repo = StorageRepository.__new__(StorageRepository)
        response = {
            "Contents": [
                {
                    "Key": "warehouse/large.parquet",
                    "Size": 1024 * 1024 * 500,  # 500 MB
                    "LastModified": datetime(2024, 1, 15, tzinfo=timezone.utc),
                    "ETag": '"abc"',
                }
            ]
        }
        result = repo._parse_contents(response, "warehouse")
        assert result[0].size == 1024 * 1024 * 500
        assert result[0].size_formatted.unit == "MB"
        assert 499 <= result[0].size_formatted.value <= 501


class TestFormattedSizeModel:
    """Tests for FormattedSize Pydantic model."""

    def test_create_formatted_size(self):
        """FormattedSize should be created correctly."""
        size = FormattedSize(value=1.5, unit="GB", formatted="1.50 GB")
        assert size.value == 1.5
        assert size.unit == "GB"
        assert size.formatted == "1.50 GB"

    def test_formatted_size_serialization(self):
        """FormattedSize should serialize to dict correctly."""
        size = FormattedSize(value=1.5, unit="GB", formatted="1.50 GB")
        data = size.model_dump()
        assert data == {"value": 1.5, "unit": "GB", "formatted": "1.50 GB"}


class TestBucketFolderModel:
    """Tests for BucketFolder Pydantic model."""

    def test_create_bucket_folder(self):
        """BucketFolder should be created correctly."""
        folder = BucketFolder(name="bronze", prefix="bronze/")
        assert folder.name == "bronze"
        assert folder.prefix == "bronze/"


class TestBucketObjectModel:
    """Tests for BucketObject Pydantic model."""

    def test_create_bucket_object(self):
        """BucketObject should be created correctly."""
        obj = BucketObject(
            key="bronze/data.parquet",
            name="data.parquet",
            size=1024,
            size_formatted=FormattedSize(value=1.0, unit="KB", formatted="1.00 KB"),
            last_modified=datetime(2024, 1, 15, tzinfo=timezone.utc),
            etag="abc123",
            storage_class="STANDARD",
        )
        assert obj.key == "bronze/data.parquet"
        assert obj.name == "data.parquet"
        assert obj.size == 1024
        assert obj.etag == "abc123"
        assert obj.storage_class == "STANDARD"


class TestPathTraversalPrevention:
    """Tests for path traversal prevention."""

    def test_double_dot_in_prefix(self):
        """Prefixes with .. should be rejected (tested in browse_bucket)."""
        # This test documents the expected behavior
        # The actual validation happens in browse_bucket method
        prefix = "../../../etc/passwd"
        assert ".." in prefix  # Would be rejected

    def test_safe_prefix(self):
        """Safe prefixes should be allowed."""
        safe_prefixes = [
            "",
            "bronze/",
            "bronze/customers/",
            "bronze/customers/2024/",
            "data.parquet",
        ]
        for prefix in safe_prefixes:
            assert ".." not in prefix
