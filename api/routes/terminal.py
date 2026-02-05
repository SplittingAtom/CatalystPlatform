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
import time
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlparse, urlunparse
from uuid import UUID, uuid4

import httpx
import websockets
from fastapi import APIRouter, Header, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from websockets.asyncio.client import connect as ws_connect

from config.settings import is_feature_enabled, is_auth_enabled, get_app_db_uri
from core.supabase_client import get_supabase_client

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/terminal", tags=["Terminal"])

# Default: localhost (API runs on host, ttyd port mapped via docker-compose.dev.yml).
# In containerized/production deployment, set TTYD_WS_URL=ws://terminal:7681/ws
TTYD_WS_URL = os.environ.get("TTYD_WS_URL", "ws://localhost:7681/ws")
MAX_CLIENT_MESSAGE_SIZE = 1_048_576  # 1MB

# ── Terminal config file management ─────────────────────────────

# Resolve docker/terminal/ directory relative to project root
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_TERMINAL_DIR = _PROJECT_ROOT / "docker" / "terminal"

# Map logical names to actual filenames
_FILE_MAP: dict[str, str] = {
    "dockerfile": "Dockerfile",
    "entrypoint": "entrypoint.sh",
    "bashrc": ".bashrc",
}

# Max file content size: 100KB
_MAX_FILE_SIZE = 102_400


class TerminalFileUpdate(BaseModel):
    file: Literal["dockerfile", "entrypoint", "bashrc"]
    content: str = Field(..., max_length=_MAX_FILE_SIZE)


class BuildState(BaseModel):
    build_id: str
    status: Literal["building", "success", "failed"]
    logs: str = ""
    started_at: float
    completed_at: Optional[float] = None
    duration_seconds: Optional[float] = None


# In-memory build state (single concurrent build allowed)
_build_states: dict[str, BuildState] = {}
_build_lock = asyncio.Lock()
_BUILD_TTL_SECONDS = 3600  # auto-cleanup after 1 hour
_MAX_LOG_SIZE = 512_000  # 512KB max log retention


def _safe_resolve(filepath: Path) -> Path:
    """Resolve path and verify it stays within the terminal directory."""
    resolved = filepath.resolve()
    terminal_dir = _TERMINAL_DIR.resolve()
    if not str(resolved).startswith(str(terminal_dir) + os.sep) and resolved != terminal_dir:
        raise HTTPException(
            status_code=403,
            detail=f"Path escapes terminal directory: {filepath.name}",
        )
    return resolved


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


def _validate_http_auth(authorization: Optional[str]) -> dict:
    """Validate Authorization header for REST endpoints. Raises HTTPException."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")
    token = authorization.removeprefix("Bearer ")
    payload = _validate_token(token)
    if not payload:
        raise HTTPException(status_code=403, detail="Insufficient permissions (super_admin required)")
    return payload


def _cleanup_stale_builds() -> None:
    """Remove build states older than TTL."""
    now = time.time()
    stale = [
        bid for bid, state in _build_states.items()
        if now - state.started_at > _BUILD_TTL_SECONDS
    ]
    for bid in stale:
        del _build_states[bid]


@router.get("/config/files")
async def get_terminal_files(authorization: Optional[str] = Header(None)):
    """Read the terminal container's editable config files."""
    _validate_http_auth(authorization)

    result: dict[str, str] = {}
    for key, filename in _FILE_MAP.items():
        filepath = _safe_resolve(_TERMINAL_DIR / filename)
        try:
            result[key] = filepath.read_text(encoding="utf-8")
        except FileNotFoundError:
            result[key] = ""
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Failed to read {filename}: {exc}")
    return result


@router.put("/config/files")
async def update_terminal_file(
    body: TerminalFileUpdate,
    authorization: Optional[str] = Header(None),
):
    """Save a modified terminal config file (atomic write)."""
    payload = _validate_http_auth(authorization)
    user_email = payload.get("email", "unknown")

    filename = _FILE_MAP[body.file]
    filepath = _safe_resolve(_TERMINAL_DIR / filename)
    tmp_path = filepath.with_suffix(".tmp")

    try:
        tmp_path.write_text(body.content, encoding="utf-8")
        tmp_path.rename(filepath)
    except OSError as exc:
        # Clean up temp file on failure
        tmp_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Failed to write {filename}: {exc}")

    logger.info(f"Terminal config '{filename}' updated by {user_email}")
    return {"success": True, "file": body.file, "size": len(body.content)}


