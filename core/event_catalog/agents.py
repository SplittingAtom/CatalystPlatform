"""Conventions of the agents:* streams: what agents and tools publish themselves.

The platform publishes nothing here any more; Foundry's own agents and Reactions
were removed by CAT-401. Agents run in Kaiju and use these streams from there.
"""

from __future__ import annotations

from core import event_types as et
from core.event_catalog.model import EventType, Field as F
from models.events import ActorType


def _message(event_type: str, stream: str, description: str, *fields: F) -> EventType:
    return EventType(event_type, stream, description, fields=fields,
                     source="mcp", module="agents", subject_type="topic", subject="reports.daily",
                     subject_description="The topic", actor=ActorType.USER, published_by="clients")


_FREE = F("text", "Free-form: the publisher decides the keys", "Example message", optional=True)

EVENTS: tuple[EventType, ...] = (
    _message(et.AGENT_MESSAGE_POSTED, "agents:messages", "A message to a topic, posted by an agent "
             "or a tool.", _FREE),
    _message(et.AGENT_TASK_CREATED, "agents:tasks", "A task was put on a topic for an agent to take.", _FREE),
    _message(et.AGENT_TASK_COMPLETED, "agents:tasks", "An agent finished a task.", _FREE),
    _message(et.AGENT_RESULT_POSTED, "agents:results", "An agent posted a result.", _FREE),
    _message(et.AGENT_STATUS_UPDATED, "agents:status", "An agent reported its status.", _FREE),
)
