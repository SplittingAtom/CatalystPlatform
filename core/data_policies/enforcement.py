"""Registration-time enforcement of Shield row filters and column masks (CAT-216).

The query connection never sees a policy-bound table's raw rows. The raw
Arrow relation is filtered and masked on a separate, locked-down *staging*
DuckDB connection, and only that result is registered on the connection that
runs the caller's SQL. Whatever the SQL does — aliases, expressions such as
``upper(ssn)``, ``SELECT *``, comma joins, subqueries, CTEs, catalog
introspection — it can only reach filtered, masked data.

This replaces the old SQL-text rewrite (row_filter.apply_row_filters) and the
result-column-name masking as the enforcement mechanism for DuckDB queries.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence, Union

import duckdb
import pyarrow as pa

from core.data_policies.models import MaskingDirective, RowFilterDirective
from core.duckdb_sandbox import SandboxedConnection, fetch_arrow_table, open_connection
from core.sql_guard import lock_down

logger = logging.getLogger(__name__)

ArrowSource = Union[pa.Table, pa.RecordBatchReader]

_DEFAULT_SALT = "catalyst-default-salt"
_IDENT_RE = re.compile(r'"((?:[^"]|"")+)"|([A-Za-z_][A-Za-z0-9_]*)')


class PolicyApplicationError(Exception):
    """A Shield policy could not be applied to a table (e.g. it references a
    column the table does not have). Distinct from the caller's own SQL errors.

    The message is fixed text plus the table and policy ids (L2): DuckDB's
    error is computed over RAW rows and can quote a value the caller's row
    filter hides, so it is logged server-side only.
    """

    error_code = "POLICY_ERROR"

    def __init__(self, message: str, policy_ids: tuple[str, ...] = ()):
        super().__init__(message)
        self.policy_ids = policy_ids


@dataclass(frozen=True)
class TablePolicy:
    """The row filters and column masks that apply to one table for one caller."""

    row_filters: tuple[str, ...] = ()
    masks: tuple[MaskingDirective, ...] = ()
    # Shield policy ids behind the filters/masks, for error reports (L2).
    policy_ids: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not self.row_filters and not self.masks


# Called with the lower-cased ``catalog.namespace.table`` identifiers a query
# will register. Returns policies keyed the same way. Raises PermissionError
# when access is denied.
PolicyResolver = Callable[[frozenset[str]], Mapping[str, TablePolicy]]


def policies_from_directives(
    masking: Sequence[MaskingDirective],
    row_filters: Sequence[RowFilterDirective],
) -> dict[str, TablePolicy]:
    """Group Shield directives into one TablePolicy per (lower-cased) table."""
    filters: dict[str, list[str]] = {}
    masks: dict[str, list[MaskingDirective]] = {}
    ids: dict[str, set[str]] = {}
    for rf in row_filters:
        filters.setdefault(rf.table.lower(), []).append(rf.expression)
        ids.setdefault(rf.table.lower(), set()).add(rf.matched_policy)
    for m in masking:
        masks.setdefault(m.table.lower(), []).append(m)
        ids.setdefault(m.table.lower(), set()).add(m.matched_policy)
    return {
        table: TablePolicy(
            tuple(filters.get(table, ())), tuple(masks.get(table, ())), tuple(sorted(ids[table])),
        )
        for table in set(filters) | set(masks)
    }


def filter_columns(policy: TablePolicy, column_names: Iterable[str]) -> set[str]:
    """Columns the row filters reference, so column pruning keeps them."""
    by_lower = {name.lower(): name for name in column_names}
    found: set[str] = set()
    for expression in policy.row_filters:
        for quoted, bare in _IDENT_RE.findall(_strip_literals(expression)):
            name = (quoted.replace('""', '"') if quoted else bare).lower()
            if name in by_lower:
                found.add(by_lower[name])
    return found


def _strip_literals(expression: str) -> str:
    return re.sub(r"'(?:[^']|'')*'", "''", expression)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _hash_salt(config: dict[str, Any]) -> str:
    """The hash-mask salt; refuses (POLICY_ERROR) when only the default exists (L9)."""
    from core.masking_salt_check import DefaultSaltRefused, resolve_hash_salt

    try:
        return resolve_hash_salt(config)
    except DefaultSaltRefused as exc:
        raise PolicyApplicationError(str(exc)) from exc


def _mask_sql(column: str, directive: MaskingDirective, params: list[Any]) -> str:
    """SQL expression mirroring core.data_policies.masking for one column."""
    col = _quote(column)
    text = f"CAST({col} AS VARCHAR)"
    config = directive.config or {}
    function = directive.function
    if function == "nullify":
        return f"CASE WHEN FALSE THEN {col} END"
    if function == "hash":
        length = max(1, min(int(config.get("hash_length", 16)), 64))
        params.append(_hash_salt(config))
        return f"CASE WHEN {col} IS NULL THEN NULL ELSE substr(sha256(? || {text}), 1, {length}) END"
    if function == "partial":
        show_last = max(0, min(int(config.get("show_last", 4)), 100))
        raw = str(config.get("mask_char", "*"))
        params.append(raw[0] if raw else "*")
        return (
            f"CASE WHEN {col} IS NULL THEN NULL "
            f"WHEN length({text}) <= {show_last} THEN {text} "
            f"ELSE repeat(?, length({text}) - {show_last}) || right({text}, {show_last}) END"
        )
    # redact, and any unknown function (fail closed)
    return f"CASE WHEN {col} IS NULL THEN NULL ELSE '***' END"


def build_policy_select(
    column_names: Sequence[str], policy: TablePolicy, source: str = "src"
) -> tuple[str, list[Any]]:
    """The staging SELECT (and its parameters) that applies ``policy``."""
    masks = {m.column.lower(): m for m in policy.masks}
    params: list[Any] = []
    projections = []
    for name in column_names:
        directive = masks.get(name.lower())
        if directive is None:
            projections.append(_quote(name))
        else:
            projections.append(f"{_mask_sql(name, directive, params)} AS {_quote(name)}")
    sql = f"SELECT {', '.join(projections) or '*'} FROM {source}"
    if policy.row_filters:
        sql += " WHERE " + " AND ".join(f"({expr})" for expr in policy.row_filters)
    return sql, params


def apply_policy(
    table_id: str, source: ArrowSource, policy: TablePolicy, *, streaming: bool = False,
) -> ArrowSource:
    """Return ``source`` with ``policy`` applied, computed off the query connection.

    The staging connection has the query sandbox's memory_limit, threads and a
    private spill directory (core.duckdb_sandbox, M4). A streamed source stays
    streamed: the returned RecordBatchReader owns the staging connection and
    closes it when exhausted or abandoned.
    Raises PolicyApplicationError if DuckDB cannot apply the policy.
    """
    if policy.is_empty:
        return source
    sql, params = build_policy_select(source.schema.names, policy)
    staging = open_connection()
    try:
        staging.register("src", source)
        lock_down(staging)
        if streaming:
            # 2.0 default batch (131,072 rows): peak stays ~one batch (CAT-289).
            reader = staging.sql(sql, params=params).to_arrow_reader()
            return _closing_reader(table_id, policy, reader, staging)
        table = fetch_arrow_table(staging, sql, params)
    except duckdb.Error as exc:
        staging.close()
        raise _policy_error(table_id, policy, exc) from exc
    except BaseException:
        staging.close()
        raise
    staging.close()
    return table


_MISSING_RELATION_MARKERS = ("Table with name", 'Catalog "', "Schema with name")


def _reads_other_table(exc: Exception) -> bool:
    """True when DuckDB failed to resolve a relation other than ``src``."""
    text = str(exc)
    return (
        isinstance(exc, (duckdb.CatalogException, duckdb.BinderException))
        and "does not exist" in text
        and any(marker in text for marker in _MISSING_RELATION_MARKERS)
    )


_OOM_MARKERS = ("Out of Memory Error",)
_INTERRUPT_MARKERS = ("INTERRUPT Error", "Interrupted!")


def _resource_error(table_id: str, exc: Exception) -> Optional[Exception]:
    """A resource failure (memory limit, interrupt/timeout) is not a broken
    policy: re-raise it as the matching DuckDB error so the query layer maps
    it to RESOURCE_LIMIT / TIMEOUT and applies its normal retry rule (L3).
    Streamed errors arrive as OSError, so the text is checked too."""
    text = str(exc)
    if isinstance(exc, duckdb.OutOfMemoryException) or any(m in text for m in _OOM_MARKERS):
        return duckdb.OutOfMemoryException(
            f"Out of Memory Error: applying the data policy on {table_id} exceeded the "
            "memory limit. Narrow the query or use engine=\"datafusion\"."
        )
    if isinstance(exc, duckdb.InterruptException) or any(m in text for m in _INTERRUPT_MARKERS):
        return duckdb.InterruptException("INTERRUPT Error: the query was interrupted")
    return None


def _policy_error(table_id: str, policy: TablePolicy, exc: Exception) -> Exception:
    """Log DuckDB's detail server-side; return the fixed client-facing error.

    A row filter that reads another table (``x IN (SELECT .. FROM c.n.other)``)
    cannot resolve on the staging connection, which holds only the filtered
    table. That fails closed (L7a) with its own message, so administrators
    know to rewrite the policy rather than look for a typo.
    """
    ids = ", ".join(policy.policy_ids) or "unknown"
    resource = _resource_error(table_id, exc)
    if resource is not None:
        logger.warning("Staging data policy %s on %s hit a resource limit: %s", ids, table_id, exc)
        return resource
    logger.error("Data policy %s could not be applied to %s: %s", ids, table_id, exc)
    if _reads_other_table(exc):
        message = (
            f"A row filter on {table_id} (policy {ids}) reads another table; row filters "
            "that read other tables are not supported. Ask an administrator to rewrite the policy."
        )
    else:
        message = (
            f"A data policy on {table_id} (policy {ids}) could not be applied. "
            "Ask an administrator to fix the policy."
        )
    return PolicyApplicationError(message, policy.policy_ids)


def _closing_reader(
    table_id: str, policy: TablePolicy, reader: pa.RecordBatchReader, staging: SandboxedConnection,
) -> pa.RecordBatchReader:
    """Wrap ``reader`` so ``staging`` is closed once the stream ends.

    Exhaustion or an error closes it in the generator's ``finally``; a reader
    that is dropped unread is closed by the connection's finalizer. Errors
    raised while streaming are redacted like eager ones (L2).
    """

    def batches():
        try:
            yield from reader
        except Exception as exc:  # DuckDB errors surface as OSError via the Arrow stream
            raise _policy_error(table_id, policy, exc) from exc
        finally:
            staging.close()

    return pa.RecordBatchReader.from_batches(reader.schema, batches())


def policy_for(policies: Optional[Mapping[str, TablePolicy]], table_id: str) -> TablePolicy:
    if not policies:
        return TablePolicy()
    return policies.get(table_id.lower(), TablePolicy())
