"""Durable Iceberg event log: schema and table management.

The lake is the event log — every event mirrored onto the ``events:all``
firehose is drained into an append-only Iceberg table (default
``catalyst.system.events``, bronze tier) partitioned by ``day(ts)`` +
``identity(stream)``. Agents query it with plain SQL:

    SELECT * FROM catalyst.system.events
    WHERE stream = 'events:catalog' AND ts > now() - INTERVAL 1 DAY

Writes are append-only; the only duplicate window (a drain crash between
the Iceberg commit and the XACK) is closed by a restart check, and reads
can always deduplicate defensively::

    QUALIFY ROW_NUMBER() OVER (PARTITION BY entry_id ORDER BY ingested_at) = 1
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

import pyarrow as pa

logger = logging.getLogger(__name__)

# Event data payloads are capped at 64KB, matching the publish-side limit
# in models/event_subscriptions.py::PublishRequest.
MAX_DATA_BYTES = 65_536

# Flattened from models/events.py::EventEnvelope. Timestamps are stored
# as UTC-naive microseconds (Iceberg TimestampType).
EVENT_LOG_ARROW_SCHEMA = pa.schema([
    pa.field("entry_id", pa.string(), nullable=False),  # Valkey stream ID — dedupe key
    pa.field("stream", pa.string(), nullable=False),    # origin stream
    pa.field("event_type", pa.string(), nullable=False),
    pa.field("source", pa.string()),
    pa.field("ts", pa.timestamp("us")),
    pa.field("correlation_id", pa.string()),
    pa.field("actor_type", pa.string()),
    pa.field("actor_id", pa.string()),
    pa.field("actor_name", pa.string()),
    pa.field("subject_type", pa.string()),
    pa.field("subject_identifier", pa.string()),
    pa.field("subject_catalog", pa.string()),
    pa.field("subject_namespace", pa.string()),
    pa.field("data", pa.string()),  # JSON string, <= 64KB
    pa.field("module", pa.string()),
    pa.field("ingested_at", pa.timestamp("us")),
])


def ensure_event_log_table(catalog: Any) -> str:
    """Create the event-log namespace and table if they don't exist.

    Idempotent: ``create_table_from_arrow`` creates the namespace,
    catches already-exists, and returns early when the table is present.

    Returns:
        The full table identifier (e.g. ``catalyst.system.events``).
    """
    from config.settings import get_settings
    from models.catalog import PartitionField, PartitionTransform
    from models.storage import StorageTier

    config = get_settings().event_log
    return catalog.create_table_from_arrow(
        namespace=config.namespace,
        table_name=config.table_name,
        arrow_schema=EVENT_LOG_ARROW_SCHEMA,
        tier=StorageTier(config.tier),
        partition_by=[
            PartitionField("ts", transform=PartitionTransform.DAY),
            PartitionField("stream"),
        ],
    )


def _parse_ts(value: str) -> Optional[datetime]:
    """Parse an ISO-8601 envelope timestamp to UTC-naive datetime."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _load_json_field(raw: str) -> dict[str, Any]:
    try:
        value = json.loads(raw) if raw else {}
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def stream_entry_to_row(
    entry_id: str,
    fields: dict[str, str],
    ingested_at: Optional[datetime] = None,
) -> dict[str, Any]:
    """Flatten a Valkey stream entry into an event-log row.

    ``fields`` is the flat stream dict produced by
    ``EventEnvelope.to_stream_dict()`` plus the ``stream`` origin marker
    added by the firehose mirror (backfill callers add it explicitly).
    Malformed sub-fields degrade to empty values — a bad event must never
    stall the drain.
    """
    if ingested_at is None:
        ingested_at = datetime.now(timezone.utc).replace(tzinfo=None)

    actor = _load_json_field(fields.get("actor", ""))
    subject = _load_json_field(fields.get("subject", ""))
    metadata = _load_json_field(fields.get("metadata", ""))

    data_raw = fields.get("data", "{}") or "{}"
    if len(data_raw.encode("utf-8", errors="replace")) > MAX_DATA_BYTES:
        data_raw = json.dumps({"truncated": True, "original_bytes": len(data_raw)})

    return {
        "entry_id": entry_id,
        "stream": fields.get("stream", ""),
        "event_type": fields.get("event_type", "unknown"),
        "source": fields.get("source", ""),
        "ts": _parse_ts(fields.get("timestamp", "")),
        "correlation_id": fields.get("correlation_id", ""),
        "actor_type": str(actor.get("type", "")),
        "actor_id": str(actor.get("id", "")),
        "actor_name": str(actor.get("name", "")),
        "subject_type": str(subject.get("type", "")),
        "subject_identifier": str(subject.get("identifier", "")),
        "subject_catalog": str(subject.get("catalog", "")),
        "subject_namespace": str(subject.get("namespace", "")),
        "data": data_raw,
        "module": str(metadata.get("module", "")),
        "ingested_at": ingested_at,
    }


def rows_to_arrow(rows: list[dict[str, Any]]) -> pa.Table:
    """Build an Arrow table matching the event-log schema."""
    return pa.Table.from_pylist(rows, schema=EVENT_LOG_ARROW_SCHEMA)
