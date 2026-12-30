"""Data ingestion functions for loading data into Iceberg tables.

``write_dataframe()`` is the single choke point through which every ingest
path (HTTP upload, bulk, API pull, server file, scheduled job, Fusion
compaction, drop-zone, Flight, dlt) commits data to Iceberg tables. Cache
invalidation, Prometheus metrics, and ingestion event publication live here
once — mirroring the EventHub.publish() single-XADD pattern.
"""

import logging
import re
import time
import warnings
from dataclasses import dataclass, field as dataclass_field
from pathlib import Path
from typing import Any, Literal, Optional

import pyarrow as pa
import pyarrow.csv as pcsv
import pyarrow.json as pjson
import pyarrow.parquet as pq

from core.catalog import Catalog
from core.event_publishers import publish_ingestion_event, publish_schema_evolved
from core.ingestion_rejects import RejectCapExceeded
from core.metrics import INGESTION_ROWS, INGESTION_TOTAL

logger = logging.getLogger(__name__)

WriteMode = Literal["append", "overwrite", "upsert"]
# Deprecated name, kept for imports that predate the choke point.
OverwriteMode = WriteMode

_VALID_MODES = ("append", "overwrite", "upsert")


class UpsertKeyError(ValueError):
    """Upsert key resolution/validation failure — maps to HTTP 422.

    D1: no keys declared anywhere; D3: NULL values in key columns; or key
    columns absent from the incoming frame.
    """

    def __init__(
        self,
        message: str,
        columns: Optional[list[str]] = None,
        null_rows: Optional[int] = None,
    ):
        super().__init__(message)
        self.columns = columns or []
        self.null_rows = null_rows


class SchemaDriftError(ValueError):
    """Incoming data's schema does not fit the table — maps to HTTP 422.

    Carries the structured column diff (new/missing/retyped) so callers see
    exactly what drifted instead of a raw PyIceberg exception.
    """

    def __init__(
        self,
        message: str,
        new_columns: Optional[list[str]] = None,
        missing_columns: Optional[list[str]] = None,
        retyped_columns: Optional[list[str]] = None,
    ):
        super().__init__(message)
        self.new_columns = new_columns or []
        self.missing_columns = missing_columns or []
        self.retyped_columns = retyped_columns or []

    def to_detail(self) -> dict:
        """Structured payload for HTTP 422 responses."""
        return {
            "message": str(self),
            "new_columns": self.new_columns,
            "missing_columns": self.missing_columns,
            "retyped_columns": self.retyped_columns,
        }


@dataclass(frozen=True)
class WriteResult:
    """Outcome of a write_dataframe() commit."""

    rows: int
    mode: str
    warnings: list[str] = dataclass_field(default_factory=list)
    rows_updated: Optional[int] = None
    rows_inserted: Optional[int] = None
    rejected_rows: Optional[int] = None
    rejects_persist_failed: bool = False
    snapshot_id: Optional[int] = None


def normalize_column_name(name: str) -> str:
    """Normalize column name to lowercase snake_case."""
    # Insert underscore before uppercase letters (camelCase -> camel_case)
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    # Replace non-alphanumeric with underscore
    s = re.sub(r"[^a-zA-Z0-9]", "_", s)
    # Lowercase
    s = s.lower()
    # Remove consecutive underscores
    s = re.sub(r"_+", "_", s)
    # Remove leading/trailing underscores
    s = s.strip("_")
    # Ensure starts with letter
    if s and s[0].isdigit():
        s = "c_" + s
    return s or "column"


