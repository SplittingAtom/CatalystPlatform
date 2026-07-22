"""Reaction guardrails (spec 0caa3c5e P2) — contain the 3 a.m. retry loop.

Per Reaction, evaluated on every matching event before a spawn:
  * **dedupe** by a templated key (default {{correlation_id}}) so an event storm
    wakes ONE agent;
  * **rate_limit_per_min** + **max_concurrency** caps;
  * a token / runtime-minute **budget** with a **dead-man switch** that
    auto-disarms (trips) the Reaction on runaway.

Decisions are observable: the dispatcher emits a `reaction.skipped` /
`reaction.disarmed` event with the reason.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from core.reactions.renderer import render_key
from models.events import EventEnvelope
from models.reactions import Reaction


@dataclass
class Decision:
    allow: bool
    reason: str = ""          # dedupe | rate | concurrency | budget | ok
    dedupe_key: Optional[str] = None   # the Valkey key reserved, so it can be released on spawn failure
    trip: bool = False        # dead-man tripped → disarm the Reaction
    detail: str = ""


def _budget_exceeded(reaction: Reaction, compute_repo) -> tuple[bool, str]:
    g = reaction.guardrails
    if g.budget_tokens is None and g.budget_minutes is None:
        return False, ""
    try:
        from services.compute.agent_usage import reaction_usage
        runtimes = compute_repo.usage_by_reaction(str(reaction.id))
        roll = reaction_usage(str(reaction.id), runtimes)
    except Exception:
        return False, ""
    if g.budget_tokens is not None and roll["total_tokens"]["total_tokens"] >= g.budget_tokens:
        return True, (f"token budget exhausted "
                      f"({roll['total_tokens']['total_tokens']}/{g.budget_tokens})")
    if g.budget_minutes is not None and roll["total_runtime_minutes"] >= g.budget_minutes:
        return True, (f"runtime-minute budget exhausted "
                      f"({roll['total_runtime_minutes']}/{g.budget_minutes})")
    return False, ""


def evaluate(reaction: Reaction, envelope: EventEnvelope, hub, compute_repo) -> Decision:
    """Decide whether to spawn for this (Reaction, event). Reserves the dedupe
    key ONLY when everything else passes, so the reservation always corresponds
    to a real spawn attempt (released on spawn failure)."""
    g = reaction.guardrails

    # Dead-man / budget FIRST — a tripped Reaction stops entirely.
    if g.dead_man:
        over, detail = _budget_exceeded(reaction, compute_repo)
        if over:
            return Decision(allow=False, reason="budget", trip=True, detail=detail)

    # Rate limit (fixed 60s window).
    if g.rate_limit_per_min:
        n = hub.rate_incr(f"reaction:{reaction.id}:rate", 60)
        if n and n > g.rate_limit_per_min:
            return Decision(allow=False, reason="rate",
                            detail=f"rate limit {g.rate_limit_per_min}/min exceeded")

    # Concurrency cap (0 = unlimited).
    if g.max_concurrency:
        running = compute_repo.count_running_agents_for_reaction(str(reaction.id))
        if running >= g.max_concurrency:
            return Decision(allow=False, reason="concurrency",
                            detail=f"max_concurrency {g.max_concurrency} reached ({running} running)")

    # Dedupe LAST — reserve only when we're committing to spawn.
    dedupe_key: Optional[str] = None
    if g.dedupe_key:
        rendered = render_key(g.dedupe_key, envelope)
        if rendered:
            dedupe_key = f"reaction:{reaction.id}:dedupe:{rendered}"
            if not hub.dedupe_reserve(dedupe_key, g.dedupe_window_seconds):
                return Decision(allow=False, reason="dedupe",
                                detail=f"duplicate of dedupe_key '{rendered}'")

    return Decision(allow=True, reason="ok", dedupe_key=dedupe_key)
