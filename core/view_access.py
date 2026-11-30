"""Which Catalyst views a query may splice in (L10).

The query engine expands ``catalog.namespace.view`` references into the
view's stored SQL. Only views the caller may see are eligible — the views
module's rules: the owner, ``public`` views, and ``group`` views shared with
one of the caller's groups. A view never shadows a real lake table: creation
rejects a lake-table identifier, and on load real tables win.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

from core.data_policies.principal import Viewer


class ViewNameConflict(ValueError):
    """The view identifier is already a lake table."""


@dataclass(frozen=True)
class ViewRecord:
    """A view's current SQL plus what decides who may use it."""

    sql: str
    owner_id: Optional[str] = None
    visibility: str = "public"
    group_ids: frozenset[str] = frozenset()


def can_view(viewer: Optional[Viewer], record: ViewRecord) -> bool:
    """Owner, public, or a group view shared with one of the viewer's groups."""
    if record.visibility == "public":
        return True
    if viewer is None or viewer.user_id is None:
        return False
    if record.owner_id is not None and str(record.owner_id) == viewer.user_id:
        return True
    return record.visibility == "group" and bool(record.group_ids & viewer.group_ids)


def visible_views(
    records: Mapping[str, ViewRecord],
    viewer: Optional[Viewer],
    lake_tables: set[str],
) -> dict[str, str]:
    """``{identifier: sql}`` of the views ``viewer`` may splice in.

    Identifiers that name a real lake table are dropped: the table wins.
    """
    return {
        identifier: record.sql
        for identifier, record in records.items()
        if identifier not in lake_tables and can_view(viewer, record)
    }


def ensure_not_lake_table(catalog: str, namespace: str, name: str) -> None:
    """Raise ViewNameConflict when ``catalog.namespace.name`` is a lake table.

    If the lake catalog cannot be reached the check passes; the query engine
    still lets real tables win over views at load time.
    """
    import logging

    from core.catalog import Catalog

    identifier = f"{catalog}.{namespace}.{name}"
    try:
        lake = Catalog()
    except Exception as e:  # noqa: BLE001 - load-time precedence still protects
        logging.getLogger(__name__).warning("Lake catalog unavailable for %s: %s", identifier, e)
        return
    if lake.table_exists(identifier):
        raise ViewNameConflict(
            f"'{identifier}' is already a table in the lake; choose another view name"
        )
