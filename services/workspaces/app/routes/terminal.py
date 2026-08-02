"""Workload terminal — BFF WebSocket proxy.

Opens a browser xterm session onto a RUNNING Workload's pod. Frames are
piped verbatim, both directions, to the compute service's pod-exec terminal
WebSocket (``/workspaces/{runtime_id}/ws/terminal``). Auth is end-to-end:
the first ``{"token": ...}`` message the browser sends is validated by the
compute side (editor access required) — the BFF is a transparent relay,
exactly like the volume-inspector terminal proxy in ``inspect.py``.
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


@router.websocket("/runtimes/{runtime_id}/ws/terminal")
async def runtime_terminal_proxy(client: WebSocket, runtime_id: str) -> None:
    await client.accept()
    upstream_url = f"{_COMPUTE_WS}/workspaces/{runtime_id}/ws/terminal"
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
                    logger.debug("terminal proxy b2c ended: %s", e)

            async def compute_to_browser() -> None:
                try:
                    async for frame in upstream:
                        if isinstance(frame, (bytes, bytearray)):
                            await client.send_bytes(frame)
                        else:
                            await client.send_text(frame)
                except Exception as e:
                    logger.debug("terminal proxy c2b ended: %s", e)

            done, pending = await asyncio.wait(
                {asyncio.create_task(browser_to_compute()),
                 asyncio.create_task(compute_to_browser())},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
    except Exception as e:
        logger.info("runtime terminal proxy failed for %s: %s", runtime_id, e)
    finally:
        try:
            await client.close()
        except Exception:
            pass
