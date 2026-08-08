"""Incremental schedule state + the single-runner guarantee (spec §3.1, D8).

Three declarative strategies live in job config as
``incremental: {strategy, ...}``:

- ``watermark``   — fetch/keep rows strictly above ``high_watermark``
- ``file_ledger`` — skip already-processed files; re-process on mtime/size change
- ``time_window`` — explicit ``[window_end − overlap, now]`` pulls

State advances ONLY after a successful Iceberg commit, and writes CAS on
``state_version`` — a conflicting writer wins and the loser does not
advance (data writes are upsert-idempotent, so the worst case is a re-read
window). The per-run ``pg_try_advisory_lock`` is session-scoped: a hung
thread keeps its connection (lock correctly held), a dead pod drops it
(lock self-releases).
"""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional
from uuid import UUID

logger = logging.getLogger(__name__)


def _connect(conn_string: str):
    import psycopg2

    return psycopg2.connect(conn_string)


# --------------------------------------------------------------------------
# Single-runner (D8)
# --------------------------------------------------------------------------


def job_lock_key(job_id: UUID | str) -> int:
    """Stable signed-64-bit advisory-lock key derived from the job UUID."""
    if isinstance(job_id, str):
        job_id = UUID(job_id)
    return int.from_bytes(job_id.bytes[:8], "big", signed=True)


@contextmanager
def try_job_lock(conn_string: str, job_id: UUID | str) -> Iterator[bool]:
    """Session-scoped pg_try_advisory_lock held for the run's duration.

    Yields True when acquired. The dedicated connection stays open until
    the context exits — a hung run keeps the lock, a dead pod's connection
    drop releases it. Connection failures yield True (fail-open: losing
    the guard must not stop all scheduled work; state CAS still protects).
    """
    conn = None
    acquired = False
    try:
        try:
            conn = _connect(conn_string)
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pg_try_advisory_lock(%s)", (job_lock_key(job_id),)
                )
                acquired = bool(cur.fetchone()[0])
        except Exception as exc:
            logger.warning(
                "Advisory-lock acquisition failed for job %s (fail-open): %s",
                job_id,
                exc,
            )
            yield True
            return
        yield acquired
    finally:
        if conn is not None:
            try:
                if acquired:
                    with conn.cursor() as cur:
                        cur.execute(
                            "SELECT pg_advisory_unlock(%s)",
                            (job_lock_key(job_id),),
                        )
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass


# --------------------------------------------------------------------------
# State accessors (CAS on state_version)
# --------------------------------------------------------------------------


def read_job_state(conn_string: str, job_id: UUID | str) -> tuple[dict, int]:
    """(state, state_version) for a job; ({}, 0) when unset."""
    conn = _connect(conn_string)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT state, state_version FROM scheduled_jobs WHERE id = %s",
                (str(job_id),),
            )
            row = cur.fetchone()
            if not row:
                return {}, 0
            return row[0] or {}, row[1] or 0
    finally:
        conn.close()


def cas_update_job_state(
    conn_string: str,
    job_id: UUID | str,
    new_state: dict,
    read_version: int,
) -> bool:
    """Compare-and-swap state write. False = a conflicting writer won."""
    conn = _connect(conn_string)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE scheduled_jobs
                SET state = %s::jsonb,
                    state_version = state_version + 1,
                    updated_at = NOW()
                WHERE id = %s AND state_version = %s
                """,
                (json.dumps(new_state), str(job_id), read_version),
            )
            updated = cur.rowcount == 1
        conn.commit()
        if not updated:
            logger.warning(
                "State CAS rejected for job %s (read version %s stale) — "
                "not advancing",
                job_id,
                read_version,
            )
        return updated
    finally:
        conn.close()


# --------------------------------------------------------------------------
# time_window strategy
# --------------------------------------------------------------------------


def build_time_window(
    state: dict,
    *,
    window_seconds: int,
    overlap_seconds: int,
    now: Optional[datetime] = None,
) -> tuple[datetime, datetime]:
    """[window_end − overlap, now]; first run reaches window_seconds back."""
    now = now or datetime.now(timezone.utc)
    prev_end = state.get("window_end")
    if prev_end:
        start = datetime.fromisoformat(prev_end) - timedelta(seconds=overlap_seconds)
    else:
        start = now - timedelta(seconds=window_seconds)
    return start, now


# --------------------------------------------------------------------------
# file_ledger strategy
# --------------------------------------------------------------------------


def filter_file_ledger(
    files: list[Any], ledger: dict[str, dict]
) -> tuple[list[Any], list[Any]]:
    """(files to process, files skipped as already-processed).

    A file re-processes when its mtime or size differs from the ledger.
    """
    todo: list[Any] = []
    skipped: list[Any] = []
    for f in files:
        path = str(f)
        try:
            stat = Path(path).stat()
        except OSError:
            todo.append(f)
            continue
        entry = ledger.get(path)
        if (
            entry
            and entry.get("mtime") == stat.st_mtime
            and entry.get("size") == stat.st_size
        ):
            skipped.append(f)
        else:
            todo.append(f)
    return todo, skipped


def ledger_entries_for(files: list[Any]) -> dict[str, dict]:
    """Ledger entries ({path: {mtime, size}}) for successfully committed files."""
    entries: dict[str, dict] = {}
    for f in files:
        path = str(f)
        try:
            stat = Path(path).stat()
        except OSError:
            continue
        entries[path] = {"mtime": stat.st_mtime, "size": stat.st_size}
    return entries


# --------------------------------------------------------------------------
# watermark strategy
# --------------------------------------------------------------------------


def apply_watermark_filter(df: Any, column: str, high_watermark: Any) -> Any:
    """Keep rows strictly above the previous high watermark."""
    import polars as pl

    if column not in df.columns:
        raise ValueError(
            f"Watermark column '{column}' not present in the fetched data "
            f"(columns: {df.columns})"
        )
    if high_watermark is None:
        return df
    # State stores watermarks as ISO strings; temporal columns need a real
    # datetime/date to compare against.
    dtype = df.schema[column]
    if isinstance(high_watermark, str) and isinstance(
        dtype, (pl.Datetime, pl.Date)
    ):
        parsed = datetime.fromisoformat(high_watermark)
        high_watermark = parsed.date() if isinstance(dtype, pl.Date) else parsed
    return df.filter(pl.col(column) > high_watermark)


def advance_watermark(df: Any, column: str, previous: Any) -> Any:
    """New high watermark = max(column) of the committed rows; holds when empty."""
    if df.height == 0:
        return previous
    value = df.select(column).max().item()
    if value is None:
        return previous
    if isinstance(value, datetime):
        return value.isoformat()
    return value
