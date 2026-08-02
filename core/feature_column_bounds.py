"""Column min/max from Iceberg manifest statistics — no data scan.

Reads the current snapshot's manifests and folds each data file's
lower/upper bounds for one column. Cost is proportional to manifest count
(small Avro files on S3), never to table size. Used by the Feature Store
for freshness (max event_time) and static-event-time detection (CAT-133/136).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from pyiceberg import conversions
from pyiceberg.manifest import DataFileContent
from pyiceberg.types import (
    DateType,
    PrimitiveType,
    TimestampType,
    TimestamptzType,
)

logger = logging.getLogger(__name__)


def is_timestamp_type(field_type: Any) -> bool:
    """True for the Iceberg types usable as an event-time column."""
    return isinstance(field_type, (TimestampType, TimestamptzType, DateType))


def _decode(field_type: PrimitiveType, raw: Optional[bytes]) -> Any:
    if raw is None:
        return None
    try:
        return conversions.from_bytes(field_type, raw)
    except Exception as e:  # malformed stats must not break registration
        logger.warning("Could not decode column bound: %s", e)
        return None


def to_datetime(field_type: Any, value: Any) -> Optional[datetime]:
    """Convert a decoded bound to a timezone-aware datetime."""
    if value is None:
        return None
    if isinstance(field_type, (TimestampType, TimestamptzType)):
        # micros since epoch
        return datetime.fromtimestamp(value / 1_000_000, tz=timezone.utc)
    if isinstance(field_type, DateType):
        # days since epoch
        return datetime.fromtimestamp(value * 86_400, tz=timezone.utc)
    return None


def column_bounds(table: Any, column_name: str) -> tuple[Any, Any]:
    """Return (min, max) of a column from manifest file statistics.

    Returns (None, None) when the table is empty or no file carries bounds
    for the column. Raises ValueError when the column does not exist.
    """
    schema = table.schema()
    field = schema.find_field(column_name)  # raises ValueError if absent
    field_id = field.field_id
    field_type = field.field_type
    if not isinstance(field_type, PrimitiveType):
        raise ValueError(f"column '{column_name}' is not a primitive type")

    snapshot = table.current_snapshot()
    if snapshot is None:
        return (None, None)

    lo: Any = None
    hi: Any = None
    for manifest in snapshot.manifests(table.io):
        for entry in manifest.fetch_manifest_entry(table.io, discard_deleted=True):
            data_file = entry.data_file
            if data_file.content != DataFileContent.DATA:
                continue
            file_lo = _decode(field_type, (data_file.lower_bounds or {}).get(field_id))
            file_hi = _decode(field_type, (data_file.upper_bounds or {}).get(field_id))
            if file_lo is not None and (lo is None or file_lo < lo):
                lo = file_lo
            if file_hi is not None and (hi is None or file_hi > hi):
                hi = file_hi
    return (lo, hi)
