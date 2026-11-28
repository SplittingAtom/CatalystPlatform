"""Edge-attested client IP resolution (CAT-204).

``X-Forwarded-For`` is attacker-controlled unless the request provably crossed
our edge proxy. Traefik adds ``X-Catalyst-Edge: <secret>`` on every public
route (a headers middleware, which OVERWRITES any client-sent value), and
``EDGE_PROXY_SECRET`` holds the same secret here. XFF is honoured only when
the header matches (constant-time compare); an unset or empty secret means XFF
is NEVER trusted and the TCP peer is the client. In-cluster pods (including
Foundry workloads) cannot know the secret, so they cannot forge a client IP.

When attested, the client is the right-most XFF hop (Traefik appends the real
peer; hops to its left were supplied by the caller and can be forged).
Internal services (rust-flight, mcp) forward the resolved IP as a single hop
together with the edge secret. ``TRUSTED_PROXY_CIDRS`` is an optional extra
peer check (default empty = no check). Garbled chains fall back to the peer.
"""

from __future__ import annotations

import ipaddress
import logging
import hmac
import os
from functools import lru_cache
from typing import Mapping, Optional

logger = logging.getLogger(__name__)

TRUSTED_PROXY_CIDRS_ENV = "TRUSTED_PROXY_CIDRS"
EDGE_PROXY_SECRET_ENV = "EDGE_PROXY_SECRET"
EDGE_HEADER = "X-Catalyst-Edge"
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


def _header(headers: Mapping[str, str], name: str) -> str:
    return headers.get(name) or headers.get(name.lower()) or ""


def _edge_attested(headers: Mapping[str, str]) -> bool:
    secret = os.getenv(EDGE_PROXY_SECRET_ENV, "")
    presented = _header(headers, EDGE_HEADER)
    if not secret or not presented:
        return False
    return hmac.compare_digest(presented.encode(), secret.encode())


def resolve_client_ip(peer: Optional[str], headers: Mapping[str, str]) -> str:
    """Resolve the client IP from the TCP peer and request headers."""
    fallback = peer or UNKNOWN_CLIENT
    if not _edge_attested(headers):
        return fallback
    networks = _trusted_networks()
    if networks:  # optional extra check: the peer must also be an allowed proxy
        peer_ip = _parse_ip(peer) if peer else None
        if peer_ip is None or not _is_trusted(peer_ip, networks):
            return fallback

    forwarded = _header(headers, "X-Forwarded-For")
    if not forwarded:
        return fallback
    for hop in reversed(forwarded.split(",")):
        hop_ip = _parse_ip(hop)
        if hop_ip is None:
            return fallback  # garbled chain: do not guess
        if not networks or not _is_trusted(hop_ip, networks):
            return str(hop_ip)
    return fallback  # every hop is a trusted proxy


def get_client_ip(request) -> str:
    """Client IP for a Starlette/FastAPI request (never raises)."""
    peer = request.client.host if getattr(request, "client", None) else None
    return resolve_client_ip(peer, request.headers)
