"""Trying a subscription before relying on it (CAT-398).

Two questions a person has about a filter:

* **What would it have caught?** :func:`try_filter` runs a filter over recent
  events with the checks of a real delivery.
* **Does my subscriber work?** :func:`send_test_event` sends the catalog's
  sample to one subscription. It goes into that subscription's own queue (a
  consumer group) or outbox (a webhook), never onto a stream. So it does not
  reach the firehose, SSE, the lake log, another subscription or a Reaction.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Optional
from uuid import uuid4

from core.event_catalog import EventType, sample_envelope
from core.event_delivery import TEST_ID_PREFIX, _deliverable
from core.event_hub import FIREHOSE_STREAM, _id_key
from core.event_scope import ReaderScope, entry_visible
from models.events import Actor, ActorType, EventEnvelope

# Readable events one trial looks at per stream.
TRIAL_MAX_EVENTS = 2000
_PAGE = 500


class HubUnavailable(Exception):
    """The Event Hub could not be read or written."""


def try_filter(
    hub: Any, streams: list[str], event_types: Optional[list[str]],
    filters: dict[str, Any], *, scope: Optional[ReaderScope], hours: int, limit: int,
) -> dict[str, Any]:
    """Which events of the last ``hours`` a subscription would have received.

    The answer is about events the caller may read and nothing else. The scan
    ends at the time asked for or after :data:`TRIAL_MAX_EVENTS` *readable*
    events. It never ends because of how many entries it passed over: a count
    or a "there is more" that depended on those would tell the caller how busy
    other Workspaces are. Their number is bounded by the stream's retention.
    """
    oldest_ms = int(time.time() * 1000) - hours * 3_600_000
    subscription = SimpleNamespace(event_types=event_types, filters=filters)
    matches: list[dict[str, Any]] = []
    per_stream = []
    for stream in dict.fromkeys(streams):
        considered = matched = 0
        complete = True
        for entry_id, fields in _newest_first(hub, stream, oldest_ms):
            if not entry_visible(stream, fields, scope):
                continue
            if considered >= TRIAL_MAX_EVENTS:
                complete = False
                break
            considered += 1
            event = _deliverable(stream, entry_id, fields, scope, subscription)
            if event is None:
                continue
            matched += 1
            if matched <= limit:
                matches.append({"stream": stream, **event})
        per_stream.append({"stream": stream, "considered": considered, "matched": matched,
                           "complete": complete})
    matches.sort(key=lambda e: _id_key(e["entry_id"]), reverse=True)
    return {
        "hours": hours,
        "considered": sum(s["considered"] for s in per_stream),
        "matched": sum(s["matched"] for s in per_stream),
        "streams": per_stream,
        "events": matches[:limit],
    }


def _newest_first(hub: Any, stream: str, oldest_ms: int):
    before = None
    while True:
        page = hub.read_before(stream, before, _PAGE)
        if page is None:
            raise HubUnavailable(stream)
        for entry_id, fields in page:
            if _id_key(entry_id)[0] < oldest_ms:
                return
            yield entry_id, fields
        if len(page) < _PAGE:
            return
        before = page[-1][0]


def stream_for(entry: EventType, subscription: Any) -> Optional[str]:
    """The subscribed stream an event of this type would arrive on. Webhooks
    are fed per stream, never from the firehose."""
    if entry.stream in subscription.streams:
        return entry.stream
    if FIREHOSE_STREAM in subscription.streams and subscription.delivery.value != "webhook":
        return FIREHOSE_STREAM
    return None


def build_test_event(entry: EventType, user_id: str, user_name: str) -> EventEnvelope:
    """The catalog sample as an event of now, by the person who sends it."""
    event = sample_envelope(
        entry,
        timestamp=datetime.now(timezone.utc).isoformat(),
        correlation_id=str(uuid4()),
        actor=Actor(type=ActorType.USER, id=user_id, name=user_name),
    )
    event.metadata.test = True
    if event.metadata.owner_id:
        event.metadata.owner_id = user_id
    return event


def send_test_event(hub: Any, repo: Any, subscription: Any, stream: str,
                    event: EventEnvelope) -> str:
    """Hand ``event`` to one subscription. Returns the id it will arrive with."""
    if subscription.delivery.value == "webhook":
        event_id = f"{TEST_ID_PREFIX}{uuid4()}"
        repo.create_webhook_delivery(
            subscription_id=subscription.id, event_id=event_id,
            event_type=event.event_type, payload=event.model_dump(mode="json"))
        return event_id
    entry_id = hub.add_test_event(stream, subscription.consumer_group, event)
    if entry_id is None:
        raise HubUnavailable(stream)
    return TEST_ID_PREFIX + entry_id
