"""Incremental schedule state + single-runner (CAT-162, spec §3.1, D8)."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import polars as pl
import pytest

from core.scheduler.incremental import (
    advance_watermark,
    apply_watermark_filter,
    build_time_window,
    cas_update_job_state,
    filter_file_ledger,
    job_lock_key,
    ledger_entries_for,
)


class TestLockKey:
    def test_stable_and_64bit(self):
        jid = UUID("12345678-1234-5678-1234-567812345678")
        k1, k2 = job_lock_key(jid), job_lock_key(str(jid))
        assert k1 == k2
        assert -(2**63) <= k1 < 2**63

    def test_distinct_jobs_distinct_keys(self):
        assert job_lock_key(uuid4()) != job_lock_key(uuid4())


class TestTimeWindow:
    def test_first_run_uses_window_seconds_back(self):
        now = datetime(2026, 8, 8, 12, 0, tzinfo=timezone.utc)
        start, end = build_time_window({}, window_seconds=3600, overlap_seconds=300, now=now)
        assert end == now
        assert start == now - timedelta(seconds=3600)

    def test_subsequent_run_overlaps_from_window_end(self):
        now = datetime(2026, 8, 8, 12, 0, tzinfo=timezone.utc)
        state = {"window_end": "2026-08-08T11:00:00+00:00"}
        start, end = build_time_window(state, window_seconds=3600, overlap_seconds=300, now=now)
        assert end == now
        assert start == datetime(2026, 8, 8, 10, 55, tzinfo=timezone.utc)


class TestFileLedger:
    def test_skips_processed_reprocesses_changed(self, tmp_path):
        a = tmp_path / "a.csv"; a.write_text("id\n1\n")
        b = tmp_path / "b.csv"; b.write_text("id\n2\n")
        c = tmp_path / "c.csv"; c.write_text("id\n3\n")

        ledger = {
            str(a): {"mtime": a.stat().st_mtime, "size": a.stat().st_size},
            str(b): {"mtime": b.stat().st_mtime - 100, "size": b.stat().st_size},
        }
        todo, skipped = filter_file_ledger([a, b, c], ledger)
        todo_names = [p.name for p in todo]
        assert todo_names == ["b.csv", "c.csv"]  # b changed, c new
        assert [s.name for s in skipped] == ["a.csv"]

    def test_entries_capture_mtime_and_size(self, tmp_path):
        f = tmp_path / "x.csv"; f.write_text("id\n1\n")
        entries = ledger_entries_for([f])
        assert str(f) in entries
        assert entries[str(f)]["size"] == f.stat().st_size


class TestWatermark:
    def test_filter_and_advance(self):
        df = pl.DataFrame({
            "ts": ["2026-01-01", "2026-01-02", "2026-01-03"],
            "v": [1, 2, 3],
        })
        filtered = apply_watermark_filter(df, "ts", "2026-01-01")
        assert filtered.height == 2  # strictly greater
        assert advance_watermark(filtered, "ts", "2026-01-01") == "2026-01-03"

    def test_no_previous_watermark_keeps_all(self):
        df = pl.DataFrame({"ts": [1, 2], "v": ["a", "b"]})
        assert apply_watermark_filter(df, "ts", None).height == 2
        assert advance_watermark(df, "ts", None) == 2

    def test_hold_when_empty(self):
        df = pl.DataFrame({"ts": [], "v": []})
        assert advance_watermark(df, "ts", "prev") == "prev"

    def test_missing_column_raises(self):
        df = pl.DataFrame({"v": [1]})
        with pytest.raises(ValueError, match="nope"):
            apply_watermark_filter(df, "nope", None)


class TestCasUpdate:
    def _conn(self, rowcount):
        conn = MagicMock()
        cur = MagicMock()
        cur.rowcount = rowcount
        conn.cursor.return_value.__enter__ = MagicMock(return_value=cur)
        conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        return conn, cur

    def test_success_increments_version(self):
        conn, cur = self._conn(rowcount=1)
        with patch("core.scheduler.incremental._connect", return_value=conn):
            ok = cas_update_job_state("uri", uuid4(), {"k": 1}, read_version=3)
        assert ok is True
        sql = cur.execute.call_args.args[0]
        assert "state_version = state_version + 1" in sql
        assert "state_version = %s" in sql
        conn.commit.assert_called_once()

    def test_stale_version_rejected(self):
        conn, cur = self._conn(rowcount=0)
        with patch("core.scheduler.incremental._connect", return_value=conn):
            ok = cas_update_job_state("uri", uuid4(), {"k": 1}, read_version=3)
        assert ok is False


class TestExecutorWiring:
    def test_time_window_injected_into_application_config(self):
        """execute_ingestion_job passes the planned window to the connector
        and advances window_end only after the commit."""
        from core.scheduler.executors import execute_ingestion_job
        from tests.unit.test_ingestion_events import _make_job

        job = _make_job({
            "source_type": "application",
            "app_name": "home_assistant",
            "app_url": "http://ha.local:8123",
            "app_token": "t",
            "app_endpoint": "history",
            "target_table": "cat.ns.ha",
            "write_mode": "upsert",
            "incremental": {
                "strategy": "time_window",
                "window_seconds": 3600,
                "overlap_seconds": 300,
            },
        })

        seen_config = {}

        def fake_app_ingest(config):
            seen_config.update(config)
            return pl.DataFrame({
                "entity_id": ["e1"], "state": ["on"],
                "last_changed": ["2026-08-08T00:00:00"],
                "last_updated": ["2026-08-08T00:00:00"],
            })

        with patch("core.scheduler.executors._ingest_from_application", side_effect=fake_app_ingest), \
             patch("core.scheduler.executors._load_job_state", return_value=({}, 0)), \
             patch("core.scheduler.executors._store_job_state") as mock_store, \
             patch("core.scheduler.executors._write_results_to_table") as mock_write, \
             patch("core.ingestion.publish_ingestion_event"):
            mock_write.return_value = MagicMock(
                warnings=[], rows_updated=None, rows_inserted=None,
                rejected_rows=None, rejects_persist_failed=False, rows=1,
            )
            result = execute_ingestion_job(job)

        assert result.success is True
        assert "_window_start" in seen_config
        assert "_window_end" in seen_config
        # state advanced to the planned window end after commit
        stored = mock_store.call_args.args
        assert stored[1]["window_end"] == seen_config["_window_end"]
        assert result.output["incremental"]["strategy"] == "time_window"


class TestWatermarkTemporalCoercion:
    def test_iso_string_watermark_vs_datetime_column(self):
        """State round-trips watermarks as ISO strings; temporal columns
        must still filter (found live at Gate 3)."""
        from datetime import datetime as dt

        df = pl.DataFrame({
            "at": [dt(2026, 8, 1), dt(2026, 8, 2), dt(2026, 8, 3)],
            "v": [1, 2, 3],
        })
        out = apply_watermark_filter(df, "at", "2026-08-02T00:00:00")
        assert out.height == 1
        assert advance_watermark(out, "at", None) == "2026-08-03T00:00:00"
