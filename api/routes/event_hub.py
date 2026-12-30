"""Event Hub endpoints: health, streams, publish, read, subscriptions, SSE.

All endpoints are gated by the ``event_hub_enabled`` feature flag.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from config.settings import get_app_db_uri, is_feature_enabled
from models.event_subscriptions import (
    FilterTrialRequest, GroupAckRequest, PublishRequest, SubscriptionCreate, TestEventRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/event-hub", tags=["Event Hub"])


def _require_event_hub_enabled() -> None:
    """Raise 404 when the feature flag is off."""
    if not is_feature_enabled("event_hub_enabled"):
        raise HTTPException(status_code=404, detail="Event Hub is not enabled")


def _get_user(request: Request):
    """Get current user from request state."""
    user = getattr(getattr(request, "state", None), "user", None)
    if user is None:
        from core.permissions import ANONYMOUS_USER
        return ANONYMOUS_USER
    return user


def _reader_scope(request: Request, user: Any, streams: list[str]):
    """The caller's Workspace scope when any of ``streams`` needs one (CAT-396).

    None for streams that are not Workspace-scoped. When membership cannot be
    established the request is refused before anything is read, so nothing is
    delivered and nothing is consumed from a consumer group.
    """
    from core.event_scope import (
        ScopeUnavailable, any_workspace_scoped, credential_headers, resolve_reader_scope,
    )

    if not any_workspace_scoped(streams):
        return None
    try:
        return resolve_reader_scope(user, credential_headers(request))
    except ScopeUnavailable as e:
        logger.warning("Workspace scope unavailable for user %s: %s", getattr(user, "id", "?"), e)
        raise HTTPException(
            status_code=503,
            detail="Workspace membership could not be checked, so nothing was delivered. "
                   "Try again.",
        )


def _get_subscription_repo():
    from core.event_subscription_repository import EventSubscriptionRepository
    conn_string = get_app_db_uri()
    if not conn_string:
        raise HTTPException(status_code=503, detail="Database not configured")
    return EventSubscriptionRepository(conn_string)


# ============================================================================
# Health & Streams (existing)
# ============================================================================


@router.get("/health")
def event_hub_health() -> dict[str, Any]:
    """Return Event Hub health status including Valkey connectivity."""
    _require_event_hub_enabled()

    from core.event_hub import get_event_hub

    hub = get_event_hub()
    if hub is None:
        return {
            "status": "unavailable",
            "valkey_connected": False,
            "streams": {},
        }

    return hub.health_check()


@router.get("/streams")
def event_hub_streams() -> dict[str, Any]:
    """List all streams with current length and retention policy."""
    _require_event_hub_enabled()

    from core.event_hub import STREAM_RETENTION, get_event_hub

    hub = get_event_hub()

    streams: dict[str, Any] = {}
    for stream_key, retention in STREAM_RETENTION.items():
        entry: dict[str, Any] = {
            "max_length": retention.max_length,
            "max_age_days": retention.max_age_days,
            "current_length": 0,
        }
        if hub is not None:
            entry["current_length"] = hub.stream_length(stream_key)
        streams[stream_key] = entry

    return {"streams": streams}


# ============================================================================
# Event catalog and filter trial (CAT-398)
# ============================================================================


@router.get("/catalog")
def event_catalog(
    request: Request,
    stream: Optional[str] = Query(None, description="Only the types of this stream"),
    event_type: Optional[str] = Query(None, description="One type, with its schema and a sample"),
    detail: bool = Query(False, description="Schema and sample for every type listed"),
) -> dict[str, Any]:
    """Every event type the platform publishes, with a description; with
    ``event_type`` or ``detail`` also the JSON schema of ``data`` and a sample.

    Documentation, the same for every signed-in caller and never a real event.
    ``can_read`` says whether the caller may subscribe to the type's stream.
    """
    _require_event_hub_enabled()

    from core.event_catalog import EVENT_CATALOG
    from core.event_stream_access import STREAM_READ_ACCESS, filter_accessible_streams

    entries = [e for e in EVENT_CATALOG.values()
               if stream in (None, e.stream) and event_type in (None, e.event_type)]
    if event_type and not entries:
        raise HTTPException(status_code=404, detail="Event type not in the catalog")

    readable = set(filter_accessible_streams(
        sorted({e.stream for e in entries}), _get_user(request), STREAM_READ_ACCESS))
    full = detail or event_type is not None
    return {
        "event_types": [{**(e.detail() if full else e.summary()), "can_read": e.stream in readable}
                        for e in entries],
        "total": len(entries),
    }


# Trials one person may run per minute. Each may read whole streams.
FILTER_TRIALS_PER_MINUTE = 30


@router.post("/filter-trial")
def filter_trial(body: FilterTrialRequest, request: Request) -> dict[str, Any]:
    """Which recent events a subscription with these streams, types and
    filters would have received. Consumes and changes nothing.

    Access is that of a subscription: every stream must be readable, and on a
    Workspace-scoped stream the answer covers only events the caller may
    receive, counts included.
    """
    _require_event_hub_enabled()

    from core import event_test_delivery
    from core.event_hub import get_event_hub
    from core.event_stream_access import STREAM_READ_ACCESS, filter_accessible_streams

    user = _get_user(request)
    denied = set(body.streams) - set(
        filter_accessible_streams(body.streams, user, STREAM_READ_ACCESS))
    if denied:
        raise HTTPException(
            status_code=403,
            detail=f"Insufficient permissions for streams: {', '.join(sorted(denied))}",
        )
    scope = _reader_scope(request, user, body.streams)

    hub = get_event_hub()
    if hub is None:
        raise HTTPException(status_code=503, detail="Event Hub unavailable")
    if hub.rate_incr(f"eventhub:trialrate:{user.id}", 60) > FILTER_TRIALS_PER_MINUTE:
        raise HTTPException(status_code=429, detail="Too many trials. Try again in a minute.")
    try:
        return event_test_delivery.try_filter(
            hub, body.streams, body.event_types, body.filters,
            scope=scope, hours=body.hours, limit=body.limit)
    except event_test_delivery.HubUnavailable:
        raise HTTPException(status_code=503, detail="Event Hub unavailable")


# ============================================================================
# Publish
# ============================================================================


@router.post("/publish")
def publish_event(body: PublishRequest, request: Request) -> dict[str, Any]:
    """Publish an event to a stream.

    Requires contributor access to the stream's module.
    """
    _require_event_hub_enabled()

    from models.event_subscriptions import PublishRequest
    from models.events import Actor, ActorType, EventEnvelope, Subject
    from core.event_stream_access import STREAM_PUBLISH_ACCESS, filter_accessible_streams
    from core.event_publisher import publish_and_fanout

    user = _get_user(request)
    accessible = filter_accessible_streams([body.stream], user, STREAM_PUBLISH_ACCESS)
    if not accessible:
        raise HTTPException(status_code=403, detail="Insufficient permissions for this stream")

    event = EventEnvelope(
        event_type=body.event_type,
        source=body.source,
        actor=Actor(
            type=ActorType.USER if str(user.id) != "system" else ActorType.SYSTEM,
            id=str(user.id),
            name=getattr(user, "email", "unknown"),
        ),
        subject=Subject(
            type=body.subject_type,
            identifier=body.subject_identifier,
            catalog=body.subject_catalog,
            namespace=body.subject_namespace,
        ),
        data=body.data,
    )

    entry_id = publish_and_fanout(body.stream, event)
    if entry_id is None:
        raise HTTPException(status_code=503, detail="Failed to publish event")

    return {"entry_id": entry_id, "stream": body.stream}


# ============================================================================
# Read Events
# ============================================================================


@router.get("/streams/{stream_name}/events")
def read_stream_events(
    stream_name: str,
    request: Request,
    cursor: str = Query("0", description="Cursor (last entry ID)"),
    limit: int = Query(100, ge=1, le=1000),
    event_type: Optional[str] = Query(None, description="Filter by event type"),
    subject_type: Optional[str] = Query(None, description="Glob filter on subject.type"),
    subject_identifier: Optional[str] = Query(None, description="Glob filter on subject.identifier"),
    subject_catalog: Optional[str] = Query(None, description="Glob filter on subject.catalog"),
    subject_namespace: Optional[str] = Query(None, description="Glob filter on subject.namespace"),
) -> dict[str, Any]:
    """Read events from a stream with cursor pagination.

    ``subject_*`` params are fnmatch-style globs evaluated server-side
    against the event subject (e.g. ``subject_catalog=baseball``,
    ``subject_identifier=reports.*``).
    """
    _require_event_hub_enabled()

    from core.event_filters import matches_subject_filters
    from core.event_hub import get_event_hub
    from core.event_scope import entry_visible
    from core.event_stream_access import STREAM_READ_ACCESS, filter_accessible_streams
    from models.events import EventEnvelope

    user = _get_user(request)
    accessible = filter_accessible_streams([stream_name], user, STREAM_READ_ACCESS)
    if not accessible:
        raise HTTPException(status_code=403, detail="Insufficient permissions for this stream")
    scope = _reader_scope(request, user, [stream_name])

    hub = get_event_hub()
    if hub is None:
        raise HTTPException(status_code=503, detail="Event Hub unavailable")

    subject_filters = {
        key: value
        for key, value in {
            "subject_type": subject_type,
            "subject_identifier": subject_identifier,
            "subject_catalog": subject_catalog,
            "subject_namespace": subject_namespace,
        }.items()
        if value
    }

    entries = hub.read(stream_name, last_id=cursor, count=limit)

    events = []
    last_id = cursor
    for entry_id, fields in entries:
        # Advance the cursor for every entry consumed from Valkey, even
        # when the entry is filtered out or fails to parse — otherwise a
        # batch with zero matches returns the input cursor unchanged and
        # a polling client spins forever on the same window.
        last_id = entry_id
        if not entry_visible(stream_name, fields, scope):
            # Another Workspace's event (CAT-396). Skipped like a filtered
            # one: the cursor moves on, the caller learns nothing about it.
            continue
        if event_type and fields.get("event_type") != event_type:
            continue
        try:
            envelope = EventEnvelope.from_stream_dict(fields)
            subject_dict = envelope.subject.model_dump()
            if not matches_subject_filters(subject_filters, subject_dict):
                continue
            events.append({
                "entry_id": entry_id,
                "event_type": envelope.event_type,
                "source": envelope.source,
                "timestamp": envelope.timestamp,
                "correlation_id": envelope.correlation_id,
                "actor": envelope.actor.model_dump(),
                "subject": subject_dict,
                "data": envelope.data,
                "metadata": envelope.metadata.model_dump(),
            })
        except Exception:
            continue

    return {
        "events": events,
        "stream": stream_name,
        "cursor": last_id,
        "has_more": len(entries) >= limit,
    }


# ============================================================================
# Subscriptions
# ============================================================================


@router.post("/subscriptions")
def create_subscription(body: SubscriptionCreate, request: Request) -> dict[str, Any]:
    """Create an SSE, webhook, or consumer_group subscription.

    ``delivery=consumer_group`` is the only way to provision a Valkey
    consumer group: the subscription row records ownership, and the
    group is created (XGROUP CREATE, mkstream) at create time.
    """
    _require_event_hub_enabled()

    from models.event_subscriptions import SubscriptionCreate
    from core.event_stream_access import STREAM_READ_ACCESS, filter_accessible_streams

    user = _get_user(request)
    accessible = filter_accessible_streams(body.streams, user, STREAM_READ_ACCESS)
    if len(accessible) != len(body.streams):
        denied = set(body.streams) - set(accessible)
        raise HTTPException(
            status_code=403,
            detail=f"Insufficient permissions for streams: {', '.join(denied)}",
        )

    from core.event_scope import any_workspace_scoped

    if (body.delivery.value == "webhook" and any_workspace_scoped(body.streams)
            and not user.is_super_admin):
        # A webhook is sent with nobody present, so the owner's Workspace
        # membership cannot be checked when it fires (CAT-396).
        raise HTTPException(
            status_code=400,
            detail="Webhooks are not available on Workspace-scoped streams "
                   "(events:serving, events:compute, events:all). Use "
                   "delivery=consumer_group and poll.",
        )

    if body.delivery.value == "webhook" and not body.webhook_url:
        raise HTTPException(status_code=400, detail="webhook_url required for webhook delivery")

    if body.delivery.value == "consumer_group" and not body.consumer_group:
        raise HTTPException(
            status_code=400,
            detail="consumer_group required for consumer_group delivery",
        )

    repo = _get_subscription_repo()

    if body.delivery.value == "consumer_group":
        # The subscription row is the authority: reject the name if any
        # active subscription already holds it on one of these streams.
        for stream in body.streams:
            existing = repo.get_subscription_by_group(stream, body.consumer_group)
            if existing is not None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Consumer group '{body.consumer_group}' already "
                        f"exists on stream '{stream}'"
                    ),
                )

    sub = repo.create_subscription(
        user_id=user.id,
        delivery=body.delivery.value,
        streams=body.streams,
        event_types=body.event_types,
        filters=body.filters,
        webhook_url=body.webhook_url,
        webhook_secret=body.webhook_secret,
        consumer_group=body.consumer_group,
    )

    if body.delivery.value == "consumer_group":
        from core.event_hub import get_event_hub

        hub = get_event_hub()
        if hub is not None:
            for stream in body.streams:
                # Starts at the end of the stream, and knows how many entries
                # came before it: that is what later shows whether retention
                # removed entries the group never read (CAT-397).
                hub.create_tracked_consumer_group(stream, body.consumer_group)

    return sub.model_dump(mode="json")


@router.delete("/subscriptions/{subscription_id}")
def delete_subscription(subscription_id: UUID, request: Request) -> dict[str, str]:
    """Delete a subscription (owner or super admin).

    Deleting a consumer_group subscription tears down the Valkey group
    (XGROUP DESTROY) on every subscribed stream.
    """
    _require_event_hub_enabled()

    user = _get_user(request)
    repo = _get_subscription_repo()

    sub = repo.get_subscription(subscription_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="Subscription not found")
    if sub.user_id != user.id and not user.is_super_admin:
        # 404, not 403 — don't reveal other users' subscription ids
        raise HTTPException(status_code=404, detail="Subscription not found")

    deleted = repo.delete_subscription(subscription_id, sub.user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Subscription not found")

    if sub.delivery.value == "consumer_group" and sub.consumer_group:
        from core.event_hub import get_event_hub

        hub = get_event_hub()
        if hub is not None:
            for stream in sub.streams:
                hub.destroy_consumer_group(stream, sub.consumer_group)
                hub.delete_group_state(stream, sub.consumer_group)

    return {"status": "deleted"}


@router.get("/subscriptions")
def list_subscriptions(request: Request) -> dict[str, Any]:
    """List current user's subscriptions."""
    _require_event_hub_enabled()

    user = _get_user(request)
    repo = _get_subscription_repo()
    subs = repo.list_subscriptions(user.id)
    return {
        "subscriptions": [s.model_dump(mode="json") for s in subs],
        "total": len(subs),
    }


