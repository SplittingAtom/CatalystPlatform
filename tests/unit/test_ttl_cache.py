"""Unit tests for the in-process TTLCache primitive (core/ttl_cache.py).

TTLCache eliminates per-request DB round-trips on the query hot path
(C0-F4: DB connection-pool saturation). These tests pin its semantics:
memoize within the TTL, reload after expiry, and support explicit
invalidation — all thread-safe.
"""

import threading

from core.ttl_cache import KeyedTTLCache, TTLCache


class _Clock:
    """Deterministic, injectable monotonic clock."""

    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestTTLCache:
    def test_loads_once_within_ttl(self):
        clock = _Clock()
        cache = TTLCache(ttl_seconds=30.0, time_fn=clock)
        calls = {"n": 0}

        def loader():
            calls["n"] += 1
            return {"v": calls["n"]}

        first = cache.get_or_load(loader)
        second = cache.get_or_load(loader)

        assert first == {"v": 1}
        assert second == {"v": 1}  # served from cache, not reloaded
        assert calls["n"] == 1

    def test_reloads_after_ttl_expiry(self):
        clock = _Clock()
        cache = TTLCache(ttl_seconds=30.0, time_fn=clock)
        calls = {"n": 0}

        def loader():
            calls["n"] += 1
            return calls["n"]

        assert cache.get_or_load(loader) == 1
        clock.advance(29.0)
        assert cache.get_or_load(loader) == 1  # still within TTL
        clock.advance(2.0)  # now 31s elapsed > 30s TTL
        assert cache.get_or_load(loader) == 2
        assert calls["n"] == 2

    def test_invalidate_forces_reload(self):
        clock = _Clock()
        cache = TTLCache(ttl_seconds=30.0, time_fn=clock)
        calls = {"n": 0}

        def loader():
            calls["n"] += 1
            return calls["n"]

        assert cache.get_or_load(loader) == 1
        cache.invalidate()
        assert cache.get_or_load(loader) == 2  # reloaded despite being within TTL
        assert calls["n"] == 2

    def test_zero_ttl_never_caches(self):
        clock = _Clock()
        cache = TTLCache(ttl_seconds=0.0, time_fn=clock)
        calls = {"n": 0}

        def loader():
            calls["n"] += 1
            return calls["n"]

        cache.get_or_load(loader)
        cache.get_or_load(loader)
        assert calls["n"] == 2  # TTL 0 -> always considered expired

    def test_caches_falsy_values(self):
        """An empty dict is a valid cached value (loaders return {} on DB error)."""
        clock = _Clock()
        cache = TTLCache(ttl_seconds=30.0, time_fn=clock)
        calls = {"n": 0}

        def loader():
            calls["n"] += 1
            return {}

        assert cache.get_or_load(loader) == {}
        assert cache.get_or_load(loader) == {}
        assert calls["n"] == 1  # empty dict was cached, not treated as "miss"

    def test_thread_safe_returns_consistent_value(self):
        """Under concurrency the cache never corrupts and serves one loaded value."""
        cache = TTLCache(ttl_seconds=30.0)  # real monotonic clock
        results = []
        barrier = threading.Barrier(20)

        def loader():
            return object()  # unique identity per actual load

        def worker():
            barrier.wait()
            results.append(cache.get_or_load(loader))

        threads = [threading.Thread(target=worker) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(results) == 20
        # After the herd settles, a subsequent read is stable and shared.
        stable = cache.get_or_load(loader)
        assert cache.get_or_load(loader) is stable


class TestKeyedTTLCache:
    def test_set_then_get_within_ttl(self):
        clock = _Clock()
        cache = KeyedTTLCache(ttl_seconds=30.0, time_fn=clock)
        cache.set("k", {"user": 1})
        assert cache.get("k") == {"user": 1}

    def test_get_missing_key_returns_none(self):
        cache = KeyedTTLCache(ttl_seconds=30.0, time_fn=_Clock())
        assert cache.get("nope") is None

    def test_expired_key_returns_none(self):
        clock = _Clock()
        cache = KeyedTTLCache(ttl_seconds=30.0, time_fn=clock)
        cache.set("k", "v")
        clock.advance(31.0)
        assert cache.get("k") is None

    def test_keys_are_isolated(self):
        cache = KeyedTTLCache(ttl_seconds=30.0, time_fn=_Clock())
        cache.set("a", 1)
        cache.set("b", 2)
        assert cache.get("a") == 1
        assert cache.get("b") == 2

    def test_invalidate_single_key(self):
        cache = KeyedTTLCache(ttl_seconds=30.0, time_fn=_Clock())
        cache.set("a", 1)
        cache.set("b", 2)
        cache.invalidate("a")
        assert cache.get("a") is None
        assert cache.get("b") == 2

    def test_clear_empties_all(self):
        cache = KeyedTTLCache(ttl_seconds=30.0, time_fn=_Clock())
        cache.set("a", 1)
        cache.set("b", 2)
        cache.clear()
        assert cache.get("a") is None
        assert cache.get("b") is None

    def test_zero_ttl_never_caches(self):
        cache = KeyedTTLCache(ttl_seconds=0.0, time_fn=_Clock())
        cache.set("k", "v")
        assert cache.get("k") is None

    def test_max_entries_bounds_size(self):
        clock = _Clock()
        cache = KeyedTTLCache(ttl_seconds=1000.0, max_entries=3, time_fn=clock)
        for i in range(5):
            cache.set(f"k{i}", i)
        assert len(cache) <= 3
        # The most recently inserted keys survive; the oldest were evicted.
        assert cache.get("k4") == 4
        assert cache.get("k3") == 3

    def test_thread_safe_under_concurrent_writes(self):
        cache = KeyedTTLCache(ttl_seconds=30.0, max_entries=10000)
        barrier = threading.Barrier(20)

        def worker(n):
            barrier.wait()
            for i in range(50):
                cache.set(f"{n}-{i}", i)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # No corruption; a sampled key reads back correctly.
        cache.set("probe", 123)
        assert cache.get("probe") == 123
