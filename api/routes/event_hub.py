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
from models.event_subscriptions import GroupAckRequest, PublishRequest, SubscriptionCreate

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
                hub.create_consumer_group(stream, body.consumer_group, start_id="$")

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


# ============================================================================
# Consumer Groups
# ============================================================================


def _resolve_owned_group(stream: str, group: str, request: Request):
    """Resolve a consumer group to its owning subscription row.

    The ``event_subscriptions`` row is the authority: 404 when no active
    consumer_group subscription holds the name on this stream, 403 unless
    the caller is the owner or a super admin.
    """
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
    from core.event_scope import is_workspace_scoped

    if sub.user_id != user.id and is_workspace_scoped(stream):
        # What a group on these streams delivers depends on its owner's
        # Workspaces, which only the owner's own credential can establish.
        # Nobody reads or acknowledges on the owner's behalf (CAT-396).
        raise HTTPException(
            status_code=403,
            detail="Only the owner can read or acknowledge a consumer group on a "
                   "Workspace-scoped stream",
        )
    return sub


@router.post("/streams/{stream_name}/groups/{group}/read")
def read_group(
    stream_name: str,
    group: str,
    request: Request,
    consumer: str = Query("default", max_length=100, description="Consumer name within the group"),
    count: int = Query(10, ge=1, le=100),
    block_ms: Optional[int] = Query(None, description="NOT SUPPORTED — rejected if provided"),
) -> dict[str, Any]:
    """Read new entries from a consumer group (XREADGROUP), poll-only.

    Returns immediately, possibly with zero events. ``block_ms`` is
    rejected, not ignored: blocking long-poll would pin threadpool
    threads (sync redis client on FastAPI's bounded threadpool). Poll
    again for more; ack processed entries via the ack endpoint.
    """
    _require_event_hub_enabled()

    from core.event_hub import get_event_hub
    from models.events import EventEnvelope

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

    from core.event_filters import matches_subject_filters
    from core.event_scope import entry_visible

    entries = hub.subscribe(stream_name, group, consumer, count=count)

    events = []
    filtered_acks: list[str] = []
    for entry_id, fields in entries:
        if not entry_visible(stream_name, fields, scope):
            # Another Workspace's event (CAT-396): acknowledged on the
            # owner's behalf, so it is neither delivered nor left pending.
            filtered_acks.append(entry_id)
            continue
        try:
            envelope = EventEnvelope.from_stream_dict(fields)
        except Exception:
            # Unparseable entries are still delivered (with raw fields)
            # so the consumer can ack them and move on.
            events.append({"entry_id": entry_id, "raw": dict(fields)})
            continue

        subject_dict = envelope.subject.model_dump()
        if (
            sub.event_types and envelope.event_type not in sub.event_types
        ) or not matches_subject_filters(sub.filters, subject_dict):
            # The subscription never wants this entry — ack it on the
            # caller's behalf so it doesn't rot in the pending list.
            filtered_acks.append(entry_id)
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

    if filtered_acks:
        hub.ack(stream_name, group, *filtered_acks)

    return {
        "events": events,
        "stream": stream_name,
        "group": group,
        "consumer": consumer,
        "filtered": len(filtered_acks),
    }


@router.post("/streams/{stream_name}/groups/{group}/ack")
def ack_group(
    stream_name: str,
    group: str,
    body: "GroupAckRequest",
    request: Request,
) -> dict[str, Any]:
    """Acknowledge processed entries in a consumer group (XACK)."""
    _require_event_hub_enabled()

    from core.event_hub import get_event_hub

    _resolve_owned_group(stream_name, group, request)

    hub = get_event_hub()
    if hub is None:
        raise HTTPException(status_code=503, detail="Event Hub unavailable")

    acknowledged = hub.ack(stream_name, group, *body.entry_ids)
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
            while True:
                if await request.is_disconnected():
                    break

                # Poll pubsub with a short timeout
                try:
                    message = await asyncio.get_event_loop().run_in_executor(
                        None, lambda: pubsub.get_message(timeout=1.0)
                    )
                except Exception:
                    message = None

                frame = _sse_frame(message, scope, type_filter)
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