# Test events one person may send per minute. Each may cause one webhook call.
TEST_EVENTS_PER_MINUTE = 20


@router.post("/subscriptions/{subscription_id}/test")
def test_subscription(
    subscription_id: UUID, body: TestEventRequest, request: Request,
) -> dict[str, Any]:
    """Send the catalog's sample of ``event_type`` to one subscription (CAT-398).

    Only the subscription's owner may, a super admin included: the event
    starts whatever the owner connected to it. The event has
    ``metadata.test`` set and is never published to a stream, so nothing else
    receives it. The subscription's filters are not applied; the answer says
    whether the sample would have passed them.
    """
    _require_event_hub_enabled()

    from core import event_test_delivery
    from core.event_catalog import EVENT_CATALOG
    from core.event_filters import matches_subject_filters
    from core.event_hub import get_event_hub
    from core.event_publisher import _owner_access_checker
    from core.event_stream_access import STREAM_READ_ACCESS, filter_accessible_streams

    user = _get_user(request)
    repo = _get_subscription_repo()
    sub = repo.get_subscription(subscription_id)
    if sub is None or sub.user_id != user.id:
        raise HTTPException(status_code=404, detail="Subscription not found")
    if not sub.is_active:
        raise HTTPException(status_code=409, detail="The subscription is not active")
    if sub.delivery.value == "sse":
        raise HTTPException(
            status_code=400,
            detail="An SSE subscription has no delivery of its own to test. "
                   "Use a consumer_group or webhook subscription.",
        )

    entry = EVENT_CATALOG.get(body.event_type)
    if entry is None:
        raise HTTPException(status_code=404, detail="Event type not in the catalog")
    stream = event_test_delivery.stream_for(entry, sub)
    if stream is None or (sub.event_types and entry.event_type not in sub.event_types):
        raise HTTPException(
            status_code=400, detail=f"The subscription does not receive {entry.event_type}")

    # The checks of a real delivery, now: stream access, Workspace membership
    # (503 when it cannot be established) and, for a webhook, the dispatch rule.
    if not filter_accessible_streams([stream], user, STREAM_READ_ACCESS):
        raise HTTPException(status_code=403, detail="Insufficient permissions for this stream")
    _reader_scope(request, user, [stream])
    if entry.audience == "super_admins" and not user.is_super_admin:
        raise HTTPException(
            status_code=400, detail=f"Only super admins receive {entry.event_type}")
    if sub.delivery.value == "webhook" and not _owner_access_checker(entry.stream)(sub.user_id):
        raise HTTPException(
            status_code=403, detail="This webhook does not receive events of this stream")

    hub = get_event_hub()
    if hub is None:
        raise HTTPException(status_code=503, detail="Event Hub unavailable")
    if hub.rate_incr(f"eventhub:testrate:{user.id}", 60) > TEST_EVENTS_PER_MINUTE:
        raise HTTPException(status_code=429, detail="Too many test events. Try again in a minute.")

    event = event_test_delivery.build_test_event(
        entry, str(user.id), getattr(user, "email", "") or "")
    try:
        entry_id = event_test_delivery.send_test_event(hub, repo, sub, stream, event)
    except event_test_delivery.HubUnavailable:
        raise HTTPException(status_code=503, detail="Event Hub unavailable")
    return {
        "entry_id": entry_id,
        "subscription_id": str(sub.id),
        "delivery": sub.delivery.value,
        "stream": stream,
        "passes_filters": matches_subject_filters(sub.filters, event.subject.model_dump()),
        "event": event.model_dump(mode="json"),
    }


