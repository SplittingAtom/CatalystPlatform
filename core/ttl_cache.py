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
from typing import Callable, Generic, Optional, TypeVar

T = TypeVar("T")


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
