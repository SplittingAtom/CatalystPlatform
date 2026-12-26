"""CAT-289: DuckDB 2.0 behaviour the platform depends on.

DuckDB 2.0 removed ``fetch_arrow_table()`` / ``.arrow()`` / ``fetch_record_batch()``
from execute() results, halved the default Arrow batch size (1,000,000 ->
131,072 rows), and made a connection refuse (ResourceInUseException) instead of
wait when another thread is using it — including ``close()``. These tests run
the real engine (no mocks for DuckDB itself).
"""

import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import duckdb
import pyarrow as pa
import pytest

from core.duckdb_sandbox import ARROW_MATERIALIZE_BATCH_SIZE, fetch_arrow_table, open_connection
from core.feature_build_runner import BuildTimeoutError, CancellableQueryRun

REPO = Path(__file__).resolve().parents[2]

# A query that runs for seconds on one thread: long enough to be "busy".
_SLOW_SQL = "SELECT sum(hash(a.range * b.range)) FROM range(30000) a, range(30000) b"

ROWS = 300_000  # > the 2.0 default batch (131,072), < the explicit 1M batch
WIDE = pa.table({
    "id": pa.array(range(ROWS), pa.int64()),
    "grp": pa.array([i % 7 for i in range(ROWS)], pa.int32()),
    "name": pa.array([f"n{i}" for i in range(ROWS)]),
})


def _cfg(**overrides):
    base = dict(memory_limit="256MB", threads=1, temp_directory="/tmp",
                max_result_rows=0, streaming_enabled=False)
    base.update(overrides)
    return SimpleNamespace(**base)


def _iceberg_table(arrow: pa.Table) -> MagicMock:
    table = MagicMock()
    schema = MagicMock()
    schema.fields = [SimpleNamespace(name=n) for n in arrow.column_names]
    table.schema.return_value = schema

    def scan(selected_fields=("*",), row_filter=None):
        s = MagicMock()
        cols = arrow.column_names if tuple(selected_fields) == ("*",) else list(selected_fields)
        s.to_arrow.return_value = arrow.select(cols)
        s.count.return_value = arrow.num_rows
        s.selected_fields = tuple(selected_fields)
        return s

    table.scan.side_effect = scan
    return table


@pytest.fixture
def lake():
    catalog = MagicMock()
    catalog.list_namespaces.return_value = ["c.n"]
    catalog.list_tables.return_value = ["t"]
    catalog.get_table.return_value = _iceberg_table(WIDE)
    cfg = _cfg()
    with patch("core.query._get_available_views", return_value={}), \
         patch("core.query._get_fusion_identifiers", return_value={}), \
         patch("core.query.count_only_projection", return_value=None), \
         patch("config.settings.get_duckdb_config", return_value=cfg):
        yield SimpleNamespace(catalog=catalog, cfg=cfg)


def _busy(con):
    """Start _SLOW_SQL on ``con`` in a thread; return (thread, outcome dict)."""
    outcome = {}

    def work():
        try:
            con.execute(_SLOW_SQL).fetchall()
            outcome["result"] = "finished"
        except duckdb.InterruptException:
            outcome["result"] = "interrupted"
        except Exception as e:  # noqa: BLE001 — surfaced by the assertion
            outcome["result"] = repr(e)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    time.sleep(0.3)  # let the query get going
    return thread, outcome


# ------------------------------------------------------ removed APIs ----

class TestNoRemovedArrowApis:
    _REMOVED = re.compile(r"\.fetch_arrow_table\(|\.fetch_record_batch\(|\)\.arrow\(\)|\.fetch_arrow_reader\(")

    def test_platform_code_does_not_call_removed_apis(self):
        offenders = []
        for top in ("core", "api", "services", "config", "models"):
            for path in (REPO / top).rglob("*.py"):
                for n, line in enumerate(path.read_text().splitlines(), 1):
                    if self._REMOVED.search(line):
                        offenders.append(f"{path.relative_to(REPO)}:{n}")
        assert offenders == []

    def test_engine_really_removed_them(self):
        """Guards the premise: if this fails DuckDB was downgraded below 2.0."""
        con = duckdb.connect()
        try:
            assert not hasattr(con.execute("SELECT 1"), "fetch_arrow_table")
        finally:
            con.close()


# ---------------------------------------- materializing call sites -----

