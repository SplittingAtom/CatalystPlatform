"""Foundry Agent Protocol stream events (spec fc2ee8af, D3) and SSE encoding."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

EVENT_TYPES = (
    "turn.started", "text.delta", "thinking.delta", "tool.call", "tool.result",
    "approval.requested", "approval.resolved", "approval.expired",
    "runtime.waking", "notice", "artifact", "memory", "turn.end", "error",
)


@dataclass(frozen=True)
class ProtocolEvent:
    event: str
    data: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.event not in EVENT_TYPES:
            raise ValueError(f"unknown protocol event: {self.event!r}")


def to_sse(ev: ProtocolEvent) -> str:
    return f"event: {ev.event}\ndata: {json.dumps(ev.data, default=str)}\n\n"
