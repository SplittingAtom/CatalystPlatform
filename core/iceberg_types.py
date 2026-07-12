"""Iceberg type parsing for the native Catalyst API.

Replaces the primitive-only TYPE_MAP lookup on native create/add-column
paths with PyIceberg's own type parsing: every v1/v2 type — including
parameterized decimal(p, s)/fixed[n] and nested struct/list/map (spec JSON
object form) — parses to a real PyIceberg type.

v3-only primitives that PyIceberg 0.11.x models (unknown, timestamp_ns,
timestamptz_ns) are gated behind the iceberg_v3_writes feature flag;
types it doesn't model yet (variant, geometry, geography) fail with a
clear message rather than a stack trace.
"""

import logging
from typing import Any, Union

from pyiceberg.types import IcebergType, NestedField

logger = logging.getLogger(__name__)

# Legacy Catalyst aliases accepted by the old TYPE_MAP.
_TYPE_ALIASES = {
    "integer": "int",
    "bool": "boolean",
}

# v3-only primitives modeled by PyIceberg 0.11.x (creation gated).
V3_ONLY_TYPE_NAMES = frozenset({"unknown", "timestamp_ns", "timestamptz_ns"})

# v3 types the spec defines but PyIceberg 0.11.x does not model yet.
_UNMODELED_V3_TYPE_NAMES = frozenset({"variant", "geometry", "geography"})


def parse_iceberg_type(raw: Union[str, dict[str, Any]]) -> IcebergType:
    """Parse a type string or spec JSON object into a PyIceberg type.

    Args:
        raw: "long", "decimal(10, 2)", "fixed[16]", or a nested type object
             ({"type": "list", ...})

    Returns:
        The parsed PyIceberg type

    Raises:
        ValueError: Unknown type, unmodeled v3 type, or a v3-only type
                    while the iceberg_v3_writes flag is off
    """
    normalized: Union[str, dict[str, Any]] = raw
    if isinstance(raw, str):
        lowered = raw.strip().lower()
        if lowered in _UNMODELED_V3_TYPE_NAMES:
            raise ValueError(
                f"Type '{raw}' is an Iceberg v3 type not yet supported by "
                "PyIceberg 0.11.x"
            )
        normalized = _TYPE_ALIASES.get(lowered, lowered)

    try:
        # NestedField's pydantic validation is PyIceberg's canonical
        # string/JSON type parser — reuse it instead of a hand-rolled map.
        parsed = NestedField(
            field_id=1, name="_probe", field_type=normalized, required=False
        ).field_type
    except Exception:
        raise ValueError(f"Unknown data type: {raw}") from None

    if str(parsed) in V3_ONLY_TYPE_NAMES:
        from config.settings import is_feature_enabled

        if not is_feature_enabled("iceberg_v3_writes"):
            raise ValueError(
                f"Type '{raw}' requires Iceberg v3 and the "
                "iceberg_v3_writes feature flag, which is disabled"
            )

    return parsed
