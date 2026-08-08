"""Unit tests for scheduler ingestion functionality."""

import os
import tempfile
from pathlib import Path

import polars as pl
import pytest
from pydantic import ValidationError

from models.scheduler import IngestionJobConfig


class TestIngestionJobConfig:
    """Tests for IngestionJobConfig model validation."""

    def test_valid_api_config(self):
        """Valid API config should pass validation."""
        config = IngestionJobConfig(
            source_type="api",
            source_url="https://api.example.com/data",
            target_table="catalog.namespace.table",
            write_mode="append",
        )
        assert config.source_type == "api"
        assert config.source_url == "https://api.example.com/data"
        assert config.target_table == "catalog.namespace.table"
        assert config.write_mode == "append"  # explicit (D4)
        assert config.normalize_columns is True

    def test_valid_file_config(self):
        """Valid file config should pass validation."""
        config = IngestionJobConfig(
            source_type="file",
            source_path="/path/to/data.csv",
            target_table="catalog.namespace.table",
            write_mode="append",
        )
        assert config.source_type == "file"
        assert config.source_path == "/path/to/data.csv"

    def test_valid_directory_config(self):
        """Valid directory config should pass validation."""
        config = IngestionJobConfig(
            source_type="directory",
            source_path="/path/to/data/",
            file_pattern="*.csv",
            recursive=True,
            target_table="catalog.namespace.table",
            write_mode="append",
        )
        assert config.source_type == "directory"
        assert config.source_path == "/path/to/data/"
        assert config.file_pattern == "*.csv"
        assert config.recursive is True

    def test_api_config_requires_source_url(self):
        """API config without source_url should fail."""
        with pytest.raises(ValidationError, match="source_url is required"):
            IngestionJobConfig(
                source_type="api",
                target_table="catalog.namespace.table",
            write_mode="append",
        )

    def test_file_config_requires_source_path(self):
        """File config without source_path should fail."""
        with pytest.raises(ValidationError, match="source_path is required"):
            IngestionJobConfig(
                source_type="file",
                target_table="catalog.namespace.table",
            write_mode="append",
        )

    def test_directory_config_requires_source_path(self):
        """Directory config without source_path should fail."""
        with pytest.raises(ValidationError, match="source_path is required"):
            IngestionJobConfig(
                source_type="directory",
                target_table="catalog.namespace.table",
            write_mode="append",
        )

    def test_target_table_format_validation(self):
        """Target table must be in catalog.namespace.table format."""
        with pytest.raises(ValidationError, match="catalog.namespace.table"):
            IngestionJobConfig(
                source_type="api",
                source_url="https://api.example.com/data",
                target_table="invalid_table",
            write_mode="append",
        )

        with pytest.raises(ValidationError, match="catalog.namespace.table"):
            IngestionJobConfig(
                source_type="api",
                source_url="https://api.example.com/data",
                target_table="schema.table",
            write_mode="append",
        )

    def test_target_table_min_length(self):
        """Target table must be at least 5 characters."""
        with pytest.raises(ValidationError):
            IngestionJobConfig(
                source_type="api",
                source_url="https://api.example.com/data",
                target_table="a.b",
            write_mode="append",
        )

    def test_timeout_bounds(self):
        """Timeout must be between 5 and 300 seconds."""
        # Valid range
        config = IngestionJobConfig(
            source_type="api",
            source_url="https://api.example.com/data",
            target_table="catalog.namespace.table",
            timeout=60,
            write_mode="append",
        )
        assert config.timeout == 60

        # Too low
        with pytest.raises(ValidationError):
            IngestionJobConfig(
                source_type="api",
                source_url="https://api.example.com/data",
                target_table="catalog.namespace.table",
                timeout=2,
            write_mode="append",
        )

        # Too high
        with pytest.raises(ValidationError):
            IngestionJobConfig(
                source_type="api",
                source_url="https://api.example.com/data",
                target_table="catalog.namespace.table",
                timeout=500,
            write_mode="append",
        )

    def test_write_mode_validation(self):
        """Write mode must be append or overwrite."""
        config = IngestionJobConfig(
            source_type="api",
            source_url="https://api.example.com/data",
            target_table="catalog.namespace.table",
            write_mode="overwrite",
        )
        assert config.write_mode == "overwrite"

    def test_headers_optional(self):
        """Headers should be optional for API config."""
        config = IngestionJobConfig(
            source_type="api",
            source_url="https://api.example.com/data",
            target_table="catalog.namespace.table",
            headers={"Authorization": "Bearer token123"},
            write_mode="append",
        )
        assert config.headers == {"Authorization": "Bearer token123"}

    def test_json_path_optional(self):
        """JSON path should be optional for API config."""
        config = IngestionJobConfig(
            source_type="api",
            source_url="https://api.example.com/data",
            target_table="catalog.namespace.table",
            json_path="data.items",
            write_mode="append",
        )
        assert config.json_path == "data.items"


