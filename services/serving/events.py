"""Serving -> Event Hub bridge (models-adapter precedent).

Emits the spec's event vocabulary to the ``events:serving`` Valkey stream:
serving.model.registered, serving.deployment.deployed|rolled_back|failed|
unhealthy, serving.key.created|revoked, serving.artifact.fetched_from_runtime.

The router subscribes to this stream to invalidate its config cache, so
key revocation and traffic flips propagate immediately (D10/D11).
Publishing is fail-soft: an event failure never fails the user request.

Every event states which Workspace it belongs to and who may see it
(CAT-396): the Event Hub delivers it only to members of that Workspace, and
a private deployment's events only to its owner. A model has no access
setting of its own, so the events of a model, a version or an artifact are
visible to the Workspace. The events of a deployment or a key need the
deployment row (``deployment=``) or an explicit ``scope=``; without either
they reach super-admins only.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping, Optional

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
    "serving.deployment.unhealthy",
    "serving.key.created",
    "serving.key.revoked",
    "serving.artifact.fetched_from_runtime",
}


# Events about a model as such. Their visibility is the Workspace's.
_WORKSPACE_VISIBLE_PREFIXES = ("serving.model.", "serving.version.", "serving.artifact.")
_ERROR_CHARS = 500


def _scope(event_type: str, data: dict, deployment: Optional[Mapping[str, Any]],
           scope: Optional[dict]) -> dict:
    from core.event_scope import deployment_scope, event_scope

    if scope is not None:
        return scope
    workspace = data.get("workspace")
    if deployment is not None:
        return deployment_scope(workspace, deployment)
    if event_type.startswith(_WORKSPACE_VISIBLE_PREFIXES):
        return event_scope(workspace, None, private=False)
    return {}


def publish_serving_event(
    event_type: str, subject_id: str, data: dict, *,
    actor_id: str = "system", actor_name: str = "",
    deployment: Optional[Mapping[str, Any]] = None,
    scope: Optional[dict] = None,
) -> None:
    if event_type not in EVENT_TYPES:
        logger.warning("unknown serving event type: %s", event_type)
        return
    try:
        if isinstance(data.get("error"), str):
            data = {**data, "error": data["error"][:_ERROR_CHARS]}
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
            metadata=EventMetadata(
                module="serving", **_scope(event_type, data, deployment, scope)),
        )
        hub.publish(STREAM, env)
    except Exception as e:
        logger.warning("serving event publish failed (%s): %s", event_type, e)
