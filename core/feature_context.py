"""Entity-context read: latest in-TTL feature values per key (CAT-144).

The agent-context query behind MCP ``get_entity_features`` (spec user
story 5): for one entity key tuple, return the latest known value of every
feature across the entity's views, with timestamps and TTL honesty —
values staler than a view's TTL are nulled (the same "feature missing"
semantics as the PIT join mask), never silently served.

Implementation: one predicate-pushed Iceberg scan per view (keys equality
pushed into PyIceberg's scan planning), latest row picked via Arrow sort.
Becomes a low-latency Postgres read when the online phase (P4) lands.

Data policies (M2): with a ``policy_resolver`` (the caller's), each view's
table is evaluated in Shield first — a deny raises PermissionError, and masks
and row filters are applied to the scanned rows by the same
registration-time machinery as the query engine (``apply_policy``). A row
filter may reference columns that are not features, so a filtered view scans
every column.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from core.data_policies.enforcement import (
    PolicyApplicationError,
    PolicyResolver,
    TablePolicy,
    apply_policy,
    policy_for,
)

logger = logging.getLogger(__name__)


class EntityContextError(Exception):
    """Bad request — unknown entity or missing/extra key values."""


def _literal(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    escaped = str(value).replace("'", "''")
    return f"'{escaped}'"


def _row_filter(key_columns: list[str], keys: dict[str, Any]) -> str:
    return " AND ".join(f"{column} == {_literal(keys[column])}" for column in key_columns)


def get_entity_context(
    catalog: Any,
    repo: Any,
    entity_name: str,
    keys: dict[str, Any],
    policy_resolver: Optional[PolicyResolver] = None,
) -> dict[str, Any]:
    """Latest feature values for one entity key tuple across all its views.

    ``policy_resolver`` applies the caller's Shield policies (deny raises
    PermissionError; masks/row filters shape the values)."""
    entity = repo.get_entity(entity_name)
    if entity is None:
        raise EntityContextError(f"entity '{entity_name}' not found")
    key_columns = entity["key_columns"]
    missing = [column for column in key_columns if column not in keys]
    if missing:
        raise EntityContextError(
            f"missing value(s) for entity key column(s): {', '.join(missing)}"
        )

    views = repo.list_views(entity=entity_name)
    results = [
        _view_context(catalog, view, key_columns, keys, policy_resolver) for view in views
    ]
    return {
        "entity": entity_name,
        "keys": {column: keys[column] for column in key_columns},
        "views": results,
        "as_of": datetime.now(timezone.utc).isoformat(),
    }


def _view_context(
    catalog: Any,
    view: dict[str, Any],
    key_columns: list[str],
    keys: dict[str, Any],
    policy_resolver: Optional[PolicyResolver] = None,
) -> dict[str, Any]:
    view_name = view["name"]
    identifier = f"{view['table_namespace']}.{view['table_name']}"
    event_time_column = view["event_time_column"]
    feature_names = [c["name"] for c in view["feature_columns"]]
    base = {
        "view": view_name,
        "table": identifier,
        "event_time": None,
        "within_ttl": None,
        "values": {name: None for name in feature_names},
    }

    # Deny / Shield outage propagate (fail closed) before anything is read.
    policy = _policy(policy_resolver, identifier)
    selected = ("*",) if policy.row_filters else tuple(
        dict.fromkeys([event_time_column, *feature_names])
    )
    try:
        table = catalog.get_table(identifier, use_cache=True)
        scan = table.scan(row_filter=_row_filter(key_columns, keys), selected_fields=selected)
        arrow_result = scan.to_arrow()
    except Exception as e:
        logger.warning("Entity-context scan failed for %s: %s", identifier, e)
        return {**base, "error": f"scan failed: {e}"}
    try:
        arrow_result = apply_policy(identifier, arrow_result, policy)
    except PolicyApplicationError as e:  # fail closed: no values for this view
        return {**base, "error": str(e)}

    if arrow_result.num_rows == 0:
        return base

    import pyarrow.compute as pc

    sort_indexes = pc.sort_indices(
        arrow_result, sort_keys=[(event_time_column, "descending")]
    )
    latest = arrow_result.take(sort_indexes[:1]).to_pylist()[0]
    event_time = latest.get(event_time_column)

    within_ttl = _within_ttl(event_time, view["ttl_seconds"])

    # TTL mask: stale values are missing values, same as the PIT join
    values = {
        name: (latest.get(name) if within_ttl is not False else None)
        for name in feature_names
    }
    return {
        **base,
        "event_time": _isoformat(event_time),
        "within_ttl": within_ttl,
        "values": values,
    }


def _policy(policy_resolver: Optional[PolicyResolver], identifier: str) -> TablePolicy:
    if policy_resolver is None:
        return TablePolicy()
    return policy_for(policy_resolver(frozenset({identifier.lower()})), identifier)


def _within_ttl(event_time: Any, ttl_seconds: Optional[int]) -> Optional[bool]:
    """TTL state; None when there is no TTL or the time is not a datetime
    (e.g. a masked event-time column)."""
    if not ttl_seconds or not isinstance(event_time, datetime):
        return None
    event_dt = event_time if event_time.tzinfo else event_time.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - event_dt).total_seconds() <= ttl_seconds


def _isoformat(event_time: Any) -> Optional[str]:
    if event_time is None:
        return None
    return event_time.isoformat() if isinstance(event_time, datetime) else str(event_time)
