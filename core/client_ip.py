"""Trusted-proxy aware client IP resolution (CAT-204).

``X-Forwarded-For`` is attacker-controlled unless the TCP peer that delivered
it is a proxy we run. ``TRUSTED_PROXY_CIDRS`` (comma-separated CIDRs/IPs) names
those proxies. Empty or unset means XFF is NEVER trusted and the TCP peer is
the client.

When the peer is trusted, the client is the right-most XFF hop that is not
itself a trusted proxy. Hops further left were supplied by whoever called the
proxy and can be forged, so they are ignored. Anything unparseable falls back
to the TCP peer (fail safe).
"""

from __future__ import annotations

import ipaddress
import logging
import os
from functools import lru_cache
from typing import Mapping, Optional

logger = logging.getLogger(__name__)

TRUSTED_PROXY_CIDRS_ENV = "TRUSTED_PROXY_CIDRS"
UNKNOWN_CLIENT = "unknown"

_Network = ipaddress.IPv4Network | ipaddress.IPv6Network


@lru_cache(maxsize=8)
def parse_trusted_proxies(raw: str) -> tuple[_Network, ...]:
    """Parse a comma-separated CIDR/IP list. Invalid entries are skipped and logged."""
    networks: list[_Network] = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            logger.error("Ignoring invalid %s entry: %r", TRUSTED_PROXY_CIDRS_ENV, item)
    return tuple(networks)


def _trusted_networks() -> tuple[_Network, ...]:
    return parse_trusted_proxies(os.getenv(TRUSTED_PROXY_CIDRS_ENV, ""))


def _parse_ip(value: str) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _is_trusted(ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
                networks: tuple[_Network, ...]) -> bool:
    return any(ip in net for net in networks if net.version == ip.version)


def resolve_client_ip(peer: Optional[str], headers: Mapping[str, str]) -> str:
    """Resolve the client IP from the TCP peer and request headers."""
    fallback = peer or UNKNOWN_CLIENT
    networks = _trusted_networks()
    peer_ip = _parse_ip(peer) if peer else None
    if not networks or peer_ip is None or not _is_trusted(peer_ip, networks):
        return fallback

    forwarded = headers.get("X-Forwarded-For") or headers.get("x-forwarded-for")
    if not forwarded:
        return fallback
    for hop in reversed(forwarded.split(",")):
        hop_ip = _parse_ip(hop)
        if hop_ip is None:
            return fallback  # garbled chain: do not guess
        if not _is_trusted(hop_ip, networks):
            return str(hop_ip)
    return fallback  # every hop is a trusted proxy


def get_client_ip(request) -> str:
    """Client IP for a Starlette/FastAPI request (never raises)."""
    peer = request.client.host if getattr(request, "client", None) else None
    return resolve_client_ip(peer, request.headers)
