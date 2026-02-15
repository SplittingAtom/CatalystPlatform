"""Unit tests for catalog listing cache (30s TTL)."""

import time
from unittest.mock import MagicMock, PropertyMock, patch

import pytest


class TestCatalogCacheHelpers:
    """Test cache helper methods directly (no DB connection needed)."""

    def _make_catalog(self):
        """Create a Catalog instance with mocked DB connection."""
        with patch("core.catalog.get_settings") as mock_settings:
            settings = MagicMock()
            settings.catalog.name = "test"
            settings.catalog.database_uri = "sqlite://"
            settings.s3.warehouse_path = "s3://test"
            settings.s3.endpoint_url = "http://localhost:9000"
            settings.s3.access_key = "test"
            settings.s3.secret_key = "test"
            settings.s3.region = "us-east-1"
            mock_settings.return_value = settings
            from core.catalog import Catalog
            cat = Catalog()
        return cat

    def test_cache_get_miss(self):
        """Cache miss returns None."""
        cat = self._make_catalog()
        assert cat._cache_get("nonexistent") is None

    def test_cache_set_and_get(self):
        """Cache set then get returns value."""
        cat = self._make_catalog()
        cat._cache_set("test_key", [1, 2, 3])
        assert cat._cache_get("test_key") == [1, 2, 3]

    def test_cache_ttl_expiry(self):
        """Cached value expires after TTL."""
        cat = self._make_catalog()
        cat._listing_cache_ttl = 0.01  # 10ms TTL for testing
        cat._cache_set("test_key", "value")
        time.sleep(0.02)
        assert cat._cache_get("test_key") is None

    def test_cache_invalidate_by_prefix(self):
        """Invalidate removes keys matching prefix."""
        cat = self._make_catalog()
        cat._cache_set("tables:ns1", ["t1"])
        cat._cache_set("tables:ns2", ["t2"])
        cat._cache_set("namespaces:all", ["ns1", "ns2"])

        cat._cache_invalidate("tables:")

        assert cat._cache_get("tables:ns1") is None
        assert cat._cache_get("tables:ns2") is None
        assert cat._cache_get("namespaces:all") == ["ns1", "ns2"]

    def test_cache_invalidate_all(self):
        """Invalidate with no prefix clears all cache."""
        cat = self._make_catalog()
        cat._cache_set("tables:ns1", ["t1"])
        cat._cache_set("namespaces:all", ["ns1"])

        cat._cache_invalidate()

        assert cat._cache_get("tables:ns1") is None
        assert cat._cache_get("namespaces:all") is None


class TestCatalogCacheIntegration:
    """Test that list methods use the cache (mocking the catalog property)."""

    def _make_catalog_with_mock_iceberg(self):
        """Create a Catalog with a mocked PyIceberg catalog."""
        with patch("core.catalog.get_settings") as mock_settings:
            settings = MagicMock()
            settings.catalog.name = "test"
            settings.catalog.database_uri = "sqlite://"
            settings.s3.warehouse_path = "s3://test"
            settings.s3.endpoint_url = "http://localhost:9000"
            settings.s3.access_key = "test"
            settings.s3.secret_key = "test"
            settings.s3.region = "us-east-1"
            mock_settings.return_value = settings
            from core.catalog import Catalog
            cat = Catalog()

        # Inject a mock for the underlying PyIceberg catalog
        mock_iceberg = MagicMock()
        cat._catalog = mock_iceberg
        return cat, mock_iceberg

    def test_list_namespaces_uses_cache(self):
        """list_namespaces returns cached result on second call."""
        cat, mock_iceberg = self._make_catalog_with_mock_iceberg()
        mock_iceberg.list_namespaces.side_effect = [
            [("baseball",)],    # first call: top-level
            [("baseball", "mlb")],  # first call: sub-namespaces
        ]

        result1 = cat.list_namespaces()

        # Reset side_effect for second call (shouldn't be needed if cache works)
        mock_iceberg.list_namespaces.side_effect = None
        mock_iceberg.list_namespaces.return_value = []

        result2 = cat.list_namespaces()

        assert result1 == result2
        # list_namespaces makes 2 calls per invocation (top-level + sub).
        # With cache, only the first invocation hits PyIceberg.
        assert mock_iceberg.list_namespaces.call_count == 2

    def test_list_tables_uses_cache(self):
        """list_tables returns cached result on second call."""
        cat, mock_iceberg = self._make_catalog_with_mock_iceberg()
        mock_iceberg.list_tables.return_value = [
            ("baseball", "mlb", "batting"),
            ("baseball", "mlb", "pitching"),
        ]

        result1 = cat.list_tables("baseball.mlb")
        result2 = cat.list_tables("baseball.mlb")

        assert result1 == result2
        assert result1 == ["batting", "pitching"]
        assert mock_iceberg.list_tables.call_count == 1

    def test_cache_returns_independent_copies(self):
        """Cached lists should be independent copies (mutation-safe)."""
        cat, mock_iceberg = self._make_catalog_with_mock_iceberg()
        mock_iceberg.list_tables.return_value = [
            ("ns", "db", "table1"),
        ]

        result1 = cat.list_tables("ns.db")
        result1.append("injected")

        result2 = cat.list_tables("ns.db")
        assert "injected" not in result2