def arrow_to_iceberg_type(arrow_type_str: str) -> str:
    """Map Arrow type string to Iceberg type."""
    t = arrow_type_str.lower()
    # Check string types first (including large_string, utf8, etc.)
    if "string" in t or "utf8" in t:
        return "string"
    # Preserve decimal precision/scale — e.g. "decimal128(15, 2)" ->
    # "decimal(15, 2)". Iceberg models decimals natively and both engines read
    # them back as Decimal128, so predicate comparisons stay exact. Without this
    # branch decimals fell through to "string", silently corrupting the data
    # (CAT-115 root cause; mirrors core/catalog.py arrow_type_to_iceberg).
    if t.startswith("decimal"):
        m = re.search(r"\((\d+)\s*,\s*(\d+)\)", t)
        if m:
            return f"decimal({m.group(1)}, {m.group(2)})"
    if "int64" in t:
        return "long"
    if "int32" in t or "int16" in t or "int8" in t:
        return "int"
    if "float64" in t or "double" in t:
        return "double"
    if "float32" in t or "float" in t:
        return "float"
    if "bool" in t:
        return "boolean"
    if "timestamp" in t:
        return "timestamp"
    if "date" in t:
        return "date"
    if "binary" in t:
        return "binary"
    return "string"


def _is_missing_table_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "does not exist" in msg or "not found" in msg or "nosuchtable" in msg


def _load_or_create_table(
    catalog: Catalog,
    table_identifier: str,
    schema: pa.Schema,
    create_if_missing: bool,
) -> Any:
    try:
        # Writer: load UNCACHED (never commit against a cached/stale snapshot).
        return catalog.get_table(table_identifier)
    except Exception as exc:
        if not (create_if_missing and _is_missing_table_error(exc)):
            raise
        parts = table_identifier.split(".")
        if len(parts) != 3:
            raise ValueError(
                f"Cannot auto-create table: invalid identifier {table_identifier!r} "
                "(expected catalog.namespace.table)"
            ) from exc
        cat, ns, table_name = parts
        catalog.create_table_from_arrow(f"{cat}.{ns}", table_name, schema)
        logger.info("Auto-created table %s for ingest", table_identifier)
        return catalog.get_table(table_identifier)


def _compute_schema_drift(
    table_schema: pa.Schema, incoming: pa.Schema
) -> tuple[list[str], list[str], list[str]]:
    """Diff the incoming Arrow schema against the table's Arrow schema.

    Returns (new_columns, missing_columns, retyped_columns) by name.
    Retyped compares the *Iceberg* logical types, so representation-only
    differences (string vs large_string) don't flag.
    """
    table_types = {f.name: arrow_to_iceberg_type(str(f.type)) for f in table_schema}
    incoming_types = {f.name: arrow_to_iceberg_type(str(f.type)) for f in incoming}
    new_columns = [n for n in incoming_types if n not in table_types]
    missing_columns = [n for n in table_types if n not in incoming_types]
    retyped_columns = [
        f"{n} ({table_types[n]} -> {incoming_types[n]})"
        for n in incoming_types
        if n in table_types and incoming_types[n] != table_types[n]
    ]
    return new_columns, missing_columns, retyped_columns


def _evolve_table_schema(
    catalog: Catalog,
    table: Any,
    table_identifier: str,
    incoming: pa.Schema,
    drift: tuple[list[str], list[str], list[str]],
    actor: dict[str, str],
) -> Any:
    """union_by_name the incoming schema into the table (new columns only).

    Type widening beyond PyIceberg's built-in promotion rules, renames, and
    drops stay with the manual column API. Publishes schema.evolved
    (fail-safe) and returns the reloaded table.
    """
    new_columns, missing_columns, retyped_columns = drift
    try:
        # Add ONLY the genuinely-new columns. union_by_name is unusable here:
        # it also merges existing fields and downgrades required -> optional
        # (incoming parser schemas are all-optional), which invalidates
        # identifier-field constraints (CAT-176).
        from pyiceberg.catalog import Catalog as _PyIcebergCatalog

        converted = _PyIcebergCatalog._convert_schema_if_needed(incoming)
        with table.update_schema() as update:
            for column in new_columns:
                field = converted.find_field(column)
                update.add_column(column, field.field_type, required=False)
    except Exception as exc:
        raise SchemaDriftError(
            f"Schema evolution failed for {table_identifier}: {exc}",
            new_columns=new_columns,
            missing_columns=missing_columns,
            retyped_columns=retyped_columns,
        ) from exc
    catalog.invalidate_table_cache(table_identifier)
    reloaded = catalog.get_table(table_identifier)
    try:
        publish_schema_evolved(
            table_identifier,
            added_columns=new_columns,
            user_id=actor.get("user_id", "system"),
            user_email=actor.get("user_email", "system"),
        )
    except Exception as exc:
        logger.warning("schema.evolved publish error for %s: %s", table_identifier, exc)
    logger.info(
        "Schema evolved for %s: added columns %s", table_identifier, new_columns
    )
    return reloaded


