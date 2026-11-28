"""Validation of reactor callback endpoints (CAT-281).

The API POSTs workloads to a registered reactor endpoint, so a registration
is an SSRF primitive. Reactors legitimately live on private cluster addresses,
so only the targets that are never a reactor are refused: non-http(s) schemes,
embedded credentials, loopback / unspecified / link-local / multicast /
reserved literals and the cloud metadata hostnames. Hostnames are not resolved
here (the dispatcher connects later); literal-address checks and the
name denylist are the static layer.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_BLOCKED_HOSTS = frozenset({"localhost", "metadata", "metadata.google.internal"})
_METADATA_V6 = ipaddress.ip_address("fd00:ec2::254")


class ReactorEndpointError(ValueError):
    """The endpoint may not be used as a reactor dispatch target."""


def _blocked_ip(ip: ipaddress._BaseAddress) -> bool:
    return bool(
        ip.is_loopback or ip.is_unspecified or ip.is_link_local
        or ip.is_multicast or ip.is_reserved or ip == _METADATA_V6
    )


def validate_reactor_endpoint(endpoint: str) -> str:
    """Return ``endpoint`` unchanged when acceptable, else raise ReactorEndpointError."""
    try:
        parts = urlsplit(endpoint.strip())
        host = (parts.hostname or "").lower()
        parts.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError as exc:
        raise ReactorEndpointError(f"Invalid reactor endpoint: {exc}") from exc

    if parts.scheme not in _ALLOWED_SCHEMES:
        raise ReactorEndpointError("Reactor endpoint must use http or https")
    if not host:
        raise ReactorEndpointError("Reactor endpoint has no host")
    if parts.username or parts.password:
        raise ReactorEndpointError("Reactor endpoint must not contain credentials")
    if host in _BLOCKED_HOSTS:
        raise ReactorEndpointError("Reactor endpoint host is not allowed")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return endpoint
    if _blocked_ip(ip):
        raise ReactorEndpointError("Reactor endpoint address is not allowed")
    return endpoint
