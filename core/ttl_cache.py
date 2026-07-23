"""Thread-safe, in-process TTL cache for hot-path metadata lookups.

Motivation (C0-F4): the query hot path opened a fresh DB connection on *every*
request to fetch slowly-changing metadata (available views, fusion identifiers).
Under concurrent load this exhausts the small DB connection pool
(``DB_POOL_MAX``), so requests queue on the pool acquisition timeout and the
whole pod stalls. Caching that metadata for a short, config-driven TTL removes
the per-request DB round-trip while keeping staleness bounded.

The cache is deliberately tiny: a single value behind a TTL, guarded by a lock.
The loader runs *outside* the lock so a slow DB fetch never serializes every
caller (which would re-create the pool contention we are trying to remove); at
worst a brief thundering herd reloads once per TTL boundary. Callers must treat
the returned object as read-only — it is shared, not copied.
"""

import threading
import time
from typing import Callable, Generic, Hashable, Optional, TypeVar

T = TypeVar("T")
K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


class TTLCache(Generic[T]):
    """Memoize a single value for ``ttl_seconds``, then reload on next access."""

    def __init__(
        self,
        ttl_seconds: float,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._time = time_fn
        self._lock = threading.Lock()
        self._value: Optional[T] = None
        self._expires_at: float = 0.0
        self._has_value = False

    def get_or_load(self, loader: Callable[[], T]) -> T:
        """Return the cached value, or call ``loader`` if missing/expired.

        A TTL of ``0`` (or less) disables caching: every call reloads.
        """
        now = self._time()
        with self._lock:
            if self._has_value and self._ttl > 0 and now < self._expires_at:
                return self._value  # type: ignore[return-value]

        # Load outside the lock: never hold the lock across a DB fetch.
        value = loader()

        with self._lock:
            self._value = value
            self._expires_at = self._time() + self._ttl
            self._has_value = True
        return value

    def invalidate(self) -> None:
        """Drop the cached value so the next access reloads."""
        with self._lock:
            self._has_value = False
            self._value = None
            self._expires_at = 0.0


class KeyedTTLCache(Generic[K, V]):
    """A bounded, thread-safe per-key TTL cache.

    Unlike :class:`TTLCache` (one value), this maps many keys to values, each
    expiring ``ttl_seconds`` after it was set. Used to memoize per-token / per-key
    auth resolutions (C0-F4). Only *positive* results should be stored — callers
    must never cache a failed authentication.

    ``max_entries`` bounds memory: an unbounded cache keyed by caller-supplied
    tokens would be a denial-of-service vector, so inserts past the cap evict the
    oldest entries (insertion order). A TTL of ``0`` (or less) disables caching.
    """

    def __init__(
        self,
        ttl_seconds: float,
        max_entries: int = 10000,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._max = max(1, max_entries)
        self._time = time_fn
        self._lock = threading.Lock()
        # key -> (expires_at, value); dict preserves insertion order for eviction.
        self._store: "dict[K, tuple[float, V]]" = {}

    def get(self, key: K) -> Optional[V]:
        """Return the cached value for ``key``, or ``None`` if missing/expired."""
        if self._ttl <= 0:
            return None
        now = self._time()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if now >= expires_at:
                self._store.pop(key, None)
                return None
            return value

    def set(self, key: K, value: V) -> None:
        """Cache ``value`` under ``key`` for the TTL. No-op when caching is disabled."""
        if self._ttl <= 0:
            return
        with self._lock:
            if key not in self._store and len(self._store) >= self._max:
                self._evict_locked()
            self._store[key] = (self._time() + self._ttl, value)

    def invalidate(self, key: K) -> None:
        """Drop a single key (e.g. on logout / key revocation)."""
        with self._lock:
            self._store.pop(key, None)

    def clear(self) -> None:
        """Drop all entries."""
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)

    def _evict_locked(self) -> None:
        """Evict expired entries first; if none, evict the oldest-inserted key."""
        now = self._time()
        expired = [k for k, (exp, _) in self._store.items() if now >= exp]
        if expired:
            for k in expired:
                self._store.pop(k, None)
            return
        # Nothing expired — drop the oldest-inserted entry (first key).
        oldest = next(iter(self._store), None)
        if oldest is not None:
            self._store.pop(oldest, None)