def _merge_via_delete_append(
    table: Any, df: pa.Table, keys: list[str]
) -> tuple[int, int]:
    """Upsert-equivalent merge as one delete+append transaction.

    Used right after schema evolution: PyIceberg 0.11's upsert() reads
    matched rows through a batch reader that does not project freshly-added
    columns for pre-evolution data files, so the join cast fails. Deleting
    the matched keys and appending the batch has identical semantics to
    upsert with when_matched_update_all (unconditional update), in a single
    commit.

    Returns:
        (rows_updated, rows_inserted)
    """
    from pyiceberg.table import upsert_util

    match_filter = upsert_util.create_match_filter(df, keys)
    matched = table.scan(
        row_filter=match_filter, selected_fields=tuple(keys)
    ).count()
    with table.transaction() as tx:
        tx.delete(delete_filter=match_filter)
        tx.append(df)
    return matched, df.num_rows - matched


def _split_null_key_rows(df: pa.Table, keys: list[str], collector: Any) -> pa.Table:
    """Route NULL-key rows into the reject collector; return the clean rows.

    Phase 2.3 relaxation of D3: instead of failing the whole request, rows
    with NULL key values become dead-letter rows.
    """
    import json as _json

    import pyarrow.compute as pc

    mask = None
    for key in keys:
        col_null = pc.is_null(df.column(key))
        mask = col_null if mask is None else pc.or_(mask, col_null)
    flags = mask.to_pylist()
    null_indices = [i for i, bad in enumerate(flags) if bad]
    if not null_indices:
        return df

    for i in null_indices:
        row = {c: df.column(c)[i].as_py() for c in df.column_names}
        null_cols = sorted(k for k in keys if row.get(k) is None)
        collector.add(
            reason=f"NULL value in upsert key column(s) {null_cols}",
            raw_record=_json.dumps(row, default=str),
            locator=f"row {i}",
        )
    keep = [i for i, bad in enumerate(flags) if not bad]
    if not keep:
        return df.slice(0, 0)
    return df.take(keep)


def _persist_collected_rejects(
    catalog: Catalog,
    table_identifier: str,
    collector: Any,
    *,
    source_type: str,
    job_id: Optional[str],
    user_id: str,
    user_email: str,
) -> bool:
    """Persist rejects AFTER the main commit (D7 ordering) + publish
    ingestion.rejected. A persist failure downgrades to a loud warning and
    a flagged event — the request never fails here. Returns the flag."""
    from core import ingestion_rejects

    persist_failed = False
    try:
        masked = ingestion_rejects.table_has_masking_policy(table_identifier)
        rejects_arrow = ingestion_rejects.build_rejects_table(
            collector,
            source_type=source_type,
            job_id=job_id,
            mask_raw_record=masked,
        )
        ingestion_rejects.persist_rejects(catalog, table_identifier, rejects_arrow)
    except Exception as exc:
        persist_failed = True
        logger.error(
            "REJECTS PERSIST FAILED for %s — %d reject(s) accounted "
            "in-memory only (reasons: %s): %s",
            table_identifier,
            collector.count,
            collector.distinct_reasons(5),
            exc,
        )
    try:
        from core import event_types

        publish_ingestion_event(
            event_types.INGESTION_REJECTED,
            table_identifier,
            user_id=user_id,
            user_email=user_email,
            source_type=source_type,
            job_id=job_id,
            rejected_rows=collector.count,
            rejects_persist_failed=persist_failed,
        )
    except Exception as exc:
        logger.warning("ingestion.rejected publish error: %s", exc)
    return persist_failed


