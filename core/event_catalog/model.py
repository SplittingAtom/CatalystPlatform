"""What a catalog entry is, and the sample event made from it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from core.event_scope import VISIBILITY_WORKSPACE, WORKSPACE_SCOPED_STREAMS
from models.events import Actor, ActorType, EventEnvelope, EventMetadata, Subject

# Names every sample uses. None of them exists on a real installation.
TABLE = "demo.sales.orders"
WORKSPACE = "example-workspace"
PROJECT = "example-project"
PROJECT_REF = f"{WORKSPACE}/{PROJECT}"
MODEL = "demand-forecast"
EMAIL = "user@example.com"
TIMESTAMP = "2026-01-15T10:30:00+00:00"


def sample_id(n: int) -> str:
    """A made-up UUID; the same ``n`` is the same thing across samples."""
    return f"00000000-0000-4000-8000-{n:012d}"


PERSON_ID = sample_id(1)

_JSON_TYPES = {str: "string", bool: "boolean", int: "integer", float: "number",
               list: "array", dict: "object"}


@dataclass(frozen=True)
class Field:
    """One key of an event's ``data``. The JSON type is the sample's type."""

    name: str
    description: str
    sample: Any
    optional: bool = False
    nullable: bool = False

    def schema(self) -> dict[str, Any]:
        kind = _JSON_TYPES[type(self.sample)]
        out: dict[str, Any] = {"type": [kind, "null"] if self.nullable else kind,
                               "description": self.description}
        if kind == "array" and self.sample:
            out["items"] = {"type": _JSON_TYPES[type(self.sample[0])]}
        return out


@dataclass(frozen=True)
class EventType:
    event_type: str
    stream: str
    description: str
    source: str
    module: str
    subject_type: str
    subject: str                      # the sample's subject.identifier
    subject_description: str
    fields: tuple[Field, ...] = ()
    subject_catalog: str = ""
    subject_namespace: str = ""
    actor: ActorType = ActorType.SYSTEM
    deprecated: bool = False
    replaced_by: Optional[str] = None
    # On events:serving and events:compute: whether the publisher states the
    # Workspace. Without it an event reaches super-admins only.
    scoped: bool = True
    # "clients": a convention for types that agents and tools publish
    # themselves through the API, not something the platform emits.
    published_by: str = "platform"

    @property
    def audience(self) -> str:
        """Who receives it, of the people who may read the stream."""
        if self.stream not in WORKSPACE_SCOPED_STREAMS:
            return "stream_readers"
        return "workspace_members" if self.scoped else "super_admins"

    def summary(self) -> dict[str, Any]:
        return {
            "event_type": self.event_type,
            "stream": self.stream,
            "description": self.description,
            "audience": self.audience,
            "deprecated": self.deprecated,
            "replaced_by": self.replaced_by,
        }

    def data_schema(self) -> dict[str, Any]:
        return {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "properties": {f.name: f.schema() for f in self.fields},
            "required": [f.name for f in self.fields if not f.optional],
            # Publishers may add keys; a subscriber must ignore what it does not know.
            "additionalProperties": True,
        }

    def detail(self) -> dict[str, Any]:
        return {
            **self.summary(),
            "source": self.source,
            "published_by": self.published_by,
            "subject": {"type": self.subject_type, "description": self.subject_description},
            "data_schema": self.data_schema(),
            "sample": sample_envelope(self).model_dump(mode="json"),
        }


def sample_envelope(entry: EventType, **overrides: Any) -> EventEnvelope:
    """The sample event of ``entry`` in the envelope a subscriber receives.
    Its fixed ids and time mark it as documentation; a test event overrides
    them (``core/event_test_delivery.py``)."""
    scope = {}
    if entry.audience == "workspace_members":
        scope = {"workspace": WORKSPACE, "visibility": VISIBILITY_WORKSPACE, "owner_id": PERSON_ID}
    person = entry.actor == ActorType.USER
    values: dict[str, Any] = {
        "event_type": entry.event_type,
        "source": entry.source,
        "timestamp": TIMESTAMP,
        "correlation_id": sample_id(99),
        "actor": Actor(type=entry.actor, id=PERSON_ID if person else "system",
                       name=EMAIL if person else "system"),
        "subject": Subject(type=entry.subject_type, identifier=entry.subject,
                           catalog=entry.subject_catalog, namespace=entry.subject_namespace),
        "data": {f.name: f.sample for f in entry.fields},
        "metadata": EventMetadata(module=entry.module, deprecated=entry.deprecated, **scope),
    }
    return EventEnvelope(**{**values, **overrides})
