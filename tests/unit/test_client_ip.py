"""CAT-204: X-Forwarded-For is honoured only from trusted proxies."""

import pytest

from core import client_ip
from core.client_ip import resolve_client_ip

TRAEFIK = "10.42.0.167"
WORKLOAD = "10.42.4.9"


@pytest.fixture
def trust(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.42.0.0/24")


def test_unset_never_trusts_xff(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_CIDRS", raising=False)
    assert resolve_client_ip(TRAEFIK, {"X-Forwarded-For": "1.2.3.4"}) == TRAEFIK


def test_empty_never_trusts_xff(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "")
    assert resolve_client_ip(TRAEFIK, {"X-Forwarded-For": "1.2.3.4"}) == TRAEFIK


def test_untrusted_peer_cannot_forge(trust):
    assert resolve_client_ip(WORKLOAD, {"X-Forwarded-For": "198.51.100.7"}) == WORKLOAD


def test_trusted_peer_uses_xff(trust):
    assert resolve_client_ip(TRAEFIK, {"X-Forwarded-For": "203.0.113.5"}) == "203.0.113.5"


def test_rightmost_untrusted_hop_wins_over_forged_left(trust):
    # client forged "198.51.100.7"; Traefik appended the real peer.
    assert resolve_client_ip(
        TRAEFIK, {"X-Forwarded-For": "198.51.100.7, 203.0.113.5"}) == "203.0.113.5"


def test_trusted_hops_on_the_right_are_skipped(trust):
    assert resolve_client_ip(
        TRAEFIK, {"X-Forwarded-For": "203.0.113.5, 10.42.0.9"}) == "203.0.113.5"


def test_all_hops_trusted_falls_back_to_peer(trust):
    assert resolve_client_ip(TRAEFIK, {"X-Forwarded-For": "10.42.0.8, 10.42.0.9"}) == TRAEFIK


def test_garbled_chain_falls_back_to_peer(trust):
    assert resolve_client_ip(TRAEFIK, {"X-Forwarded-For": "not-an-ip"}) == TRAEFIK
    assert resolve_client_ip(TRAEFIK, {"X-Forwarded-For": "203.0.113.5, junk"}) == TRAEFIK


def test_no_header_returns_peer(trust):
    assert resolve_client_ip(TRAEFIK, {}) == TRAEFIK


def test_no_peer_is_unknown(trust):
    assert resolve_client_ip(None, {"X-Forwarded-For": "1.2.3.4"}) == "unknown"


def test_invalid_config_entries_are_ignored(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "garbage, 10.42.0.167")
    assert resolve_client_ip(TRAEFIK, {"X-Forwarded-For": "1.2.3.4"}) == "1.2.3.4"
    assert resolve_client_ip("10.42.0.168", {"X-Forwarded-For": "1.2.3.4"}) == "10.42.0.168"


def test_ipv6_and_mixed_versions(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "fd00::/8")
    assert resolve_client_ip("fd00::1", {"X-Forwarded-For": "2001:db8::5"}) == "2001:db8::5"
    assert resolve_client_ip("10.0.0.1", {"X-Forwarded-For": "2001:db8::5"}) == "10.0.0.1"


def test_get_client_ip_reads_request(trust):
    class Req:
        class client:  # noqa: N801
            host = TRAEFIK
        headers = {"X-Forwarded-For": "203.0.113.5"}

    assert client_ip.get_client_ip(Req) == "203.0.113.5"
