"""Consumer-group delivery for the Event Hub API (CAT-397).

What a subscriber that polls a consumer group gets:

* **At-least-once.** An entry that was read but not acknowledged is delivered
  again once it has waited :func:`redeliver_after_seconds` (60 by default)
  since its last delivery. The reader that asks gets it, whichever consumer
  name it uses.
* **A stable id.** ``entry_id`` is the Valkey stream id of the entry. It never
  changes between deliveries, so it is the key to drop duplicates by.
* **A delivery counter.** ``delivery_count`` is 1 on the first delivery.
* **No silent drop.** After :func:`max_deliveries` deliveries (5 by default)
  an entry that is still not acknowledged moves to the group's dead-letter
  stream, where it stays readable until the subscriber discards it.
* **Lag.** :func:`group_status` reports what is not yet delivered, what is
  pending, and whether retention removed entries before the group read them.

Every entry, new or redelivered or dead, passes the same checks before it is
handed out: the Workspace rule of ``core.event_scope`` with the owner's
current scope, then the subscription's own filters. What fails them is
acknowledged on the owner's behalf, so it is neither delivered nor pending.

A test event (CAT-398, ``core/event_test_delivery.py``) comes from a queue of
the group's own, with an ``entry_id`` that starts with ``test:`` and
``metadata.test`` set. It is redelivered like any other until acknowledged,
but is discarded, not dead-lettered, after the last delivery.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

from core.event_filters import matches_subject_filters
from core.event_hub import _id_key
from core.event_scope import ReaderScope, entry_visible
from models.events import EventEnvelope

logger = logging.getLogger(__name__)

MIN_REDELIVER_AFTER_SECONDS = 5
MAX_REDELIVER_AFTER_SECONDS = 86_400
# Entries one read may look at beyond those it returns. A reader in a small
# Workspace would otherwise page through other Workspaces' events one
# near-empty response at a time.
SCAN_LIMIT = 1000
_MAX_BATCHES = 25
_UNDELIVERED_COUNT_CAP = 1000
TEST_ID_PREFIX = "test:"


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.getenv(name, "") or default)
    except ValueError:
        value = default
    return max(low, min(high, value))


def redeliver_after_seconds() -> int:
    """Seconds an unacknowledged entry waits before it is delivered again."""
    return _env_int("EVENT_HUB_REDELIVER_AFTER_SECONDS", 60,
                    MIN_REDELIVER_AFTER_SECONDS, MAX_REDELIVER_AFTER_SECONDS)


def max_deliveries() -> int:
    """Deliveries after which an unacknowledged entry becomes a dead letter."""
    return _env_int("EVENT_HUB_MAX_DELIVERIES", 5, 1, 1000)


def event_payload(entry_id: str, fields: dict[str, str]) -> dict[str, Any]:
    """An entry as the API returns it. Raises when the entry does not parse."""
    envelope = EventEnvelope.from_stream_dict(fields)
    return {
        "entry_id": entry_id,
        "event_type": envelope.event_type,
        "source": envelope.source,
        "timestamp": envelope.timestamp,
        "correlation_id": envelope.correlation_id,
        "actor": envelope.actor.model_dump(),
        "subject": envelope.subject.model_dump(),
        "data": envelope.data,
        "metadata": envelope.metadata.model_dump(),
    }


def _deliverable(
    stream: str, entry_id: str, fields: dict[str, str],
    scope: Optional[ReaderScope], subscription: Any,
) -> Optional[dict[str, Any]]:
    """The payload to hand out, or None when the owner must not get it or the
    subscription does not want it."""
    if not entry_visible(stream, fields, scope):
        return None
    try:
        payload = event_payload(entry_id, fields)
    except Exception:
        # Unparseable entries are still delivered (with raw fields) so the
        # consumer can ack them and move on.
        return {"entry_id": entry_id, "raw": dict(fields)}
    event_types = getattr(subscription, "event_types", None)
    if event_types and payload["event_type"] not in event_types:
        return None
    if not matches_subject_filters(getattr(subscription, "filters", None), payload["subject"]):
        return None
    return payload


def _read_test_events(
    hub: Any, stream: str, group: str, consumer: str, *,
    count: int, idle_ms: int, limit: int,
) -> list[dict[str, Any]]:
    """Test events waiting for this group: unacknowledged ones, then new ones.

    The Workspace rule and the filters do not apply. The owner sent these to
    themselves, and they hold catalog samples, nobody's data.
    """
    if not hub.has_test_events(stream, group):
        return []
    key = hub.test_event_key(stream, group)
    deliveries = {row["message_id"]: int(row.get("times_delivered") or 1)
                  for row in hub.pending_idle(key, group, idle_ms, 100)}
    hub.remove_test_events(stream, group, [i for i, n in deliveries.items() if n >= limit])
    again = [i for i, n in deliveries.items() if n < limit][:count]
    entries = [(i, fields, deliveries[i] + 1)
               for i, fields in hub.claim(key, group, consumer, idle_ms, again)]
    if len(entries) < count:
        entries += [(i, fields, 1) for i, fields in
                    hub.subscribe(key, group, consumer, count=count - len(entries))]
    return [{**event_payload(TEST_ID_PREFIX + i, fields),
             "delivery_count": n, "redelivered": n > 1} for i, fields, n in entries]


def ack(hub: Any, stream: str, group: str, entry_ids: list[str]) -> int:
    """Acknowledge entries, test events among them. Returns how many were pending."""
    tests = [i.removeprefix(TEST_ID_PREFIX) for i in entry_ids if i.startswith(TEST_ID_PREFIX)]
    real = [i for i in entry_ids if not i.startswith(TEST_ID_PREFIX)]
    done = hub.remove_test_events(stream, group, tests) if tests else 0
    return done + (hub.ack(stream, group, *real) if real else 0)


def read_group(
    hub: Any, stream: str, group: str, consumer: str, *,
    count: int, scope: Optional[ReaderScope], subscription: Any,
    redeliver_after: Optional[int] = None,
) -> dict[str, Any]:
    """One poll of a consumer group: redeliveries first, then new entries.

    Never returns more than ``count`` events. Returns the response body
    without the lag block.
    """
    idle_seconds = redeliver_after if redeliver_after is not None else redeliver_after_seconds()
    idle_ms = idle_seconds * 1000
    limit = max_deliveries()

    events = _read_test_events(hub, stream, group, consumer,
                               count=count, idle_ms=idle_ms, limit=limit)
    filtered: list[str] = []
    dead_lettered = 0
    expired = 0

    # Entries lost to retention before this group read them. Must run before
    # the read: the read moves the group past the gap.
    hub.note_expired_unread(stream, group)

    # -- 1. entries read before and not acknowledged -----------------------
    pending = hub.pending_idle(stream, group, idle_ms, count + 100)
    deliveries = {row["message_id"]: int(row.get("times_delivered") or 1) for row in pending}
    worn_out = [i for i, n in deliveries.items() if n >= limit]
    again = [i for i, n in deliveries.items() if n < limit][:count - len(events)]

    if worn_out:
        # Claim first (without raising the counter): of two concurrent
        # readers only one wins each entry, so it is dead-lettered once.
        won = [str(i) for i in hub.claim(stream, group, consumer, idle_ms, worn_out, justid=True)]
        present = hub.get_entries(stream, won)
        for entry_id in won:
            fields = present.get(entry_id)
            if fields is None:
                hub.ack(stream, group, entry_id)
                expired += 1
            elif not entry_visible(stream, fields, scope):
                filtered.append(entry_id)
            elif hub.dead_letter(stream, group, entry_id, fields, deliveries[entry_id]):
                dead_lettered += 1

    if again:
        claimed = hub.claim(stream, group, consumer, idle_ms, again)
        claimed_ids = {entry_id for entry_id, _ in claimed}
        missing = [i for i in again if i not in claimed_ids]
        if missing:
            # Not claimed: another reader took it just now (it still exists),
            # or retention removed it (the server dropped it from pending).
            still_there = hub.get_entries(stream, missing)
            gone = [i for i in missing if i not in still_there]
            if gone:
                hub.ack(stream, group, *gone)
                expired += len(gone)
        for entry_id, fields in claimed:
            payload = _deliverable(stream, entry_id, fields, scope, subscription)
            if payload is None:
                filtered.append(entry_id)
                continue
            payload["delivery_count"] = deliveries[entry_id] + 1
            payload["redelivered"] = True
            events.append(payload)

    redelivered = sum(1 for e in events if e["redelivered"])
    if expired:
        hub.note_expired_pending(stream, group, expired)

    # -- 2. new entries -----------------------------------------------------
    scanned = 0
    has_more = False
    for _ in range(_MAX_BATCHES):
        wanted = count - len(events)
        if wanted <= 0 or scanned >= SCAN_LIMIT:
            has_more = True
            break
        batch = hub.subscribe(stream, group, consumer, count=wanted)
        scanned += len(batch)
        for entry_id, fields in batch:
            payload = _deliverable(stream, entry_id, fields, scope, subscription)
            if payload is None:
                filtered.append(entry_id)
                continue
            payload["delivery_count"] = 1
            payload["redelivered"] = False
            events.append(payload)
        if len(batch) < wanted:
            break  # the stream has nothing more for this group right now
    else:
        has_more = True

    if filtered:
        hub.ack(stream, group, *filtered)

    stats = hub.group_stats(stream, group)

    return {
        "events": events,
        "stream": stream,
        "group": group,
        "consumer": consumer,
        "filtered": len(filtered),
        "redelivered": redelivered,
        "dead_lettered": dead_lettered,
        # Running totals for the group, the same numbers as the status
        # endpoint: compare with the previous poll to notice a loss.
        "expired": {
            "unread": int(stats.get("expired_unread") or 0),
            "pending": int(stats.get("expired_pending") or 0),
            "last_at": stats.get("last_expired_at"),
        },
        "has_more": has_more,
        "redeliver_after_seconds": idle_seconds,
        "max_deliveries": limit,
    }


def group_status(hub: Any, stream: str, group: str) -> Optional[dict[str, Any]]:
    """How far behind a consumer group is. None when the group does not exist.

    Counts are of the stream, before any filter: on a Workspace-scoped stream
    ``undelivered`` includes other Workspaces' entries that the group will
    read and discard.
    """
    # Record a loss that is visible now, so that the status alone shows it.
    hub.note_expired_unread(stream, group)
    row = hub.group_info(stream, group)
    if row is None:
        return None
    info = hub.stream_info(stream) or {}
    stats = hub.group_stats(stream, group)

    length = int(info.get("length") or 0)
    first = info.get("first-entry")
    last = info.get("last-entry")
    first_id = first[0] if first else None
    last_id = last[0] if last else None
    position = str(row.get("last-delivered-id") or "0-0")

    undelivered = row.get("lag")
    exact = undelivered is not None
    if undelivered is None:
        # Valkey reports no lag for a group without a usable entries-read.
        if length == 0 or (last_id and _id_key(position) >= _id_key(last_id)):
            undelivered, exact = 0, True
        elif first_id and _id_key(position) < _id_key(first_id):
            undelivered, exact = length, True
        else:
            undelivered = hub.count_after(stream, position, _UNDELIVERED_COUNT_CAP)
            exact = undelivered is not None and undelivered < _UNDELIVERED_COUNT_CAP

    behind_ms = 0
    if undelivered and last_id:
        behind_ms = max(0, _id_key(last_id)[0] - _id_key(position)[0])

    oldest = hub.oldest_pending(stream, group)
    dead = hub.dead_letter_info(stream, group)
    removed = int(stats.get("dead_letter_removed") or 0)
    expired_unread = int(stats.get("expired_unread") or 0)
    expired_pending = int(stats.get("expired_pending") or 0)

    return {
        "stream": stream,
        "group": group,
        "undelivered": undelivered,
        "undelivered_exact": exact,
        "pending": int(row.get("pending") or 0),
        "oldest_pending_age_ms": oldest.get("time_since_delivered") if oldest else None,
        "consumers": int(row.get("consumers") or 0),
        "last_delivered_id": position,
        "behind_ms": behind_ms,
        "expired": {
            # False: this group cannot tell yet (created before CAT-397 and
            # not read to the end of the stream since).
            "tracked": row.get("entries-read") is not None,
            "unread": expired_unread,
            "pending": expired_pending,
            "any": bool(expired_unread or expired_pending),
            "last_at": stats.get("last_expired_at"),
        },
        "dead_letter": {
            "count": dead["count"],
            "total": dead["total"],
            # Dead letters pushed out by the dead-letter stream's own limit.
            "dropped": max(0, dead["total"] - dead["count"] - removed),
        },
        "stream_length": length,
        "first_entry_id": first_id,
        "last_entry_id": last_id,
        "redeliver_after_seconds": redeliver_after_seconds(),
        "max_deliveries": max_deliveries(),
    }


def read_dead_letters(
    hub: Any, stream: str, group: str, *, count: int, scope: Optional[ReaderScope],
) -> list[dict[str, Any]]:
    """Dead letters of a group that its owner may still see."""
    out: list[dict[str, Any]] = []
    for dead_letter_id, fields in hub.dead_letter_read(stream, group, count):
        fields = dict(fields)
        entry_id = fields.pop("dlq_entry_id", "")
        fields.pop("dlq_stream", None)
        deliveries = fields.pop("dlq_deliveries", "0")
        at = fields.pop("dlq_at", None)
        if not entry_visible(stream, fields, scope):
            continue
        try:
            payload = event_payload(entry_id, fields)
        except Exception:
            payload = {"entry_id": entry_id, "raw": fields}
        payload.update(dead_letter_id=dead_letter_id, delivery_count=int(deliveries or 0),
                       dead_lettered_at=at)
        out.append(payload)
    return out
