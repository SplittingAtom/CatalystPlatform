"""Unit tests for query hot-path metadata caching (T2 / CAT-105).

`_get_available_views()` and `_get_fusion_identifiers()` were each opening a
fresh DB connection on EVERY query_sql, a primary contributor to C0-F4
(DB connection-pool saturation). They are now memoized behind a short,
config-driven TTL. These tests assert the DB loader is invoked once per TTL
window (not once per call) and that invalidation makes a newly-created view
visible immediately.
"""

from unittest.mock import patch

import core.query as query


class TestAvailableViewsCache:
    def test_memoized_within_ttl(self):
        """Two queries in a row must NOT each hit the DB — loader called once."""
        with patch.object(
            query, "_load_available_views", return_value={"c.n.v": "SELECT 1"}
        ) as loader:
            first = query._get_available_views()
            second = query._get_available_views()

        assert first == {"c.n.v": "SELECT 1"}
        assert second == {"c.n.v": "SELECT 1"}
        assert loader.call_count == 1

    def test_new_view_visible_after_invalidation(self):
        """A newly-created view appears immediately when the cache is invalidated."""
        with patch.object(
            query, "_load_available_views", return_value={"c.n.old": "SELECT 1"}
        ):
            assert query._get_available_views() == {"c.n.old": "SELECT 1"}

        query.invalidate_metadata_caches()

        with patch.object(
            query,
            "_load_available_views",
            return_value={"c.n.old": "SELECT 1", "c.n.new": "SELECT 2"},
        ):
            refreshed = query._get_available_views()

        assert "c.n.new" in refreshed


class TestFusionIdentifiersCache:
    def test_memoized_within_ttl(self):
        with patch.object(
            query, "_load_fusion_identifiers", return_value={"c.n.t": "/hot/path"}
        ) as loader:
            first = query._get_fusion_identifiers()
            second = query._get_fusion_identifiers()

        assert first == {"c.n.t": "/hot/path"}
        assert second == {"c.n.t": "/hot/path"}
        assert loader.call_count == 1

    def test_invalidation_reloads(self):
        with patch.object(query, "_load_fusion_identifiers", return_value={}):
            assert query._get_fusion_identifiers() == {}
        query.invalidate_metadata_caches()
        with patch.object(
            query, "_load_fusion_identifiers", return_value={"c.n.t": "/p"}
        ) as loader:
            assert query._get_fusion_identifiers() == {"c.n.t": "/p"}
            assert loader.call_count == 1
