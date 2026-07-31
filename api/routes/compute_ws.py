"""WebSocket endpoints for the Compute module.

Currently hosts the in-pod **terminal** proxy. Build-log streaming is left
as HTTP polling in ``compute_admin`` since the admin UI already polls the
log endpoint; adding a WS later is straightforward.

Auth model mirrors ``api/routes/terminal.py``:
  1. Client accepts the socket and sends a JSON auth frame with ``{"token":
     "<jwt>"}`` as the first message. JWTs are not passed in the URL so
     they don't show up in access logs or browser history.
  2. Server validates the JWT and resolves the Catalyst user.
  3. Server resolves per-workspace access via ``resolve_workspace_access``
     (editor access required for an interactive shell).
  4. Server opens a pod-exec WebSocket to the apiserver and proxies
     bidirectionally, translating the k8s channel protocol to/from the
     xterm.js binary protocol used in the UI.

The client UI uses xterm.js directly (not ttyd), so the frame format is:

   • Client → server: raw stdin bytes (binary), or JSON text messages like
     ``{"resize":{"cols":N,"rows":M}}`` for terminal resize.
   • Server → client: raw stdout/stderr bytes (binary).

This is intentionally simpler than the ttyd binary protocol used for the
shared system terminal — we don't need the 3-byte command/auth framing
because auth happened up front.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shlex
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from config.settings import is_auth_enabled, get_app_db_uri
from core.compute.config import get_compute_settings
from core.compute.k8s_client import (
    EXEC_ERROR_CHANNEL,
    EXEC_RESIZE_CHANNEL,
    EXEC_STDERR_CHANNEL,
    EXEC_STDIN_CHANNEL,
    EXEC_STDOUT_CHANNEL,
    get_k8s_client,
)
from core.compute.repository import ComputeRepository
from core.supabase_client import get_supabase_client
from models.compute import WorkspaceAccessLevel, WorkspaceStatus

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspaces", tags=["Workspaces"])

MAX_CLIENT_MESSAGE_BYTES = 65_536        # one xterm.js binary frame
AUTH_TIMEOUT_SECONDS = 5.0
IDLE_RECV_TIMEOUT_SECONDS = 300          # drop dead clients after 5 min silence

# Foundry terminal prompt — two lines:  ⬢ user@foundry ~/path  then  ❯ .
# Orange hexagon (the forge), cyan user, purple host, blue cwd. The \[ \]
# guards keep readline's column math right despite the ANSI colors.
_FOUNDRY_PS1 = (
    "\\[\\e[38;5;208m\\]⬢\\[\\e[0m\\] "
    "\\[\\e[1;38;5;51m\\]\\u\\[\\e[0m\\]"
    "\\[\\e[2m\\]@\\[\\e[0m\\]"
    "\\[\\e[1;38;5;135m\\]foundry\\[\\e[0m\\] "
    "\\[\\e[38;5;39m\\]\\w\\[\\e[0m\\]"
    "\\n\\[\\e[38;5;208m\\]❯\\[\\e[0m\\] "
)

# Layered on top of the user's own ~/.bashrc (sourced first) so image PATH
# and env setup survive and the Foundry prompt wins afterwards.
_FOUNDRY_RC = (
    "[ -f ~/.bashrc ] && . ~/.bashrc\n"
    "export TERM=xterm-256color\n"
    f"export PS1='{_FOUNDRY_PS1}'\n"
)

# Prefer bash with the Foundry rcfile; fall back to plain sh if the image
# has no bash. The rcfile is written per-session to a fixed tmp path.
FOUNDRY_SHELL_BOOTSTRAP = (
    "if command -v bash > /dev/null 2>&1; then "
    f"printf %s {shlex.quote(_FOUNDRY_RC)} > /tmp/.catalyst-foundry-rc; "
    "exec bash --rcfile /tmp/.catalyst-foundry-rc; "
    "else exec sh; fi"
)


# ---------------------------------------------------------------------------
# Auth helpers — mirror terminal.py but resolve workspace access instead of
# super_admin.
# ---------------------------------------------------------------------------


def _get_repo() -> ComputeRepository:
    uri = get_app_db_uri()
    if not uri:
        raise RuntimeError("Application database not configured")
    return ComputeRepository(uri)


def _resolve_workspace_session(
    token: str, workspace_id: UUID
) -> Optional[tuple[UUID, WorkspaceAccessLevel, str]]:
    """Validate JWT + resolve workspace access.

    Returns ``(user_id, access_level, namespace_slug)`` tuple or ``None``
    if auth fails or access is denied. Separate from the HTTP route auth
    because WebSocket handshakes don't get the middleware chain.
    """
    if not is_auth_enabled():
        repo = _get_repo()
        workspace = repo.get_workspace(workspace_id)
        if workspace is None:
            logger.info("WS resolve: workspace %s not found (auth disabled)", workspace_id)
            return None
        return workspace.owner_id, WorkspaceAccessLevel.ADMIN, workspace.slug

    try:
        supabase = get_supabase_client()
        payload = supabase.validate_token_sync(token)
        if not payload or not payload.get("sub"):
            logger.info("WS resolve: invalid or sub-less payload")
            return None
    except Exception as e:
        logger.warning("WS JWT validation failed: %s", e)
        return None

    from core.auth_repository import AuthRepository

    uri = get_app_db_uri()
    if not uri:
        logger.info("WS resolve: app DB not configured")
        return None
    auth_repo = AuthRepository(uri)
    try:
        user = auth_repo.get_user_by_supabase_id(UUID(payload["sub"]))
    except Exception as e:
        logger.warning("WS user lookup failed: %s", e)
        return None
    if user is None:
        logger.info("WS resolve: no local user for supabase_id=%s", payload.get("sub"))
        return None

    repo = _get_repo()
    workspace = repo.get_workspace(workspace_id)
    if workspace is None:
        logger.info("WS resolve: workspace %s not found", workspace_id)
        return None

    if user.is_super_admin or str(workspace.owner_id) == str(user.id):
        return user.id, WorkspaceAccessLevel.ADMIN, workspace.slug

    level = repo.resolve_effective_access(workspace_id, user.id)
    if level is None:
        logger.info(
            "WS resolve: user=%s has no access to workspace=%s",
            user.id, workspace_id,
        )
        return None
    return user.id, level, workspace.slug


# ---------------------------------------------------------------------------
# Terminal WS
# ---------------------------------------------------------------------------


@router.websocket("/{workspace_id}/ws/terminal")
async def workspace_terminal_ws(websocket: WebSocket, workspace_id: UUID):
    """Bidirectional shell proxy to the workspace pod via ``pod/exec``."""
    await websocket.accept()
    logger.info("WS handshake: workspace=%s accepted", workspace_id)

    # --- 1. Auth handshake -------------------------------------------------
    try:
        raw = await asyncio.wait_for(
            websocket.receive_text(), timeout=AUTH_TIMEOUT_SECONDS,
        )
        logger.info("WS handshake: received auth frame len=%d", len(raw))
        auth_msg = json.loads(raw)
        token = auth_msg.get("token", "")
    except asyncio.TimeoutError:
        logger.info("WS handshake: auth timeout")
        await websocket.close(code=4401, reason="Authentication timeout")
        return
    except json.JSONDecodeError as e:
        logger.info("WS handshake: json decode error %s", e)
        await websocket.close(code=4401, reason="Invalid auth message")
        return
    except Exception as e:
        logger.info("WS handshake: unexpected error %r", e)
        await websocket.close(code=4401, reason="Invalid auth message")
        return

    if not token and is_auth_enabled():
        logger.info("WS handshake: missing token")
        await websocket.close(code=4401, reason="Missing authentication token")
        return

    logger.info("WS handshake: resolving session (token_len=%d)", len(token))
    try:
        session = _resolve_workspace_session(token, workspace_id)
    except Exception as e:
        logger.exception("WS handshake: resolve_workspace_session crashed")
        await websocket.close(code=4500, reason=f"Auth error: {e}")
        return
    logger.info("WS handshake: session=%s", "ok" if session else "denied")
    if session is None:
        await websocket.close(code=4401, reason="Not authorized for this workspace")
        return
    user_id, access_level, slug = session

    # Editor (or higher) required to run code in the workspace. Readers get
    # 403 — we don't want them to execute shell commands.
    rank = {
        WorkspaceAccessLevel.READER: 1,
        WorkspaceAccessLevel.EDITOR: 2,
        WorkspaceAccessLevel.ADMIN: 3,
    }
    if rank[access_level] < rank[WorkspaceAccessLevel.EDITOR]:
        logger.warning(
            "WS handshake: editor required, got %s", access_level,
        )
        await websocket.close(
            code=4403, reason="Editor access required for in-pod terminal",
        )
        return

    # --- 2. Look up the workspace and validate it's ready ------------------
    repo = _get_repo()
    workspace = repo.get_workspace(workspace_id)
    if workspace is None:
        logger.info("WS handshake: workspace %s not found", workspace_id)
        await websocket.close(code=4404, reason="Workspace not found")
        return
    logger.info("WS handshake: status=%s", workspace.status.value)
    if workspace.status != WorkspaceStatus.READY:
        await websocket.send_text(
            f"\r\nError: Workspace is not running (status={workspace.status.value})\r\n"
        )
        await websocket.close(code=4409, reason="Workspace not running")
        return

    logger.warning(
        "WS terminal opened: workspace=%s slug=%s user=%s",
        workspace_id, slug, user_id,
    )

    # --- 3. Open the pod-exec stream to the apiserver ----------------------
    k8s_client = get_k8s_client()
    settings = get_compute_settings()
    if settings.dry_run:
        await websocket.send_text("\r\nDry-run mode: pod exec disabled.\r\n")
        await websocket.close(code=4503, reason="Dry-run mode")
        return

    shell_cmd = ["/bin/sh", "-c", FOUNDRY_SHELL_BOOTSTRAP]

    try:
        stream_cm = k8s_client.open_pod_exec_stream(
            workspace.namespace, slug,
            command=shell_cmd, container="workspace", tty=True,
        )
    except Exception as e:
        logger.exception("Failed to prepare pod exec stream")
        await websocket.send_text(f"\r\nError: {e}\r\n")
        await websocket.close(code=4502, reason="Exec setup failed")
        return

    try:
        async with stream_cm as k8s_ws:
            await _relay_session(websocket, k8s_ws)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.exception("Pod exec session ended with error")
        try:
            await websocket.send_text(f"\r\nError: {e}\r\n")
        except Exception:
            pass
    finally:
        logger.info("WS terminal closed: workspace=%s", workspace_id)
        try:
            await websocket.close()
        except Exception:
            pass


async def _relay_session(client_ws: WebSocket, k8s_ws: Any) -> None:
    """Run both relay directions until one side closes.

    ``client_ws`` is the FastAPI :class:`WebSocket` connected to the
    browser. ``k8s_ws`` is an aiohttp ClientWebSocketResponse talking to
    the apiserver pod-exec endpoint.
    """
    loop_done: asyncio.Event = asyncio.Event()

    async def client_to_k8s() -> None:
        """Browser → apiserver. Handles resize JSON and binary stdin."""
        try:
            while not loop_done.is_set():
                try:
                    msg = await asyncio.wait_for(
                        client_ws.receive(), timeout=IDLE_RECV_TIMEOUT_SECONDS,
                    )
                except asyncio.TimeoutError:
                    # Idle — send a keepalive pulse as a stdin empty write
                    # so the apiserver WS doesn't reap us. Safe because
                    # we're writing a zero-length stdin frame.
                    await k8s_ws.send_bytes(bytes([EXEC_STDIN_CHANNEL]))
                    continue

                if msg.get("type") == "websocket.disconnect":
                    return

                if "text" in msg and msg["text"] is not None:
                    # Resize is the only text message we honor. Ignore
                    # anything else to avoid surprise behavior.
                    try:
                        parsed = json.loads(msg["text"])
                    except (json.JSONDecodeError, TypeError):
                        continue
                    resize = parsed.get("resize")
                    if isinstance(resize, dict):
                        payload = json.dumps(
                            {
                                "Width": int(resize.get("cols", 80)),
                                "Height": int(resize.get("rows", 24)),
                            }
                        ).encode("utf-8")
                        await k8s_ws.send_bytes(
                            bytes([EXEC_RESIZE_CHANNEL]) + payload,
                        )
                elif "bytes" in msg and msg["bytes"] is not None:
                    data: bytes = msg["bytes"]
                    if len(data) > MAX_CLIENT_MESSAGE_BYTES:
                        logger.warning("Dropping oversized client frame (%d B)", len(data))
                        continue
                    await k8s_ws.send_bytes(
                        bytes([EXEC_STDIN_CHANNEL]) + data,
                    )
        except WebSocketDisconnect:
            pass
        except Exception as e:
            logger.debug("client_to_k8s ended: %s", e)
        finally:
            loop_done.set()

    async def k8s_to_client() -> None:
        """Apiserver → browser. Strips the channel byte and forwards."""
        try:
            async for message in k8s_ws:
                # aiohttp WSMessage: .type, .data
                mtype = getattr(message, "type", None)
                data = getattr(message, "data", None)

                # Gracefully handle close/ping/pong without forwarding.
                type_name = getattr(mtype, "name", "").lower()
                if type_name in ("close", "closing", "closed"):
                    break
                if type_name in ("ping", "pong"):
                    continue

                if isinstance(data, (bytes, bytearray)):
                    if not data:
                        continue
                    channel = data[0]
                    payload = bytes(data[1:])
                    if channel in (EXEC_STDOUT_CHANNEL, EXEC_STDERR_CHANNEL):
                        if payload:
                            await client_ws.send_bytes(payload)
                    elif channel == EXEC_ERROR_CHANNEL:
                        # k8s sends a JSON status when the exec fails;
                        # forward it verbatim as a text frame so the UI can
                        # surface it in the terminal pane.
                        if payload:
                            try:
                                await client_ws.send_text(
                                    "\r\n[error] "
                                    + payload.decode("utf-8", errors="replace")
                                    + "\r\n"
                                )
                            except Exception:
                                pass
                        break
                    # Ignore resize (we don't expect inbound resize) and
                    # unknown channels.
                elif isinstance(data, str):
                    # Text frames are rare from pod-exec; forward as text.
                    await client_ws.send_text(data)
        except Exception as e:
            logger.debug("k8s_to_client ended: %s", e)
        finally:
            loop_done.set()

    tasks = [
        asyncio.create_task(client_to_k8s()),
        asyncio.create_task(k8s_to_client()),
    ]
    try:
        await loop_done.wait()
    finally:
        for t in tasks:
            t.cancel()
        for t in tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
