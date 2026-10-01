"""Run-aware idle detection for Agent Runtimes (spec fc2ee8af, D1/D13).

A conversational agent pod is mostly network-bound (waiting on the model
gateway), so CPU is an unreliable idle signal in both directions: a long turn
can dip below the CPU threshold (false idle → hibernate mid-turn) and a chatty
sidecar can keep an unused pod warm. Agents therefore idle on *runs*: a pod is
idle when no run is active and the idle window has elapsed since the later of
pod readiness and the last run's completion. ``always_on`` opts out.

Fail-safe: any repository error means "not idle" — never hibernate on missing data.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Protocol

logger = logging.getLogger(__name__)

DEFAULT_IDLE_MINUTES = 30


class _RunRepo(Protocol):
    def count_active_agent_runs(self, workspace_id: Any) -> int: ...
    def last_agent_run_finished_at(self, workspace_id: Any) -> datetime | None: ...


def _utc(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    return ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)


def agent_idle_seconds(ws: Any) -> int:
    """The idle window for an agent Runtime; 0 means "never hibernate"."""
    if bool(getattr(ws, "always_on", False)):
        return 0
    minutes = int(getattr(ws, "idle_timeout_minutes", DEFAULT_IDLE_MINUTES) or DEFAULT_IDLE_MINUTES)
    return minutes * 60


def agent_is_idle(repo: _RunRepo, ws: Any, idle_seconds: int, *, now: datetime | None = None) -> bool:
    """True when the agent has no active run and ``idle_seconds`` elapsed since
    its last activity (pod ready / last run finished)."""
    if idle_seconds <= 0:
        return False
    now = now or datetime.now(timezone.utc)
    try:
        if repo.count_active_agent_runs(ws.id) > 0:
            return False
        last_run = _utc(repo.last_agent_run_finished_at(ws.id))
    except Exception as e:  # fail safe
        logger.warning("agent idle check for %s failed (%s); treating as active", getattr(ws, "slug", ws), e)
        return False
    candidates = [t for t in (_utc(getattr(ws, "ready_at", None)),
                              _utc(getattr(ws, "last_started_at", None)), last_run) if t]
    if not candidates:
        return False
    return (now - max(candidates)).total_seconds() >= idle_seconds
