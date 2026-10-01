"""In-process run log for /invoke and /chat (Foundry Agent Protocol /runs).

The PLATFORM is the durable record (compute ``agent_runs``); this is the
best-effort in-pod view the protocol exposes. Bounded, immutable records.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Optional

MAX_RUNS = 200


@dataclass(frozen=True)
class Run:
    id: str
    kind: str
    status: str
    started_at: float
    finished_at: Optional[float] = None
    tokens_in: int = 0
    tokens_out: int = 0
    session_id: Optional[str] = None
    error: Optional[str] = None
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class RunLog:
    def __init__(self, max_runs: int = MAX_RUNS) -> None:
        self._runs: dict[str, Run] = {}
        self._max = max_runs

    def start(self, kind: str, session_id: Optional[str] = None) -> Run:
        run = Run(id=str(uuid.uuid4()), kind=kind, status="running", started_at=time.time(), session_id=session_id)
        self._runs[run.id] = run
        if len(self._runs) > self._max:
            oldest = next(iter(self._runs))
            del self._runs[oldest]
        return run

    def finish(self, run_id: str, status: str, **fields: Any) -> Run:
        run = replace(self._runs[run_id], status=status, finished_at=time.time(), **fields)
        self._runs[run_id] = run
        return run

    def get(self, run_id: str) -> Optional[Run]:
        return self._runs.get(run_id)

    def list(self, limit: int = 50) -> list[Run]:
        return sorted(self._runs.values(), key=lambda r: r.started_at, reverse=True)[:limit]
