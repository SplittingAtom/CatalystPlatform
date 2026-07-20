"""Usage rollups for the Models Usage page (WS 622b1ff5).

Reads the events:models stream and rolls up token usage from
models.request.completed events. Three groupings — by workspace (the
authoritative/default layer), by alias, and by instance owner (attribution
is instance-level by design, so the label is 'instance owner', not 'user').
"""

from __future__ import annotations

import json
import logging

logger = logging.getLogger(__name__)

STREAM = "events:models"
COMPLETED = "models.request.completed"


def _blank() -> dict:
    return {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def _add(bucket: dict, key: str, data: dict) -> dict:
    b = bucket.setdefault(key, _blank())
    b["requests"] += 1
    b["prompt_tokens"] += int(data.get("prompt_tokens", 0) or 0)
    b["completion_tokens"] += int(data.get("completion_tokens", 0) or 0)
    b["total_tokens"] += int(data.get("total_tokens", 0) or 0)
    return b


def compute_usage(max_events: int = 5000) -> dict:
    """Roll up recent completed-request events into the three groupings."""
    from core.event_hub import get_event_hub

    hub = get_event_hub()
    if hub is None:
        return {"available": False,
                "detail": "Event Hub unavailable; usage rollups are disabled.",
                "by_workspace": [], "by_alias": [], "by_owner": [],
                "total_tokens": 0, "total_requests": 0, "event_count": 0}

    entries = hub.read_recent(STREAM, count=max_events)

    by_workspace: dict[str, dict] = {}
    by_alias: dict[str, dict] = {}
    by_owner: dict[str, dict] = {}
    owner_names: dict[str, str] = {}
    total_tokens = 0
    total_requests = 0

    for _entry_id, fields in entries:
        if fields.get("event_type") != COMPLETED:
            continue
        try:
            data = json.loads(fields.get("data", "{}"))
        except Exception:
            continue
        _add(by_workspace, data.get("workspace") or "(unattributed)", data)
        _add(by_alias, data.get("alias") or "(unknown)", data)
        owner_id = data.get("owner_id") or "(unattributed)"
        _add(by_owner, owner_id, data)
        if data.get("owner_name"):
            owner_names[owner_id] = data["owner_name"]
        total_tokens += int(data.get("total_tokens", 0) or 0)
        total_requests += 1

    def rows(bucket: dict, key_name: str, names: dict | None = None) -> list[dict]:
        out = []
        for k, v in bucket.items():
            row = {key_name: k, **v}
            if names is not None:
                row["owner_name"] = names.get(k, "")
            out.append(row)
        return sorted(out, key=lambda r: r["total_tokens"], reverse=True)

    return {
        "available": True,
        "by_workspace": rows(by_workspace, "workspace"),
        "by_alias": rows(by_alias, "alias"),
        "by_owner": rows(by_owner, "owner_id", owner_names),
        "total_tokens": total_tokens,
        "total_requests": total_requests,
        "event_count": len(entries),
    }
