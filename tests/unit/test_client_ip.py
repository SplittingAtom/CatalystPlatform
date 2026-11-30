"""CAT-204: X-Forwarded-For is honoured only when the edge proxy attests it.

Traefik overwrites ``X-Catalyst-Edge`` with a shared secret on every public
route, so only requests that really crossed the edge carry the matching value.
"""

import pytest

from core import client_ip
from core.client_ip import resolve_client_ip

TRAEFIK = "10.42.0.167"
WORKLOAD = "10.42.4.9"
SECRET = "s3cret-edge-value"
EDGE = {"X-Catalyst-Edge": SECRET}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_CIDRS", raising=False)
    monkeypatch.delenv("EDGE_PROXY_SECRET", raising=False)


@pytest.fixture
def edge(monkeypatch):
    monkeypatch.setenv("EDGE_PROXY_SECRET", SECRET)


def test_no_secret_never_trusts_xff_even_with_header(monkeypatch):
    headers = {"X-Forwarded-For": "1.2.3.4", **EDGE}
    assert resolve_client_ip(TRAEFIK, headers) == TRAEFIK


def test_empty_secret_never_trusts_xff(monkeypatch):
    monkeypatch.setenv("EDGE_PROXY_SECRET", "")
    headers = {"X-Forwarded-For": "1.2.3.4", "X-Catalyst-Edge": ""}
    assert resolve_client_ip(TRAEFIK, headers) == TRAEFIK


def test_missing_edge_header_ignores_xff(edge):
    assert resolve_client_ip(WORKLOAD, {"X-Forwarded-For": "198.51.100.7"}) == WORKLOAD


def test_wrong_edge_header_ignores_xff(edge):
    headers = {"X-Forwarded-For": "198.51.100.7", "X-Catalyst-Edge": "nope"}
    assert resolve_client_ip(WORKLOAD, headers) == WORKLOAD


def test_valid_edge_header_uses_rightmost_hop(edge):
    headers = {"X-Forwarded-For": "198.51.100.7, 203.0.113.5", **EDGE}
    assert resolve_client_ip(TRAEFIK, headers) == "203.0.113.5"


def test_single_hop(edge):
    assert resolve_client_ip(TRAEFIK, {"X-Forwarded-For": "203.0.113.5", **EDGE}) == "203.0.113.5"


def test_garbled_chain_falls_back_to_peer(edge):
    assert resolve_client_ip(TRAEFIK, {"X-Forwarded-For": "not-an-ip", **EDGE}) == TRAEFIK
    assert resolve_client_ip(TRAEFIK, {"X-Forwarded-For": "203.0.113.5, junk", **EDGE}) == TRAEFIK


def test_no_xff_with_edge_returns_peer(edge):
    assert resolve_client_ip(TRAEFIK, dict(EDGE)) == TRAEFIK


def test_no_peer_without_trust_is_unknown():
    assert resolve_client_ip(None, {"X-Forwarded-For": "1.2.3.4"}) == "unknown"


def test_ipv6(edge):
    headers = {"X-Forwarded-For": "2001:db8::5", **EDGE}
    assert resolve_client_ip("fd00::1", headers) == "2001:db8::5"


def test_optional_cidr_peer_check_is_extra(edge, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.42.0.0/24")
    headers = {"X-Forwarded-For": "203.0.113.5", **EDGE}
    assert resolve_client_ip(TRAEFIK, headers) == "203.0.113.5"
    # Valid edge secret but peer outside the optional allow-list: distrust.
    assert resolve_client_ip(WORKLOAD, headers) == WORKLOAD


def test_cidr_alone_no_longer_trusts_xff(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.42.0.0/16")
    assert resolve_client_ip(TRAEFIK, {"X-Forwarded-For": "1.2.3.4"}) == TRAEFIK


def test_lowercase_header_names(edge):
    headers = {"x-forwarded-for": "203.0.113.5", "x-catalyst-edge": SECRET}
    assert resolve_client_ip(TRAEFIK, headers) == "203.0.113.5"


def test_get_client_ip_reads_request(edge):
    class Req:
        class client:  # noqa: N801
            host = TRAEFIK
        headers = {"X-Forwarded-For": "203.0.113.5", **EDGE}

    assert client_ip.get_client_ip(Req) == "203.0.113.5"