# ============================================================================
# Consumer Groups
# ============================================================================


def _owner_may_still_read(owner_id: Any, stream: str) -> bool:
    """Whether the owner of a group is still active and may read ``stream``.

    Used when somebody else (a super admin) operates the owner's group. When
    the owner calls, the auth middleware has just resolved their credential,
    account and permissions, so that check is the request itself. Fails
    closed on any error.
    """
    from core.auth_repository import AuthRepository
    from core.event_stream_access import STREAM_READ_ACCESS, filter_accessible_streams

    try:
        owner = AuthRepository(get_app_db_uri()).get_user(owner_id)
        if owner is None or not owner.is_active:
            return False
        return bool(filter_accessible_streams([stream], owner, STREAM_READ_ACCESS))
    except Exception:
        logger.exception("Consumer-group owner re-check failed for %s", owner_id)
        return False


def _resolve_owned_group(stream: str, group: str, request: Request, *, consume: bool = True):
    """Resolve a consumer group to its owning subscription row.

    The ``event_subscriptions`` row is the authority: 404 when no active
    consumer_group subscription holds the name on this stream, 403 unless
    the caller is the owner or a super admin.

    Access is checked again on every call (CAT-397), never remembered from
    when the subscription was made: the caller's own stream access here, and
    the owner's when the caller is not the owner. ``consume`` is False for
    calls that only look (status): those a super admin may make on any group.
    """
    from core.event_scope import is_workspace_scoped
    from core.event_stream_access import STREAM_READ_ACCESS, filter_accessible_streams

    user = _get_user(request)
    accessible = filter_accessible_streams([stream], user, STREAM_READ_ACCESS)
    if not accessible:
        raise HTTPException(status_code=403, detail="Insufficient permissions for this stream")

    repo = _get_subscription_repo()
    sub = repo.get_subscription_by_group(stream, group)
    if sub is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"No consumer_group subscription for group '{group}' on "
                f"stream '{stream}'. Provision one via POST /event-hub/subscriptions."
            ),
        )
    if sub.user_id != user.id and not user.is_super_admin:
        raise HTTPException(status_code=403, detail="Not the owner of this consumer group")
    if sub.user_id == user.id or not consume:
        return sub
    if is_workspace_scoped(stream):
        # What a group on these streams delivers depends on its owner's
        # Workspaces, which only the owner's own credential can establish.
        # Nobody reads or acknowledges on the owner's behalf (CAT-396).
        raise HTTPException(
            status_code=403,
            detail="Only the owner can read or acknowledge a consumer group on a "
                   "Workspace-scoped stream",
        )
    if not _owner_may_still_read(sub.user_id, stream):
        raise HTTPException(
            status_code=403,
            detail="The owner of this consumer group no longer has access to the stream",
        )
    return sub


