"""Volume Inspector terminal — BFF WebSocket proxy (WS 3477a6f7 Phase 2).

The Foundry portal has no path to the compute service's pod-exec terminal
WebSocket other than through this BFF. This route accepts the browser xterm
WebSocket and pipes frames verbatim, both directions, to the compute service's
``/volumes/{ns}/inspect/ws/terminal`` endpoint. Auth is handled end-to-end by
the first ``{"token": ...}`` message the browser sends (the compute side
validates it) — the BFF is a transparent relay, matching how the compute
terminal WS authenticates.
"""

import asyncio
import logging
import os

import websockets
from fastapi import APIRouter, WebSocket

logger = logging.getLogger(__name__)

router = APIRouter()

_COMPUTE_HTTP = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")
_COMPUTE_WS = _COMPUTE_HTTP.replace("https://", "wss://").replace("http://", "ws://")


@router.websocket("/volumes/{namespace}/inspect/ws/terminal")
async def inspect_terminal_proxy(client: WebSocket, namespace: str) -> None:
    await client.accept()
    upstream_url = f"{_COMPUTE_WS}/volumes/{namespace}/inspect/ws/terminal"
    try:
        async with websockets.connect(upstream_url, max_size=None,
                                       open_timeout=10) as upstream:
            async def browser_to_compute() -> None:
                try:
                    while True:
                        msg = await client.receive()
                        if msg.get("type") == "websocket.disconnect":
                            return
                        if msg.get("text") is not None:
                            await upstream.send(msg["text"])
                        elif msg.get("bytes") is not None:
                            await upstream.send(msg["bytes"])
                except Exception as e:
                    logger.debug("inspect proxy b2c ended: %s", e)

            async def compute_to_browser() -> None:
                try:
                    async for frame in upstream:
                        if isinstance(frame, (bytes, bytearray)):
                            await client.send_bytes(frame)
                        else:
                            await client.send_text(frame)
                except Exception as e:
                    logger.debug("inspect proxy c2b ended: %s", e)

            done, pending = await asyncio.wait(
                {asyncio.create_task(browser_to_compute()),
                 asyncio.create_task(compute_to_browser())},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
    except Exception as e:
        logger.info("inspect terminal proxy failed for %s: %s", namespace, e)
    finally:
        try:
            await client.close()
        except Exception:
            pass
