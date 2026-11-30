"""Memory-bounded Iceberg scan streaming for DuckDB (CAT-269).

pyiceberg 0.12's ``DataScan.to_arrow_batch_reader()`` is not memory-bounded:
it is built on ``ArrowScan.to_record_batches``, which runs
``executor.map(batches_for_task, tasks)`` where every task materializes a whole
data file, and ``ThreadPoolExecutor.map`` submits all files at once. Finished
files queue in memory until the consumer reaches them, so streaming a large
table into DuckDB effectively loads all of it into the Python heap — the cause
of the api OOM-kills on 60M-row ``lineitem`` queries.

:func:`sequential_batch_reader` produces the same batches (same projection, row
filter, delete files and schema cast) but reads one data file at a time, so
peak memory is roughly one file's projected batches.

:func:`count_only_projection` lets a bare ``SELECT count(*) FROM t`` read a
single narrow column instead of every column.
"""

from __future__ import annotations

import re
from typing import Iterator, Optional

import pyarrow as pa

# A bare count over one table: no WHERE / GROUP BY / JOIN, optional alias.
_BARE_COUNT = re.compile(
    r"""^\s*SELECT\s+COUNT\s*\(\s*\*\s*\)\s*(?:AS\s+"?\w+"?\s*)?
        FROM\s+[\w."]+\s*;?\s*$""",
    re.IGNORECASE | re.VERBOSE,
)

# Cheapest-to-read primitive types first.
_NARROW_TYPE_ORDER = (
    "boolean", "int", "date", "long", "float", "time", "double",
    "timestamp", "timestamptz", "decimal",
)


def is_bare_count(sql: str) -> bool:
    """True for ``SELECT count(*) [AS x] FROM <table>`` and nothing more."""
    return bool(_BARE_COUNT.match(sql or ""))


def _type_rank(field) -> Optional[int]:
    if not field.field_type.is_primitive:
        return None
    name = str(field.field_type).split("(")[0].lower()
    return _NARROW_TYPE_ORDER.index(name) if name in _NARROW_TYPE_ORDER else len(_NARROW_TYPE_ORDER)


def narrowest_column(schema) -> Optional[str]:
    """Name of the cheapest top-level primitive column of an Iceberg schema."""
    ranked = [(rank, i, f.name) for i, f in enumerate(schema.fields) if (rank := _type_rank(f)) is not None]
    return min(ranked)[2] if ranked else None


def count_only_projection(sql: str, schema) -> Optional[tuple[str, ...]]:
    """Single-column projection for a bare count(*), else None."""
    if not is_bare_count(sql):
        return None
    column = narrowest_column(schema)
    return (column,) if column else None


def sequential_batch_reader(scan) -> pa.RecordBatchReader:
    """A RecordBatchReader over ``scan`` that reads one data file at a time."""
    from pyiceberg.io.pyarrow import ArrowScan, schema_to_pyarrow

    projected = scan.projection()
    target_schema = schema_to_pyarrow(projected)
    arrow_scan = ArrowScan(
        scan.table_metadata,
        scan.io,
        projected,
        scan.row_filter,
        scan.case_sensitive,
        scan.limit,
    )
    limit = scan.limit

    def batches() -> Iterator[pa.RecordBatch]:
        remaining = limit
        for task in scan.plan_files():
            # One task per call: pyiceberg materializes only this file.
            for batch in arrow_scan.to_record_batches([task]):
                if remaining is not None:
                    if remaining <= 0:
                        return
                    if len(batch) > remaining:
                        batch = batch.slice(0, remaining)
                    remaining -= len(batch)
                yield batch
            if remaining is not None and remaining <= 0:
                return

    return pa.RecordBatchReader.from_batches(target_schema, batches()).cast(target_schema)
