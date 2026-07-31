"""Feature-view registration validation (CAT-133, spec D2/D3).

Hard errors are reserved for correctness breakers: table missing, entity
key / event-time / feature columns missing, non-timestamp event time.
Everything else is a loud, structured warning — static-looking event time
(likely a dimension table), TTL on a static table, features overlapping
the join keys — returned to the caller, never a block.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from pyiceberg.exceptions import NoSuchTableError

from core.feature_column_bounds import column_bounds, is_timestamp_type
from models.features import FeatureColumn, ValidationWarning

logger = logging.getLogger(__name__)


class FeatureValidationError(Exception):
    """Raised when registration hits one or more correctness breakers."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


def validate_feature_view(
    catalog: Any,
    table_identifier: str,
    key_columns: list[str],
    event_time_column: str,
    feature_columns: list[FeatureColumn],
    ttl_seconds: Optional[int],
) -> list[ValidationWarning]:
    """Validate a feature-view registration against the live table schema.

    Returns the warning list on success; raises FeatureValidationError with
    every correctness breaker found (not just the first).
    """
    errors: list[str] = []
    warnings: list[ValidationWarning] = []

    try:
        table = catalog.get_table(table_identifier)
    except NoSuchTableError:
        raise FeatureValidationError(
            [f"table '{table_identifier}' does not exist in the catalog"]
        )
    except Exception as e:
        raise FeatureValidationError(
            [f"table '{table_identifier}' could not be loaded: {e}"]
        )

    schema = table.schema()
    fields_by_name = {f.name: f for f in schema.fields}

    for key in key_columns:
        if key not in fields_by_name:
            errors.append(f"entity key column '{key}' does not exist on the table")

    event_field = fields_by_name.get(event_time_column)
    if event_field is None:
        errors.append(f"event_time_column '{event_time_column}' does not exist on the table")
    elif not is_timestamp_type(event_field.field_type):
        errors.append(
            f"event_time_column '{event_time_column}' has type "
            f"'{event_field.field_type}' — must be a timestamp or date column"
        )

    for col in feature_columns:
        if col.name not in fields_by_name:
            errors.append(f"feature column '{col.name}' does not exist on the table")

    if errors:
        raise FeatureValidationError(errors)

    key_set = set(key_columns)
    overlap = [c.name for c in feature_columns if c.name in key_set or c.name == event_time_column]
    if overlap:
        warnings.append(
            ValidationWarning(
                code="feature_overlaps_key",
                message=(
                    "Feature columns overlap the entity keys or event-time column: "
                    + ", ".join(overlap)
                ),
                details={"columns": overlap},
            )
        )

    warnings.extend(
        _check_static_event_time(table, event_time_column, ttl_seconds)
    )
    return warnings


def _check_static_event_time(
    table: Any, event_time_column: str, ttl_seconds: Optional[int]
) -> list[ValidationWarning]:
    """Warn when event_time looks static (single distinct value) — likely a
    dimension table; steer to a valid_from-style column (D3). Detection uses
    manifest bounds only; a stats hiccup silently skips the check."""
    try:
        lo, hi = column_bounds(table, event_time_column)
    except Exception as e:
        logger.warning(
            "Static event-time check skipped for %s.%s: %s",
            table.name(), event_time_column, e,
        )
        return []

    if lo is None or lo != hi:
        return []

    warnings = [
        ValidationWarning(
            code="static_event_time",
            message=(
                f"event_time_column '{event_time_column}' has a single distinct "
                "value across the whole table — this looks like a dimension "
                "table. Consider a 'valid_from'-style column instead. "
                "No TTL default is applied for this view."
            ),
            details={"value": str(lo)},
        )
    ]
    if ttl_seconds:
        warnings.append(
            ValidationWarning(
                code="ttl_on_static_table",
                message=(
                    "A TTL is set but the event time is static — once the TTL "
                    "window passes, every joined value will be NULL."
                ),
                details={"ttl_seconds": ttl_seconds},
            )
        )
    return warnings
