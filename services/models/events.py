"""Model Gateway -> Event Hub bridge (WS 3a9ef509).

The adapter receives LiteLLM success/failure callbacks and emits attribution
events to the ``events:models`` stream. Attribution (workspace / instance
owner) is resolved from the minted-key alias via the adapter's own
catalyst_virtual_keys table, so the LiteLLM container never needs to know it.

Aggregation rules from the spec:
- models.rate_limited is emitted ONCE per key per minute (never per request).
- models.quota.warning fires ONCE per 80% crossing of an enabled workspace
  token quota, not continuously.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Optional

logger = logging.getLogger(__name__)

STREAM = "events:models"


def _load_quotas() -> dict[str, int]:
    """Per-workspace token quotas (JSON map slug->tokens). Empty = no quota,
    so quota.warning never fires unless an operator enables one."""
    raw = os.getenv("MODELS_WORKSPACE_TOKEN_QUOTAS", "").strip()
    if not raw:
        return {}
    try:
        return {str(k): int(v) for k, v in json.loads(raw).items()}
    except Exception as e:
        logger.warning("bad MODELS_WORKSPACE_TOKEN_QUOTAS: %s", e)
        return {}


class ModelsEventBridge:
    """Owns event emission + the two aggregators. Thread-safe (the callback
    endpoint and the flush loop touch shared state)."""

    def __init__(self, keys_repo, now_minute=None):
        self._keys = keys_repo
        self._lock = threading.Lock()
        # rate-limit buckets: {(alias, minute_epoch): count}
        self._rl_buckets: dict[tuple[str, int], int] = {}
        # per-workspace cumulative tokens + which quota crossings warned
        self._ws_tokens: dict[str, int] = {}
        self._warned: set[str] = set()
        self._quotas = _load_quotas()
        # injectable clock for tests (returns integer minute)
        self._now_minute = now_minute or (lambda: int(__import__("time").time() // 60))

    # -- attribution -------------------------------------------------------

    def _attrib(self, alias: Optional[str]) -> dict:
        if not alias or self._keys is None:
            return {"workspace": "", "instance_id": "", "owner_id": "", "owner_name": ""}
        try:
            row = self._keys.get_by_alias(alias)
        except Exception:
            row = None
        if not row:
            return {"workspace": "", "instance_id": "", "owner_id": "", "owner_name": ""}
        return {
            "workspace": row.get("workspace") or "",
            "instance_id": row.get("instance_id") or "",
            "owner_id": row.get("owner_id") or "",
            "owner_name": row.get("owner_name") or "",
        }

    # -- publishing --------------------------------------------------------

    def _publish(self, event_type: str, subject_id: str, data: dict) -> None:
        try:
            from core.event_hub import get_event_hub
            from models.events import Actor, ActorType, EventEnvelope, EventMetadata, Subject
            hub = get_event_hub()
            if hub is None:
                return
            owner = data.get("owner_id") or "system"
            env = EventEnvelope(
                event_type=event_type,
                source="models-adapter",
                actor=Actor(type=ActorType.SYSTEM if owner == "system" else ActorType.USER,
                            id=str(owner), name=data.get("owner_name", "")),
                subject=Subject(type="model", identifier=subject_id),
                data=data,
                metadata=EventMetadata(module="models"),
            )
            hub.publish(STREAM, env)
        except Exception as e:
            logger.warning("models event publish failed (%s): %s", event_type, e)

    # -- callback entry points --------------------------------------------

    def record_success(self, *, alias, model, prompt_tokens, completion_tokens,
                       resolved_model=None, latency_ms=None, cache_hit=None,
                       empty_completion=None, body_preview=None):
        a = self._attrib(alias)
        total = int(prompt_tokens or 0) + int(completion_tokens or 0)
        data = {
            **a, "alias": model or "", "prompt_tokens": int(prompt_tokens or 0),
            "completion_tokens": int(completion_tokens or 0), "total_tokens": total,
            "status_code": 200,
        }
        # AI-debug enrichment (WS c3839763): only include what the gateway
        # callback actually captured, so old callbacks stay compatible.
        self._merge_debug(data, resolved_model=resolved_model, latency_ms=latency_ms,
                          cache_hit=cache_hit, empty_completion=empty_completion,
                          body_preview=body_preview)
        self._publish("models.request.completed", model or "", data)
        self._account_quota(a["workspace"], total)

    def record_failure(self, *, alias, model, status_code, error_class,
                       resolved_model=None, latency_ms=None, retry_after=None,
                       error_detail=None):
        # Rate limits are aggregated, not emitted per request.
        if int(status_code or 0) == 429 or (error_class or "").endswith("RateLimitError"):
            with self._lock:
                key = (alias or "", self._now_minute())
                self._rl_buckets[key] = self._rl_buckets.get(key, 0) + 1
            return
        a = self._attrib(alias)
        data = {
            **a, "alias": model or "", "status_code": int(status_code or 0),
            "error_class": error_class or "",
        }
        self._merge_debug(data, resolved_model=resolved_model, latency_ms=latency_ms,
                          retry_after=retry_after, error_detail=error_detail)
        self._publish("models.request.failed", model or "", data)

    @staticmethod
    def _merge_debug(data: dict, **fields) -> None:
        """Attach only the debug fields the callback actually provided
        (None -> omitted), keeping the metadata-only default clean."""
        for k, v in fields.items():
            if v is not None:
                data[k] = v

    def key_event(self, event_type: str, row: dict):
        """key.minted / key.revoked from the keys router."""
        self._publish(event_type, str(row.get("id", "")), {
            "workspace": row.get("workspace") or "", "instance_id": row.get("instance_id") or "",
            "owner_id": row.get("owner_id") or "", "owner_name": row.get("owner_name") or "",
            "key_type": row.get("key_type") or "",
        })

    # -- aggregation -------------------------------------------------------

    def flush_rate_limits(self, *, force=False) -> int:
        """Emit one aggregated models.rate_limited per (key, closed minute).
        With force=True, flush the current minute too (used at shutdown/tests)."""
        current = self._now_minute()
        emitted = 0
        with self._lock:
            ready = [(k, c) for k, c in self._rl_buckets.items()
                     if force or k[1] < current]
            for k in [k for k, _ in ready]:
                self._rl_buckets.pop(k, None)
        for (alias, minute), count in ready:
            a = self._attrib(alias)
            self._publish("models.rate_limited", alias, {
                **a, "minute": minute, "count": count})
            emitted += 1
        return emitted

    def _account_quota(self, workspace: str, tokens: int) -> None:
        if not workspace:
            return
        quota = self._quotas.get(workspace)
        if not quota:
            return
        with self._lock:
            self._ws_tokens[workspace] = self._ws_tokens.get(workspace, 0) + tokens
            used = self._ws_tokens[workspace]
            already = workspace in self._warned
            crossed = used >= 0.8 * quota
            if crossed and not already:
                self._warned.add(workspace)
        if quota and (used >= 0.8 * quota) and not already:
            self._publish("models.quota.warning", workspace, {
                "workspace": workspace, "used_tokens": used, "quota_tokens": quota,
                "threshold_pct": 80})