@router.post("/streams/{stream_name}/groups/{group}/read")
def read_group(
    stream_name: str,
    group: str,
    request: Request,
    consumer: str = Query("default", max_length=100, description="Consumer name within the group"),
    count: int = Query(10, ge=1, le=100),
    redeliver_after_seconds: Optional[int] = Query(
        None, ge=5, le=86400,
        description="Deliver again what was read this long ago and not acknowledged "
                    "(default 60, or EVENT_HUB_REDELIVER_AFTER_SECONDS)"),
    block_ms: Optional[int] = Query(None, description="NOT SUPPORTED — rejected if provided"),
) -> dict[str, Any]:
    """Poll a consumer group: unacknowledged entries first, then new ones.

    At-least-once (CAT-397). An entry that was read and not acknowledged is
    returned again once it has waited ``redeliver_after_seconds``; each event
    carries ``entry_id`` (stable across deliveries: drop duplicates by it) and
    ``delivery_count``. After the maximum number of deliveries an entry moves
    to the group's dead letters instead of being delivered again. Acknowledge
    with the ack endpoint once an event is safely handled.

    Returns immediately, possibly with zero events. ``block_ms`` is
    rejected, not ignored: blocking long-poll would pin threadpool
    threads (sync redis client on FastAPI's bounded threadpool).
    """
    _require_event_hub_enabled()

    from core import event_delivery
    from core.event_hub import get_event_hub

    if block_ms is not None:
        raise HTTPException(
            status_code=400,
            detail="block_ms is not supported: group reads are poll-only",
        )

    sub = _resolve_owned_group(stream_name, group, request)
    scope = _reader_scope(request, _get_user(request), [stream_name])

    hub = get_event_hub()
    if hub is None:
        raise HTTPException(status_code=503, detail="Event Hub unavailable")

    return event_delivery.read_group(
        hub, stream_name, group, consumer, count=count, scope=scope,
        subscription=sub, redeliver_after=redeliver_after_seconds,
    )


