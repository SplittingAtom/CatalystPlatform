"""Tests for the READ-ONLY get_table cache (T4 / CAT-107).

Loading an Iceberg table does DB lookups + a pyiceberg load_table that reads
metadata.json from S3/MinIO. Under load those slow reads saturate the request
threadpool and stall the whole pod (C0-F4). get_table(use_cache=True) memoizes the
loaded table on READ paths; writers must never use the cache (a cached table is a
point-in-time snapshot — committing against a stale one is unsafe), and writes
invalidate. These tests pin exactly that.
"""

from unittest.mock import patch

import pytest

from core.catalog import Catalog, _get_shared_table_cache


def _catalog():
    return Catalog()


@pytest.fixture(autouse=True)
def _clean_table_cache():
    """The table cache is PROCESS-WIDE — one object shared by every Catalog
    instance — so isolation has to be asked for rather than assumed."""
    _get_shared_table_cache().clear()
    yield
    _get_shared_table_cache().clear()


class TestGetTableCache:
    def test_use_cache_true_memoizes(self):
        cat = _catalog()
        with patch.object(cat, "_load_table", side_effect=lambda tid: f"table:{tid}") as loader:
            a = cat.get_table("c.n.t", use_cache=True)
            b = cat.get_table("c.n.t", use_cache=True)
        assert a == "table:c.n.t" and b == "table:c.n.t"
        assert loader.call_count == 1  # loaded once, served from cache the 2nd time

    def test_default_never_caches_writer_safety(self):
        """Default (use_cache=False) must always load fresh — writers rely on this."""
        cat = _catalog()
        with patch.object(cat, "_load_table", side_effect=lambda tid: object()) as loader:
            first = cat.get_table("c.n.t")
            second = cat.get_table("c.n.t")
        assert first is not second  # fresh object each time
        assert loader.call_count == 2

    def test_writer_uncached_after_reader_cached(self):
        """Even if a reader cached the table, the default writer path loads fresh."""
        cat = _catalog()
        with patch.object(cat, "_load_table", side_effect=lambda tid: object()) as loader:
            cat.get_table("c.n.t", use_cache=True)  # reader populates cache
            writer_table = cat.get_table("c.n.t")   # writer path, default
            reader_again = cat.get_table("c.n.t", use_cache=True)
        # writer got a fresh load; reader still served the original cached instance
        assert loader.call_count == 2
        assert writer_table is not reader_again

    def test_invalidate_single_table(self):
        cat = _catalog()
        with patch.object(cat, "_load_table", side_effect=lambda tid: f"v:{tid}") as loader:
            cat.get_table("c.n.t", use_cache=True)
            cat.invalidate_table_cache("c.n.t")
            cat.get_table("c.n.t", use_cache=True)
        assert loader.call_count == 2  # reloaded after invalidation

    def test_write_invalidation_makes_new_snapshot_visible(self):
        """After a write invalidates, the next read sees the new table state."""
        cat = _catalog()
        versions = iter(["snap1", "snap2"])
        with patch.object(cat, "_load_table", side_effect=lambda tid: next(versions)):
            assert cat.get_table("c.n.t", use_cache=True) == "snap1"
            cat.invalidate_table_cache("c.n.t")  # simulates a commit/append
            assert cat.get_table("c.n.t", use_cache=True) == "snap2"

    def test_cache_invalidate_clears_table_cache(self):
        """Any catalog mutation (via _cache_invalidate) drops the table cache."""
        cat = _catalog()
        with patch.object(cat, "_load_table", side_effect=lambda tid: f"v:{tid}") as loader:
            cat.get_table("c.n.t", use_cache=True)
            cat._cache_invalidate()  # create/drop/rename/commit all call this
            cat.get_table("c.n.t", use_cache=True)
        assert loader.call_count == 2

    def test_distinct_tables_isolated(self):
        cat = _catalog()
        with patch.object(cat, "_load_table", side_effect=lambda tid: f"v:{tid}"):
            a = cat.get_table("c.n.a", use_cache=True)
            b = cat.get_table("c.n.b", use_cache=True)
        assert a == "v:c.n.a" and b == "v:c.n.b"


class TestCacheIsSharedAcrossInstances:
    """The app builds a dozen Catalog objects (one per route module, plus the
    Iceberg REST adapter). They must share one cache, or the instance that
    writes is never the instance holding the stale copy — which is how a native
    add-column stayed invisible to REST clients for the whole TTL."""

    def test_two_instances_share_one_cache(self):
        a, b = _catalog(), _catalog()
        assert a._table_cache is b._table_cache

    def test_invalidation_by_the_writer_reaches_a_different_reader(self):
        writer, reader = _catalog(), _catalog()
        with patch.object(reader, "_load_table", side_effect=lambda tid: "old") as load_old:
            assert reader.get_table("c.n.t", use_cache=True) == "old"
            assert load_old.call_count == 1

        # The writer commits through its OWN Catalog and invalidates.
        writer.invalidate_table_cache("c.n.t")

        with patch.object(reader, "_load_table", side_effect=lambda tid: "new") as load_new:
            assert reader.get_table("c.n.t", use_cache=True) == "new"
            assert load_new.call_count == 1, "reader served a stale table after a write"