def _resolve_upsert_keys(table: Any, key_columns: Optional[list[str]]) -> list[str]:
    """D1: explicit key_columns win; else the table's identifier fields."""
    if key_columns:
        return list(key_columns)
    identifier_fields = sorted(table.schema().identifier_field_names())
    if not identifier_fields:
        raise UpsertKeyError(
            "mode=upsert requires key_columns in the request or identifier "
            "fields declared on the table (set them via "
            "PUT /tables/{ns}/{table}/schema/identifier-fields)"
        )
    return identifier_fields


def _validate_upsert_frame(df: pa.Table, keys: list[str]) -> None:
    """Key columns must exist in the frame and contain no NULLs (D3)."""
    missing = [k for k in keys if k not in df.column_names]
    if missing:
        raise UpsertKeyError(
            f"Upsert key columns missing from the incoming data: {missing}",
            columns=missing,
        )
    null_counts = {k: df.column(k).null_count for k in keys}
    null_cols = {k: n for k, n in null_counts.items() if n}
    if null_cols:
        total = max(null_cols.values())
        raise UpsertKeyError(
            f"NULL values in upsert key column(s) {sorted(null_cols)} "
            f"({sum(null_cols.values())} null value(s), affecting up to {total} "
            "row(s)) — whole request rejected (D3; Phase 2.3 adds "
            "reject-capture)",
            columns=sorted(null_cols),
            null_rows=sum(null_cols.values()),
        )


def _align_key_nullability(df: pa.Table, keys: list[str]) -> pa.Table:
    """Cast key columns to non-nullable to match required identifier fields.

    Safe because _validate_upsert_frame already proved they hold no NULLs;
    without this, frames from CSV/JSON parsers (always nullable) fail
    PyIceberg's required-vs-optional field check (CAT-175).
    """
    fields = []
    changed = False
    for f in df.schema:
        if f.name in keys and f.nullable:
            fields.append(f.with_nullable(False))
            changed = True
        else:
            fields.append(f)
    return df.cast(pa.schema(fields)) if changed else df


def _align_required_nullability(df: pa.Table, table_schema: pa.Schema) -> pa.Table:
    """Cast null-free frame columns non-nullable where the table requires it.

    Parsers emit all-optional fields; PyIceberg rejects optional frame
    columns against required table columns on EVERY mode (CAT-175/176).
    Columns that actually contain NULLs are left alone — the write then
    fails with PyIceberg's own required-field violation, which is correct.
    """
    fields = []
    changed = False
    for f in df.schema:
        idx = table_schema.get_field_index(f.name)
        if idx < 0:
            fields.append(f)
            continue
        table_field = table_schema.field(idx)
        if not table_field.nullable and f.nullable and df.column(f.name).null_count == 0:
            fields.append(f.with_nullable(False))
            changed = True
        else:
            fields.append(f)
    return df.cast(pa.schema(fields)) if changed else df


def _dedupe_keep_last(df: pa.Table, keys: list[str]) -> pa.Table:
    """PyIceberg upsert requires unique join keys in the source frame.

    Keeps the LAST occurrence of each key, preserving the original arrow
    schema (rows are selected by index, never round-tripped).
    """
    import polars as pl

    key_frame = pl.from_arrow(df.select(keys)).with_row_index("__row_idx")
    kept = key_frame.unique(subset=keys, keep="last", maintain_order=True)
    if kept.height == df.num_rows:
        return df
    indices = sorted(kept["__row_idx"].to_list())
    return df.take(indices)


