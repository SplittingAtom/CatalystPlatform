"""Model Hub observability — live traffic + session logs + AI-debug detail.

Admin-only surface over the same ``events:models`` stream the Usage rollup
reads (WS c3839763). Two endpoints, both super_admin-gated:

  GET /observe/summary?window=15   rolling health snapshot (is traffic
                                    happening? success/error, rate, cache,
                                    latency, top errors) over the last N min.
  GET /observe/logs?instance_id=…  recent per-request log entries, newest
                                    first, filterable by instance/workspace/
                                    alias — the "logs of a current session".

The frontend polls these ~every 2.5s, so the view is near-real-time without
any SSE plumbing. Metadata-only by default: prompt/response bodies are never
returned unless the ``models_capture_bodies`` flag is on AND the gateway
callback captured a redacted preview (see events.py / catalyst_callback.py).
"""

from __future__ import annotations

import json
import logging
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.middleware.auth import get_current_user
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/observe", tags=["models-observability"])

STREAM = "events:models"
REQUEST_EVENTS = {"models.request.completed", "models.request.failed"}
DEBUG_EVENTS = REQUEST_EVENTS | {"models.rate_limited", "models.quota.warning"}


def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """Model Hub observability is admin-only (super_admin)."""
    if not getattr(user, "is_super_admin", False):
        raise HTTPException(status_code=403, detail="administrator access required")
    return user


def _entry_ts_ms(entry_id: str) -> int:
    """Valkey stream ids are ``<ms>-<seq>`` — the ms half is the wall clock."""
    try:
        return int(str(entry_id).split("-", 1)[0])
    except (ValueError, AttributeError):
        return 0


def _bodies_enabled() -> bool:
    """Full prompt/response previews are OFF unless the flag is explicitly on."""
    try:
        from config.settings import is_feature_enabled
        return bool(is_feature_enabled("models_capture_bodies"))
    except Exception:
        return False


def _normalize(entry_id: str, fields: dict, *, redact_bodies: bool) -> dict:
    """One raw stream entry -> a normalized, UI-friendly log record."""
    try:
        data = json.loads(fields.get("data", "{}"))
    except Exception:
        data = {}
    event_type = fields.get("event_type", "")
    if event_type == "models.request.completed":
        kind = "ok"
    elif event_type == "models.request.failed":
        kind = "error"
    elif event_type == "models.rate_limited":
        kind = "rate_limited"
    elif event_type == "models.quota.warning":
        kind = "quota"
    else:
        kind = "info"
    rec = {
        "id": entry_id,
        "ts_ms": _entry_ts_ms(entry_id),
        "event_type": event_type,
        "kind": kind,
        # alias here is the model GROUP the caller asked for (catalyst/code…).
        "alias": data.get("alias") or "",
        "resolved_model": data.get("resolved_model") or "",
        "status_code": data.get("status_code"),
        "prompt_tokens": int(data.get("prompt_tokens", 0) or 0),
        "completion_tokens": int(data.get("completion_tokens", 0) or 0),
        "total_tokens": int(data.get("total_tokens", 0) or 0),
        "latency_ms": data.get("latency_ms"),
        "cache_hit": bool(data.get("cache_hit")) if "cache_hit" in data else None,
        "retry_after": data.get("retry_after"),
        "empty_completion": bool(data.get("empty_completion")) if "empty_completion" in data else None,
        "error_class": data.get("error_class") or "",
        "error_detail": data.get("error_detail") or "",
        "workspace": data.get("workspace") or "",
        "instance_id": data.get("instance_id") or "",
        "owner_id": data.get("owner_id") or "",
        "owner_name": data.get("owner_name") or "",
        "key_type": data.get("key_type") or "",
        # aggregated rate-limit fields
        "count": data.get("count"),
        "minute": data.get("minute"),
    }
    preview = data.get("body_preview")
    if preview and not redact_bodies:
        rec["body_preview"] = preview  # already redacted+truncated at capture
    return rec


def _read(count: int) -> "list[tuple[str, dict]] | None":
    from core.event_hub import get_event_hub
    hub = get_event_hub()
    if hub is None:
        return None
    return hub.read_recent(STREAM, count=count)


