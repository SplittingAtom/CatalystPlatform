"""Unit tests for SSRF validation in ingestion endpoints."""

import pytest

from core.scheduler.executors import JobExecutionError, validate_source_url


class TestSSRFValidation:
    """Test that validate_source_url blocks internal/private URLs."""

    def test_localhost_blocked(self):
        with pytest.raises(JobExecutionError, match="not allowed"):
            validate_source_url("http://localhost:8080/api")

    def test_127_0_0_1_blocked(self):
        with pytest.raises(JobExecutionError, match="not allowed"):
            validate_source_url("http://127.0.0.1/api")

    def test_0_0_0_0_blocked(self):
        with pytest.raises(JobExecutionError, match="not allowed"):
            validate_source_url("http://0.0.0.0/api")

    def test_aws_metadata_blocked(self):
        """AWS metadata endpoint (169.254.169.254) must be blocked."""
        with pytest.raises(JobExecutionError, match="not allowed"):
            validate_source_url("http://169.254.169.254/latest/meta-data/")

    def test_private_10_network_blocked(self):
        with pytest.raises(JobExecutionError, match="internal network"):
            validate_source_url("http://10.0.0.1/api")

    def test_private_172_network_blocked(self):
        with pytest.raises(JobExecutionError, match="internal network"):
            validate_source_url("http://172.16.0.1/api")

    def test_private_192_168_network_blocked(self):
        with pytest.raises(JobExecutionError, match="internal network"):
            validate_source_url("http://192.168.1.1/api")

    def test_public_url_allowed(self):
        """Public URLs should pass validation."""
        result = validate_source_url("https://api.example.com/data")
        assert result == "https://api.example.com/data"

    def test_https_public_allowed(self):
        result = validate_source_url("https://jsonplaceholder.typicode.com/posts")
        assert result == "https://jsonplaceholder.typicode.com/posts"

    def test_ftp_scheme_blocked(self):
        with pytest.raises(JobExecutionError, match="Invalid URL scheme"):
            validate_source_url("ftp://example.com/file")

    def test_no_scheme_blocked(self):
        with pytest.raises(JobExecutionError, match="Invalid URL scheme"):
            validate_source_url("example.com/api")

    def test_missing_hostname_blocked(self):
        with pytest.raises(JobExecutionError):
            validate_source_url("http:///path")
