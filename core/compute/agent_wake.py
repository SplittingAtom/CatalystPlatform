"""Wake-on-invocation for Agent Runtimes (spec fc2ee8af, D1/D4).

Browse/search never wakes a pod; a new turn or ``/invoke`` does. The helper
starts a hibernated pod, lets the caller signal ``runtime.waking`` to its
client, polls until READY, and emits ``agent.runtime.woke`` once (with the
measured wake latency). Timeouts and start failures raise ``AgentWakeError``
so the invocation path can return a visible 503 instead of hanging.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

from core.event_publishers import publish_agent_runtime_event
from models.compute import WorkspaceStatus

logger = logging.getLogger(__name__)

DEFAULT_WAKE_TIMEOUT_S = 90.0
DEFAULT_POLL_S = 2.0
_WAKEABLE = (WorkspaceStatus.STOPPED, WorkspaceStatus.ERROR)


class AgentWakeError(RuntimeError):
    """The agent pod could not be brought to READY."""


@dataclass(frozen=True)
class WakeResult:
    workspace: Any
    woke: bool
    wake_ms: int


async def wake_agent(
    repo: Any,
    provisioner: Any,
    ws: Any,
    owner_id: Any,
    *,
    timeout_s: float = DEFAULT_WAKE_TIMEOUT_S,
    poll_s: float = DEFAULT_POLL_S,
    reason: str = "invocation",
    on_waking: Optional[Callable[[], Any]] = None,
    publish: Callable[..., Any] = publish_agent_runtime_event,
) -> WakeResult:
    """Ensure ``ws`` is READY, starting it if hibernated. Never returns a non-READY pod."""
    if ws.status == WorkspaceStatus.READY:
        return WakeResult(workspace=ws, woke=False, wake_ms=0)

    started = time.monotonic()
    if ws.status in _WAKEABLE:
        try:
            await provisioner.start_workspace(ws.id, owner_id)
        except Exception as e:
            raise AgentWakeError(f"agent {ws.slug} failed to start: {e}") from e
    if on_waking is not None:
        # A client-side notification must never abort the wake itself.
        try:
            result = on_waking()
            if isinstance(result, Awaitable):
                await result
        except Exception as e:
            logger.warning("agent %s: on_waking callback failed: %s", ws.slug, e)

    deadline = started + timeout_s
    current = ws
    while time.monotonic() < deadline:
        current = repo.get_workspace(ws.id) or current
        if current.status == WorkspaceStatus.READY:
            wake_ms = int((time.monotonic() - started) * 1000)
            publish("woke", current.slug, current.id, data={"wake_ms": wake_ms, "reason": reason})
            logger.info("agent %s woke in %dms (%s)", current.slug, wake_ms, reason)
            return WakeResult(workspace=current, woke=True, wake_ms=wake_ms)
        await asyncio.sleep(poll_s)
    status = getattr(getattr(current, "status", None), "value", getattr(current, "status", "?"))
    raise AgentWakeError(f"agent {ws.slug} did not become ready within {timeout_s:.0f}s (status: {status})")
