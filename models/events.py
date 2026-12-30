"""Pydantic models for the Event Hub event envelope."""

import json
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class ActorType(str, Enum):
    """Types of actors that can produce events."""

    USER = "user"
    SERVICE_ACCOUNT = "service_account"
    AGENT = "agent"
    SYSTEM = "system"


class Actor(BaseModel):
    """Who or what caused the event."""

    type: ActorType
    id: str
    name: str = ""


class Subject(BaseModel):
    """What the event is about."""

    type: str
    identifier: str
    catalog: str = ""
    namespace: str = ""


class EventMetadata(BaseModel):
    """Event metadata for access control and retention."""

    module: str = "catalog"
    access_level_required: str = "reader"
    ttl_hours: int = 168
    # True on deprecated dual-emit duplicates (e.g. legacy workspace.* events
    # shadowing canonical compute.runtime.*). Consumers should ignore these.
    deprecated: bool = False
    # Workspace scope (CAT-396). Set by the publisher on the Workspace-scoped
    # streams (events:serving, events:compute); the Event Hub delivers such an
    # event only to members of ``workspace``, and when ``visibility`` is
    # "private" only to ``owner_id``. An event on those streams without a
    # workspace and a known visibility reaches super-admins only.
    workspace: str = ""
    visibility: str = ""
    owner_id: str = ""
    # True on a sample event somebody sent to their own subscription to try it
    # (CAT-398). Such an event is never on a stream, so nobody else gets it.
    test: bool = False


class EventEnvelope(BaseModel):
    """Full event envelope published to Valkey Streams.

    Every event follows this structure regardless of stream.
    """

    event_type: str
    source: str = "catalog-service"
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    correlation_id: str = Field(
        default_factory=lambda: str(uuid.uuid4())
    )
    actor: Actor = Field(
        default_factory=lambda: Actor(type=ActorType.SYSTEM, id="system", name="system")
    )
    subject: Subject
    data: dict[str, Any] = Field(default_factory=dict)
    metadata: EventMetadata = Field(default_factory=EventMetadata)

    def to_stream_dict(self) -> dict[str, str]:
        """Serialize to a flat dict[str, str] for XADD.

        Valkey Streams require all field values to be strings.
        Complex objects are JSON-encoded.
        """
        return {
            "event_type": self.event_type,
            "source": self.source,
            "timestamp": self.timestamp,
            "correlation_id": self.correlation_id,
            "actor": self.actor.model_dump_json(),
            "subject": self.subject.model_dump_json(),
            "data": json.dumps(self.data),
            "metadata": self.metadata.model_dump_json(),
        }

    @classmethod
    def from_stream_dict(cls, entry: dict[str, str]) -> "EventEnvelope":
        """Deserialize from a Valkey Stream entry."""
        return cls(
            event_type=entry["event_type"],
            source=entry.get("source", "unknown"),
            timestamp=entry.get("timestamp", ""),
            correlation_id=entry.get("correlation_id", ""),
            actor=Actor.model_validate_json(entry.get("actor", "{}")),
            subject=Subject.model_validate_json(entry.get("subject", "{}")),
            data=json.loads(entry.get("data", "{}")),
            metadata=EventMetadata.model_validate_json(entry.get("metadata", "{}")),
        )