@router.get("/streams/{stream_name}/groups/{group}/status")
def group_status(stream_name: str, group: str, request: Request) -> dict[str, Any]:
    """How far behind a consumer group is (CAT-397).

    ``undelivered`` entries not yet handed to the group, ``pending`` entries
    handed out and not acknowledged, ``expired`` entries that retention
    removed before the group read them (``unread``) or before they could be
    redelivered (``pending``), and the group's dead letters. Open to the
    group's owner and to super admins.
    """
    _require_event_hub_enabled()

    from core import event_delivery
    from core.event_hub import get_event_hub

    _resolve_owned_group(stream_name, group, request, consume=False)

    hub = get_event_hub()
    if hub is None:
        raise HTTPException(status_code=503, detail="Event Hub unavailable")

    status = event_delivery.group_status(hub, stream_name, group)
    if status is None:
        raise HTTPException(status_code=404, detail="Consumer group not found in the stream")
    return status


@router.get("/streams/{stream_name}/groups/{group}/dead-letter")
def read_dead_letters(
    stream_name: str,
    group: str,
    request: Request,
    count: int = Query(100, ge=1, le=1000),
) -> dict[str, Any]:
    """Entries that were delivered the maximum number of times and never
    acknowledged (CAT-397). They stay here until discarded with the
    dead-letter ack endpoint. Reading does not remove them.
    """
    _require_event_hub_enabled()

    from core import event_delivery
    from core.event_hub import get_event_hub

    _resolve_owned_group(stream_name, group, request)
    scope = _reader_scope(request, _get_user(request), [stream_name])

    hub = get_event_hub()
    if hub is None:
        raise HTTPException(status_code=503, detail="Event Hub unavailable")

    events = event_delivery.read_dead_letters(hub, stream_name, group, count=count, scope=scope)
    return {"events": events, "stream": stream_name, "group": group}


