"""Deprecation-window proxy for the extracted compute service.

The Data Lake API no longer serves /compute/* and /workspaces/* itself —
catalyst-compute (services/compute) owns those tables and the k8s workloads.
Legacy clients (the current UI) keep their URLs; this module forwards
HTTP verbatim and bridges the one WebSocket route (workspace terminal).

Remove together with the legacy routes at the end of the deprecation window.
"""

import asyncio
import logging
import os

import httpx
import websockets
from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Compute Proxy"])

COMPUTE_SERVICE_URL = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")

# Hop-by-hop headers must not be forwarded either direction.
_HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "host", "content-length",
}

_client: httpx.AsyncClient | None = None


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(base_url=COMPUTE_SERVICE_URL, timeout=120)
    return _client


async def _forward(request: Request, path: str) -> Response:
    headers = {
        name: value for name, value in request.headers.items()
        if name.lower() not in _HOP_HEADERS
    }
    body = await request.body()
    try:
        upstream = await _get_client().request(
            request.method, path, params=request.query_params,
            headers=headers, content=body,
        )
    except httpx.HTTPError as e:
        logger.error("compute proxy error for %s %s: %s", request.method, path, e)
        return Response(
            content='{"detail":"compute service unavailable"}',
            status_code=502, media_type="application/json",
        )
    # httpx has already decompressed upstream.content, so the upstream
    # Content-Encoding no longer describes the body. Passing it on made
    # clients try to gunzip plain bytes (CAT-412).
    response_headers = {
        name: value for name, value in upstream.headers.items()
        if name.lower() not in _HOP_HEADERS and name.lower() != "content-encoding"
    }
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=response_headers,
    )


@router.websocket("/workspaces/{workspace_id}/ws/terminal")
async def proxy_workspace_terminal(websocket: WebSocket, workspace_id: str):
    """Bidirectional WS bridge to the compute service's terminal endpoint."""
    await websocket.accept(subprotocol=websocket.headers.get("sec-websocket-protocol"))
    upstream_url = (
        COMPUTE_SERVICE_URL.replace("http://", "ws://").replace("https://", "wss://")
        + f"/workspaces/{workspace_id}/ws/terminal"
    )
    try:
        async with websockets.connect(upstream_url, max_size=None) as upstream:

            async def client_to_upstream():
                while True:
                    message = await websocket.receive()
                    if message.get("type") == "websocket.disconnect":
                        break
                    if message.get("bytes") is not None:
                        await upstream.send(message["bytes"])
                    elif message.get("text") is not None:
                        await upstream.send(message["text"])

            async def upstream_to_client():
                async for frame in upstream:
                    if isinstance(frame, bytes):
                        await websocket.send_bytes(frame)
                    else:
                        await websocket.send_text(frame)

            done, pending = await asyncio.wait(
                [asyncio.create_task(client_to_upstream()),
                 asyncio.create_task(upstream_to_client())],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
    except (WebSocketDisconnect, websockets.ConnectionClosed):
        pass
    except Exception as e:
        logger.warning("compute WS proxy error for %s: %s", workspace_id, e)
    finally:
        try:
            await websocket.close()
        except Exception:
            pass


@router.api_route(
    "/compute/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
async def proxy_compute(request: Request, path: str):
    return await _forward(request, f"/compute/{path}")


@router.api_route(
    "/workspaces/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
async def proxy_workspaces(request: Request, path: str):
    return await _forward(request, f"/workspaces/{path}")


@router.api_route("/workspaces", methods=["GET", "POST"], include_in_schema=False)
async def proxy_workspaces_root(request: Request):
    return await _forward(request, "/workspaces")


@router.api_route(
    "/agents/{path:path}",
    methods=["GET", "POST"],
    include_in_schema=False,
)
async def proxy_agents(request: Request, path: str):
    """Agent invocation from inside a Runtime: a notebook uses its injected
    CATALYST_API_URL + CATALYST_API_KEY to POST $CATALYST_API_URL/agents/{id}/
    invoke, which forwards to the compute invocation choke point (v1.4)."""
    return await _forward(request, f"/agents/{path}")