@router.get("/summary")
async def summary(
    request: Request,
    window: int = Query(15, ge=1, le=1440, description="rolling window, minutes"),
    max_events: int = Query(5000, ge=100, le=50000),
    user: CurrentUser = Depends(require_admin),
):
    """Rolling Model-Hub health: is traffic happening, and how is it going?"""
    entries = _read(max_events)
    if entries is None:
        return {"available": False,
                "detail": "Event Hub unavailable; live traffic is disabled."}

    now_ms = int(time.time() * 1000)
    cutoff = now_ms - window * 60_000
    redact = not _bodies_enabled()

    completed = failed = rate_limited = quota_warnings = 0
    cache_hits = empty = 0
    tokens = 0
    latencies: list[float] = []
    by_alias: dict[str, int] = {}
    by_workspace: dict[str, int] = {}
    by_owner: dict[str, dict] = {}
    errors: dict[tuple, dict] = {}

    for entry_id, fields in entries:
        if _entry_ts_ms(entry_id) < cutoff:
            continue
        rec = _normalize(entry_id, fields, redact_bodies=redact)
        et = rec["event_type"]
        if et == "models.request.completed":
            completed += 1
            tokens += rec["total_tokens"]
            if rec["cache_hit"]:
                cache_hits += 1
            if rec["empty_completion"]:
                empty += 1
            if isinstance(rec["latency_ms"], (int, float)):
                latencies.append(float(rec["latency_ms"]))
            by_alias[rec["alias"]] = by_alias.get(rec["alias"], 0) + 1
            by_workspace[rec["workspace"] or "(unattributed)"] = \
                by_workspace.get(rec["workspace"] or "(unattributed)", 0) + 1
            o = by_owner.setdefault(rec["owner_id"] or "(unattributed)",
                                    {"requests": 0, "owner_name": rec["owner_name"]})
            o["requests"] += 1
        elif et == "models.request.failed":
            failed += 1
            key = (rec["error_class"] or "error", rec["alias"], rec["status_code"])
            e = errors.setdefault(key, {
                "error_class": rec["error_class"], "alias": rec["alias"],
                "status_code": rec["status_code"], "resolved_model": rec["resolved_model"],
                "detail": rec["error_detail"], "count": 0})
            e["count"] += 1
        elif et == "models.rate_limited":
            rate_limited += int(rec["count"] or 0)
        elif et == "models.quota.warning":
            quota_warnings += 1

    total = completed + failed
    span_min = max(1.0, min(window, (now_ms - cutoff) / 60_000))
    latencies.sort()

    def pct(p: float):
        if not latencies:
            return None
        idx = min(len(latencies) - 1, int(p * len(latencies)))
        return round(latencies[idx], 1)

    gw = request.app.state.gateway
    try:
        healthy = await gw.alive()
    except Exception:
        healthy = False

    return {
        "available": True,
        "as_of_ms": now_ms,
        "window_minutes": window,
        "gateway": {"healthy": healthy, "url": getattr(gw, "base_url", "")},
        "requests": total,
        "completed": completed,
        "failed": failed,
        "error_rate": round(failed / total, 3) if total else 0.0,
        "requests_per_min": round(total / span_min, 2),
        "total_tokens": tokens,
        "rate_limited": rate_limited,
        "quota_warnings": quota_warnings,
        "cache_hits": cache_hits,
        "empty_completions": empty,
        "latency_ms": {"p50": pct(0.5), "p95": pct(0.95),
                       "max": round(latencies[-1], 1) if latencies else None,
                       "samples": len(latencies)},
        "top_errors": sorted(errors.values(), key=lambda e: e["count"], reverse=True)[:8],
        "by_alias": sorted(
            [{"alias": k or "(unknown)", "requests": v} for k, v in by_alias.items()],
            key=lambda r: r["requests"], reverse=True),
        "by_workspace": sorted(
            [{"workspace": k, "requests": v} for k, v in by_workspace.items()],
            key=lambda r: r["requests"], reverse=True),
        "by_owner": sorted(
            [{"owner_id": k, **v} for k, v in by_owner.items()],
            key=lambda r: r["requests"], reverse=True),
        "bodies_captured": not redact,
    }


@router.get("/logs")
async def logs(
    instance_id: str = Query("", description="filter to one running instance (session)"),
    workspace: str = Query(""),
    alias: str = Query("", description="model group, e.g. catalyst/code"),
    kind: str = Query("", description="ok|error|rate_limited|quota"),
    limit: int = Query(200, ge=1, le=1000),
    max_events: int = Query(5000, ge=100, le=50000),
    user: CurrentUser = Depends(require_admin),
):
    """Recent per-request log entries, newest first — the drill-down / session log."""
    entries = _read(max_events)
    if entries is None:
        return {"available": False, "entries": [],
                "detail": "Event Hub unavailable; request logs are disabled."}

    redact = not _bodies_enabled()
    out: list[dict] = []
    for entry_id, fields in entries:
        if fields.get("event_type") not in DEBUG_EVENTS:
            continue
        rec = _normalize(entry_id, fields, redact_bodies=redact)
        if instance_id and rec["instance_id"] != instance_id:
            continue
        if workspace and rec["workspace"] != workspace:
            continue
        if alias and rec["alias"] != alias:
            continue
        if kind and rec["kind"] != kind:
            continue
        out.append(rec)
        if len(out) >= limit:
            break
    return {"available": True, "entries": out, "count": len(out),
            "bodies_captured": not redact}
