"""DuckDB memory budget check (CAT-84).

Every query opens its own in-memory DuckDB database, and DuckDB's
``memory_limit`` applies per database. The real ceiling for one api pod is
therefore::

    uvicorn worker processes × query thread-pool size
        × DuckDB databases per query × DUCKDB_MEMORY_LIMIT

A query whose table has a Shield policy streams it through a second, equally
bounded *staging* database (core.data_policies.enforcement, M4), so a query
can hold two databases at once.

When that exceeds the container memory limit, a few concurrent heavy queries
OOM the pod instead of spilling or failing cleanly. This module computes the
ceiling at startup and logs an error when it does not fit, so the setting
cannot drift silently again.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_UNITS = {
    "": 1,
    "b": 1,
    "kb": 1000, "mb": 1000**2, "gb": 1000**3, "tb": 1000**4,
    "kib": 1024, "mib": 1024**2, "gib": 1024**3, "tib": 1024**4,
}
_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]*)\s*$")
# Headroom kept for the Python process, Arrow buffers and caches.
DEFAULT_HEADROOM_FRACTION = 0.25
CGROUP_V2_LIMIT = Path("/sys/fs/cgroup/memory.max")
# Query database + policy staging database (both use DUCKDB_MEMORY_LIMIT).
DUCKDB_DATABASES_PER_QUERY = 2


def parse_size(value: str) -> Optional[int]:
    """Parse DuckDB-style sizes ("768MB", "4GB", "1.5GiB") into bytes."""
    match = _SIZE_RE.match(value or "")
    if not match:
        return None
    number, unit = float(match.group(1)), match.group(2).lower()
    if unit not in _UNITS:
        return None
    return int(number * _UNITS[unit])


def container_memory_limit(path: Path = CGROUP_V2_LIMIT) -> Optional[int]:
    """The cgroup v2 memory limit in bytes, or None when unlimited/unknown."""
    try:
        raw = path.read_text().strip()
    except OSError:
        return None
    return None if raw in ("", "max") else int(raw)


@dataclass(frozen=True)
class BudgetCheck:
    worker_processes: int
    pool_size: int
    per_query_bytes: int
    databases_per_query: int
    ceiling_bytes: int
    container_limit_bytes: Optional[int]
    usable_bytes: Optional[int]

    @property
    def fits(self) -> bool:
        return self.usable_bytes is None or self.ceiling_bytes <= self.usable_bytes


def check_budget(
    worker_processes: int,
    pool_size: int,
    memory_limit: str,
    container_limit_bytes: Optional[int],
    headroom_fraction: float = DEFAULT_HEADROOM_FRACTION,
    databases_per_query: int = 1,
) -> Optional[BudgetCheck]:
    per_database = parse_size(memory_limit)
    if per_database is None:
        logger.error("Cannot parse DUCKDB_MEMORY_LIMIT=%r; budget not checked", memory_limit)
        return None
    usable = (
        int(container_limit_bytes * (1 - headroom_fraction))
        if container_limit_bytes is not None
        else None
    )
    return BudgetCheck(
        worker_processes=worker_processes,
        pool_size=pool_size,
        per_query_bytes=per_database * databases_per_query,
        databases_per_query=databases_per_query,
        ceiling_bytes=worker_processes * pool_size * databases_per_query * per_database,
        container_limit_bytes=container_limit_bytes,
        usable_bytes=usable,
    )


def log_budget_at_startup() -> Optional[BudgetCheck]:
    """Evaluate the live configuration and log the result (never raises)."""
    try:
        from config.settings import get_duckdb_config

        workers = int(os.getenv("API_WORKER_PROCESSES", "2"))
        pool = int(os.getenv("QUERY_THREAD_POOL_SIZE", "4"))
        result = check_budget(
            workers, pool, get_duckdb_config().memory_limit, container_memory_limit(),
            databases_per_query=DUCKDB_DATABASES_PER_QUERY,
        )
    except Exception as exc:  # noqa: BLE001 — diagnostics must not stop startup
        logger.warning("DuckDB budget check skipped: %s", exc)
        return None
    if result is None:
        return None
    gib = 1024**3
    summary = (
        f"{result.worker_processes} workers x {result.pool_size} queries x "
        f"{result.databases_per_query} databases x "
        f"{result.per_query_bytes / result.databases_per_query / gib:.2f} GiB = "
        f"{result.ceiling_bytes / gib:.2f} GiB"
    )
    if result.usable_bytes is None:
        logger.info("DuckDB memory ceiling %s (no container limit detected)", summary)
    elif result.fits:
        logger.info("DuckDB memory ceiling %s fits %.2f GiB usable", summary, result.usable_bytes / gib)
    else:
        logger.error(
            "DuckDB memory ceiling %s EXCEEDS %.2f GiB usable of the %.2f GiB container limit — "
            "concurrent heavy queries can OOM this pod; lower QUERY_THREAD_POOL_SIZE or "
            "DUCKDB_MEMORY_LIMIT (CAT-84)",
            summary, result.usable_bytes / gib, result.container_limit_bytes / gib,
        )
    return result
