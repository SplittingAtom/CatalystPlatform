"""Neutron table-property projection for feature views (CAT-134).

On feature-view create/update/delete the registry writes/removes
``catalyst.feature-view.*`` properties through the normal Iceberg commit
path, so any standard client (PyIceberg, Feast IcebergSource, Trino) sees
the feature contract in loadTable. This is roadmap #8's first concrete
implementation.

Property keys (spec section "Neutron table-property projection"):

    catalyst.feature-view              = "customer_behavior"
    catalyst.feature-view.entity       = "customer"
    catalyst.feature-view.keys         = "customer_id"
    catalyst.feature-view.event-time   = "event_ts"
    catalyst.feature-view.ttl-seconds  = "7776000"      (absent when no TTL)
    catalyst.feature-view.features     = "a,b,c"
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

PROJECTION_ROOT = "catalyst.feature-view"
PROJECTION_KEYS = (
    PROJECTION_ROOT,
    f"{PROJECTION_ROOT}.entity",
    f"{PROJECTION_ROOT}.keys",
    f"{PROJECTION_ROOT}.event-time",
    f"{PROJECTION_ROOT}.ttl-seconds",
    f"{PROJECTION_ROOT}.features",
)


def build_projection_properties(
    view_name: str,
    entity_name: str,
    key_columns: list[str],
    event_time_column: str,
    ttl_seconds: Optional[int],
    feature_column_names: list[str],
) -> dict[str, str]:
    props = {
        PROJECTION_ROOT: view_name,
        f"{PROJECTION_ROOT}.entity": entity_name,
        f"{PROJECTION_ROOT}.keys": ",".join(key_columns),
        f"{PROJECTION_ROOT}.event-time": event_time_column,
        f"{PROJECTION_ROOT}.features": ",".join(feature_column_names),
    }
    if ttl_seconds:
        props[f"{PROJECTION_ROOT}.ttl-seconds"] = str(ttl_seconds)
    return props


def project_feature_view(catalog: Any, table_identifier: str, props: dict[str, str]) -> None:
    """Commit the projection properties onto the table.

    Removes any stale ``catalyst.feature-view.*`` keys not in the desired
    set (e.g. a TTL that was cleared), sets the rest, and invalidates both
    table caches so the next loadTable reflects the commit. Concurrent-writer
    conflicts ride PyIceberg's optimistic commit machinery and surface to the
    caller as CommitFailedException.
    """
    table = catalog.get_table(table_identifier, use_cache=False)
    existing = dict(table.properties)
    stale = [k for k in PROJECTION_KEYS if k in existing and k not in props]
    changed = {k: v for k, v in props.items() if existing.get(k) != v}
    if not stale and not changed:
        return
    with table.transaction() as tx:
        if changed:
            tx.set_properties(**changed)
        if stale:
            tx.remove_properties(*stale)
    catalog.invalidate_table_cache(table_identifier)
    logger.info(
        "Projected feature-view properties onto %s (%d set, %d removed)",
        table_identifier, len(changed), len(stale),
    )


def clear_feature_view_projection(catalog: Any, table_identifier: str) -> None:
    """Remove exactly the ``catalyst.feature-view.*`` keys and nothing else.

    Missing table (dropped since registration) is treated as already clean.
    """
    from pyiceberg.exceptions import NoSuchTableError

    try:
        table = catalog.get_table(table_identifier, use_cache=False)
    except NoSuchTableError:
        logger.info("Projection clear skipped — %s no longer exists", table_identifier)
        return
    present = [k for k in PROJECTION_KEYS if k in table.properties]
    if not present:
        return
    with table.transaction() as tx:
        tx.remove_properties(*present)
    catalog.invalidate_table_cache(table_identifier)
    logger.info("Cleared feature-view properties from %s", table_identifier)