class TestDirectoryIngestion:
    """Tests for directory ingestion helper functions."""

    def test_read_single_file_csv(self, temp_dir):
        """Should read a single CSV file."""
        from core.scheduler.executors import _read_single_file

        # Create test CSV file
        csv_path = Path(temp_dir) / "test.csv"
        csv_path.write_text("name,age\nalice,25\nbob,30")

        df = _read_single_file(str(csv_path))
        assert len(df) == 2
        assert df.columns == ["name", "age"]

    def test_read_single_file_json(self, temp_dir):
        """Should read a single JSON file."""
        from core.scheduler.executors import _read_single_file

        # Create test JSON file
        json_path = Path(temp_dir) / "test.json"
        json_path.write_text('[{"name": "alice", "age": 25}]')

        df = _read_single_file(str(json_path))
        assert len(df) == 1
        assert "name" in df.columns

    def test_read_single_file_ndjson(self, temp_dir):
        """Should read a single NDJSON file."""
        from core.scheduler.executors import _read_single_file

        # Create test NDJSON file
        ndjson_path = Path(temp_dir) / "test.ndjson"
        ndjson_path.write_text('{"name": "alice", "age": 25}\n{"name": "bob", "age": 30}')

        df = _read_single_file(str(ndjson_path))
        assert len(df) == 2

    def test_read_single_file_unsupported(self, temp_dir):
        """Should raise error for unsupported file format."""
        from core.scheduler.executors import _read_single_file, JobExecutionError

        # Create test file with unsupported extension
        txt_path = Path(temp_dir) / "test.txt"
        txt_path.write_text("some data")

        with pytest.raises(JobExecutionError, match="Unsupported file format"):
            _read_single_file(str(txt_path))


