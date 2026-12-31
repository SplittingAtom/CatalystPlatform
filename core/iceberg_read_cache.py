"""Per-process read cache for immutable Iceberg files on the pyiceberg path (CAT-270).

The DuckDB query path reads data files, manifests and metadata JSON from the
single MinIO box through pyiceberg on every query. With several query workers
the shared MinIO request rate/bandwidth becomes the ceiling (workers idle on
I/O). Iceberg never rewrites a path — each commit writes new files — so the
bytes of a path are valid forever and can be served from memory.

:class:`CachingFsspecFileIO` is a drop-in ``py-io-impl`` for the catalogs: its
``new_input`` returns an input file that serves whole files up to
``ICEBERG_READ_CACHE_MAX_FILE_MB`` from a byte-bounded LRU shared by the
process (``ICEBERG_READ_CACHE_MB``; 0 disables). Bigger files stream from
storage as before. Writes and deletes go straight to the underlying FileIO.
"""

from __future__ import annotations

import logging
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Optional

import pyarrow as pa
from pyiceberg.io import InputFile, InputStream
from pyiceberg.io.fsspec import FsspecFileIO

from core import s3_compat

logger = logging.getLogger(__name__)

# Every catalog takes its FileIO from this module, so this runs before any S3 session is made.
s3_compat.install()

CACHE_MB_ENV = "ICEBERG_READ_CACHE_MB"
MAX_FILE_MB_ENV = "ICEBERG_READ_CACHE_MAX_FILE_MB"
DEFAULT_MAX_FILE_MB = 64
MIB = 1024 * 1024


def _env_int(name: str, default: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.error("Invalid %s=%r; using %d", name, raw, default)
        return default
    if not 0 <= value <= maximum:
        logger.error("Out-of-range %s=%r; using %d", name, raw, default)
        return default
    return value


@dataclass(frozen=True)
class CacheStats:
    budget_bytes: int
    bytes: int
    entries: int
    hits: int
    misses: int
    bypassed: int


class ReadCache:
    """Thread-safe whole-file LRU bounded by total bytes."""

    def __init__(self, budget_bytes: int, max_file_bytes: int):
        self.budget = budget_bytes
        self.max_file = min(max_file_bytes, budget_bytes)
        self._files: "OrderedDict[str, bytes]" = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()
        self._loading: dict[str, threading.Lock] = {}
        self.hits = self.misses = self.bypassed = 0

    def get(self, key: str) -> Optional[bytes]:
        with self._lock:
            data = self._files.get(key)
            if data is not None:
                self._files.move_to_end(key)
                self.hits += 1
            return data

    def put(self, key: str, data: bytes) -> None:
        if len(data) > self.max_file:
            return
        with self._lock:
            if key in self._files:
                return
            self._files[key] = data
            self._bytes += len(data)
            while self._bytes > self.budget and self._files:
                _, evicted = self._files.popitem(last=False)
                self._bytes -= len(evicted)

    def loading_lock(self, key: str) -> threading.Lock:
        """Per-key lock so concurrent misses for one file fetch it once."""
        with self._lock:
            return self._loading.setdefault(key, threading.Lock())

    def release_loading(self, key: str) -> None:
        with self._lock:
            self._loading.pop(key, None)

    def record_miss(self) -> None:
        with self._lock:
            self.misses += 1

    def record_bypass(self) -> None:
        with self._lock:
            self.bypassed += 1

    def stats(self) -> CacheStats:
        with self._lock:
            return CacheStats(self.budget, self._bytes, len(self._files), self.hits, self.misses, self.bypassed)


_GLOBAL: Optional[ReadCache] = None
_GLOBAL_LOCK = threading.Lock()
_CONFIGURED = False


def global_cache() -> Optional[ReadCache]:
    """The process cache, sized from the environment on first use (None = off)."""
    global _GLOBAL, _CONFIGURED
    with _GLOBAL_LOCK:
        if not _CONFIGURED:
            budget_mb = _env_int(CACHE_MB_ENV, 0, 64 * 1024)
            max_file_mb = _env_int(MAX_FILE_MB_ENV, DEFAULT_MAX_FILE_MB, 64 * 1024)
            if budget_mb > 0:
                _GLOBAL = ReadCache(budget_mb * MIB, max_file_mb * MIB)
                logger.info("Iceberg read cache enabled: %d MiB (files up to %d MiB)", budget_mb, max_file_mb)
            _CONFIGURED = True
        return _GLOBAL


def io_impl() -> str:
    """The ``py-io-impl`` the catalogs should use."""
    if global_cache() is not None:
        return "core.iceberg_read_cache.CachingFsspecFileIO"
    return "pyiceberg.io.fsspec.FsspecFileIO"


class CachedInputFile(InputFile):
    """Serves an immutable file from the cache, loading it whole on first use."""

    def __init__(self, inner: InputFile, cache: ReadCache):
        super().__init__(inner.location)
        self._inner = inner
        self._cache = cache

    def __len__(self) -> int:
        data = self._cache.get(self.location)
        return len(data) if data is not None else len(self._inner)

    def exists(self) -> bool:
        return self._inner.exists()

    def open(self, seekable: bool = True) -> InputStream:
        data = self._cache.get(self.location)
        if data is not None:
            return pa.BufferReader(data)
        lock = self._cache.loading_lock(self.location)
        with lock:
            data = self._cache.get(self.location)  # another thread may have loaded it
            if data is None:
                if len(self._inner) > self._cache.max_file:
                    self._cache.record_bypass()
                    self._cache.release_loading(self.location)
                    return self._inner.open(seekable)
                self._cache.record_miss()
                with self._inner.open(seekable) as stream:
                    data = stream.read()
                self._cache.put(self.location, data)
        self._cache.release_loading(self.location)
        return pa.BufferReader(data)


class CachingFsspecFileIO(FsspecFileIO):
    """FsspecFileIO whose reads go through the process read cache."""

    def new_input(self, location: str) -> InputFile:
        inner = super().new_input(location)
        cache = global_cache()
        return CachedInputFile(inner, cache) if cache is not None else inner