def _partition_alignment_warning(
    table: Any, keys: list[str], table_identifier: str
) -> Optional[str]:
    """D2: warn (never block) when no upsert key is a partition source column."""
    try:
        spec = table.spec()
        if not spec.fields:
            return None
        schema = table.schema()
        partition_columns = set()
        for pf in spec.fields:
            try:
                partition_columns.add(schema.find_field(pf.source_id).name)
            except Exception:
                continue
        if partition_columns and not (set(keys) & partition_columns):
            return (
                f"upsert keys {sorted(keys)} do not include any partition "
                f"column of {table_identifier} ({sorted(partition_columns)}); "
                "the merge scans the whole table (proceeding per D2)"
            )
    except Exception as exc:
        logger.debug("Partition alignment check skipped: %s", exc)
    return None


def write_dataframe(
    catalog: Catalog,
    table_identifier: str,
    df: pa.Table,
    mode: WriteMode = "append",
    *,
    key_columns: Optional[list[str]] = None,
    evolve_schema: bool = False,
    source_type: str = "unknown",
    actor: Optional[dict[str, str]] = None,
    job_id: Optional[str] = None,
    files: Optional[int] = None,
    create_if_missing: bool = False,
    emit_events: bool = True,
    rejects: Optional[Any] = None,
) -> WriteResult:
    """Commit a PyArrow Table to an Iceberg table — the single ingest choke point.

    Owns, in one place for every ingest path: the Iceberg write dispatch
    (append | overwrite | upsert), table-cache invalidation, Prometheus
    counters, and ingestion event publication (fail-safe — observability
    errors never fail the write).

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)
        df: PyArrow Table to commit
        mode: 'append', 'overwrite', or 'upsert'
        key_columns: upsert join keys; overrides the table's identifier
            fields (D1). Ignored for append/overwrite.
        evolve_schema: reserved for opt-in schema evolution (CAT-158)
        source_type: ingest path label for metrics/events (csv, scheduled, ...)
        actor: optional {'user_id', 'user_email'} attributed on events
        job_id: scheduled-job id, carried on events
        create_if_missing: create the table from the frame's schema when absent
        emit_events: internal — the deprecated alias disables observability to
            keep legacy (non-ingest) callers' behavior identical

    Returns:
        WriteResult (rows, mode, warnings, upsert counts)

    Raises:
        UpsertKeyError: no keys resolvable, keys missing from the frame, or
            NULLs in key columns (maps to HTTP 422)
    """
    if mode not in _VALID_MODES:
        raise ValueError(
            f"Unsupported write mode {mode!r}; expected one of {_VALID_MODES}"
        )
    actor = actor or {}
    user_id = actor.get("user_id", "system")
    user_email = actor.get("user_email", "system")
    start = time.monotonic()
    warnings_out: list[str] = []
    rows_updated: Optional[int] = None
    rows_inserted: Optional[int] = None
    evolved_this_call = False
    committed_rows = df.num_rows
    rejects_persist_failed = False

    try:
        table = _load_or_create_table(
            catalog, table_identifier, df.schema, create_if_missing
        )

        try:
            table_arrow_schema = table.schema().as_arrow()
        except Exception:
            table_arrow_schema = None
        if isinstance(table_arrow_schema, pa.Schema):
            drift = _compute_schema_drift(table_arrow_schema, df.schema)
        else:
            drift = ([], [], [])
        new_columns, _missing, _retyped = drift
        if new_columns:
            if not evolve_schema:
                raise SchemaDriftError(
                    f"Incoming data adds column(s) {new_columns} unknown to "
                    f"{table_identifier}. Retry with evolve_schema=true to add "
                    "them, or drop them from the upload. "
                    f"(missing from upload: {_missing or 'none'}; "
                    f"type changes: {_retyped or 'none'})",
                    new_columns=new_columns,
                    missing_columns=_missing,
                    retyped_columns=_retyped,
                )
            table = _evolve_table_schema(
                catalog, table, table_identifier, df.schema, drift, actor
            )
            warnings_out.append(
                f"schema evolved: added column(s) {new_columns}"
            )
            evolved_this_call = True

        if isinstance(table_arrow_schema, pa.Schema):
            # required-column nullability alignment applies to every mode
            df = _align_required_nullability(df, table_arrow_schema)

        if mode == "upsert":
            keys = _resolve_upsert_keys(table, key_columns)
            missing_keys = [k for k in keys if k not in df.column_names]
            if missing_keys:
                raise UpsertKeyError(
                    f"Upsert key columns missing from the incoming data: "
                    f"{missing_keys}",
                    columns=missing_keys,
                )
            rejects_active = False
            if rejects is not None:
                from config.settings import get_ingestion_config

                rejects_active = get_ingestion_config().rejects_enabled
            if rejects_active:
                # Phase 2.3: NULL-key rows become dead-letter rows instead
                # of failing the whole request (relaxes D3)
                df = _split_null_key_rows(df, keys, rejects)
                committed_rows = df.num_rows
            else:
                _validate_upsert_frame(df, keys)
            alignment = _partition_alignment_warning(table, keys, table_identifier)
            if alignment:
                warnings_out.append(alignment)
                logger.warning(alignment)
            # empty frame (every row rejected) skips dedupe and the merge —
            # rejects still persist below and the request reports rows=0
            deduped = (
                _align_key_nullability(_dedupe_keep_last(df, keys), keys)
                if df.num_rows
                else df
            )
            if deduped.num_rows < df.num_rows:
                dropped = df.num_rows - deduped.num_rows
                warnings_out.append(
                    f"{dropped} duplicate-key row(s) in the batch were "
                    "collapsed (keep-last) before the merge"
                )
            if deduped.num_rows == 0:
                rows_updated, rows_inserted = 0, 0
            elif evolved_this_call:
                rows_updated, rows_inserted = _merge_via_delete_append(
                    table, deduped, keys
                )
            else:
                upsert_result = table.upsert(deduped, join_cols=keys)
                rows_updated = getattr(upsert_result, "rows_updated", None)
                rows_inserted = getattr(upsert_result, "rows_inserted", None)
        elif mode == "overwrite":
            table.overwrite(df)
        else:
            table.append(df)
    except (UpsertKeyError, SchemaDriftError, RejectCapExceeded):
        # Client errors before any commit — no failure event/metric; route
        # layers translate to 422 and record via their failure helpers.
        # (RejectCapExceeded = D7 whole-request abort, nothing written.)
        raise
    except ValueError as exc:
        # PyIceberg schema-compatibility failures surface as ValueError;
        # convert to the structured drift error when a diff explains it.
        try:
            _write_stage_schema = table.schema().as_arrow()
            if not isinstance(_write_stage_schema, pa.Schema):
                raise TypeError("not a real arrow schema (mock)")
            new_c, miss_c, retyped_c = _compute_schema_drift(
                _write_stage_schema, df.schema
            )
        except Exception:
            # table may be unbound (load failure) or schema unreadable
            new_c, miss_c, retyped_c = [], [], []
        if retyped_c or new_c or miss_c:
            raise SchemaDriftError(
                f"Incoming data does not fit {table_identifier}: {exc}",
                new_columns=new_c,
                missing_columns=miss_c,
                retyped_columns=retyped_c,
            ) from exc
        if emit_events:
            _emit_failure(
                table_identifier, source_type, exc, user_id, user_email,
                mode=mode, job_id=job_id,
                duration_ms=(time.monotonic() - start) * 1000,
            )
            exc._ingestion_event_published = True  # type: ignore[attr-defined]
        raise
    except Exception as exc:
        if emit_events:
            _emit_failure(
                table_identifier, source_type, exc, user_id, user_email,
                mode=mode, job_id=job_id,
                duration_ms=(time.monotonic() - start) * 1000,
            )
            # Route-level handlers check this to avoid double-publishing.
            exc._ingestion_event_published = True  # type: ignore[attr-defined]
        raise

    # New snapshot committed -> drop any cached read copy so readers see it.
    if committed_rows:
        catalog.invalidate_table_cache(table_identifier)

    # D7 ordering: main table first, rejects second. A rejects failure is a
    # loud warning + flagged event, never a request failure.
    rejected_count: Optional[int] = None
    if rejects is not None and getattr(rejects, "count", 0):
        rejected_count = rejects.count
        rejects_persist_failed = _persist_collected_rejects(
            catalog,
            table_identifier,
            rejects,
            source_type=source_type,
            job_id=job_id,
            user_id=user_id,
            user_email=user_email,
        )
        warnings_out.append(
            f"{rejected_count} row(s) rejected into "
            f"{table_identifier}__rejects"
            + (" (PERSIST FAILED — counts in-memory only)"
               if rejects_persist_failed else "")
        )

    if emit_events:
        _emit_success(
            table_identifier, source_type, committed_rows, user_id, user_email,
            mode=mode, job_id=job_id, files=files,
            duration_ms=(time.monotonic() - start) * 1000,
            rows_updated=rows_updated, rows_inserted=rows_inserted,
        )

    return WriteResult(
        rows=committed_rows,
        mode=mode,
        warnings=warnings_out,
        rows_updated=rows_updated,
        rows_inserted=rows_inserted,
        rejected_rows=rejected_count,
        rejects_persist_failed=rejects_persist_failed,
        snapshot_id=_current_snapshot_id(table),
    )


