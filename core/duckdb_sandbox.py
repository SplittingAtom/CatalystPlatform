"""Resource-bounded DuckDB connections with a private spill directory (H1, M4).

DuckDB adds the configured ``temp_directory`` to ``allowed_directories`` when
external access is disabled (core.sql_guard.lock_down). If every connection
in a pod spilled into the same ``DUCKDB_TEMP_DIR``, any query could
``read_blob('<temp dir>/**')`` and read the plaintext column blocks another
user's query had spilled.

``open_connection`` therefore gives each connection a fresh subdirectory of
the configured root (``mkdtemp``: unique name, mode 0700) and applies the
same memory_limit / threads as every other query connection. The only
directory the connection may read after lockdown is its own spill directory.
The directory is removed when the connection is closed — explicitly, via the
context manager, or when the wrapper is garbage-collected (an abandoned
streamed reader, an exception path that dropped the reference).
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import time
import weakref
from typing import Any, Optional

import duckdb
import pyarrow as pa

logger = logging.getLogger(__name__)

SPILL_DIR_PREFIX = "q-"

# close() on a connection busy in another thread: interrupt and retry for up
# to this long (DuckDB honours interrupts within milliseconds).
_BUSY_CLOSE_TIMEOUT_SECONDS = 10.0
_BUSY_CLOSE_RETRY_SECONDS = 0.05

# Arrow batch size for every call that materializes a full result
# (``to_arrow_table``). DuckDB 2.0 lowered the default from 1,000,000 to
# 131,072 rows; passing 1M keeps the pre-2.0 memory profile and chunking
# (CAT-289 batch-size analysis). Streaming paths (``to_arrow_reader``) keep
# the 2.0 default, which bounds their peak to roughly one batch.
ARROW_MATERIALIZE_BATCH_SIZE = 1_000_000


def fetch_arrow_table(
    con: Any, sql: str, params: Optional[Any] = None, max_rows: Optional[int] = None,
) -> pa.Table:
    """Run ``sql`` on ``con`` and materialize the whole result as Arrow.

    The DuckDB 2.0 replacement for the removed execute()-result Arrow fetch.
    Goes through ``con.sql()`` (a relation), not ``execute()``: Arrow output on
    a DB-API execute() result makes an extra copy of every row in 2.0 (~2x the
    transient peak; CAT-289). ``con`` may be a raw connection or a
    SandboxedConnection. ``max_rows`` stops DuckDB after that many rows, so an
    oversized result is never materialized in full.
    """
    relation = con.sql(sql) if params is None else con.sql(sql, params=params)
    if max_rows is None:
        return relation.to_arrow_table(batch_size=ARROW_MATERIALIZE_BATCH_SIZE)
    limited = relation.limit(max_rows).to_arrow_table(batch_size=ARROW_MATERIALIZE_BATCH_SIZE)
    # limit() renames duplicate columns (n, n -> n, n_1); keep the query's own
    # names so a write rejects duplicates instead of storing invented ones.
    return limited.rename_columns(relation.columns)


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def make_private_spill_dir(root: str) -> str:
    """Create and return a unique 0700 subdirectory of ``root``."""
    os.makedirs(root, mode=0o700, exist_ok=True)
    return tempfile.mkdtemp(prefix=SPILL_DIR_PREFIX, dir=root)


def _close_busy_safe(con: duckdb.DuckDBPyConnection) -> None:
    """Close ``con`` even while another thread is running a query on it.

    DuckDB 2.0 refuses (ResourceInUseException) instead of waiting when a
    connection is busy on another thread — close() included. That happens when
    a CancellableQueryRun worker outlives its interrupt grace period and the
    owner closes in its ``finally``. Interrupt the running query (allowed from
    any thread) and retry until the worker lets go.
    """
    deadline = time.monotonic() + _BUSY_CLOSE_TIMEOUT_SECONDS
    while True:
        try:
            con.close()
            return
        except duckdb.ResourceInUseException:
            if time.monotonic() >= deadline:
                raise
            con.interrupt()
            time.sleep(_BUSY_CLOSE_RETRY_SECONDS)


def _release(con: duckdb.DuckDBPyConnection, spill_dir: str) -> None:
    """Close ``con`` and delete its spill directory (runs at most once)."""
    try:
        _close_busy_safe(con)
    except Exception:  # noqa: BLE001 — still remove the directory
        logger.exception("Closing a sandboxed DuckDB connection failed")
    try:
        shutil.rmtree(spill_dir)
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("Could not remove DuckDB spill directory %s: %s", spill_dir, exc)


class SandboxedConnection:
    """A DuckDB connection that owns a private spill directory.

    Behaves like the wrapped ``DuckDBPyConnection`` (attribute access is
    delegated); ``close()`` also deletes the spill directory.
    """

    def __init__(self, con: duckdb.DuckDBPyConnection, spill_dir: str):
        self._con = con
        self.spill_dir = spill_dir
        self._finalizer = weakref.finalize(self, _release, con, spill_dir)

    @property
    def raw(self) -> duckdb.DuckDBPyConnection:
        return self._con

    def close(self) -> None:
        self._finalizer()

    @property
    def closed(self) -> bool:
        return not self._finalizer.alive

    def __getattr__(self, name: str) -> Any:
        return getattr(self._con, name)

    def __enter__(self) -> "SandboxedConnection":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()


def open_connection(config: Optional[Any] = None) -> SandboxedConnection:
    """Open an in-memory DuckDB connection with the query sandbox limits.

    ``config`` defaults to ``config.settings.get_duckdb_config()``. The caller
    still calls ``core.sql_guard.lock_down`` once its relations are registered.
    """
    if config is None:
        from config.settings import get_duckdb_config

        config = get_duckdb_config()
    spill_dir = make_private_spill_dir(config.temp_directory)
    con = duckdb.connect()
    try:
        con.execute(f"SET memory_limit={_sql_literal(str(config.memory_limit))}")
        if int(config.threads) > 0:
            con.execute(f"SET threads={int(config.threads)}")
        con.execute(f"SET temp_directory={_sql_literal(spill_dir)}")
    except Exception:
        _release(con, spill_dir)
        raise
    return SandboxedConnection(con, spill_dir)