@router.post("/rebuild")
async def trigger_rebuild(authorization: Optional[str] = Header(None)):
    """Trigger docker compose rebuild of the terminal container."""
    payload = _validate_http_auth(authorization)
    user_email = payload.get("email", "unknown")

    async with _build_lock:
        _cleanup_stale_builds()

        # Check no build already in progress
        for state in _build_states.values():
            if state.status == "building":
                raise HTTPException(
                    status_code=409,
                    detail=f"Build {state.build_id} already in progress",
                )

        build_id = str(uuid4())
        state = BuildState(
            build_id=build_id,
            status="building",
            started_at=time.time(),
        )
        _build_states[build_id] = state

    logger.info("Terminal rebuild triggered by %s (build_id=%s)", user_email, build_id)

    # Launch build in background
    asyncio.create_task(_run_build(build_id))

    return {"build_id": build_id, "status": "building"}


def _update_build_logs(state: BuildState, logs_parts: list[str]) -> None:
    """Update build state logs, capping at max size."""
    combined = "".join(logs_parts)
    if len(combined) > _MAX_LOG_SIZE:
        combined = "...(truncated)\n" + combined[-_MAX_LOG_SIZE:]
    state.logs = combined


async def _collect_output(
    proc: asyncio.subprocess.Process,
    state: BuildState,
    logs_parts: list[str],
) -> None:
    """Read subprocess stdout and update build logs."""
    if proc.stdout is None:
        state.logs += "\nInternal error: subprocess stdout not captured\n"
        return
    line_count = 0
    async for line in proc.stdout:
        decoded = line.decode("utf-8", errors="replace")
        logs_parts.append(decoded)
        line_count += 1
        if line_count % 20 == 0:
            _update_build_logs(state, logs_parts)
    _update_build_logs(state, logs_parts)


async def _run_build(build_id: str) -> None:
    """Execute docker compose build + up in a subprocess."""
    state = _build_states.get(build_id)
    if not state:
        return

    try:
        proc = await asyncio.create_subprocess_exec(
            "docker", "compose",
            "-f", str(_PROJECT_ROOT / "docker-compose.yml"),
            "build", "--no-cache", "terminal",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=str(_PROJECT_ROOT),
        )

        logs_parts: list[str] = []
        await _collect_output(proc, state, logs_parts)
        await proc.wait()

        if proc.returncode != 0:
            state.status = "failed"
            state.completed_at = time.time()
            state.duration_seconds = state.completed_at - state.started_at
            logger.error("Terminal build %s failed (exit %s)", build_id, proc.returncode)
            return

        # Build succeeded — now bring the container up
        up_proc = await asyncio.create_subprocess_exec(
            "docker", "compose",
            "-f", str(_PROJECT_ROOT / "docker-compose.yml"),
            "up", "-d", "terminal",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=str(_PROJECT_ROOT),
        )

        await _collect_output(up_proc, state, logs_parts)
        await up_proc.wait()

        if up_proc.returncode == 0:
            state.status = "success"
        else:
            state.status = "failed"

    except Exception as exc:
        state.status = "failed"
        state.logs += f"\nInternal error: {exc}\n"
        logger.exception("Terminal build %s error", build_id)
    finally:
        state.completed_at = time.time()
        state.duration_seconds = state.completed_at - state.started_at


@router.get("/rebuild/{build_id}")
async def get_build_status(
    build_id: UUID,
    authorization: Optional[str] = Header(None),
):
    """Poll build status and logs."""
    _validate_http_auth(authorization)
    _cleanup_stale_builds()

    state = _build_states.get(str(build_id))
    if not state:
        raise HTTPException(status_code=404, detail="Build not found")

    return {
        "build_id": state.build_id,
        "status": state.status,
        "logs": state.logs,
        "started_at": state.started_at,
        "completed_at": state.completed_at,
        "duration_seconds": state.duration_seconds,
    }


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
