"""Perf Cycle 1 regression tests (spec 8fad8dc6).

Locks in the two behaviours the concurrency fix depends on:
  * T1 — the compute Runtime list offloads its blocking DB call to the
    threadpool, so N concurrent requests run in parallel instead of serializing
    on the event loop.
  * T3 — cluster_capacity fans out its scalar queries with gather and caches the
    result for a short TTL (no repeated 8-query Prometheus fan-out).
"""

import asyncio
import time
import types

import pytest

import services.compute.runtimes as runtimes
import services.compute.metrics_proxy as mp


def _fake_ws(i: int, owner_id: str):
    """A minimal object exposing the attributes _list_runtimes reads."""
    return types.SimpleNamespace(
        id=f"id-{i}", slug=f"slug-{i}", name=f"rt-{i}", status="ready",
        type="development", subdomain=f"sub-{i}", access_tier="internal",
        runtime_id=f"rid-{i}", runtime_name="jupyterlab", cpus=1.0, memory_mb=1024,
        storage_gb=10, namespace=f"catalyst-ws-{i}", created_at=None,
        owner_id=owner_id, owner_name="tester", package_name=None,
        status_message=None, paused_at=None,
        app_command=None, app_port=None, app_health_path=None,
        config_source=None,
    )


@pytest.mark.asyncio
async def test_list_runtimes_offloads_and_parallelizes(monkeypatch):
    """5 concurrent list calls, each with a 100ms blocking DB read, must finish in
    well under the 500ms a serialized event loop would take — proving the sync
    query runs in the threadpool, not on the loop."""
    user = types.SimpleNamespace(id="owner-1", is_super_admin=True)
    blocking_s = 0.1

    class FakeRepo:
        def list_workspaces_for_user(self, uid, is_super_admin=False, include_terminated=False):
            time.sleep(blocking_s)  # blocking psycopg — must be offloaded
            return [_fake_ws(i, user.id) for i in range(3)]

    monkeypatch.setattr(runtimes, "get_repository", lambda: FakeRepo())

    t0 = time.perf_counter()
    results = await asyncio.gather(*[runtimes._list_runtimes(False, user) for _ in range(5)])
    elapsed = time.perf_counter() - t0

    # Correct shape + rows.
    assert len(results) == 5 and all(len(r) == 3 for r in results)
    assert results[0][0]["name"] == "rt-0" and results[0][0]["mine"] is True
    # Parallel: 5×100ms serialized would be ≥500ms; offloaded runs concurrently.
    assert elapsed < 0.35, f"offload did not parallelize (elapsed={elapsed:.3f}s)"


@pytest.mark.asyncio
async def test_cluster_capacity_gathers_and_caches(monkeypatch):
    """First call fans out 8 scalar queries (gather); a second call within the
    TTL returns the cached result without re-querying Prometheus."""
    mp._capacity_cache = None  # reset module cache
    calls = {"n": 0}

    async def fake_scalar(promql):
        calls["n"] += 1
        return 1.0

    monkeypatch.setattr(mp, "_scalar", fake_scalar)

    first = await mp.cluster_capacity()
    assert calls["n"] == 8, "capacity should issue exactly 8 scalar queries"
    assert first["query"] == "cluster_capacity"

    second = await mp.cluster_capacity()
    assert calls["n"] == 8, "second call within TTL must be served from cache"
    assert second is first