class TestMaterializingCallsKeepOneMillionRowBatches:
    def test_constant(self):
        assert ARROW_MATERIALIZE_BATCH_SIZE == 1_000_000

    def test_helper_is_one_batch_without_the_db_api_copy(self):
        """fetch_arrow_table goes through con.sql(): execute()-based Arrow output
        warns about (and makes) an extra copy of every row in 2.0."""
        import warnings

        con = duckdb.connect()
        try:
            con.register("w", WIDE)
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                result = fetch_arrow_table(con, "SELECT * FROM w WHERE id >= ? ORDER BY id", [0])
                big = fetch_arrow_table(con, "SELECT range FROM range(3000000)")
            assert result.equals(WIDE)
            # Chunking follows the parallel pipeline; batch_size is the upper
            # bound and is honoured (the 2.0 default would give 131,072-row batches).
            assert [b.num_rows for b in big.to_batches()] == [1_000_000] * 3
            assert fetch_arrow_table(con, "SELECT count(*) AS n FROM w").column("n").to_pylist() == [ROWS]
        finally:
            con.close()

    def test_helper_after_a_partial_fetch_on_the_same_connection(self):
        """query_sql_paginated's shape: a scalar fetch, then the Arrow page."""
        from core.query import _first_row

        con = duckdb.connect()
        try:
            con.register("w", WIDE)
            assert _first_row(con, "SELECT count(*) FROM w") == (ROWS,)
            assert fetch_arrow_table(con, "SELECT * FROM w LIMIT 3").num_rows == 3
        finally:
            con.close()

    def test_premise_partial_fetch_blocks_sql(self):
        """Why _first_row drains: an undrained fetchone() blocks con.sql()."""
        con = duckdb.connect()
        try:
            con.register("w", WIDE)
            con.execute("SELECT id FROM w").fetchone()
            with pytest.raises(duckdb.ResourceInUseException):
                con.sql("SELECT 1").fetchall()
        finally:
            con.close()

    def test_query_sql_returns_identical_table(self, lake):
        from core.query import query_sql

        result = query_sql(lake.catalog, "SELECT id, grp, name FROM c.n.t ORDER BY id")
        assert result.num_rows == ROWS
        assert result.equals(WIDE)

    def test_hot_tier_read_returns_identical_rows(self, tmp_path):
        """A persistent table scans per row group, so chunking follows storage
        (not the batch size); the content must be unchanged."""
        from core.fusion_hot_tier import FusionHotTier

        tier = FusionHotTier(str(tmp_path))
        tier.create_table([{"name": "id", "type": "long"}, {"name": "name", "type": "string"}])
        tier.insert_rows(WIDE.select(["id", "name"]))
        result = tier.read_all_as_arrow()
        assert result.num_rows == ROWS
        assert max(b.num_rows for b in result.to_batches()) <= ARROW_MATERIALIZE_BATCH_SIZE
        assert result.sort_by("id").column("name").equals(WIDE.column("name"))


# ------------------------------------------------- pagination ---------

class TestPaginatedOnDuckDB2:
    def test_count_then_page_on_the_same_connection(self, lake):
        from core.query import query_sql_paginated

        page, total = query_sql_paginated(
            lake.catalog, "SELECT id, name FROM c.n.t", limit=5, offset=10,
            sort_column="id", sort_direction="desc",
        )
        assert total == ROWS
        assert page.column("id").to_pylist() == list(range(ROWS - 11, ROWS - 16, -1))

    def test_invalid_sort_column_still_reported(self, lake):
        from core.query import query_sql_paginated

        with pytest.raises(ValueError, match="Invalid sort column"):
            query_sql_paginated(lake.catalog, "SELECT id FROM c.n.t", sort_column="nope")

    def test_column_stats_mixes_partial_and_full_fetches(self, lake):
        from core.query import query_column_stats

        stats = query_column_stats(lake.catalog, "SELECT grp FROM c.n.t", "grp")
        assert stats["count"] == ROWS


# ------------------------------------------- cross-thread / interrupt -

class TestCrossThread:
    def test_premise_busy_connection_refuses_other_threads(self):
        con = duckdb.connect()
        con.execute("SET threads=1")
        thread, outcome = _busy(con)
        try:
            with pytest.raises(duckdb.ResourceInUseException):
                con.execute("SELECT 1").fetchall()
            assert con.cursor().execute("SELECT 1").fetchall() == [(1,)]
        finally:
            con.interrupt()
            thread.join(10)
            con.close()
        assert outcome["result"] == "interrupted"

    def test_interrupt_from_another_thread_is_allowed(self):
        con = duckdb.connect()
        con.execute("SET threads=1")
        thread, outcome = _busy(con)
        con.interrupt()
        thread.join(10)
        assert outcome["result"] == "interrupted"
        assert con.execute("SELECT 1").fetchall() == [(1,)]  # reusable afterwards
        con.close()

    def test_sandboxed_close_while_busy_interrupts_and_closes(self):
        with patch("config.settings.get_duckdb_config", return_value=_cfg()):
            con = open_connection()
        thread, outcome = _busy(con)
        con.close()  # must not raise even though another thread is mid-query
        thread.join(10)
        assert not thread.is_alive()
        assert outcome["result"] in ("interrupted", "finished") or "closed" in outcome["result"].lower()
        assert con.closed
        with pytest.raises(duckdb.ConnectionException):
            con.raw.execute("SELECT 1")
        assert not Path(con.spill_dir).exists()

    def test_cancellable_run_timeout_on_real_engine(self):
        with patch("config.settings.get_duckdb_config", return_value=_cfg()):
            con = open_connection()
        run = CancellableQueryRun(con, timeout_seconds=0.3)
        with pytest.raises(BuildTimeoutError):
            run.run(lambda: fetch_arrow_table(con, _SLOW_SQL))
        con.close()  # the worker is gone; closing must be clean
        assert con.closed

    def test_cancellable_run_cancel_from_watchdog_thread(self):
        from core.feature_build_runner import BuildCancelledError

        with patch("config.settings.get_duckdb_config", return_value=_cfg()):
            con = open_connection()
        run = CancellableQueryRun(con, timeout_seconds=30)
        threading.Timer(0.3, run.cancel).start()
        with pytest.raises(BuildCancelledError):
            run.run(lambda: fetch_arrow_table(con, _SLOW_SQL))
        con.close()
        assert con.closed

    def test_feature_build_on_a_worker_thread_then_close_on_caller(self):
        """The builder pattern: connection opened on the caller thread, used on
        CancellableQueryRun's worker, closed back on the caller."""
        with patch("config.settings.get_duckdb_config", return_value=_cfg()):
            con = open_connection()
        con.register("w", WIDE)
        run = CancellableQueryRun(con, timeout_seconds=30)
        result = run.run(lambda: fetch_arrow_table(con, "SELECT * FROM w ORDER BY id"))
        assert result.equals(WIDE)
        con.close()
