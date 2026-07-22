"""Shared pooled HTTP client for BFF → compute proxying (Cycle 1 T4).

Every proxy route used to open a fresh ``httpx.AsyncClient`` per request, paying
TCP/TLS setup each time and keeping no keepalive pool. This module provides one
lazily-created, connection-pooled client reused across all requests. Per-call
timeouts are passed on each ``.get``/``.post``/``.stream`` call, so a single
shared client serves both fast reads and long-lived streams/deploys.
"""

from __future__ import annotations

import httpx

_client: httpx.AsyncClient | None = None


def get_client() -> httpx.AsyncClient:
    """Return the process-wide pooled async client (created on first use)."""
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            limits=httpx.Limits(max_connections=200, max_keepalive_connections=40),
        )
    return _client


async def aclose() -> None:
    """Close the shared client (call on app shutdown)."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
