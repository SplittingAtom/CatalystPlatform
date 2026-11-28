"""Automatic snapshot pinning for training-dataset builds (CAT-139, D1).

Before a build runs, every source table (feature-view tables and the spine
table alike) is resolved to its current Iceberg snapshot ID; the scans that
feed the PIT join execute against those pinned snapshots. Regenerate
re-runs the identical generated SQL against the identical pins —
byte-identical output regardless of subsequent writes.

A pin of ``None`` records "the table had no snapshot at build time" (empty
table); regeneration honors it by registering an empty relation, never the
table's current state. A pin whose snapshot has since been expired by table
maintenance raises :class:`PinExpiredError` — a clear failure, never a
silently wrong result (ac-3).
"""

from __future__ import annotations

import logging
from typing import Any, Mapping, Optional, Sequence

from core.data_policies.enforcement import TablePolicy, filter_columns, policy_for
from core.query_registration import register_lake_table

logger = logging.getLogger(__name__)


class PinExpiredError(Exception):
    """One or more pinned snapshots no longer exist on their tables."""

    def __init__(self, expired: dict[str, int]):
        self.expired = expired
        detail = ", ".join(f"{t} @ {s}" for t, s in sorted(expired.items()))
        super().__init__(
            f"pinned snapshot(s) no longer exist (expired by table "
            f"maintenance): {detail}. The dataset cannot be regenerated "
            "byte-identically; rebuild it to capture fresh pins."
        )


def resolve_pins(
    catalog: Any, table_identifiers: Sequence[str]
) -> dict[str, Optional[int]]:
    """Resolve each table to its current snapshot ID (None when empty).

    Reads uncached so pins reflect the true current state at build time.
    """
    pins: dict[str, Optional[int]] = {}
    for identifier in table_identifiers:
        if identifier in pins:
            continue
        table = catalog.get_table(identifier, use_cache=False)
        snapshot = table.current_snapshot()
        pins[identifier] = snapshot.snapshot_id if snapshot else None
    return pins


def _split_identifier(identifier: str) -> tuple[str, str, str]:
    parts = identifier.split(".")
    if len(parts) != 3:
        raise ValueError(
            f"table identifier '{identifier}' must be catalog.namespace.table"
        )
    return parts[0], parts[1], parts[2]


def register_pinned_tables(
    con: Any,
    catalog: Any,
    pins: dict[str, Optional[int]],
    selected_columns: Optional[dict[str, Sequence[str]]] = None,
    policies: Optional[Mapping[str, TablePolicy]] = None,
) -> None:
    """Register every pinned table into DuckDB at its pinned snapshot.

    ``policies`` (Shield row filters/masks per table, H3) are applied before
    the relation reaches ``con`` — via core.query_registration, the same
    random-name, policy-applied registration /query/sql uses (CAT-216), so
    caller-written spine SQL never sees raw rows. Pruned scans keep the
    columns the row filters reference.

    Mirrors the query engine's registration layout (ATTACH per catalog,
    schema per namespace, zero-copy VIEW over the registered Arrow relation)
    so generated PIT SQL resolves ``catalog.namespace.table`` identifiers
    unchanged. ``selected_columns`` prunes each scan to the columns the
    build actually reads.

    Raises PinExpiredError before registering anything when any pinned
    snapshot is missing from its table's snapshot log.
    """
    tables: dict[str, Any] = {
        identifier: catalog.get_table(identifier, use_cache=False)
        for identifier in pins
    }

    expired = {
        identifier: pin
        for identifier, pin in pins.items()
        if pin is not None
        and all(s.snapshot_id != pin for s in tables[identifier].snapshots())
    }
    if expired:
        raise PinExpiredError(expired)

    created_databases: set[str] = set()
    created_schemas: set[str] = set()
    for identifier, pin in pins.items():
        db_name, schema_name, table_name = _split_identifier(identifier)
        if db_name not in created_databases:
            con.execute(f'ATTACH \':memory:\' AS "{db_name}"')
            created_databases.add(db_name)
        schema_key = f"{db_name}.{schema_name}"
        if schema_key not in created_schemas:
            con.execute(f'CREATE SCHEMA IF NOT EXISTS "{db_name}"."{schema_name}"')
            created_schemas.add(schema_key)

        policy = policy_for(policies, identifier)
        arrow_table = _pinned_arrow(
            tables[identifier], pin, (selected_columns or {}).get(identifier), policy,
        )
        register_lake_table(
            con, db_name, schema_name, table_name, arrow_table, policy=policy,
        )
        logger.info(
            "Registered %s @ snapshot %s (%s rows, policy=%s)",
            identifier, pin, arrow_table.num_rows, not policy.is_empty,
        )


def _pinned_arrow(
    table: Any, pin: Optional[int], selected: Optional[Sequence[str]], policy: TablePolicy,
) -> Any:
    """The table's rows at ``pin`` (empty when pinned empty), pruned to
    ``selected`` plus any columns ``policy``'s row filters need."""
    from pyiceberg.io.pyarrow import schema_to_pyarrow

    columns: tuple[str, ...] = tuple(selected or ("*",))
    if columns != ("*",) and policy.row_filters:
        names = schema_to_pyarrow(table.schema()).names
        extra = filter_columns(policy, names) - set(columns)
        columns = columns + tuple(n for n in names if n in extra)
    if pin is None:
        # empty at build time — regeneration must stay empty
        arrow_schema = schema_to_pyarrow(table.schema())
        if columns != ("*",):
            arrow_schema = pa_schema_subset(arrow_schema, columns)
        return arrow_schema.empty_table()
    return table.scan(snapshot_id=pin, selected_fields=columns).to_arrow()


def pa_schema_subset(arrow_schema: Any, columns: Sequence[str]) -> Any:
    """Project an Arrow schema onto the selected column subset, in order."""
    import pyarrow as pa

    return pa.schema([arrow_schema.field(name) for name in columns])
