"""ASGI integration: flag-gated /mcp mount and session-manager lifecycle.

The MCP app is mounted unconditionally at /mcp; each request checks the
``mcp_enabled`` feature flag so toggling it takes effect without a
restart. The streamable-HTTP session manager must be running for the
app to serve requests — the API's startup/shutdown events call
``start_mcp_session_manager`` / ``stop_mcp_session_manager`` (mounted
sub-apps don't get their own lifespan).
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

_mcp: Optional[Any] = None
_mcp_app: Optional[Any] = None
_session_cm: Optional[Any] = None


def get_mcp() -> Any:
    """Lazily build the FastMCP singleton."""
    global _mcp
    if _mcp is None:
        from mcp_server.server import build_mcp
        _mcp = build_mcp()
    return _mcp


def get_mcp_app() -> Any:
    """Lazily build the streamable-HTTP ASGI app (single instance)."""
    global _mcp_app
    if _mcp_app is None:
        from mcp_server.server import _transport_security

        mcp = get_mcp()
        # mcp 2.x: transport settings live on streamable_http_app(), not
        # the server. The app is mounted at /mcp by the API, so the
        # internal route lives at the mount root.
        _mcp_app = mcp.streamable_http_app(
            streamable_http_path="/",
            stateless_http=True,
            transport_security=_transport_security(),
        )
    return _mcp_app


async def _is_mcp_enabled() -> bool:
    import anyio

    def _check() -> bool:
        try:
            from config.settings import is_feature_enabled
            return is_feature_enabled("mcp_enabled")
        except Exception:
            return False

    return await anyio.to_thread.run_sync(_check)


class FlagGatedMCPApp:
    """ASGI app that serves MCP only while the mcp_enabled flag is on."""

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            # The mount receives no lifespan events; nothing else expected.
            return

        if not await _is_mcp_enabled():
            await send({
                "type": "http.response.start",
                "status": 404,
                "headers": [(b"content-type", b"application/json")],
            })
            await send({
                "type": "http.response.body",
                "body": b'{"detail": "MCP is not enabled"}',
            })
            return

        await get_mcp_app()(scope, receive, send)


async def start_mcp_session_manager() -> None:
    """Enter the streamable-HTTP session manager (API startup)."""
    global _session_cm
    if _session_cm is not None:
        return
    get_mcp_app()  # ensure the session manager exists
    _session_cm = get_mcp().session_manager.run()
    await _session_cm.__aenter__()
    logger.info("MCP session manager started (mounted at /mcp)")


async def stop_mcp_session_manager() -> None:
    """Exit the streamable-HTTP session manager (API shutdown)."""
    global _session_cm
    if _session_cm is None:
        return
    try:
        await _session_cm.__aexit__(None, None, None)
    finally:
        _session_cm = None
    logger.info("MCP session manager stopped")
