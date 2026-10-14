"""Compute-side session relay for Agent Runtimes (spec fc2ee8af, D3/D4).

The control plane owns session ids and never lets clients reach a pod: every
session call goes browser → BFF → here → the pod's ClusterIP Service. The pod
opens-or-creates the Pi session of the id it is given (``POST /sessions
{id}``, idempotent), so a hibernated pod resumes a session's history from its
PV on wake. Turns are relayed as SSE byte-for-byte; the relay only *reads*
``turn.end`` to record usage.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

import httpx

from core.compute import names

logger = logging.getLogger(__name__)

SESSION_ID_RE = r"^[a-z0-9](?:[a-z0-9._-]{0,62}[a-z0-9])?$"
POD_PORT = 80
CONNECT_TIMEOUT_S = 10.0


class PodError(RuntimeError):
    """The pod answered with an error status (or was unreachable)."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"pod returned {status}: {detail}")
        self.status = status
        self.detail = detail


def new_session_id() -> str:
    return uuid.uuid4().hex


def pod_base_url(ws: Any) -> str:
    """In-cluster FQDN of the agent pod's protocol port (never an ingress)."""
    svc = names.workspace_app_name(ws.slug)
    return f"http://{svc}.{ws.namespace}.svc.cluster.local:{POD_PORT}"


KEEPALIVE = b": keepalive\n\n"


def sse_event(event: str, data: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n".encode("utf-8")


@dataclass
class SseParser:
    """Incremental SSE parser: feed raw chunks, get (event, data) tuples."""
    _buf: str = ""
    _event: Optional[str] = None
    _data: list[str] = field(default_factory=list)

    def feed(self, chunk: bytes) -> list[tuple[str, Any]]:
        self._buf += chunk.decode("utf-8", "replace")
        out: list[tuple[str, Any]] = []
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            line = line.rstrip("\r")
            if line == "":
                if self._event is not None:
                    raw = "\n".join(self._data)
                    try:
                        payload: Any = json.loads(raw) if raw else {}
                    except json.JSONDecodeError:
                        payload = {"raw": raw}
                    out.append((self._event, payload))
                self._event, self._data = None, []
            elif line.startswith("event:"):
                self._event = line[6:].strip()
            elif line.startswith("data:"):
                self._data.append(line[5:].lstrip())
        return out


def _detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict) and "detail" in body:
            return str(body["detail"])
    except ValueError:
        pass
    return resp.text[:300] or f"HTTP {resp.status_code}"


async def pod_request(client: httpx.AsyncClient, method: str, url: str, *, json_body: Optional[dict] = None) -> Any:
    """One JSON request to the pod; non-2xx → PodError, transport errors → PodError(502)."""
    try:
        resp = await client.request(method, url, json=json_body)
    except httpx.HTTPError as e:
        raise PodError(502, f"agent pod unreachable: {e}") from e
    if resp.status_code >= 400:
        raise PodError(resp.status_code, _detail(resp))
    try:
        return resp.json()
    except ValueError as e:
        raise PodError(502, f"agent pod returned a non-JSON body: {e}") from e


async def ensure_pod_session(client: httpx.AsyncClient, base: str, session_id: str, *,
                             headless: bool = False, agent: Optional[dict[str, Any]] = None,
                             history: Optional[list[dict[str, Any]]] = None) -> Any:
    """Idempotently make the pod know ``session_id``. With ``history`` (Pi
    AgentMessages from the record) the pod rebuilds its session file when the
    PV has none; the response's ``session_file`` says present|rebuilt|absent."""
    body: dict[str, Any] = {"id": session_id, "headless": headless, "agent": agent or {}}
    if history is not None:
        body["history"] = history
    return await pod_request(client, "POST", f"{base}/sessions", json_body=body)


UsageHook = Callable[[str, dict[str, Any]], Awaitable[None]]


async def relay_turn(client: httpx.AsyncClient, base: str, session_id: str, message: str,
                     *, on_turn_end: Optional[UsageHook] = None) -> AsyncIterator[bytes]:
    """Stream the pod's SSE for one turn. Raises PodError before the first byte
    on a non-200; afterwards transport errors become a trailing ``error`` event."""
    parser = SseParser()
    ended = False
    try:
        async with client.stream("POST", f"{base}/sessions/{session_id}/turns", json={"message": message}) as resp:
            if resp.status_code != 200:
                await resp.aread()
                raise PodError(resp.status_code, _detail(resp))
            async for chunk in resp.aiter_bytes():
                for event, data in parser.feed(chunk):
                    if event == "turn.end":
                        ended = True
                        if on_turn_end is not None:
                            await on_turn_end(str(data.get("status", "completed")), dict(data.get("usage") or {}))
                yield chunk
    except httpx.HTTPError as e:
        logger.warning("turn relay for session %s broke mid-stream: %s", session_id, e)
        if not ended and on_turn_end is not None:
            await on_turn_end("error", {})
        yield sse_event("error", {"session_id": session_id, "message": f"stream interrupted: {e}"})