def _current_snapshot_id(table: Any) -> Optional[int]:
    """The table's snapshot after this write; never fails a committed write."""
    try:
        snapshot = table.current_snapshot()
        return snapshot.snapshot_id if snapshot else None
    except Exception as exc:
        logger.warning("Could not read the snapshot id: %s", exc)
        return None


def replace_dataframe(
    catalog: Catalog,
    namespace: str,
    table_name: str,
    df: pa.Table,
    *,
    properties: Optional[dict[str, str]] = None,
    partition_by: Optional[list[Any]] = None,
    source_type: str = "unknown",
    files: Optional[int] = None,
    emit_events: bool = True,
) -> WriteResult:
    """Replace a table's schema and rows; a failure leaves the old table intact.

    Use instead of drop + create + write_dataframe, which loses the table when
    the write fails. Metrics and events match write_dataframe.
    """
    table_identifier = f"{namespace}.{table_name}"
    start = time.monotonic()
    try:
        catalog.replace_table_from_arrow(
            namespace, table_name, df, properties=properties, partition_by=partition_by
        )
    except ValueError as exc:
        # Data Iceberg cannot store. As in write_dataframe, the route reports it.
        raise SchemaDriftError(
            f"Incoming data does not fit {table_identifier}: {exc}",
            new_columns=[], missing_columns=[], retyped_columns=[],
        ) from exc
    except Exception as exc:
        if emit_events:
            _emit_failure(
                table_identifier, source_type, exc, "system", "system",
                mode="overwrite", job_id=None,
                duration_ms=(time.monotonic() - start) * 1000,
            )
            # Route-level handlers check this to avoid double-publishing.
            exc._ingestion_event_published = True  # type: ignore[attr-defined]
        raise
    if emit_events:
        _emit_success(
            table_identifier, source_type, df.num_rows, "system", "system",
            mode="overwrite", job_id=None, files=files,
            duration_ms=(time.monotonic() - start) * 1000,
        )
    return WriteResult(rows=df.num_rows, mode="overwrite")


