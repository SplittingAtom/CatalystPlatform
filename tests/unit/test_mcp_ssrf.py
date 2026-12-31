"""D7 SSRF filter for registered MCP URLs: https only, no private/loopback/link-local/metadata
targets (literal or resolved), operator allow-list for lab hosts."""

from __future__ import annotations

import pytest

from core.compute import mcp_ssrf as ssrf


def _resolver(mapping):
    def resolve(host, *_a, **_k):
        ips = mapping.get(host)
        if ips is None:
            raise OSError("nxdomain")
        return [(None, None, None, None, (ip, 0)) for ip in ips]
    return resolve


def test_accepts_public_https_and_normalizes():
    out = ssrf.validate_mcp_url("https://mcp.example.com/mcp#frag", resolve=_resolver({"mcp.example.com": ["93.184.216.34"]}))
    assert out == "https://mcp.example.com/mcp"


@pytest.mark.parametrize("url", ["http://mcp.example.com/mcp", "ftp://x/y", "https://", "https://user:pw@mcp.example.com/mcp", "not a url"])
def test_rejects_non_https_malformed_and_userinfo(url):
    with pytest.raises(ssrf.SsrfError):
        ssrf.validate_mcp_url(url, resolve=_resolver({"mcp.example.com": ["93.184.216.34"]}))


@pytest.mark.parametrize("host", ["127.0.0.1", "10.1.2.3", "172.16.5.5", "192.168.1.80", "169.254.169.254", "0.0.0.0", "[::1]", "[fe80::1]", "localhost", "api.svc", "x.cluster.local"])
def test_rejects_literal_private_loopback_metadata_and_internal_names(host):
    with pytest.raises(ssrf.SsrfError):
        ssrf.validate_mcp_url(f"https://{host}/mcp", resolve=_resolver({}))


def test_rejects_public_name_that_resolves_to_a_blocked_address():
    with pytest.raises(ssrf.SsrfError, match="resolves"):
        ssrf.validate_mcp_url("https://evil.example.com/mcp", resolve=_resolver({"evil.example.com": ["1.2.3.4", "169.254.169.254"]}))


@pytest.mark.parametrize("ip", ["100.64.0.1", "100.100.100.200", "100.127.255.254"])
def test_shared_address_space_needs_the_allow_list(ip):
    """CAT-362: RFC 6598 addresses are neither private nor public to ``ipaddress``."""
    with pytest.raises(ssrf.SsrfError):
        ssrf.validate_mcp_url(f"https://{ip}/mcp", resolve=_resolver({}))
    named = _resolver({"mcp.example.com": [ip]})
    with pytest.raises(ssrf.SsrfError):
        ssrf.validate_mcp_url("https://mcp.example.com/mcp", resolve=named)
    assert ssrf.validate_mcp_url("https://mcp.example.com/mcp", resolve=named, allowed_hosts=("mcp.example.com",))
    for neighbour in ("100.63.255.255", "100.128.0.1"):
        assert ssrf.validate_mcp_url(f"https://{neighbour}/mcp", resolve=_resolver({}))


def test_rejects_unresolvable_host():
    with pytest.raises(ssrf.SsrfError, match="resolve"):
        ssrf.validate_mcp_url("https://nope.example.com/mcp", resolve=_resolver({}))


def test_operator_allow_list_bypasses_only_the_range_check(monkeypatch):
    # Lab clusters serve public names from RFC-1918 ingress IPs; an operator may allow a suffix.
    allowed = ("*.atom.splittingatom.io",)
    out = ssrf.validate_mcp_url("https://mcp-test.atom.splittingatom.io/mcp", resolve=_resolver({"mcp-test.atom.splittingatom.io": ["192.168.1.80"]}),
                                allowed_hosts=allowed)
    assert out.startswith("https://mcp-test.atom.splittingatom.io")
    with pytest.raises(ssrf.SsrfError):  # still https-only
        ssrf.validate_mcp_url("http://mcp-test.atom.splittingatom.io/mcp", resolve=_resolver({}), allowed_hosts=allowed)
    with pytest.raises(ssrf.SsrfError):  # the metadata IP is never allowed, even for an allowed name
        ssrf.validate_mcp_url("https://mcp-test.atom.splittingatom.io/mcp", resolve=_resolver({"mcp-test.atom.splittingatom.io": ["169.254.169.254"]}),
                              allowed_hosts=allowed)
    with pytest.raises(ssrf.SsrfError):  # a different name is not covered by the suffix
        ssrf.validate_mcp_url("https://other.example.com/mcp", resolve=_resolver({"other.example.com": ["192.168.1.80"]}), allowed_hosts=allowed)


def test_allowed_hosts_from_env(monkeypatch):
    monkeypatch.setenv("AGENTS_MCP_ALLOWED_HOSTS", " *.atom.splittingatom.io , exact.example.com ")
    assert ssrf.allowed_hosts_from_env() == ("*.atom.splittingatom.io", "exact.example.com")
    monkeypatch.delenv("AGENTS_MCP_ALLOWED_HOSTS")
    assert ssrf.allowed_hosts_from_env() == ()
