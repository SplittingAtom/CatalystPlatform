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
import weakref
from typing import Any, Optional

import duckdb

logger = logging.getLogger(__name__)

SPILL_DIR_PREFIX = "q-"


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def make_private_spill_dir(root: str) -> str:
    """Create and return a unique 0700 subdirectory of ``root``."""
    os.makedirs(root, mode=0o700, exist_ok=True)
    return tempfile.mkdtemp(prefix=SPILL_DIR_PREFIX, dir=root)


def _release(con: duckdb.DuckDBPyConnection, spill_dir: str) -> None:
    """Close ``con`` and delete its spill directory (runs at most once)."""
    try:
        con.close()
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
