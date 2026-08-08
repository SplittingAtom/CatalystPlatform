"""Table-cache TTL freshness ceiling (CAT-164, spec ca722af2 D11).

The Flight DoPut path invalidates the Python table cache over HTTP,
fire-and-forget. The TTL is the self-healing backstop: a lost invalidation
degrades to "stale <= ceiling", never "stale indefinitely".
"""

import time
from unittest.mock import MagicMock, patch

import pytest

from core.ttl_cache import KeyedTTLCache


class TestTtlExpiry:
    def test_entries_expire_at_ttl(self):
        cache = KeyedTTLCache(ttl_seconds=0.2, max_entries=10)
        cache.set("t1", "snapshot-A")
        assert cache.get("t1") == "snapshot-A"
        time.sleep(0.25)
        assert cache.get("t1") is None  # self-healed

    def test_invalidation_still_immediate(self):
        cache = KeyedTTLCache(ttl_seconds=60, max_entries=10)
        cache.set("t1", "snapshot-A")
        cache.invalidate("t1")
        assert cache.get("t1") is None


class TestConfiguredCeiling:
    def test_default_ttl_within_ceiling(self):
        from config.settings import get_worker_config
        from core.catalog import TABLE_CACHE_TTL_CEILING_SECONDS

        assert (
            get_worker_config().catalog_table_cache_ttl
            <= TABLE_CACHE_TTL_CEILING_SECONDS
        )

    def test_oversized_ttl_clamped(self, monkeypatch):
        import core.catalog as catalog_module

        monkeypatch.setattr(catalog_module, "_shared_table_cache", None)
        wc = MagicMock(
            catalog_table_cache_ttl=600.0, catalog_table_cache_max=100
        )
        with patch.object(catalog_module, "get_worker_config", return_value=wc):
            cache = catalog_module._get_shared_table_cache()
        try:
            assert cache._ttl == catalog_module.TABLE_CACHE_TTL_CEILING_SECONDS
        finally:
            monkeypatch.setattr(catalog_module, "_shared_table_cache", None)


class TestMissedInvalidationSelfHeals:
    def test_stale_read_recovers_within_ttl(self, monkeypatch):
        """A write that never invalidates (lost DoPut callback) is served
        stale only until the TTL expires."""
        import core.catalog as catalog_module

        monkeypatch.setattr(catalog_module, "_shared_table_cache", None)
        wc = MagicMock(catalog_table_cache_ttl=0.3, catalog_table_cache_max=100)
        with patch.object(catalog_module, "get_worker_config", return_value=wc):
            cache = catalog_module._get_shared_table_cache()
        try:
            cache.set("cat.ns.t", "old-snapshot")
            # external writer commits; its invalidation callback is LOST
            assert cache.get("cat.ns.t") == "old-snapshot"  # stale window
            time.sleep(0.35)
            assert cache.get("cat.ns.t") is None  # reader reloads fresh
        finally:
            monkeypatch.setattr(catalog_module, "_shared_table_cache", None)
