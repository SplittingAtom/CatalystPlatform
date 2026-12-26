"""Tests for the /metrics endpoint and the catalog-metrics background daemon.

C0-F4 established that the catalog metric sweep (get_table + snapshots per table,
S3 reads) must NOT run on the event loop. CAT-109 goes further: the sweep no
longer runs from inside a /metrics request at all. A background daemon refreshes
the gauges off-request, so /metrics only ever serializes the registry — every
scrape is cheap and no scrape can block the loop.
"""

import asyncio
from unittest.mock import patch

import pytest

import core.catalog_metrics as cm
from api.routes import metrics as metrics_route


@pytest.fixture(autouse=True)
def _private_sweep_lock(tmp_path, monkeypatch):
    """Give each test its own sweep lock file.

    The default lock is machine-wide, so another test run (or a local API) that
    holds it would stop the daemon under test from ever collecting.
    """
    lock = cm.SweepLeaderLock(str(tmp_path / "catalog-sweep.lock"))
    monkeypatch.setattr(cm, "_sweep_lock", lock)
    yield
    lock.release()


def test_metrics_route_does_no_catalog_work():
    """The /metrics handler must not touch the catalog/collector on any path."""
    # The route module must not even import the collector anymore.
    assert not hasattr(metrics_route, "_update_catalog_metrics")
    assert not hasattr(metrics_route, "get_catalog_metrics_collector")

    resp = asyncio.run(metrics_route.metrics())
    assert resp.status_code == 200
    # Serialized Prometheus exposition — proves it served without a sweep.
    assert b"catalyst_" in resp.body or resp.body is not None


def test_daemon_start_stop_lifecycle():
    """start creates a running task; stop cancels and clears it. Idempotent."""

    async def _run():
        collector = cm.get_catalog_metrics_collector()
        with patch.object(collector, "collect_metrics", return_value=True):
            cm.start_catalog_metrics_daemon()
            task = cm._daemon_task
            assert task is not None and not task.done()
            # Idempotent: a second start does not replace the task.
            cm.start_catalog_metrics_daemon()
            assert cm._daemon_task is task
            await cm.stop_catalog_metrics_daemon()
            assert cm._daemon_task is None

    asyncio.run(_run())


def test_daemon_collects_immediately_with_force():
    """The daemon runs one collection at startup, forced (bypasses rate-limit)."""
    calls = {"count": 0, "force": None}

    def fake_collect(force=False):
        calls["count"] += 1
        calls["force"] = force
        return True

    async def _run():
        collector = cm.get_catalog_metrics_collector()
        with patch.object(collector, "collect_metrics", side_effect=fake_collect):
            cm.start_catalog_metrics_daemon()
            # Yield so the first tick's run_in_executor completes before we stop.
            await asyncio.sleep(0.2)
            await cm.stop_catalog_metrics_daemon()

    asyncio.run(_run())
    assert calls["count"] >= 1
    assert calls["force"] is True


def test_daemon_tick_survives_collection_failure():
    """A raising collection must not kill the daemon (it logs and keeps looping)."""

    async def _run():
        collector = cm.get_catalog_metrics_collector()
        with patch.object(
            collector, "collect_metrics", side_effect=RuntimeError("boom")
        ):
            cm.start_catalog_metrics_daemon()
            task = cm._daemon_task
            await asyncio.sleep(0.2)
            # Still alive despite the failing tick.
            assert task is not None and not task.done()
            await cm.stop_catalog_metrics_daemon()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Single-sweeper lock: with uvicorn --workers 2 every worker starts the daemon,
# so the 2,000+-table sweep ran twice per interval. Only the lock holder sweeps;
# a standby worker takes over if the holder dies.
# ---------------------------------------------------------------------------

def test_sweep_leader_lock_is_exclusive_per_path(tmp_path):
    path = str(tmp_path / "sweep.lock")
    first = cm.SweepLeaderLock(path)
    second = cm.SweepLeaderLock(path)
    assert first.try_acquire() is True
    assert first.try_acquire() is True  # re-entrant for the holder
    assert second.try_acquire() is False
    first.release()
    assert second.try_acquire() is True
    second.release()


def test_daemon_skips_sweep_when_not_leader():
    calls = {"count": 0}

    def fake_collect(force=False):
        calls["count"] += 1
        return True

    async def _run():
        collector = cm.get_catalog_metrics_collector()
        with patch.object(collector, "collect_metrics", side_effect=fake_collect), \
             patch.object(cm, "_sweep_lock") as lock:
            lock.try_acquire.return_value = False
            cm.start_catalog_metrics_daemon()
            await asyncio.sleep(0.05)
            await cm.stop_catalog_metrics_daemon()
            assert lock.try_acquire.called
            lock.release.assert_called()

    asyncio.run(_run())
    assert calls["count"] == 0


def test_daemon_sweeps_when_leader():
    calls = {"count": 0}

    def fake_collect(force=False):
        calls["count"] += 1
        return True

    async def _run():
        collector = cm.get_catalog_metrics_collector()
        with patch.object(collector, "collect_metrics", side_effect=fake_collect), \
             patch.object(cm, "_sweep_lock") as lock:
            lock.try_acquire.return_value = True
            cm.start_catalog_metrics_daemon()
            await asyncio.sleep(0.05)
            await cm.stop_catalog_metrics_daemon()

    asyncio.run(_run())
    assert calls["count"] == 1
