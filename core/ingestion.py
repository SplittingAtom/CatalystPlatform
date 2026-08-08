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

# "upsert" joins in Phase 1 (CAT-157).
WriteMode = Literal["append", "overwrite"]
# Deprecated name, kept for imports that predate the choke point.
OverwriteMode = WriteMode

_VALID_MODES = ("append", "overwrite")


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
) -> int:
    """Commit a PyArrow Table to an Iceberg table — the single ingest choke point.

    Owns, in one place for every ingest path: the Iceberg write dispatch,
    table-cache invalidation, Prometheus counters, and ingestion event
    publication (fail-safe — observability errors never fail the write).

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)
        df: PyArrow Table to commit
        mode: 'append' or 'overwrite' ('upsert' arrives in Phase 1)
        key_columns: reserved for mode='upsert' (Phase 1)
        evolve_schema: reserved for opt-in schema evolution (Phase 1)
        source_type: ingest path label for metrics/events (csv, scheduled, ...)
        actor: optional {'user_id', 'user_email'} attributed on events
        job_id: scheduled-job id, carried on events
        create_if_missing: create the table from the frame's schema when absent
        emit_events: internal — the deprecated alias disables observability to
            keep legacy (non-ingest) callers' behavior identical

    Returns:
        Number of rows committed
    """
    if mode not in _VALID_MODES:
        raise ValueError(
            f"Unsupported write mode {mode!r}; expected one of {_VALID_MODES}"
        )
    if key_columns is not None or evolve_schema:
        raise NotImplementedError(
            "key_columns/evolve_schema land in Phase 1 (CAT-157/CAT-158)"
        )

    actor = actor or {}
    user_id = actor.get("user_id", "system")
    user_email = actor.get("user_email", "system")
    start = time.monotonic()

    try:
        table = _load_or_create_table(
            catalog, table_identifier, df.schema, create_if_missing
        )
        if mode == "overwrite":
            table.overwrite(df)
        else:
            table.append(df)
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
        )

    return df.num_rows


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
    )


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