@router.post("/streams/{stream_name}/groups/{group}/dead-letter/ack")
def ack_dead_letters(
    stream_name: str,
    group: str,
    body: "GroupAckRequest",
    request: Request,
) -> dict[str, Any]:
    """Discard dead letters. ``entry_ids`` are their ``dead_letter_id`` values."""
    _require_event_hub_enabled()

    from core.event_hub import get_event_hub

    _resolve_owned_group(stream_name, group, request)

    hub = get_event_hub()
    if hub is None:
        raise HTTPException(status_code=503, detail="Event Hub unavailable")

    removed = hub.dead_letter_remove(stream_name, group, body.entry_ids)
    return {"removed": removed, "stream": stream_name, "group": group}


@router.post("/streams/{stream_name}/groups/{group}/ack")
def ack_group(
    stream_name: str,
    group: str,
    body: "GroupAckRequest",
    request: Request,
) -> dict[str, Any]:
    """Acknowledge processed entries in a consumer group (XACK)."""
    _require_event_hub_enabled()

    from core import event_delivery
    from core.event_hub import get_event_hub

    _resolve_owned_group(stream_name, group, request)

    hub = get_event_hub()
    if hub is None:
        raise HTTPException(status_code=503, detail="Event Hub unavailable")

    acknowledged = event_delivery.ack(hub, stream_name, group, body.entry_ids)
    return {
        "acknowledged": acknowledged,
        "stream": stream_name,
        "group": group,
    }


