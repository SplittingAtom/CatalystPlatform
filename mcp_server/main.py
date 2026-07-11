"""Standalone MCP server entrypoint: ``python -m mcp_server.main``.

Escape hatch for promoting the MCP layer to its own Deployment (e.g. if
long-lived MCP sessions ever pressure the API's uvicorn workers). Set
MCP_PROXY_BASE_URL to the API service URL (default http://127.0.0.1:8000)
— the server stays a pure proxy either way.
"""

from __future__ import annotations

import logging
import os


def main() -> None:
    import uvicorn

    from mcp_server.server import build_mcp

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    mcp = build_mcp()
    mcp.settings.streamable_http_path = "/mcp"
    app = mcp.streamable_http_app()  # carries its own lifespan when run directly

    uvicorn.run(
        app,
        host=os.getenv("MCP_HOST", "0.0.0.0"),
        port=int(os.getenv("MCP_PORT", "8819")),
    )


if __name__ == "__main__":
    main()
