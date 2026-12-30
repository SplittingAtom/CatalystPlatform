"""The event catalog: every event type the platform publishes (CAT-398).

One entry per type, with what it means, the schema of its ``data`` and a
sample. The API, the console and the MCP tool ``list_event_types`` all serve
this module; there is no second list.

* ``tests/unit/test_event_catalog.py`` reads the publish calls from the source
  and fails when a published type has no entry here, and when an entry is left
  over for a type nobody publishes any more.
* To add a type, add an ``EventType`` to the module of its area. To retire one,
  delete its entry; the agent types are on their own in ``agents.py``, so
  removing them is removing that file and its line in ``_AREAS`` (CAT-388).
* A schema is derived from the same fields as the sample, so the two cannot
  disagree.
* Samples are made up. Use the names in ``model.py`` (``demo.sales.orders``,
  ``example-workspace``, ``user@example.com``) and never copy a real event.
"""

from __future__ import annotations

from core.event_catalog import agents, foundry, lake
from core.event_catalog.model import EventType, Field, sample_envelope

_AREAS = (lake, foundry, agents)


def _index() -> dict[str, EventType]:
    out: dict[str, EventType] = {}
    for area in _AREAS:
        for entry in area.EVENTS:
            if entry.event_type in out:
                raise ValueError(f"event type {entry.event_type} is in the catalog twice")
            out[entry.event_type] = entry
    return out


EVENT_CATALOG: dict[str, EventType] = _index()

__all__ = ["EVENT_CATALOG", "EventType", "Field", "sample_envelope"]
