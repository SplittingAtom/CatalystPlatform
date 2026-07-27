"""Valkey-backed cache of Iceberg REST ``loadTable`` responses.

Lives in core, not in the route module, because BOTH sides of the catalog have
to invalidate it: the REST write endpoints, and the native/UI write paths in
:mod:`core.catalog`. When only the REST side invalidated, a native drop or
schema change left this cache answering with the pre-write response for the
whole TTL — the same native/REST parity break the in-process ``get_table``
cache had, one layer further out.

Every function here is fail-safe: Valkey being unavailable degrades to "no
cache", and a cache error never propagates into the write that triggered it.
"""

from __future__ import annotations

import logging
from typing import Optional

from core.valkey_client import get_valkey_client

logger = logging.getLogger(__name__)

# The v2 prefix marks the PyIceberg-model serialization (CAT-70) — bumping it
# prevents serving cached responses in the old hand-rolled shape.
TABLE_CACHE_PREFIX = "iceberg:table:v2"
TABLE_CACHE_TTL = 30  # seconds

# loadTable is cached per snapshot mode; invalidation must clear every one.
SNAPSHOT_MODES = ("all", "refs")


def table_cache_key(namespace_str: str, table: str, snapshot_mode: str = "all") -> str:
    """Cache key for one loadTable response."""
    return f"{TABLE_CACHE_PREFIX}:{namespace_str}:{table}:{snapshot_mode}"


def get_cached_table(cache_key: str) -> Optional[str]:
    """Cached JSON, or None on miss / unavailability."""
    try:
        valkey = get_valkey_client()
        if not valkey.is_available():
            return None
        cached = valkey.get(cache_key)
        if cached:
            logger.debug(f"Cache hit for {cache_key}")
        return cached
    except Exception as e:
        logger.warning(f"Cache read error for {cache_key}: {e}")
        return None


def cache_table(cache_key: str, json_str: str) -> None:
    """Store serialized JSON with the TTL. Silently skipped if unavailable."""
    try:
        valkey = get_valkey_client()
        if not valkey.is_available():
            return
        valkey.set(cache_key, json_str, ex=TABLE_CACHE_TTL)
        logger.debug(f"Cached {cache_key} (TTL={TABLE_CACHE_TTL}s)")
    except Exception as e:
        logger.warning(f"Cache write error for {cache_key}: {e}")


def invalidate_table(namespace_str: str, table: str) -> None:
    """Drop every cached snapshot mode for one table."""
    try:
        valkey = get_valkey_client()
        if not valkey.is_available():
            return
        valkey.delete(*(table_cache_key(namespace_str, table, m) for m in SNAPSHOT_MODES))
        logger.debug(f"Invalidated REST response cache for {namespace_str}.{table}")
    except Exception as e:
        logger.warning(f"Cache invalidation error: {e}")


def invalidate_identifier(table_identifier: str) -> None:
    """Invalidate by full ``catalog.namespace.table`` identifier.

    The native catalog works in full identifiers while the REST cache is keyed
    by (namespace, table); this is the seam between them.
    """
    parts = table_identifier.split(".")
    if len(parts) < 3:
        # Not a table identifier (e.g. a bare namespace) — nothing keyed on it.
        return
    invalidate_table(".".join(parts[:-1]), parts[-1])


def invalidate_all() -> None:
    """Drop every cached loadTable response.

    Used when a write's blast radius is not a single table (create/drop/rename
    at the catalog level). Scans by prefix rather than flushing, so nothing
    else in Valkey is touched.
    """
    try:
        valkey = get_valkey_client()
        if not valkey.is_available():
            return
        client = valkey.client
        if client is None:
            return
        keys = list(client.scan_iter(match=f"{TABLE_CACHE_PREFIX}:*", count=500))
        if keys:
            valkey.delete(*keys)
            logger.debug(f"Invalidated {len(keys)} cached REST table responses")
    except Exception as e:
        logger.warning(f"Cache invalidation (all) error: {e}")
