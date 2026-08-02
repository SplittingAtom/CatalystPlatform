"""Router-side inference logging (spec fb278c86 D20).

On by default at 100% sampling, per-deployment sampling knob + off switch.
Payloads over 32 KB are TRUNCATED, never dropped. The writer is async and
batched (flush every few seconds); on any failure records are DROPPED and
counted — logging never blocks or fails inference.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import random
from typing import Any, Callable, Optional

import httpx

logger = logging.getLogger(__name__)

PAYLOAD_CAP_BYTES = 32 * 1024
_FLUSH_SECONDS = 3.0
_BATCH_MAX = 500
_BUFFER_MAX = 5000


def _cap(value: Any) -> "tuple[str, bool]":
    """Serialize a payload, truncating at 32 KB (flag, never drop)."""
    try:
        text = json.dumps(value, default=str)
    except Exception:
        text = str(value)
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= PAYLOAD_CAP_BYTES:
        return text, False
    return raw[:PAYLOAD_CAP_BYTES].decode("utf-8", errors="replace"), True


class InferenceLogClient:
    def __init__(self, *, control_plane_url: str, internal_token: str,
                 on_drop: Optional[Callable[[int], None]] = None):
        self._url = control_plane_url.rstrip("/")
        self._token = internal_token
        self._buffer: list[dict] = []
        self._on_drop = on_drop or (lambda n: None)
        self._task: Optional[asyncio.Task] = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._flush_loop())

    def enqueue(self, *, deployment: dict, request_id: str,
                key_id: Optional[str], principal: str, request_body: Any,
                predictions: Any, latency_ms: float, status: int,
                source: str) -> None:
        """Never raises, never blocks. Sampling decided here (D20)."""
        try:
            if not deployment.get("logging_enabled", True):
                return
            pct = int(deployment.get("sampling_pct") or 100)
            if pct < 100 and random.random() * 100 >= pct:
                return
            req_text, req_trunc = _cap(request_body)
            resp_text, resp_trunc = _cap(predictions)
            record = {
                "request_id": request_id,
                "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
                "workspace": deployment.get("workspace") or "",
                "project": deployment.get("project") or "",
                "model": deployment.get("model") or "",
                "deployment_id": str(deployment.get("id") or ""),
                "model_version": (f"v{deployment['active_version']}"
                                  if deployment.get("active_version") else ""),
                "key_id": str(key_id or ""),
                "principal": principal or "",
                "source": source,
                "request_payload": req_text,
                "response_payload": resp_text,
                "latency_ms": float(latency_ms),
                "status": int(status),
                "truncated": bool(req_trunc or resp_trunc),
            }
            if len(self._buffer) >= _BUFFER_MAX:
                # Shed oldest — inference keeps serving, the counter climbs.
                self._buffer = self._buffer[-(_BUFFER_MAX // 2):]
                self._on_drop(_BUFFER_MAX - len(self._buffer))
            self._buffer.append(record)
        except Exception as e:
            logger.debug("inference-log enqueue error (dropped): %s", e)
            self._on_drop(1)

    async def _flush_loop(self) -> None:
        while True:
            await asyncio.sleep(_FLUSH_SECONDS)
            if not self._buffer:
                continue
            batch, self._buffer = self._buffer[:_BATCH_MAX], self._buffer[_BATCH_MAX:]
            try:
                async with httpx.AsyncClient(timeout=20) as client:
                    resp = await client.post(
                        f"{self._url}/internal/serving/inference-log",
                        json={"records": batch},
                        headers={"X-Internal-Token": self._token})
                if resp.status_code != 200:
                    raise RuntimeError(f"writer returned {resp.status_code}")
            except Exception as e:
                # Drop, never block, never retry (D20).
                logger.warning("inference-log flush dropped %d records: %s",
                               len(batch), e)
                self._on_drop(len(batch))
