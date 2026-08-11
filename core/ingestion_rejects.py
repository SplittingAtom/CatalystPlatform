"""Dead-letter capture for row-level ingest failures (spec §2.3, D6/D7).

Rejected rows land in ``{namespace}.{table}__rejects`` — auto-created on
first reject at the write_dataframe() choke point. D6: a parent table with
any Shield masking policy gets metadata-only rejects (no raw_record). D7:
overflowing the cap aborts the whole request pre-commit; the main table
commits before rejects, and a rejects-persist failure is a loud warning,
never a request failure.
"""

from __future__ import annotations

import fnmatch
import logging
import time as _time
from datetime import datetime, timezone
from typing import Any, Optional

import pyarrow as pa

logger = logging.getLogger(__name__)

REJECTS_SUFFIX = "__rejects"
RAW_RECORD_MAX_BYTES = 64 * 1024

REJECTS_ARROW_SCHEMA = pa.schema([
    pa.field("rejected_at", pa.timestamp("us")),
    pa.field("source_type", pa.string()),
    pa.field("job_id", pa.string()),
    pa.field("reject_reason", pa.string()),
    pa.field("raw_record", pa.string()),  # nullable; NULL under D6
    pa.field("row_locator", pa.string()),
    pa.field("source_file", pa.string()),
])


class RejectCapExceeded(Exception):
    """More rejects than INGESTION_REJECTS_MAX_ROWS — whole request aborts
    pre-commit (D7): past the cap it's a wrong file, not bad rows."""

    def __init__(self, cap: int, count: int, reasons: list[str]):
        self.cap = cap
        self.count = count
        self.reasons_sample = reasons[:20]
        super().__init__(
            f"Rejected row count exceeded the {cap}-row cap "
            f"({count} rejects) — request aborted, nothing was written. "
            f"First distinct reasons: {self.reasons_sample}"
        )


class RejectCollector:
    """Accumulates rejected rows for one ingest request."""

    def __init__(self, max_rows: int, source_file: Optional[str] = None):
        self.max_rows = max_rows
        self.source_file = source_file
        self.reasons: list[str] = []
        self.raw_records: list[Optional[str]] = []
        self.locators: list[str] = []

    @property
    def count(self) -> int:
        return len(self.reasons)

    def distinct_reasons(self, limit: int = 20) -> list[str]:
        seen: list[str] = []
        for reason in self.reasons:
            if reason not in seen:
                seen.append(reason)
                if len(seen) >= limit:
                    break
        return seen

    def add(
        self, reason: str, raw_record: Optional[str], locator: str
    ) -> None:
        if self.count >= self.max_rows:
            raise RejectCapExceeded(
                self.max_rows, self.count + 1, self.distinct_reasons()
            )
        if raw_record is not None and len(raw_record) > RAW_RECORD_MAX_BYTES:
            raw_record = raw_record[:RAW_RECORD_MAX_BYTES]
        self.reasons.append(reason)
        self.raw_records.append(raw_record)
        self.locators.append(locator)


def make_invalid_row_handler(collector: RejectCollector):
    """pyarrow CSV invalid_row_handler that captures skipped rows."""

    def handler(invalid_row: Any) -> str:
        collector.add(
            reason=(
                f"expected {invalid_row.expected_columns} columns, "
                f"got {invalid_row.actual_columns}"
            ),
            raw_record=invalid_row.text,
            locator=(
                f"line {invalid_row.number}"
                if invalid_row.number is not None
                else "line unknown"
            ),
        )
        return "skip"

    return handler


def rejects_identifier(parent_identifier: str) -> str:
    return f"{parent_identifier}{REJECTS_SUFFIX}"


def build_rejects_table(
    collector: RejectCollector,
    *,
    source_type: str,
    job_id: Optional[str],
    mask_raw_record: bool,
) -> pa.Table:
    """Materialize the collector as an arrow table in the rejects schema."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    n = collector.count
    raw = [None] * n if mask_raw_record else collector.raw_records
    return pa.table(
        {
            "rejected_at": [now] * n,
            "source_type": [source_type] * n,
            "job_id": [job_id or ""] * n,
            "reject_reason": collector.reasons,
            "raw_record": raw,
            "row_locator": collector.locators,
            "source_file": [collector.source_file or ""] * n,
        },
        schema=REJECTS_ARROW_SCHEMA,
    )


def persist_rejects(
    catalog: Any, parent_identifier: str, rejects_arrow: pa.Table
) -> None:
    """Append to {parent}__rejects, creating it on first reject."""
    identifier = rejects_identifier(parent_identifier)
    try:
        table = catalog.get_table(identifier)
    except Exception:
        parts = identifier.split(".")
        if len(parts) != 3:
            raise ValueError(f"Invalid rejects identifier: {identifier}")
        catalog.create_table_from_arrow(
            f"{parts[0]}.{parts[1]}", parts[2], REJECTS_ARROW_SCHEMA
        )
        table = catalog.get_table(identifier)
    table.append(rejects_arrow)
    catalog.invalidate_table_cache(identifier)


# --- D6: masking-policy lookup, cached ------------------------------------

_policy_cache: dict[str, tuple[bool, float]] = {}
_POLICY_CACHE_TTL_SECONDS = 60.0


def _fetch_masking_policies() -> list[tuple[str, str, str]]:
    """Enabled masking-policy patterns straight from the app DB.

    Shield's HTTP /policies endpoint requires a user token the choke point
    doesn't have (scheduled runs have no request context), so this reads
    the same data_policies table Shield serves from.
    """
    import psycopg2

    from config.settings import get_app_db_uri

    conn = psycopg2.connect(get_app_db_uri())
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT catalog_pattern, namespace_pattern, table_pattern
                FROM data_policies
                WHERE is_enabled
                  AND (
                        policy_type::text IN ('masking', 'mask')
                     OR cardinality(masking_columns) > 0
                  )
                """
            )
            return [tuple(row) for row in cur.fetchall()]
    finally:
        conn.close()


def table_has_masking_policy(table_identifier: str) -> bool:
    """One cached lookup per ingest: does the parent have a masking policy?

    Fail-closed for privacy: with the data_policies flag on and Shield
    unreachable, assume masked (metadata-only rejects). Flag off → False.
    """
    cached = _policy_cache.get(table_identifier)
    if cached and (_time.monotonic() - cached[1]) < _POLICY_CACHE_TTL_SECONDS:
        return cached[0]

    result = _lookup_masking_policy(table_identifier)
    _policy_cache[table_identifier] = (result, _time.monotonic())
    return result


def _lookup_masking_policy(table_identifier: str) -> bool:
    try:
        from config.settings import is_feature_enabled

        if not is_feature_enabled("data_policies"):
            return False
    except Exception:
        pass

    parts = table_identifier.split(".")
    if len(parts) != 3:
        return False
    catalog_name, namespace, table = parts

    try:
        patterns = _fetch_masking_policies()
    except Exception as exc:
        logger.warning(
            "Masking-policy lookup failed for %s — treating as masked "
            "(fail-closed, metadata-only rejects): %s",
            table_identifier,
            exc,
        )
        return True

    for catalog_pattern, namespace_pattern, table_pattern in patterns:
        if (
            fnmatch.fnmatch(catalog_name, catalog_pattern)
            and fnmatch.fnmatch(namespace, namespace_pattern)
            and fnmatch.fnmatch(table, table_pattern)
        ):
            return True
    return False


def reset_policy_cache() -> None:
    _policy_cache.clear()
