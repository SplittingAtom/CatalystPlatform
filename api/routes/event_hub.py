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
from models.event_subscriptions import PublishRequest, SubscriptionCreate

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
) -> dict[str, Any]:
    """Read events from a stream with cursor pagination."""
    _require_event_hub_enabled()

    from core.event_hub import get_event_hub
    from core.event_stream_access import STREAM_READ_ACCESS, filter_accessible_streams
    from models.events import EventEnvelope

    user = _get_user(request)
    accessible = filter_accessible_streams([stream_name], user, STREAM_READ_ACCESS)
    if not accessible:
        raise HTTPException(status_code=403, detail="Insufficient permissions for this stream")

    hub = get_event_hub()
    if hub is None:
        raise HTTPException(status_code=503, detail="Event Hub unavailable")

    entries = hub.read(stream_name, last_id=cursor, count=limit)

    events = []
    last_id = cursor
    for entry_id, fields in entries:
        if event_type and fields.get("event_type") != event_type:
            continue
        try:
            envelope = EventEnvelope.from_stream_dict(fields)
            events.append({
                "entry_id": entry_id,
                "event_type": envelope.event_type,
                "source": envelope.source,
                "timestamp": envelope.timestamp,
                "correlation_id": envelope.correlation_id,
                "actor": envelope.actor.model_dump(),
                "subject": envelope.subject.model_dump(),
                "data": envelope.data,
                "metadata": envelope.metadata.model_dump(),
            })
        except Exception:
            continue
        last_id = entry_id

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
    """Create a webhook or consumer_group subscription."""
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

    if body.delivery.value == "webhook" and not body.webhook_url:
        raise HTTPException(status_code=400, detail="webhook_url required for webhook delivery")

    repo = _get_subscription_repo()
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

    return sub.model_dump(mode="json")


@router.delete("/subscriptions/{subscription_id}")
def delete_subscription(subscription_id: UUID, request: Request) -> dict[str, str]:
    """Delete a subscription (owner only)."""
    _require_event_hub_enabled()

    user = _get_user(request)
    repo = _get_subscription_repo()
    deleted = repo.delete_subscription(subscription_id, user.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Subscription not found")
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
# SSE Endpoint
# ============================================================================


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

    # Resolve user from token query param or request state
    user = _get_user(request)
    if token:
        try:
            from api.middleware.auth import _decode_jwt_token, _resolve_user_from_payload
            payload = _decode_jwt_token(token)
            if payload:
                resolved = await _resolve_user_from_payload(payload)
                if resolved:
                    user = resolved
        except Exception:
            pass

    stream_list = [s.strip() for s in streams.split(",") if s.strip()]
    type_filter = set(event_types.split(",")) if event_types else None

    accessible = filter_accessible_streams(stream_list, user, STREAM_READ_ACCESS)
    if not accessible:
        raise HTTPException(status_code=403, detail="No accessible streams")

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

                if message and message["type"] == "message":
                    try:
                        data = json.loads(message["data"])
                        evt_type = data.get("event_type", "")
                        if type_filter and evt_type not in type_filter:
                            continue
                        yield f"event: {evt_type}\ndata: {json.dumps(data)}\n\n"
                    except Exception:
                        continue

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