# ============================================================================
# SSE Endpoint
# ============================================================================


def _sse_frame(message: Any, scope: Any, type_filter: Optional[set[str]]) -> Optional[str]:
    """The SSE frame for one pub/sub message, or None when it is not sent.

    The payload has the stream entry's fields, so the Workspace rule reads it
    as it reads an entry (CAT-396). Anything that does not parse is dropped.
    """
    from core.event_scope import entry_visible

    if not message or message.get("type") != "message":
        return None
    try:
        data = json.loads(message["data"])
        channel = message.get("channel") or ""
        if isinstance(channel, bytes):
            channel = channel.decode("utf-8", "replace")
        if not isinstance(data, dict) or not entry_visible(
                channel.removeprefix("pubsub:"), data, scope):
            return None
        evt_type = data.get("event_type", "")
        if type_filter and evt_type not in type_filter:
            return None
        return f"event: {evt_type}\ndata: {json.dumps(data)}\n\n"
    except Exception:
        return None


# How often an open SSE connection has its access checked again (CAT-397).
SSE_RECHECK_SECONDS = 30.0


async def _sse_recheck(request: Request, user: Any, streams: list[str]):
    """Check again whether an open SSE connection may go on.

    Returns ``(streams still readable, Workspace scope)``, or None when access
    has ended: the credential no longer resolves (revoked key, expired or
    signed-out session, deactivated account) or no stream is readable any
    more. The credential is resolved the way a new request's would be. When
    Workspace membership cannot be checked the scope comes back as None, so
    Workspace-scoped events are withheld until the next check succeeds.
    """
    from api.middleware.auth import extract_api_key, extract_token, get_credential_resolver
    from core.event_scope import (
        ScopeUnavailable, any_workspace_scoped, credential_headers, resolve_reader_scope,
    )
    from core.event_stream_access import STREAM_READ_ACCESS, filter_accessible_streams
    from core.permissions import ANONYMOUS_USER

    credential = extract_api_key(request) or extract_token(request)
    auth_on = getattr(request.state, "auth_enabled", True)
    if auth_on and credential and user is not ANONYMOUS_USER:
        try:
            user = await get_credential_resolver().resolve_credential(credential)
        except Exception:
            logger.exception("SSE credential re-check failed")
            user = None
        if user is None:
            return None

    readable = filter_accessible_streams(streams, user, STREAM_READ_ACCESS)
    if not readable:
        return None

    scope = None
    if any_workspace_scoped(readable):
        try:
            scope = await asyncio.get_running_loop().run_in_executor(
                None, resolve_reader_scope, user, credential_headers(request))
        except ScopeUnavailable as e:
            logger.warning("SSE Workspace scope unavailable for user %s: %s",
                           getattr(user, "id", "?"), e)
    return readable, scope


