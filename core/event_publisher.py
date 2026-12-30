"""High-level event publishing with webhook fanout.

Combines EventHub.publish() with webhook delivery enqueuing.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


def publish_and_fanout(
    stream: str,
    event: Any,
    enqueue_webhooks: bool = True,
) -> Optional[str]:
    """Publish an event to a stream and enqueue matching webhook deliveries.

    Args:
        stream: The stream key (e.g. ``events:catalog``).
        event: An ``EventEnvelope`` instance.
        enqueue_webhooks: If True, also enqueue webhook deliveries for
            matching subscriptions.

    Returns:
        The stream entry ID on success, ``None`` on failure.
    """
    from core.event_hub import get_event_hub

    hub = get_event_hub()
    if hub is None:
        return None

    entry_id = hub.publish(stream, event)
    if entry_id is None:
        return None

    if enqueue_webhooks:
        try:
            _enqueue_webhooks(stream, entry_id, event)
        except Exception as e:
            logger.warning("Webhook enqueue error for %s: %s", stream, e)

    return entry_id


def _enqueue_webhooks(stream: str, entry_id: str, event: Any) -> None:
    """Enqueue webhook deliveries for subscriptions matching this stream."""
    from config.settings import get_app_db_uri

    conn_string = get_app_db_uri()
    if not conn_string:
        return

    from core.event_subscription_repository import EventSubscriptionRepository

    repo = EventSubscriptionRepository(conn_string)
    subscriptions = repo.get_webhook_subscriptions_for_stream(stream)

    event_type = getattr(event, "event_type", "unknown")
    payload = event.model_dump() if hasattr(event, "model_dump") else {}

    subject = getattr(event, "subject", None)
    subject_dict = subject.model_dump() if hasattr(subject, "model_dump") else {}

    owner_allowed = _owner_access_checker(stream)

    for sub in subscriptions:
        if not owner_allowed(sub.get("user_id")):
            continue

        # Filter by event_types if specified
        sub_event_types = sub.get("event_types")
        if sub_event_types and event_type not in sub_event_types:
            continue

        # Subject-level glob filters (AND semantics; empty matches all)
        from core.event_filters import matches_subject_filters
        if not matches_subject_filters(sub.get("filters"), subject_dict):
            continue

        try:
            repo.create_webhook_delivery(
                subscription_id=sub["id"],
                event_id=entry_id,
                event_type=event_type,
                payload=payload,
            )
        except Exception as e:
            logger.warning(
                "Failed to enqueue webhook delivery for sub %s: %s",
                sub["id"], e,
            )


def _owner_access_checker(stream: str):
    """Return ``fn(user_id) -> bool``: may the owner still read ``stream``?

    Only streams in ``REAUTHORIZE_AT_DISPATCH`` are re-checked (against the
    owner's current permissions, once per owner per event). Fails closed: a
    missing/inactive owner or a lookup error means no delivery. On the
    Workspace-scoped streams only a super admin's webhook is fed.
    """
    from core.event_stream_access import (
        REAUTHORIZE_AT_DISPATCH,
        STREAM_READ_ACCESS,
        filter_accessible_streams,
    )

    from core.event_scope import WORKSPACE_SCOPED_STREAMS

    if stream not in REAUTHORIZE_AT_DISPATCH:
        return lambda _user_id: True

    from config.settings import get_app_db_uri
    from core.auth_repository import AuthRepository

    auth_repo = AuthRepository(get_app_db_uri())
    verdicts: dict[str, bool] = {}

    def allowed(user_id: Any) -> bool:
        key = str(user_id)
        if key not in verdicts:
            verdicts[key] = _owner_may_read(auth_repo, user_id, stream)
        return verdicts[key]

    def _owner_may_read(repo: Any, uid: Any, name: str) -> bool:
        try:
            owner = repo.get_user(uid) if uid is not None else None
            if owner is None or not owner.is_active:
                return False
            if name in WORKSPACE_SCOPED_STREAMS and not owner.is_super_admin:
                # A webhook is sent without its owner present, so their
                # Workspace membership cannot be checked here (CAT-396).
                return False
            return bool(filter_accessible_streams([name], owner, STREAM_READ_ACCESS))
        except Exception:
            logger.exception("Webhook owner re-authorization failed for %s", uid)
            return False

    return allowed
