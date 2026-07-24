"""Unit tests for SSRF validation in ingestion endpoints."""

from unittest.mock import patch

import pytest

from core.scheduler.executors import JobExecutionError, validate_source_url


def _addrinfo(ip: str, port: int | None = None):
    """Build a getaddrinfo-style result list resolving to a single IP.

    getaddrinfo returns a list of 5-tuples: (family, type, proto, canonname,
    sockaddr). Only sockaddr[0] (the address string) is consulted.
    """
    return [(2, 1, 6, "", (ip, port or 0))]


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
        """Public URLs (resolving to a public IP) should pass validation."""
        with patch("core.scheduler.executors.socket.getaddrinfo",
                   return_value=_addrinfo("93.184.216.34")):
            result = validate_source_url("https://api.example.com/data")
        assert result == "https://api.example.com/data"

    def test_https_public_allowed(self):
        with patch("core.scheduler.executors.socket.getaddrinfo",
                   return_value=_addrinfo("151.101.1.140")):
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


class TestSSRFDNSRebind:
    """Hostnames that RESOLVE to internal addresses must be rejected."""

    def test_host_resolving_to_loopback_blocked(self):
        """A public-looking host resolving to 127.0.0.1 must be blocked."""
        with patch("core.scheduler.executors.socket.getaddrinfo",
                   return_value=_addrinfo("127.0.0.1")):
            with pytest.raises(JobExecutionError, match="resolves to internal"):
                validate_source_url("http://evil.example.com/")

    def test_host_resolving_to_metadata_blocked(self):
        """A host resolving to the cloud-metadata IP must be blocked."""
        with patch("core.scheduler.executors.socket.getaddrinfo",
                   return_value=_addrinfo("169.254.169.254")):
            with pytest.raises(JobExecutionError, match="resolves to internal"):
                validate_source_url("http://metadata.evil.com/latest/meta-data/")

    def test_host_resolving_to_private_10_blocked(self):
        """A host resolving to an RFC-1918 10.x address must be blocked."""
        with patch("core.scheduler.executors.socket.getaddrinfo",
                   return_value=_addrinfo("10.1.2.3")):
            with pytest.raises(JobExecutionError, match="resolves to internal"):
                validate_source_url("http://internal.evil.com/")

    def test_host_resolving_to_private_192_168_blocked(self):
        """A host resolving to a 192.168.x address must be blocked."""
        with patch("core.scheduler.executors.socket.getaddrinfo",
                   return_value=_addrinfo("192.168.5.5")):
            with pytest.raises(JobExecutionError, match="resolves to internal"):
                validate_source_url("http://router.evil.com/")

    def test_host_resolving_to_ipv6_loopback_blocked(self):
        """A host resolving to ::1 must be blocked."""
        with patch("core.scheduler.executors.socket.getaddrinfo",
                   return_value=[(10, 1, 6, "", ("::1", 0, 0, 0))]):
            with pytest.raises(JobExecutionError, match="resolves to internal"):
                validate_source_url("http://v6.evil.com/")

    def test_mixed_resolution_with_one_private_blocked(self):
        """If ANY resolved address is internal, reject (partial-poison DNS)."""
        addrs = _addrinfo("93.184.216.34") + _addrinfo("10.0.0.9")
        with patch("core.scheduler.executors.socket.getaddrinfo", return_value=addrs):
            with pytest.raises(JobExecutionError, match="resolves to internal"):
                validate_source_url("http://rebind.evil.com/")

    def test_literal_private_ip_still_blocked_without_dns(self):
        """Literal private IPs are rejected up front (no DNS needed)."""
        with patch("core.scheduler.executors.socket.getaddrinfo") as m:
            with pytest.raises(JobExecutionError, match="internal network"):
                validate_source_url("http://10.0.0.1/api")
            # Literal-IP rejection short-circuits before resolution.
            m.assert_not_called()

    def test_unresolvable_host_blocked(self):
        """A host that fails DNS resolution must be rejected, not passed through."""
        import socket as _socket
        with patch("core.scheduler.executors.socket.getaddrinfo",
                   side_effect=_socket.gaierror("no such host")):
            with pytest.raises(JobExecutionError, match="Could not resolve"):
                validate_source_url("http://nonexistent.invalid/")
