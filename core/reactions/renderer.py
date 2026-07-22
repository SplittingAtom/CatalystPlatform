"""Event-as-prompt renderer (spec 0caa3c5e P2 · prompt-template ticket).

Safely interpolates EventEnvelope fields into a Reaction's prompt_template so
"the event IS the prompt" with no per-Reaction glue code. Supported paths:

    {{event_type}} {{source}} {{timestamp}} {{correlation_id}}
    {{subject.identifier}} {{subject.namespace}} {{subject.catalog}} {{subject.type}}
    {{actor.name}} {{actor.type}} {{actor.id}}
    {{data.<key>}}  (dot-path into the event's data payload)

Safety properties (ac-2 / ac-3):
  * Pure string substitution over a FIXED path grammar — no eval, no attribute
    access beyond the whitelisted envelope shape, so a crafted event cannot
    reach tool/system layers. The rendered string is only ever the agent's
    USER-task; the headless refuse-mutation preamble is prepended downstream in
    the container entrypoint, structurally before this text.
  * Missing/unknown fields fail safe: rendered as an empty string and reported
    in ``missing`` (never a crash, never a stack trace into the dispatcher).
  * Output is size-capped.
"""

from __future__ import annotations

import re
from typing import Any

from models.events import EventEnvelope

_TOKEN = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")
MAX_PROMPT_CHARS = 16_000


def build_context(envelope: EventEnvelope) -> dict[str, Any]:
    """Flatten an envelope into the dotted-path namespace templates may read."""
    actor_type = getattr(envelope.actor.type, "value", envelope.actor.type)
    ctx: dict[str, Any] = {
        "event_type": envelope.event_type,
        "source": envelope.source,
        "timestamp": envelope.timestamp,
        "correlation_id": envelope.correlation_id,
        "subject.identifier": envelope.subject.identifier,
        "subject.namespace": envelope.subject.namespace,
        "subject.catalog": envelope.subject.catalog,
        "subject.type": envelope.subject.type,
        "actor.name": envelope.actor.name,
        "actor.type": actor_type,
        "actor.id": envelope.actor.id,
    }
    # data.* — one level of dot-nesting into the JSON payload.
    for k, v in (envelope.data or {}).items():
        ctx[f"data.{k}"] = v
    return ctx


def render(template: str, envelope: EventEnvelope) -> tuple[str, list[str]]:
    """Render ``template`` against ``envelope``.

    Returns ``(rendered, missing)`` — ``missing`` is the list of referenced
    paths that were absent (reported for dry-run / observability; they render
    as empty strings so the dispatcher never crashes).
    """
    ctx = build_context(envelope)
    missing: list[str] = []

    def _sub(m: re.Match) -> str:
        path = m.group(1)
        if path in ctx and ctx[path] is not None:
            return str(ctx[path])
        missing.append(path)
        return ""

    rendered = _TOKEN.sub(_sub, template)
    if len(rendered) > MAX_PROMPT_CHARS:
        rendered = rendered[:MAX_PROMPT_CHARS] + "\n…[truncated]"
    # De-dupe missing while preserving order.
    seen: set[str] = set()
    missing = [p for p in missing if not (p in seen or seen.add(p))]
    return rendered, missing


def render_key(template: str, envelope: EventEnvelope) -> str:
    """Render a dedupe-key template (same grammar). Empty template → ''."""
    if not template:
        return ""
    rendered, _ = render(template, envelope)
    return rendered.strip()
