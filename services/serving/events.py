"""Serving -> Event Hub bridge (models-adapter precedent).

Emits the spec's event vocabulary to the ``events:serving`` Valkey stream:
serving.model.registered, serving.deployment.deployed|rolled_back|failed,
serving.key.created|revoked, serving.artifact.fetched_from_runtime.

The router subscribes to this stream to invalidate its config cache, so
key revocation and traffic flips propagate immediately (D10/D11).
Publishing is fail-soft: an event failure never fails the user request.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

STREAM = "events:serving"

EVENT_TYPES = {
    "serving.model.registered",
    "serving.model.deleted",
    "serving.version.registered",
    "serving.deployment.created",
    "serving.deployment.deployed",
    "serving.deployment.rolled_back",
    "serving.deployment.failed",
    "serving.deployment.deleted",
    "serving.deployment.auth_mode_changed",
    "serving.deployment.access_changed",
    "serving.deployment.settings_changed",
    "serving.deployment.status_changed",
    "serving.key.created",
    "serving.key.revoked",
    "serving.artifact.fetched_from_runtime",
}


def publish_serving_event(
    event_type: str, subject_id: str, data: dict, *,
    actor_id: str = "system", actor_name: str = "",
) -> None:
    if event_type not in EVENT_TYPES:
        logger.warning("unknown serving event type: %s", event_type)
        return
    try:
        from core.event_hub import get_event_hub
        from models.events import Actor, ActorType, EventEnvelope, EventMetadata, Subject

        hub = get_event_hub()
        if hub is None:
            return
        env = EventEnvelope(
            event_type=event_type,
            source="serving",
            actor=Actor(
                type=ActorType.SYSTEM if actor_id == "system" else ActorType.USER,
                id=str(actor_id), name=actor_name,
            ),
            subject=Subject(type="model_deployment", identifier=subject_id),
            data=data,
            metadata=EventMetadata(module="serving"),
        )
        hub.publish(STREAM, env)
    except Exception as e:
        logger.warning("serving event publish failed (%s): %s", event_type, e)
