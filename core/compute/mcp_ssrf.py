"""SSRF filter for addresses a third party gives us (spec fc2ee8af D7).

Written for the MCP servers agents connected to (removed, CAT-388); MCP sign-in
uses it for client metadata documents (``core/oauth/client_metadata.py``). The
control plane fetches such a URL, so it must never point inside the cluster or
at the cloud metadata service. Rules: ``https`` only, no userinfo, no loopback / private /
link-local / multicast / reserved / unspecified target — whether written as a
literal or reached through DNS (every resolved address is checked, which closes
the rebind-to-private gap for the validation step). Internal name suffixes
(``localhost``, ``.svc``, ``.cluster.local``, ``.internal``, ``.local``) are
rejected outright.

Lab clusters publish their hosts on RFC-1918 ingress addresses; an operator may
list name patterns in ``AGENTS_MCP_ALLOWED_HOSTS`` (comma-separated, ``*.``
prefix wildcard) that skip the private-range check. The https-only rule and the
metadata / loopback / unspecified blocks still apply to allowed names.
"""

from __future__ import annotations

import fnmatch
import ipaddress
import os
import socket
from typing import Callable, Iterable
from urllib.parse import urlsplit, urlunsplit

ALLOWED_HOSTS_ENV = "AGENTS_MCP_ALLOWED_HOSTS"
_INTERNAL_SUFFIXES = (".svc", ".cluster.local", ".internal", ".local", ".localhost")
_INTERNAL_NAMES = frozenset({"localhost", "metadata", "metadata.google.internal"})
_METADATA_IPS = frozenset({ipaddress.ip_address("169.254.169.254"), ipaddress.ip_address("fd00:ec2::254")})

Resolver = Callable[..., Iterable[tuple]]


class SsrfError(ValueError):
    """The URL may not be used as an MCP server endpoint."""


def is_blocked_address(ip: ipaddress._BaseAddress) -> bool:
    """Loopback, private, link-local (incl. 169.254.169.254), multicast, reserved, unspecified,
    and anything else that is not public, such as the shared range 100.64.0.0/10 (CAT-362)."""
    return bool(not ip.is_global or ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def is_always_blocked_address(ip: ipaddress._BaseAddress) -> bool:
    """What even an operator allow-list never unlocks: loopback, unspecified, the metadata endpoints."""
    return bool(ip.is_loopback or ip.is_unspecified or ip in _METADATA_IPS)


def allowed_hosts_from_env(env: dict[str, str] | None = None) -> tuple[str, ...]:
    raw = (os.environ if env is None else env).get(ALLOWED_HOSTS_ENV, "")
    return tuple(p.strip().lower() for p in raw.split(",") if p.strip())


def _host_allowed(host: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(host, p) for p in patterns)


def _literal_ip(host: str) -> ipaddress._BaseAddress | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _resolved_ips(host: str, resolve: Resolver) -> list[ipaddress._BaseAddress]:
    try:
        infos = list(resolve(host, None))
    except (OSError, ValueError) as e:
        raise SsrfError(f"cannot resolve host {host!r}: {e}") from e
    ips: list[ipaddress._BaseAddress] = []
    for info in infos:
        addr = info[4][0] if len(info) > 4 and info[4] else None
        if addr:
            ip = _literal_ip(str(addr).split("%", 1)[0])
            if ip is not None:
                ips.append(ip)
    if not ips:
        raise SsrfError(f"cannot resolve host {host!r}: no addresses")
    return ips


def validate_mcp_url(url: str, *, resolve: Resolver = socket.getaddrinfo, allowed_hosts: Iterable[str] | None = None) -> str:
    """Return the normalized URL (fragment dropped) or raise :class:`SsrfError`."""
    try:
        parts = urlsplit((url or "").strip())
    except ValueError as e:
        raise SsrfError(f"malformed URL: {e}") from e
    if parts.scheme != "https":
        raise SsrfError("MCP server URLs must use https")
    if not parts.hostname:
        raise SsrfError("MCP server URL has no host")
    if parts.username or parts.password:
        raise SsrfError("credentials in the URL are not allowed")
    host = parts.hostname.lower()
    if host in _INTERNAL_NAMES or host.endswith(_INTERNAL_SUFFIXES):
        raise SsrfError(f"host {host!r} is an internal name")
    patterns = tuple(allowed_hosts) if allowed_hosts is not None else allowed_hosts_from_env()
    allowed = _host_allowed(host, patterns)
    literal = _literal_ip(host)
    ips = [literal] if literal is not None else _resolved_ips(host, resolve)
    for ip in ips:
        if is_always_blocked_address(ip) or (not allowed and is_blocked_address(ip)):
            where = "is" if literal is not None else "resolves to"
            raise SsrfError(f"host {host!r} {where} a blocked address range")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
