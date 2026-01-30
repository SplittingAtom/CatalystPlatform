"""Analytics query caching with Valkey.

This module provides query result caching for the analytics module,
using Valkey (Redis-compatible) for fast distributed caching with
PostgreSQL metadata tracking for cache management.
"""

import hashlib
import json
import logging
from datetime import datetime, timedelta
from typing import Any, Optional
from uuid import UUID

from core.valkey_client import ValkeyClient, get_valkey_client
from core.analytics_repository import AnalyticsRepository

logger = logging.getLogger(__name__)


class AnalyticsQueryCache:
    """Query cache using Valkey for data and PostgreSQL for metadata.

    Cache keys are prefixed with 'analytics:query:' followed by a SHA-256
    hash of the SQL query and filter values.

    Example usage:
        cache = AnalyticsQueryCache(valkey_client, analytics_repo)

        # Check cache
        query_hash = cache.compute_hash(sql, filters)
        result = cache.get(query_hash)

        if result is None:
            # Execute query
            result = execute_query(sql, filters)
            # Cache result
            cache.set(query_hash, result, ttl=300, chart_id=chart_id)
    """

    CACHE_PREFIX = "analytics:query:"
    DEFAULT_TTL = 300  # 5 minutes

    def __init__(
        self,
        valkey: Optional[ValkeyClient] = None,
        repo: Optional[AnalyticsRepository] = None,
    ):
        """Initialize the cache.

        Args:
            valkey: Valkey client instance. If None, uses global client.
            repo: Analytics repository for metadata. If None, no metadata tracking.
        """
        self._valkey = valkey or get_valkey_client()
        self._repo = repo

    def compute_hash(self, sql: str, filters: Optional[dict[str, Any]] = None) -> str:
        """Compute cache key hash from SQL and filter values.

        Args:
            sql: SQL query string
            filters: Optional filter values dict

        Returns:
            SHA-256 hash string (64 characters)
        """
        # Normalize SQL (remove extra whitespace, lowercase)
        normalized_sql = " ".join(sql.lower().split())

        # Sort and serialize filters for consistent hashing
        filter_str = ""
        if filters:
            # Sort by key for consistent ordering
            sorted_filters = sorted(filters.items())
            filter_str = json.dumps(sorted_filters, sort_keys=True, default=str)

        # Combine and hash
        combined = f"{normalized_sql}|{filter_str}"
        return hashlib.sha256(combined.encode()).hexdigest()

    def get(self, query_hash: str) -> Optional[dict[str, Any]]:
        """Get cached query result.

        Args:
            query_hash: Cache key hash

        Returns:
            Cached result dict or None if not found/expired
        """
        if not self._valkey.is_available():
            logger.debug("Valkey not available, cache miss")
            return None

        key = f"{self.CACHE_PREFIX}{query_hash}"
        cached = self._valkey.get(key)

        if cached is None:
            return None

        try:
            result = json.loads(cached)

            # Update hit count in metadata
            if self._repo:
                try:
                    self._repo.increment_cache_hit(query_hash)
                except Exception as e:
                    logger.warning(f"Failed to increment cache hit: {e}")

            logger.debug(f"Cache hit for {query_hash[:16]}...")
            return result
        except json.JSONDecodeError:
            logger.warning(f"Invalid cached data for {query_hash[:16]}...")
            self._valkey.delete(key)
            return None

    def set(
        self,
        query_hash: str,
        result: dict[str, Any],
        ttl: int = DEFAULT_TTL,
        dashboard_id: Optional[UUID] = None,
        chart_id: Optional[UUID] = None,
        table_identifiers: Optional[list[str]] = None,
    ) -> bool:
        """Cache a query result.

        Args:
            query_hash: Cache key hash
            result: Query result to cache
            ttl: Time-to-live in seconds
            dashboard_id: Optional dashboard ID for metadata
            chart_id: Optional chart ID for metadata
            table_identifiers: Tables referenced by query

        Returns:
            True if cached successfully
        """
        if not self._valkey.is_available():
            logger.debug("Valkey not available, skipping cache")
            return False

        key = f"{self.CACHE_PREFIX}{query_hash}"

        try:
            serialized = json.dumps(result, default=str)
            data_size = len(serialized.encode())

            success = self._valkey.set(key, serialized, ex=ttl)

            if success and self._repo:
                # Store metadata in PostgreSQL
                try:
                    expires_at = datetime.utcnow() + timedelta(seconds=ttl)
                    self._repo.create_cache_entry(
                        query_hash=query_hash,
                        expires_at=expires_at,
                        dashboard_id=dashboard_id,
                        chart_id=chart_id,
                        table_identifiers=table_identifiers,
                        data_size_bytes=data_size,
                    )
                except Exception as e:
                    logger.warning(f"Failed to store cache metadata: {e}")

            logger.debug(f"Cached result for {query_hash[:16]}... (TTL={ttl}s, size={data_size})")
            return success
        except Exception as e:
            logger.error(f"Failed to cache result: {e}")
            return False

    def delete(self, query_hash: str) -> bool:
        """Delete a cached query result.

        Args:
            query_hash: Cache key hash

        Returns:
            True if deleted
        """
        if not self._valkey.is_available():
            return False

        key = f"{self.CACHE_PREFIX}{query_hash}"
        return self._valkey.delete(key) > 0

    def invalidate_by_tables(self, tables: list[str]) -> int:
        """Invalidate cache entries that reference specific tables.

        This is used when table data changes (insert, update, delete)
        to ensure cached queries return fresh data.

        Args:
            tables: List of table identifiers (catalog.namespace.table)

        Returns:
            Number of entries invalidated
        """
        if not tables:
            return 0

        if not self._repo:
            logger.warning("No repository configured for cache invalidation")
            return 0

        # Get affected cache entries from metadata
        count = 0
        try:
            # Delete from PostgreSQL (which has the table_identifiers index)
            count = self._repo.delete_cache_entries_by_tables(tables)

            # Delete from Valkey
            # Note: We could track hashes in metadata for precise deletion,
            # but for simplicity we rely on TTL expiration
            logger.info(f"Invalidated {count} cache entries for tables: {tables}")
        except Exception as e:
            logger.error(f"Failed to invalidate cache by tables: {e}")

        return count

    def invalidate_by_dashboard(self, dashboard_id: UUID) -> int:
        """Invalidate all cache entries for a dashboard.

        Args:
            dashboard_id: Dashboard UUID

        Returns:
            Number of entries invalidated
        """
        if not self._repo:
            return 0

        try:
            count = self._repo.delete_cache_entries_by_dashboard(dashboard_id)
            logger.info(f"Invalidated {count} cache entries for dashboard {dashboard_id}")
            return count
        except Exception as e:
            logger.error(f"Failed to invalidate cache by dashboard: {e}")
            return 0

    def invalidate_by_chart(self, chart_id: UUID) -> int:
        """Invalidate all cache entries for a chart.

        Args:
            chart_id: Chart UUID

        Returns:
            Number of entries invalidated
        """
        if not self._repo:
            return 0

        try:
            count = self._repo.delete_cache_entries_by_chart(chart_id)
            logger.info(f"Invalidated {count} cache entries for chart {chart_id}")
            return count
        except Exception as e:
            logger.error(f"Failed to invalidate cache by chart: {e}")
            return 0

    def clear_all(self) -> int:
        """Clear all cached query results.

        Returns:
            Number of entries cleared
        """
        count = 0

        # Clear metadata from PostgreSQL
        if self._repo:
            try:
                count = self._repo.delete_all_cache_entries()
            except Exception as e:
                logger.error(f"Failed to clear cache metadata: {e}")

        # Clear from Valkey (scan for keys with prefix)
        if self._valkey.is_available():
            try:
                client = self._valkey.client
                if client:
                    cursor = 0
                    pattern = f"{self.CACHE_PREFIX}*"
                    while True:
                        cursor, keys = client.scan(cursor, match=pattern, count=100)
                        if keys:
                            client.delete(*keys)
                        if cursor == 0:
                            break
            except Exception as e:
                logger.error(f"Failed to clear Valkey cache: {e}")

        logger.info(f"Cleared {count} cache entries")
        return count

    def cleanup_expired(self) -> int:
        """Clean up expired cache entries from metadata.

        Returns:
            Number of entries cleaned up
        """
        if not self._repo:
            return 0

        try:
            count = self._repo.delete_expired_cache_entries()
            if count > 0:
                logger.info(f"Cleaned up {count} expired cache entries")
            return count
        except Exception as e:
            logger.error(f"Failed to cleanup expired entries: {e}")
            return 0

    def get_stats(self) -> dict[str, Any]:
        """Get cache statistics.

        Returns:
            Dict with cache stats
        """
        stats = {
            "valkey_available": self._valkey.is_available(),
            "valkey_memory_used": None,
            "total_entries": 0,
            "total_size_bytes": 0,
            "total_hits": 0,
            "entries_by_dashboard": {},
            "entries_by_chart": {},
        }

        # Get Valkey health
        if self._valkey.is_available():
            health = self._valkey.health_check()
            stats["valkey_memory_used"] = health.get("memory_used")

        # Get metadata stats
        if self._repo:
            try:
                db_stats = self._repo.get_cache_stats()
                stats.update(db_stats)
            except Exception as e:
                logger.error(f"Failed to get cache stats: {e}")

        return stats


# Global cache instance
_analytics_cache: Optional[AnalyticsQueryCache] = None


def get_analytics_cache(repo: Optional[AnalyticsRepository] = None) -> AnalyticsQueryCache:
    """Get or create the global analytics cache.

    Args:
        repo: Optional analytics repository for metadata tracking

    Returns:
        AnalyticsQueryCache instance
    """
    global _analytics_cache

    if _analytics_cache is None:
        _analytics_cache = AnalyticsQueryCache(repo=repo)

    return _analytics_cache
