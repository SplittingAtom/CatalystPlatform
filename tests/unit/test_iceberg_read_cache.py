"""Read cache for immutable Iceberg files on the pyiceberg path (CAT-270)."""

import threading

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import core.iceberg_read_cache as rc
from core.iceberg_read_cache import CachedInputFile, ReadCache


class FakeInput:
    """Minimal pyiceberg InputFile stand-in that counts storage reads."""

    def __init__(self, location: str, data: bytes):
        self.location, self.data = location, data
        self.opens = 0
        self.lens = 0

    def __len__(self):
        self.lens += 1
        return len(self.data)

    def exists(self):
        return True

    def open(self, seekable=True):
        self.opens += 1
        return pa.BufferReader(self.data)


def test_hit_after_miss_serves_same_bytes():
    cache = ReadCache(1 << 20, 1 << 20)
    inner = FakeInput("s3://b/t/data/a.parquet", b"0123456789")
    f = CachedInputFile(inner, cache)
    assert f.open().read() == b"0123456789"
    assert f.open().read() == b"0123456789"
    assert inner.opens == 1
    s = cache.stats()
    assert (s.hits, s.misses, s.entries) == (1, 1, 1)


def test_oversize_files_bypass_the_cache():
    cache = ReadCache(1 << 20, 4)
    inner = FakeInput("s3://b/t/data/big.parquet", b"0123456789")
    f = CachedInputFile(inner, cache)
    f.open().read()
    f.open().read()
    assert inner.opens == 2 and cache.stats().entries == 0 and cache.stats().bypassed == 2


def test_budget_evicts_least_recently_used():
    cache = ReadCache(25, 10)
    for name in "abc":
        CachedInputFile(FakeInput(f"s3://b/{name}", b"x" * 10), cache).open().read()
    s = cache.stats()
    assert s.bytes <= 25 and s.entries == 2
    assert cache.get("s3://b/a") is None and cache.get("s3://b/c") is not None


def test_concurrent_misses_fetch_once():
    cache = ReadCache(1 << 20, 1 << 20)
    inner = FakeInput("s3://b/t/data/c.parquet", b"payload")
    results = []

    def reader():
        results.append(CachedInputFile(inner, cache).open().read())

    threads = [threading.Thread(target=reader) for _ in range(16)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results == [b"payload"] * 16 and inner.opens == 1


def test_parquet_read_from_cache_matches_direct(tmp_path):
    table = pa.table({"id": list(range(1000)), "v": [i * 0.5 for i in range(1000)]})
    path = tmp_path / "f.parquet"
    pq.write_table(table, path)
    data = path.read_bytes()
    cache = ReadCache(1 << 24, 1 << 24)
    f = CachedInputFile(FakeInput(f"file://{path}", data), cache)
    f.open().read()  # warm
    assert pq.read_table(f.open(), columns=["v"]).equals(table.select(["v"]))


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv(rc.CACHE_MB_ENV, raising=False)
    monkeypatch.setattr(rc, "_CONFIGURED", False)
    monkeypatch.setattr(rc, "_GLOBAL", None)
    assert rc.global_cache() is None
    assert rc.io_impl() == "pyiceberg.io.fsspec.FsspecFileIO"


def test_enabled_from_env(monkeypatch):
    monkeypatch.setenv(rc.CACHE_MB_ENV, "16")
    monkeypatch.setenv(rc.MAX_FILE_MB_ENV, "2")
    monkeypatch.setattr(rc, "_CONFIGURED", False)
    monkeypatch.setattr(rc, "_GLOBAL", None)
    cache = rc.global_cache()
    assert cache.budget == 16 * rc.MIB and cache.max_file == 2 * rc.MIB
    assert rc.io_impl() == "core.iceberg_read_cache.CachingFsspecFileIO"


def test_end_to_end_pyiceberg_scan_through_caching_io(tmp_path, monkeypatch):
    """A real pyiceberg table read via CachingFsspecFileIO hits the cache on re-read."""
    from pyiceberg.catalog.sql import SqlCatalog

    monkeypatch.setattr(rc, "_CONFIGURED", True)
    monkeypatch.setattr(rc, "_GLOBAL", ReadCache(1 << 26, 1 << 24))
    cat = SqlCatalog(
        "t", uri=f"sqlite:///{tmp_path}/c.db", warehouse=f"file://{tmp_path}/wh",
        **{"py-io-impl": "core.iceberg_read_cache.CachingFsspecFileIO"},
    )
    cat.create_namespace(("lake", "demo"))
    schema = pa.schema([pa.field("id", pa.int64(), nullable=False), pa.field("name", pa.string())])
    tbl = cat.create_table(("lake", "demo", "t"), schema=schema)
    tbl.append(pa.table({"id": [1, 2, 3], "name": ["a", "b", "c"]}).cast(schema))
    tbl = cat.load_table(("lake", "demo", "t"))
    first = tbl.scan().to_arrow()
    misses_after_first = rc._GLOBAL.stats().misses
    second = tbl.scan().to_arrow()
    assert first.equals(second) and first.num_rows == 3
    s = rc._GLOBAL.stats()
    assert s.hits > 0 and s.misses == misses_after_first, s