def _emit_success(
    table_identifier: str,
    source_type: str,
    rows: int,
    user_id: str,
    user_email: str,
    *,
    mode: str,
    job_id: Optional[str],
    duration_ms: float,
    files: Optional[int] = None,
    rows_updated: Optional[int] = None,
    rows_inserted: Optional[int] = None,
) -> None:
    """Fail-safe: metrics + completed event; errors logged, never raised."""
    try:
        INGESTION_TOTAL.labels(source_type=source_type, status="success").inc()
        parts = table_identifier.rsplit(".", 1)
        namespace = parts[0] if len(parts) == 2 else ""
        table_name = parts[-1]
        INGESTION_ROWS.labels(namespace=namespace, table=table_name).inc(rows)
    except Exception as exc:
        logger.warning("Ingestion metrics error for %s: %s", table_identifier, exc)
    try:
        from core import event_types

        publish_ingestion_event(
            event_types.INGESTION_COMPLETED,
            table_identifier,
            user_id=user_id,
            user_email=user_email,
            source_type=source_type,
            rows=rows,
            mode=mode,
            job_id=job_id,
            files=files,
            duration_ms=duration_ms,
            rows_updated=rows_updated,
            rows_inserted=rows_inserted,
        )
    except Exception as exc:
        logger.warning("Ingestion event error for %s: %s", table_identifier, exc)


