"""CAT-137 — builder-scoped DuckDB timeout + cancel.

Proves the core defect fix: a deadline actually interrupts a running DuckDB
query (con.interrupt()) and frees the worker thread, unlike the scheduler's
future.result(timeout) pattern which leaks the thread. Also covers the
explicit cancel path (ac-3) and the active-run registry the API uses to
reach a running build.
"""

from __future__ import annotations

import threading
import time

import duckdb
import pytest

from core.feature_build_runner import (
    BuildCancelledError,
    BuildRunRegistry,
    BuildTimeoutError,
    CancellableQueryRun,
)

# A cross join big enough to run for minutes if never interrupted.
LONG_QUERY = """
    SELECT count(*)
    FROM range(1000000) a, range(1000000) b
    WHERE (a.range * b.range) % 7 = 3
"""


def _run_long(con: duckdb.DuckDBPyConnection):
    return con.execute(LONG_QUERY).fetchall()


class TestDeadline:
    def test_timeout_interrupts_and_frees_thread(self):
        """ac-1/ac-2: the deadline interrupts the query; run() raises
        BuildTimeoutError promptly instead of leaking a busy thread."""
        con = duckdb.connect()
        run = CancellableQueryRun(con, timeout_seconds=0.5)
        threads_before = threading.active_count()
        start = time.monotonic()
        with pytest.raises(BuildTimeoutError) as exc_info:
            run.run(lambda: _run_long(con))
        elapsed = time.monotonic() - start
        # interrupt lands quickly; far below the query's natural runtime
        assert elapsed < 10
        assert "0.5" in str(exc_info.value) or "deadline" in str(exc_info.value).lower()
        # the worker thread exited (no wedged thread remains)
        deadline = time.monotonic() + 5
        while threading.active_count() > threads_before and time.monotonic() < deadline:
            time.sleep(0.05)
        assert threading.active_count() <= threads_before
        con.close()

    def test_completes_within_deadline(self):
        con = duckdb.connect()
        run = CancellableQueryRun(con, timeout_seconds=30)
        result = run.run(lambda: con.execute("SELECT 41 + 1").fetchall())
        assert result == [(42,)]
        con.close()

    def test_no_deadline_runs_to_completion(self):
        con = duckdb.connect()
        run = CancellableQueryRun(con, timeout_seconds=None)
        result = run.run(lambda: con.execute("SELECT 1").fetchall())
        assert result == [(1,)]
        con.close()


class TestCancel:
    def test_cancel_from_another_thread(self):
        """ac-3: an external cancel exercises the same interrupt."""
        con = duckdb.connect()
        run = CancellableQueryRun(con, timeout_seconds=300)

        canceller = threading.Timer(0.4, run.cancel)
        canceller.start()
        start = time.monotonic()
        with pytest.raises(BuildCancelledError):
            run.run(lambda: _run_long(con))
        assert time.monotonic() - start < 10
        assert run.cancelled
        canceller.join()
        con.close()

    def test_cancel_before_run_is_immediate(self):
        con = duckdb.connect()
        run = CancellableQueryRun(con, timeout_seconds=300)
        run.cancel()
        with pytest.raises(BuildCancelledError):
            run.run(lambda: con.execute("SELECT 1").fetchall())
        con.close()

    def test_cancel_after_completion_is_noop(self):
        con = duckdb.connect()
        run = CancellableQueryRun(con, timeout_seconds=30)
        assert run.run(lambda: con.execute("SELECT 1").fetchall()) == [(1,)]
        assert run.cancel() is False  # nothing left to cancel
        con.close()


class TestRegistry:
    def test_register_cancel_unregister(self):
        registry = BuildRunRegistry()
        con = duckdb.connect()
        run = CancellableQueryRun(con, timeout_seconds=300)
        registry.register("ds-1", run)
        assert registry.get("ds-1") is run
        assert registry.cancel("ds-1") is True
        assert run.cancelled
        registry.unregister("ds-1")
        assert registry.get("ds-1") is None
        con.close()

    def test_cancel_unknown_key_returns_false(self):
        registry = BuildRunRegistry()
        assert registry.cancel("nope") is False

    def test_registered_run_cancel_interrupts_live_query(self):
        """End-to-end ac-3: cancel via the registry stops a live query."""
        registry = BuildRunRegistry()
        con = duckdb.connect()
        run = CancellableQueryRun(con, timeout_seconds=300)
        registry.register("ds-live", run)
        canceller = threading.Timer(0.4, lambda: registry.cancel("ds-live"))
        canceller.start()
        with pytest.raises(BuildCancelledError):
            run.run(lambda: _run_long(con))
        canceller.join()
        registry.unregister("ds-live")
        con.close()
