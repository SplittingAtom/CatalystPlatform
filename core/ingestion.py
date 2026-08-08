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
from core.event_publishers import publish_ingestion_event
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


@dataclass(frozen=True)
class WriteResult:
    """Outcome of a write_dataframe() commit."""

    rows: int
    mode: str
    warnings: list[str] = dataclass_field(default_factory=list)
    rows_updated: Optional[int] = None
    rows_inserted: Optional[int] = None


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
    if evolve_schema:
        raise NotImplementedError("evolve_schema lands with CAT-158")

    actor = actor or {}
    user_id = actor.get("user_id", "system")
    user_email = actor.get("user_email", "system")
    start = time.monotonic()
    warnings_out: list[str] = []
    rows_updated: Optional[int] = None
    rows_inserted: Optional[int] = None

    try:
        table = _load_or_create_table(
            catalog, table_identifier, df.schema, create_if_missing
        )
        if mode == "upsert":
            keys = _resolve_upsert_keys(table, key_columns)
            _validate_upsert_frame(df, keys)
            alignment = _partition_alignment_warning(table, keys, table_identifier)
            if alignment:
                warnings_out.append(alignment)
                logger.warning(alignment)
            deduped = _dedupe_keep_last(df, keys)
            if deduped.num_rows < df.num_rows:
                dropped = df.num_rows - deduped.num_rows
                warnings_out.append(
                    f"{dropped} duplicate-key row(s) in the batch were "
                    "collapsed (keep-last) before the merge"
                )
            upsert_result = table.upsert(deduped, join_cols=keys)
            rows_updated = getattr(upsert_result, "rows_updated", None)
            rows_inserted = getattr(upsert_result, "rows_inserted", None)
        elif mode == "overwrite":
            table.overwrite(df)
        else:
            table.append(df)
    except UpsertKeyError:
        # Client error before any write — no failure event/metric; route
        # layers translate to 422 and record via their failure helpers.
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
    catalog.invalidate_table_cache(table_identifier)

    if emit_events:
        _emit_success(
            table_identifier, source_type, df.num_rows, user_id, user_email,
            mode=mode, job_id=job_id, files=files,
            duration_ms=(time.monotonic() - start) * 1000,
            rows_updated=rows_updated, rows_inserted=rows_inserted,
        )

    return WriteResult(
        rows=df.num_rows,
        mode=mode,
        warnings=warnings_out,
        rows_updated=rows_updated,
        rows_inserted=rows_inserted,
    )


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