@router.get("/sse")
async def event_hub_sse(
    request: Request,
    streams: str = Query(..., description="Comma-separated stream names"),
    event_types: Optional[str] = Query(None, description="Comma-separated event types"),
    token: Optional[str] = Query(None, description="Auth token (EventSource doesn't support headers)"),
) -> StreamingResponse:
    """Server-Sent Events endpoint for real-time event streaming.

    Auth is passed via the ``token`` query param since EventSource
    doesn't support custom headers.
    """
    _require_event_hub_enabled()

    from core.event_hub import get_event_hub
    from core.event_stream_access import STREAM_READ_ACCESS, filter_accessible_streams

    # Resolve user from request state (middleware handles token query param auth)
    user = _get_user(request)

    stream_list = [s.strip() for s in streams.split(",") if s.strip()]
    type_filter = set(event_types.split(",")) if event_types else None

    accessible = filter_accessible_streams(stream_list, user, STREAM_READ_ACCESS)
    if not accessible:
        raise HTTPException(status_code=403, detail="No accessible streams")
    scope = _reader_scope(request, user, accessible)

    hub = get_event_hub()
    if hub is None:
        raise HTTPException(status_code=503, detail="Event Hub unavailable")

    try:
        from core.metrics import SSE_CONNECTIONS_ACTIVE
        SSE_CONNECTIONS_ACTIVE.inc()
    except Exception:
        pass

    async def event_generator():
        pubsub = hub.get_pubsub()
        if pubsub is None:
            yield "event: error\ndata: Event Hub unavailable\n\n"
            return

        channels = [f"pubsub:{s}" for s in accessible]
        try:
            pubsub.subscribe(*channels)
        except Exception as e:
            logger.error("SSE subscription error: %s", e)
            yield "event: error\ndata: Subscription failed\n\n"
            return

        try:
            keepalive_counter = 0
            live_scope = scope
            live_streams = list(accessible)
            loop = asyncio.get_running_loop()
            next_check = loop.time() + SSE_RECHECK_SECONDS
            while True:
                if await request.is_disconnected():
                    break

                if loop.time() >= next_check:
                    # A connection outlives the request that opened it; the
                    # access it was opened with must not (CAT-397).
                    next_check = loop.time() + SSE_RECHECK_SECONDS
                    checked = await _sse_recheck(request, user, live_streams)
                    if checked is None:
                        yield "event: error\ndata: Access to these streams has ended\n\n"
                        break
                    still, live_scope = checked
                    lost = [s for s in live_streams if s not in still]
                    if lost:
                        try:
                            pubsub.unsubscribe(*[f"pubsub:{s}" for s in lost])
                        except Exception:
                            break
                        live_streams = still

                # Poll pubsub with a short timeout
                try:
                    message = await asyncio.get_event_loop().run_in_executor(
                        None, lambda: pubsub.get_message(timeout=1.0)
                    )
                except Exception:
                    message = None

                frame = _sse_frame(message, live_scope, type_filter)
                if frame is not None:
                    yield frame

                keepalive_counter += 1
                if keepalive_counter >= 15:
                    yield ": keepalive\n\n"
                    keepalive_counter = 0
        finally:
            try:
                pubsub.unsubscribe(*channels)
                pubsub.close()
            except Exception:
                pass

            try:
                from core.metrics import SSE_CONNECTIONS_ACTIVE
                SSE_CONNECTIONS_ACTIVE.dec()
            except Exception:
                pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