def _emit_failure(
    table_identifier: str,
    source_type: str,
    error: Exception,
    user_id: str,
    user_email: str,
    *,
    mode: str,
    job_id: Optional[str],
    duration_ms: float,
) -> None:
    """Fail-safe: metrics + failed event; errors logged, never raised."""
    try:
        INGESTION_TOTAL.labels(source_type=source_type, status="error").inc()
    except Exception as exc:
        logger.warning("Ingestion metrics error for %s: %s", table_identifier, exc)
    try:
        from core import event_types

        publish_ingestion_event(
            event_types.INGESTION_FAILED,
            table_identifier,
            user_id=user_id,
            user_email=user_email,
            source_type=source_type,
            error=str(error),
            mode=mode,
            job_id=job_id,
            duration_ms=duration_ms,
        )
    except Exception as exc:
        logger.warning("Ingestion event error for %s: %s", table_identifier, exc)


def ingest_dataframe(
    catalog: Catalog,
    table_identifier: str,
    df: pa.Table,
    mode: WriteMode = "append",
) -> int:
    """Deprecated alias for :func:`write_dataframe`.

    Preserves the pre-choke-point contract exactly (write + cache
    invalidation, no metrics/events) for legacy non-ingest callers
    (CTAS, serving inference log, feature builds).
    """
    warnings.warn(
        "ingest_dataframe() is deprecated; use write_dataframe()",
        DeprecationWarning,
        stacklevel=2,
    )
    return write_dataframe(
        catalog, table_identifier, df, mode,
        source_type="legacy", emit_events=False,
    ).rows


def ingest_csv(
    catalog: Catalog,
    table_identifier: str,
    file_path: str | Path,
    mode: OverwriteMode = "append",
    delimiter: str = ",",
    has_header: bool = True,
    column_names: Optional[list[str]] = None,
) -> int:
    """
    Ingest a CSV file into an Iceberg table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)
        file_path: Path to the CSV file
        mode: 'append' to add rows, 'overwrite' to replace all data
        delimiter: CSV delimiter character
        has_header: Whether the CSV has a header row
        column_names: Optional list of column names (if no header)

    Returns:
        Number of rows ingested
    """
    read_options = pcsv.ReadOptions(
        column_names=column_names if not has_header else None,
    )
    parse_options = pcsv.ParseOptions(delimiter=delimiter)

    df = pcsv.read_csv(
        file_path,
        read_options=read_options,
        parse_options=parse_options,
    )

    return ingest_dataframe(catalog, table_identifier, df, mode)


def ingest_json(
    catalog: Catalog,
    table_identifier: str,
    file_path: str | Path,
    mode: OverwriteMode = "append",
) -> int:
    """
    Ingest a JSON lines file into an Iceberg table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)
        file_path: Path to the JSON file (newline-delimited JSON)
        mode: 'append' to add rows, 'overwrite' to replace all data

    Returns:
        Number of rows ingested
    """
    df = pjson.read_json(file_path)
    return ingest_dataframe(catalog, table_identifier, df, mode)


def ingest_parquet(
    catalog: Catalog,
    table_identifier: str,
    file_path: str | Path,
    mode: OverwriteMode = "append",
) -> int:
    """
    Ingest a Parquet file into an Iceberg table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)
        file_path: Path to the Parquet file
        mode: 'append' to add rows, 'overwrite' to replace all data

    Returns:
        Number of rows ingested
    """
    df = pq.read_table(file_path)
    return ingest_dataframe(catalog, table_identifier, df, mode)