class TestSecurityValidation:
    """Tests for security validation functions."""

    def test_validate_source_url_valid(self):
        """Should accept valid public URLs.

        DNS is mocked to a public IP so the SSRF resolve-and-validate step is
        deterministic and never hits the network.
        """
        from unittest.mock import patch

        from core.scheduler.executors import validate_source_url

        valid_urls = [
            "https://api.example.com/data",
            "http://public-api.com/v1/users",
            "https://data.gov/api/dataset",
        ]
        public_addrinfo = [(2, 1, 6, "", ("93.184.216.34", 0))]
        with patch("core.scheduler.executors.socket.getaddrinfo",
                   return_value=public_addrinfo):
            for url in valid_urls:
                result = validate_source_url(url)
                assert result == url

    def test_validate_source_url_blocks_localhost(self):
        """Should block localhost URLs (SSRF protection)."""
        from core.scheduler.executors import validate_source_url, JobExecutionError

        blocked_urls = [
            "http://localhost/api",
            "http://127.0.0.1/data",
            "http://0.0.0.0:8000/",
        ]
        for url in blocked_urls:
            with pytest.raises(JobExecutionError, match="not allowed"):
                validate_source_url(url)

    def test_validate_source_url_blocks_internal_networks(self):
        """Should block internal network IPs (SSRF protection)."""
        from core.scheduler.executors import validate_source_url, JobExecutionError

        blocked_urls = [
            "http://10.0.0.1/api",
            "http://172.16.0.1/data",
            "http://192.168.1.1/",
            "http://169.254.169.254/metadata",  # AWS metadata
        ]
        for url in blocked_urls:
            with pytest.raises(JobExecutionError, match="internal network|not allowed"):
                validate_source_url(url)

    def test_validate_source_url_rejects_invalid_scheme(self):
        """Should reject non-HTTP(S) schemes."""
        from core.scheduler.executors import validate_source_url, JobExecutionError

        invalid_urls = [
            "ftp://files.example.com/data.csv",
            "file:///etc/passwd",
        ]
        for url in invalid_urls:
            with pytest.raises(JobExecutionError, match="Invalid URL scheme"):
                validate_source_url(url)

    def test_validate_source_path_valid(self, temp_dir, monkeypatch):
        """Should accept paths within allowed directories."""
        from core.scheduler.executors import validate_source_path

        # Set allowed paths to include temp_dir
        monkeypatch.setattr(
            "core.scheduler.executors.ALLOWED_INGESTION_PATHS",
            [temp_dir]
        )

        test_path = Path(temp_dir) / "data.csv"
        test_path.touch()

        result = validate_source_path(str(test_path))
        assert result == str(test_path.resolve())

    def test_validate_source_path_blocks_traversal(self, temp_dir, monkeypatch):
        """Should block path traversal attempts."""
        from core.scheduler.executors import validate_source_path, JobExecutionError

        # Set allowed paths
        monkeypatch.setattr(
            "core.scheduler.executors.ALLOWED_INGESTION_PATHS",
            [temp_dir]
        )

        # Attempt path traversal
        traversal_paths = [
            "/etc/passwd",
            f"{temp_dir}/../../../etc/passwd",
            "/root/.ssh/id_rsa",
        ]
        for path in traversal_paths:
            with pytest.raises(JobExecutionError, match="Access denied"):
                validate_source_path(path)

    def test_validate_headers_blocks_dangerous_headers(self):
        """Should block dangerous HTTP headers."""
        with pytest.raises(ValidationError, match="not allowed"):
            IngestionJobConfig(
                source_type="api",
                source_url="https://api.example.com/data",
                target_table="catalog.namespace.table",
                headers={"Host": "evil.com"},
            write_mode="append",
        )

    def test_validate_headers_blocks_injection(self):
        """Should block header injection attempts."""
        with pytest.raises(ValidationError, match="Invalid characters"):
            IngestionJobConfig(
                source_type="api",
                source_url="https://api.example.com/data",
                target_table="catalog.namespace.table",
                headers={"X-Custom": "value\r\nEvil-Header: injected"},
            write_mode="append",
        )


class TestColumnNormalization:
    """Tests for column name normalization."""

    def test_normalize_dataframe_columns(self):
        """Should normalize column names to snake_case."""
        from core.scheduler.executors import _normalize_dataframe_columns

        df = pl.DataFrame({
            "firstName": [1],
            "LastName": [2],
            "user-id": [3],
            "already_snake": [4],
        })

        normalized = _normalize_dataframe_columns(df)
        expected_columns = ["first_name", "last_name", "user_id", "already_snake"]
        assert normalized.columns == expected_columns

    def test_normalize_preserves_data(self):
        """Normalization should preserve data values."""
        from core.scheduler.executors import _normalize_dataframe_columns

        df = pl.DataFrame({
            "UserName": ["alice", "bob"],
            "userAge": [25, 30],
        })

        normalized = _normalize_dataframe_columns(df)
        assert normalized["user_name"].to_list() == ["alice", "bob"]
        assert normalized["user_age"].to_list() == [25, 30]

    def test_normalize_no_changes_needed(self):
        """Should handle columns that are already normalized."""
        from core.scheduler.executors import _normalize_dataframe_columns

        df = pl.DataFrame({
            "name": ["alice"],
            "age": [25],
            "is_active": [True],
        })

        normalized = _normalize_dataframe_columns(df)
        assert normalized.columns == df.columns


@pytest.fixture
def temp_dir():
    """Create a temporary directory for test files."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield tmpdir
