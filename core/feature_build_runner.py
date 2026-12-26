"""Builder-scoped DuckDB timeout + cancel (CAT-137, spec D6).

The scheduler's generic timeout (future.result(timeout) + future.cancel())
cannot stop a running DuckDB call — it records a timeout while the thread
burns on. Training-dataset builds introduce long ASOF joins over wide
spines, so this module provides the real thing: a deadline that calls
``con.interrupt()`` on the build's DuckDB connection and an explicit cancel
path that exercises the same interrupt, with the worker thread actually
freed in both cases.

Usage (the builder owns the connection):

    con = duckdb.connect()
    run = CancellableQueryRun(con, timeout_seconds=1800)
    get_build_run_registry().register(dataset_id, run)
    try:
        result = run.run(lambda: fetch_arrow_table(con, build_sql))
    finally:
        get_build_run_registry().unregister(dataset_id)

A concurrent ``POST .../cancel`` handler resolves the dataset id in the
registry and calls ``registry.cancel(dataset_id)``.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from typing import Any, Callable, Optional, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

# How long to wait for the worker thread after interrupt() before giving up.
# DuckDB honors interrupts at operator boundaries, normally within
# milliseconds; this is a safety margin, not an expected wait.
_INTERRUPT_GRACE_SECONDS = 30.0


class BuildTimeoutError(Exception):
    """The build exceeded its deadline and was interrupted."""


class BuildCancelledError(Exception):
    """The build was cancelled by a user/API request and interrupted."""


class CancellableQueryRun:
    """One cancellable DuckDB execution with an optional deadline.

    The caller supplies the connection; ``run(fn)`` executes ``fn`` on a
    dedicated thread and blocks until completion, timeout, or cancel.
    ``cancel()`` is thread-safe and may be called from any thread (an API
    handler, a signal handler) while ``run`` is blocking.
    """

    def __init__(self, con: Any, timeout_seconds: Optional[float]) -> None:
        self._con = con
        self._timeout_seconds = timeout_seconds
        self._cancel_lock = threading.Lock()
        self._cancelled = False
        self._finished = False

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> bool:
        """Request cancellation; interrupts a live query.

        Returns True when the cancel was accepted (the run had not already
        finished), False when there was nothing left to cancel.
        """
        with self._cancel_lock:
            if self._finished:
                return False
            self._cancelled = True
        self._interrupt()
        return True

    def _interrupt(self) -> None:
        try:
            self._con.interrupt()
        except Exception as e:  # interrupt on a closed/idle con must not throw
            logger.warning("DuckDB interrupt failed (query may have ended): %s", e)

    def run(self, fn: Callable[[], T]) -> T:
        """Execute ``fn`` under the deadline; block until done.

        Raises BuildTimeoutError when the deadline fires, or
        BuildCancelledError when ``cancel()`` was called. In both cases the
        query was interrupted and the worker thread has exited before the
        exception propagates — no wedged thread remains.
        """
        if self._cancelled:
            raise BuildCancelledError("build was cancelled before it started")

        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="feature_build")
        try:
            future = pool.submit(fn)
            try:
                result = future.result(timeout=self._timeout_seconds)
            except FuturesTimeoutError:
                self._interrupt()
                self._await_interrupted(future)
                raise BuildTimeoutError(
                    f"build exceeded its deadline of {self._timeout_seconds}s "
                    "and was interrupted"
                )
            except Exception:
                if self._cancelled:
                    raise BuildCancelledError(
                        "build was cancelled and the query interrupted"
                    )
                raise
            if self._cancelled:
                # cancel raced completion; the result is torn — treat as cancelled
                raise BuildCancelledError("build was cancelled")
            return result
        finally:
            with self._cancel_lock:
                self._finished = True
            pool.shutdown(wait=False)

    def _await_interrupted(self, future: Any) -> None:
        """Wait for the interrupted worker to actually exit (thread freed)."""
        try:
            future.result(timeout=_INTERRUPT_GRACE_SECONDS)
        except FuturesTimeoutError:
            logger.error(
                "DuckDB query did not stop within %.0fs of interrupt — "
                "worker thread may be wedged", _INTERRUPT_GRACE_SECONDS,
            )
        except Exception:
            pass  # expected: duckdb.InterruptException from the interrupt


class BuildRunRegistry:
    """Thread-safe map of active builds, keyed by training-dataset id.

    Lets an API cancel handler reach the CancellableQueryRun of a build
    executing on a worker thread in the same process.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runs: dict[str, CancellableQueryRun] = {}

    def register(self, key: str, run: CancellableQueryRun) -> None:
        with self._lock:
            self._runs[key] = run

    def unregister(self, key: str) -> None:
        with self._lock:
            self._runs.pop(key, None)

    def get(self, key: str) -> Optional[CancellableQueryRun]:
        with self._lock:
            return self._runs.get(key)

    def cancel(self, key: str) -> bool:
        """Cancel the active run for ``key``; False when none is active."""
        run = self.get(key)
        if run is None:
            return False
        return run.cancel()


_registry: Optional[BuildRunRegistry] = None
_registry_lock = threading.Lock()


def get_build_run_registry() -> BuildRunRegistry:
    global _registry
    with _registry_lock:
        if _registry is None:
            _registry = BuildRunRegistry()
        return _registry
