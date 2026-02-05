"""Terminal WebSocket proxy for browser-based shell access.

Proxies WebSocket connections from the UI to the ttyd instance
running inside the terminal Docker container. Authentication is
handled here so ttyd itself needs no auth configuration.

Auth flow: client connects, sends a JSON auth message as the first
frame, server validates JWT, then begins bidirectional relay to ttyd.
"""

import asyncio
import json
import logging
import os
from typing import Optional
from urllib.parse import urlparse, urlunparse
from uuid import UUID

import httpx
import websockets
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from websockets.asyncio.client import connect as ws_connect

from config.settings import is_feature_enabled, is_auth_enabled, get_app_db_uri
from core.supabase_client import get_supabase_client

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/terminal", tags=["Terminal"])

# Default: localhost (API runs on host, ttyd port mapped via docker-compose).
# In containerized API deployment, set TTYD_WS_URL=ws://terminal:7681/ws
TTYD_WS_URL = os.environ.get("TTYD_WS_URL", "ws://localhost:7681/ws")
MAX_CLIENT_MESSAGE_SIZE = 1_048_576  # 1MB


def _validate_token(token: str) -> Optional[dict]:
    """Validate a JWT token and check terminal access permissions.

    When auth is disabled, returns an anonymous payload.
    When auth is enabled, validates the JWT and checks that
    the user is a super_admin (terminal is an admin feature).
    """
    if not is_auth_enabled():
        return {"sub": "anonymous", "email": "anonymous@catalyst.local"}

    try:
        supabase = get_supabase_client()
        payload = supabase.validate_token_sync(token)
        if not payload or not payload.get("sub"):
            return None

        # Check user has admin access (terminal is a privileged feature)
        conn_string = get_app_db_uri()
        if conn_string:
            from core.auth_repository import AuthRepository
            auth_repo = AuthRepository(conn_string)
            user = auth_repo.get_user_by_supabase_id(UUID(payload["sub"]))
            if not user or not user.is_super_admin:
                logger.warning(f"Terminal access denied for {payload.get('email')} (not super_admin)")
                return None

        return payload
    except Exception as e:
        logger.warning(f"Terminal JWT validation failed: {e}")
    return None


@router.get("/status")
async def terminal_status():
    """Check terminal container health and feature flag."""
    enabled = is_feature_enabled("terminal_enabled")
    if not enabled:
        return {"enabled": False, "status": "disabled"}

    try:
        async with httpx.AsyncClient() as client:
            parsed = urlparse(TTYD_WS_URL)
            scheme = "https" if parsed.scheme == "wss" else "http"
            health_url = urlunparse((scheme, parsed.netloc, "/", "", "", ""))
            resp = await client.get(health_url, timeout=3)
            healthy = resp.status_code == 200
    except Exception:
        healthy = False

    return {
        "enabled": True,
        "status": "online" if healthy else "offline",
    }


@router.websocket("/ws")
async def terminal_ws(websocket: WebSocket):
    """WebSocket proxy to the terminal container.

    Auth flow:
    1. Accept the WebSocket connection
    2. Wait for first message: JSON with {"token": "<jwt>"}
    3. Validate the token
    4. Begin bidirectional relay to ttyd
    """
    # Check feature flag
    if not is_feature_enabled("terminal_enabled"):
        await websocket.close(code=4403, reason="Terminal module is disabled")
        return

    # Accept first, then authenticate via first message (no token in URL)
    await websocket.accept()

    # Wait for auth handshake
    try:
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=5.0)
        auth_msg = json.loads(raw)
        token = auth_msg.get("token", "")
    except asyncio.TimeoutError:
        await websocket.close(code=4401, reason="Authentication timeout")
        return
    except (json.JSONDecodeError, Exception):
        await websocket.close(code=4401, reason="Invalid auth message")
        return

    if not token:
        await websocket.close(code=4401, reason="Missing authentication token")
        return

    payload = _validate_token(token)
    if not payload:
        await websocket.close(code=4401, reason="Invalid or expired token")
        return

    user_email = payload.get("email", "unknown")
    logger.info(f"Terminal session started for {user_email}")

    # Connect to ttyd (requires 'tty' subprotocol)
    try:
        ttyd_ws = await ws_connect(
            TTYD_WS_URL,
            additional_headers={"Origin": "http://localhost"},
            subprotocols=["tty"],
            max_size=MAX_CLIENT_MESSAGE_SIZE,
        )
        # Complete ttyd auth handshake (no auth configured, send empty token)
        await ttyd_ws.send(json.dumps({"AuthToken": ""}))
        # Wait for ttyd to acknowledge before starting relay
        await asyncio.wait_for(ttyd_ws.recv(), timeout=5.0)
    except asyncio.TimeoutError:
        logger.error("ttyd auth handshake timed out")
        await websocket.send_text("\r\nError: Terminal handshake timed out.\r\n")
        await websocket.close(code=4502, reason="Terminal handshake timeout")
        return
    except Exception as e:
        logger.error(f"Failed to connect to ttyd: {e}")
        await websocket.send_text("\r\nError: Terminal container is not available.\r\n")
        await websocket.close(code=4502, reason="Terminal container unavailable")
        return

    async def client_to_ttyd():
        """Relay messages from browser to ttyd, with size limit."""
        try:
            while True:
                data = await websocket.receive_bytes()
                if len(data) > MAX_CLIENT_MESSAGE_SIZE:
                    logger.warning("Oversized message from client, dropping")
                    continue
                await ttyd_ws.send(data)
        except WebSocketDisconnect:
            pass
        except Exception as e:
            logger.debug(f"client_to_ttyd ended: {e}")

    async def ttyd_to_client():
        """Relay messages from ttyd to browser."""
        try:
            async for message in ttyd_ws:
                if isinstance(message, bytes):
                    await websocket.send_bytes(message)
                else:
                    await websocket.send_text(message)
        except websockets.exceptions.ConnectionClosed:
            pass
        except Exception as e:
            logger.debug(f"ttyd_to_client ended: {e}")

    # Run both relay tasks concurrently
    try:
        done, pending = await asyncio.wait(
            [
                asyncio.create_task(client_to_ttyd()),
                asyncio.create_task(ttyd_to_client()),
            ],
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
    except Exception as e:
        logger.debug(f"Terminal proxy ended: {e}")
    finally:
        try:
            await ttyd_ws.close()
        except Exception:
            pass
        try:
            await websocket.close()
        except Exception:
            pass
        logger.info(f"Terminal session ended for {user_email}")
