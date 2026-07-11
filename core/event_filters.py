"""Subject-level filters for Event Hub subscriptions.

A subscription's ``filters`` JSONB holds fnmatch-style globs evaluated
against the event's subject::

    {"subject_catalog": "baseball", "subject_namespace": "mlb*"}

Every present key must match (AND semantics); an empty dict matches
everything. Filters are applied in both delivery paths — webhook
enqueueing and consumer-group reads — and the same keys are accepted as
query params on the REST poll endpoint.
"""

from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Any, Optional

# The allowed filter keys, mapped to the corresponding Subject attribute.
SUBJECT_FILTER_KEYS: dict[str, str] = {
    "subject_type": "type",
    "subject_identifier": "identifier",
    "subject_catalog": "catalog",
    "subject_namespace": "namespace",
}


def validate_subject_filters(filters: dict[str, Any]) -> dict[str, str]:
    """Validate a subscription's filters dict, returning it normalized.

    Raises:
        ValueError: On unknown keys or non-string values.
    """
    unknown = set(filters) - set(SUBJECT_FILTER_KEYS)
    if unknown:
        raise ValueError(
            f"Unknown filter keys: {', '.join(sorted(unknown))}. "
            f"Allowed: {', '.join(sorted(SUBJECT_FILTER_KEYS))}"
        )
    for key, value in filters.items():
        if not isinstance(value, str) or not value:
            raise ValueError(f"Filter {key} must be a non-empty glob string")
    return dict(filters)


def matches_subject_filters(
    filters: Optional[dict[str, Any]],
    subject: dict[str, Any],
) -> bool:
    """Whether a subject dict passes a subscription's filters.

    ``subject`` uses the envelope's field names (type, identifier,
    catalog, namespace). Unknown or malformed filter entries are ignored
    rather than failing delivery.
    """
    if not filters:
        return True

    if isinstance(filters, str):
        # JSONB columns can surface as raw JSON strings depending on the
        # cursor; parse defensively.
        import json
        try:
            filters = json.loads(filters)
        except ValueError:
            return True
        if not isinstance(filters, dict) or not filters:
            return True

    for key, pattern in filters.items():
        attr = SUBJECT_FILTER_KEYS.get(key)
        if attr is None or not isinstance(pattern, str):
            continue
        value = str(subject.get(attr, "") or "")
        if not fnmatchcase(value, pattern):
            return False
    return True
