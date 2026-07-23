"""Per-Runtime + per-Reaction usage attribution for headless Agent Runtimes
(spec 0caa3c5e P1 · ticket 3).

Two grains of usage feed the Phase-2 budget/dead-man guardrail and the Phase-3
fleet panel:

  * **tokens** — JOINED from the Model Gateway's ``events:models`` stream
    (``models.request.completed``) by the agent-tier key's ``workspace`` (= the
    Runtime slug). We READ the gateway stream; we never copy token counts into
    compute's own store (Foundry Runtimes rule: one source of truth).
  * **runtime-minutes** — derived from the Runtime lifecycle
    (``agent_started_at`` → ``agent_finished_at``), the compute-owned signal.

Both roll up per Runtime and aggregate by ``reaction_id``.
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

_MODELS_STREAM = "events:models"
_COMPLETED = "models.request.completed"

# The reaction dispatcher calls token_usage_by_workspace on the HOT PATH (budget
# guardrail, per matching event) — an O(max_events) Valkey scan. Cache the
# default-window result for a few seconds so a burst of events doesn't re-scan
# the stream each time (WS 2d54b618).
_USAGE_CACHE_TTL = float(os.getenv("REACTION_USAGE_CACHE_TTL", "5"))
_usage_cache: dict[str, Any] = {"ts": -1e9, "val": {}}


def _blank_tokens() -> dict[str, int]:
    return {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def token_usage_by_workspace(max_events: int = 5000) -> dict[str, dict[str, int]]:
    """Sum gateway token usage per workspace slug from ``events:models``.

    Returns ``{slug: {requests, prompt_tokens, completion_tokens, total_tokens}}``.
    Empty (not an error) when the Event Hub is unavailable — usage is best-effort.
    """
    # Short-TTL cache of the default window (the guardrail hot path).
    now = time.monotonic()
    if max_events == 5000 and (now - _usage_cache["ts"]) < _USAGE_CACHE_TTL:
        return _usage_cache["val"]

    try:
        from core.event_hub import get_event_hub
        hub = get_event_hub()
    except Exception as e:  # pragma: no cover - defensive
        logger.debug("agent usage: event hub import failed: %s", e)
        hub = None
    if hub is None:
        return {}

    out: dict[str, dict[str, int]] = {}
    for _entry_id, fields in hub.read_recent(_MODELS_STREAM, count=max_events):
        if fields.get("event_type") != _COMPLETED:
            continue
        try:
            data = json.loads(fields.get("data", "{}"))
        except Exception:
            continue
        slug = data.get("workspace")
        if not slug:
            continue
        b = out.setdefault(slug, _blank_tokens())
        b["requests"] += 1
        b["prompt_tokens"] += int(data.get("prompt_tokens", 0) or 0)
        b["completion_tokens"] += int(data.get("completion_tokens", 0) or 0)
        b["total_tokens"] += int(data.get("total_tokens", 0) or 0)
    if max_events == 5000:
        _usage_cache["ts"] = now
        _usage_cache["val"] = out
    return out


def _runtime_minutes(started: Optional[datetime], finished: Optional[datetime]) -> float:
    if not started:
        return 0.0
    end = finished or datetime.now(timezone.utc)
    return round(max(0.0, (end - started).total_seconds()) / 60.0, 3)


def runtime_usage(ws, tokens_by_slug: Optional[dict[str, dict[str, int]]] = None) -> dict[str, Any]:
    """Usage rollup for a single Agent Runtime row."""
    if tokens_by_slug is None:
        tokens_by_slug = token_usage_by_workspace()
    return {
        "runtime_id": str(ws.id),
        "slug": ws.slug,
        "reaction_id": ws.agent_reaction_id,
        "correlation_id": ws.agent_correlation_id,
        "state": ws.agent_state,
        "exit_code": ws.agent_exit_code,
        "runtime_minutes": _runtime_minutes(ws.agent_started_at, ws.agent_finished_at),
        "tokens": tokens_by_slug.get(ws.slug, _blank_tokens()),
    }


def reaction_usage(reaction_id: str, runtimes: list) -> dict[str, Any]:
    """Aggregate usage across every Agent Runtime spawned by one Reaction."""
    tokens_by_slug = token_usage_by_workspace()
    per_runtime = [runtime_usage(ws, tokens_by_slug) for ws in runtimes]
    total_minutes = round(sum(r["runtime_minutes"] for r in per_runtime), 3)
    total_tokens = _blank_tokens()
    for r in per_runtime:
        for k in total_tokens:
            total_tokens[k] += int(r["tokens"].get(k, 0))
    return {
        "reaction_id": reaction_id,
        "runtime_count": len(per_runtime),
        "total_runtime_minutes": total_minutes,
        "total_tokens": total_tokens,
        "runtimes": per_runtime,
    }
