# Phase 3: Distributed Sessions & Query Caching

## Overview

Phase 3 builds on the Valkey infrastructure from Phase 2 to add distributed session management and query result caching. This enables true horizontal scaling where any API worker can handle any request.

## Goals

1. **Distributed Wrangling Sessions**: Share Polars session state across all API workers
2. **Query Result Caching**: Cache DuckDB query results to reduce redundant computation
3. **Session Resilience**: Sessions survive worker restarts and deployments
4. **Performance**: Sub-millisecond session retrieval, significant query speedup for repeated queries

## Prerequisites

- Phase 2 complete (Valkey integration, rate limiting, circuit breakers)
- Valkey running with sufficient memory (recommend 512MB+ for production)
- `VALKEY_ENABLED=true`

---

## Part 1: Distributed Wrangling Sessions

### Current State

Sessions are stored in-memory in `core/polars_wrangling/session.py`:

```python
# Current: In-memory session storage
_sessions: dict[str, WranglingSession] = {}

class WranglingSession:
    session_id: str
    source_table: str
    engine: str  # "polars" or "pandas"
    current_df: pl.DataFrame | pd.DataFrame
    operation_history: list[dict]
    created_at: datetime
    last_accessed: datetime
```

**Problems:**
- Sessions lost on worker restart
- User stuck to same worker (sticky sessions required)
- Can't scale horizontally without session affinity

### Target State

Sessions stored in Valkey with lazy DataFrame loading:

```python
# Target: Valkey-backed session storage
class DistributedSessionManager:
    def get_session(self, session_id: str) -> WranglingSession
    def save_session(self, session: WranglingSession) -> None
    def delete_session(self, session_id: str) -> None
```

### Implementation Design

#### 1.1 Session Serialization

Sessions need efficient serialization. DataFrames are stored separately from metadata.

**Session Metadata (JSON in Valkey Hash):**
```python
{
    "session_id": "uuid",
    "source_table": "baseball.mlb.batting",
    "engine": "polars",
    "operation_history": [...],  # List of operations applied
    "created_at": "2026-01-26T10:00:00Z",
    "last_accessed": "2026-01-26T10:05:00Z",
    "row_count": 10000,
    "schema": [{"name": "col1", "type": "Int64"}, ...],
    "df_key": "session:uuid:df"  # Reference to DataFrame blob
}
```

**DataFrame Storage (Binary blob):**
```python
# Option A: Arrow IPC format (recommended)
# - Fast serialization/deserialization
# - Preserves schema exactly
# - Works with both Polars and Pandas
buffer = df.to_arrow().serialize()
valkey.set(f"session:{session_id}:df", buffer)

# Option B: Parquet bytes (more compact, slower)
buffer = df.write_parquet(None)  # Returns bytes
```

#### 1.2 Valkey Key Structure

```
session:{session_id}           # Hash: session metadata
session:{session_id}:df        # Binary: serialized DataFrame
session:{session_id}:history   # List: operation history (for undo)
```

#### 1.3 Session Manager Implementation

**File: `core/polars_wrangling/distributed_session.py`**

```python
from core.valkey_client import get_valkey_client
import pyarrow as pa
import polars as pl

class DistributedSessionManager:
    """Valkey-backed session storage for horizontal scaling."""

    def __init__(self, ttl: int = 1800):
        self._client = get_valkey_client()
        self._ttl = ttl  # 30 minutes default
        self._local_cache: dict[str, WranglingSession] = {}

    def get_session(self, session_id: str) -> Optional[WranglingSession]:
        """Load session from Valkey (with local caching)."""
        # Check local cache first (avoid repeated deserializations)
        if session_id in self._local_cache:
            session = self._local_cache[session_id]
            if not session.is_expired():
                return session

        # Load from Valkey
        metadata = self._client.hgetall(f"session:{session_id}")
        if not metadata:
            return None

        # Load DataFrame
        df_bytes = self._client.get(f"session:{session_id}:df")
        if df_bytes:
            reader = pa.ipc.open_stream(df_bytes)
            arrow_table = reader.read_all()
            df = pl.from_arrow(arrow_table)
        else:
            df = None

        session = WranglingSession.from_metadata(metadata, df)
        self._local_cache[session_id] = session

        # Update last accessed
        self._client.hset(f"session:{session_id}", "last_accessed", datetime.utcnow().isoformat())
        self._client.expire(f"session:{session_id}", self._ttl)

        return session

    def save_session(self, session: WranglingSession) -> None:
        """Save session to Valkey."""
        session_key = f"session:{session.session_id}"
        df_key = f"{session_key}:df"

        # Serialize DataFrame to Arrow IPC
        if session.current_df is not None:
            arrow_table = session.current_df.to_arrow()
            sink = pa.BufferOutputStream()
            writer = pa.ipc.new_stream(sink, arrow_table.schema)
            writer.write_table(arrow_table)
            writer.close()
            df_bytes = sink.getvalue().to_pybytes()

            self._client.set(df_key, df_bytes)
            self._client.expire(df_key, self._ttl)

        # Save metadata
        metadata = session.to_metadata()
        metadata["df_key"] = df_key
        self._client.hset(session_key, mapping=metadata)
        self._client.expire(session_key, self._ttl)

        # Update local cache
        self._local_cache[session.session_id] = session

    def delete_session(self, session_id: str) -> None:
        """Delete session from Valkey and local cache."""
        self._client.delete(
            f"session:{session_id}",
            f"session:{session_id}:df",
            f"session:{session_id}:history"
        )
        self._local_cache.pop(session_id, None)
```

#### 1.4 Graceful Degradation

When Valkey is unavailable, fall back to in-memory sessions:

```python
def get_session_manager() -> SessionManager:
    """Get session manager with automatic fallback."""
    if is_valkey_session_enabled() and get_valkey_client().is_available():
        return DistributedSessionManager()
    else:
        return InMemorySessionManager()  # Current implementation
```

#### 1.5 Configuration

```bash
# Enable distributed sessions
VALKEY_SESSION_ENABLED=true

# Session TTL (seconds) - default 30 minutes
VALKEY_SESSION_TTL=1800

# Max DataFrame size to store (bytes) - larger ones stay in-memory only
VALKEY_SESSION_MAX_DF_SIZE=104857600  # 100MB
```

### Session Migration

For existing sessions during deployment:
1. New requests get distributed sessions
2. Existing in-memory sessions continue working on their worker
3. Sessions naturally expire (30 min TTL)
4. No explicit migration needed

---

## Part 2: Query Result Caching

### Current State

Every SQL query executes fresh against DuckDB:

```python
# Current: No caching
def execute_sql(sql: str) -> QueryResult:
    # Load tables, execute query, return results
    # Same query = same computation every time
```

### Target State

Cache query results in Valkey with intelligent invalidation:

```python
# Target: Cached queries
def execute_sql(sql: str, use_cache: bool = True) -> QueryResult:
    if use_cache:
        cached = cache.get(sql)
        if cached:
            return cached

    result = _execute_fresh(sql)
    cache.set(sql, result, ttl=300)
    return result
```

### Implementation Design

#### 2.1 Cache Key Strategy

```python
import hashlib

def make_cache_key(sql: str, tables: list[str]) -> str:
    """Generate cache key from SQL and referenced tables."""
    # Normalize SQL (lowercase, strip whitespace)
    normalized_sql = normalize_sql(sql)

    # Include table versions for invalidation
    table_versions = [get_table_version(t) for t in tables]

    # Hash everything
    content = f"{normalized_sql}:{':'.join(sorted(table_versions))}"
    hash_value = hashlib.sha256(content.encode()).hexdigest()[:16]

    return f"query_cache:{hash_value}"
```

#### 2.2 Table Version Tracking

Track table modifications to invalidate cache:

```python
def get_table_version(table_identifier: str) -> str:
    """Get table version (snapshot ID or last modified time)."""
    # Option 1: Use Iceberg snapshot ID
    table = catalog.load_table(table_identifier)
    return str(table.current_snapshot().snapshot_id)

    # Option 2: Use modification timestamp
    # return str(table.metadata.last_updated_ms)
```

#### 2.3 Cache Storage Format

```python
# Valkey key: query_cache:{hash}
# Value: JSON with metadata + columnar data

{
    "sql": "SELECT * FROM batting WHERE year > 2000",
    "tables": ["baseball.mlb.batting"],
    "table_versions": ["4974755005658001309"],
    "cached_at": "2026-01-26T10:00:00Z",
    "expires_at": "2026-01-26T10:05:00Z",
    "row_count": 5000,
    "schema": [...],
    "data": {
        "player_id": ["p1", "p2", ...],
        "year": [2001, 2002, ...]
    }
}
```

#### 2.4 Query Cache Implementation

**File: `core/query_cache.py`**

```python
import json
import hashlib
from datetime import datetime, timedelta
from core.valkey_client import get_valkey_client
from config.settings import get_valkey_config

class QueryCache:
    """Valkey-backed query result cache."""

    def __init__(self):
        self._client = get_valkey_client()
        self._config = get_valkey_config()
        self._ttl = self._config.cache_ttl  # Default 5 minutes

    def get(self, sql: str, tables: list[str]) -> Optional[dict]:
        """Get cached query result if valid."""
        if not self._config.cache_enabled:
            return None

        key = self._make_key(sql, tables)
        cached = self._client.get(key)

        if not cached:
            return None

        try:
            result = json.loads(cached)

            # Verify table versions haven't changed
            if not self._validate_versions(result.get("table_versions", {}), tables):
                self._client.delete(key)
                return None

            return result
        except (json.JSONDecodeError, KeyError):
            return None

    def set(self, sql: str, tables: list[str], result: dict) -> None:
        """Cache query result."""
        if not self._config.cache_enabled:
            return

        # Don't cache very large results
        result_size = len(json.dumps(result))
        if result_size > 10_000_000:  # 10MB limit
            return

        key = self._make_key(sql, tables)

        cache_entry = {
            "sql": sql,
            "tables": tables,
            "table_versions": {t: self._get_table_version(t) for t in tables},
            "cached_at": datetime.utcnow().isoformat(),
            "row_count": result.get("row_count", 0),
            "schema": result.get("schema", []),
            "data": result.get("data", {}),
        }

        self._client.set(key, json.dumps(cache_entry), ex=self._ttl)

    def invalidate_table(self, table_identifier: str) -> int:
        """Invalidate all cache entries for a table."""
        # Use pattern matching to find and delete
        pattern = f"query_cache:*"
        deleted = 0

        for key in self._client.scan_iter(pattern):
            cached = self._client.get(key)
            if cached:
                try:
                    entry = json.loads(cached)
                    if table_identifier in entry.get("tables", []):
                        self._client.delete(key)
                        deleted += 1
                except json.JSONDecodeError:
                    pass

        return deleted

    def _make_key(self, sql: str, tables: list[str]) -> str:
        """Generate cache key."""
        normalized = self._normalize_sql(sql)
        table_str = ":".join(sorted(tables))
        content = f"{normalized}:{table_str}"
        hash_val = hashlib.sha256(content.encode()).hexdigest()[:16]
        return f"query_cache:{hash_val}"

    def _normalize_sql(self, sql: str) -> str:
        """Normalize SQL for consistent caching."""
        # Remove extra whitespace, lowercase keywords
        import re
        sql = re.sub(r'\s+', ' ', sql.strip())
        # Could add more normalization (keyword lowercasing, etc.)
        return sql

    def _get_table_version(self, table: str) -> str:
        """Get current table version for cache validation."""
        try:
            from core.catalog import get_catalog
            catalog = get_catalog()
            iceberg_table = catalog.load_table(table)
            snapshot = iceberg_table.current_snapshot()
            return str(snapshot.snapshot_id) if snapshot else "0"
        except Exception:
            return "unknown"

    def _validate_versions(self, cached_versions: dict, tables: list[str]) -> bool:
        """Check if cached table versions are still current."""
        for table in tables:
            current_version = self._get_table_version(table)
            cached_version = cached_versions.get(table)
            if current_version != cached_version:
                return False
        return True
```

#### 2.5 Integration with Query Execution

**File: `core/query.py` (modifications)**

```python
from core.query_cache import QueryCache

_query_cache: Optional[QueryCache] = None

def get_query_cache() -> QueryCache:
    global _query_cache
    if _query_cache is None:
        _query_cache = QueryCache()
    return _query_cache

def execute_sql(
    sql: str,
    limit: int = 10000,
    use_cache: bool = True,
) -> dict:
    """Execute SQL query with optional caching."""

    # Parse tables from SQL
    tables = extract_table_names(sql)

    # Check cache
    if use_cache:
        cache = get_query_cache()
        cached_result = cache.get(sql, tables)
        if cached_result:
            cached_result["from_cache"] = True
            return cached_result

    # Execute fresh
    result = _execute_sql_fresh(sql, limit)
    result["from_cache"] = False

    # Cache result
    if use_cache and result.get("row_count", 0) < 100000:  # Don't cache huge results
        cache.set(sql, tables, result)

    return result
```

#### 2.6 Cache Invalidation on Write

**File: `core/catalog.py` (modifications)**

```python
def append_to_table(table_identifier: str, data: pa.Table) -> None:
    """Append data to table and invalidate cache."""
    # ... existing append logic ...

    # Invalidate query cache
    from core.query_cache import get_query_cache
    cache = get_query_cache()
    invalidated = cache.invalidate_table(table_identifier)
    logger.info(f"Invalidated {invalidated} cached queries for {table_identifier}")
```

#### 2.7 Configuration

```bash
# Enable query caching
VALKEY_CACHE_ENABLED=true

# Cache TTL (seconds) - default 5 minutes
VALKEY_CACHE_TTL=300

# Max result size to cache (bytes) - default 10MB
VALKEY_CACHE_MAX_SIZE=10485760

# Max rows to cache per query
VALKEY_CACHE_MAX_ROWS=100000
```

#### 2.8 Cache Bypass

Allow users to bypass cache when needed:

```python
# API: POST /query/sql
{
    "sql": "SELECT * FROM batting",
    "use_cache": false  # Bypass cache
}
```

```bash
# Header-based bypass
curl -X POST /query/sql \
  -H "X-Cache-Control: no-cache" \
  -d '{"sql": "SELECT * FROM batting"}'
```

---

## Part 3: Health & Monitoring

### Enhanced Health Endpoint

Add session and cache stats to `/health`:

```json
{
  "status": "healthy",
  "checks": {
    "valkey": {
      "enabled": true,
      "healthy": true,
      "features": {
        "rate_limit": true,
        "circuit_breaker": true,
        "session": true,
        "cache": true
      }
    }
  },
  "sessions": {
    "distributed": true,
    "active_count": 15,
    "total_memory_mb": 45.2
  },
  "query_cache": {
    "enabled": true,
    "entries": 234,
    "hit_rate": 0.73,
    "memory_mb": 128.5
  }
}
```

### Prometheus Metrics

```python
# New metrics for Phase 3
catalyst_sessions_active = Gauge("catalyst_sessions_active", "Active wrangling sessions")
catalyst_sessions_distributed = Gauge("catalyst_sessions_distributed", "Sessions in Valkey")

catalyst_query_cache_hits = Counter("catalyst_query_cache_hits_total", "Query cache hits")
catalyst_query_cache_misses = Counter("catalyst_query_cache_misses_total", "Query cache misses")
catalyst_query_cache_size = Gauge("catalyst_query_cache_size_bytes", "Query cache size")
catalyst_query_cache_entries = Gauge("catalyst_query_cache_entries", "Query cache entry count")
```

---

## Implementation Plan

### Phase 3a: Distributed Sessions (Week 1-2)

1. **Create `DistributedSessionManager`** class
2. **Add Arrow IPC serialization** for DataFrames
3. **Update session endpoints** to use new manager
4. **Add fallback logic** for Valkey unavailability
5. **Add session metrics** to health endpoint
6. **Test with multiple workers**

### Phase 3b: Query Caching (Week 3-4)

1. **Create `QueryCache`** class
2. **Integrate with `execute_sql`**
3. **Add cache invalidation** on table writes
4. **Add cache bypass** options
5. **Add cache metrics** to health endpoint
6. **Performance testing and tuning**

### Testing Strategy

1. **Unit tests** for serialization/deserialization
2. **Integration tests** with Valkey
3. **Multi-worker tests** (session handoff)
4. **Cache invalidation tests**
5. **Performance benchmarks**
6. **Graceful degradation tests** (Valkey down)

---

## Configuration Summary

```bash
# Phase 3 Configuration

# Distributed Sessions
VALKEY_SESSION_ENABLED=true
VALKEY_SESSION_TTL=1800              # 30 minutes
VALKEY_SESSION_MAX_DF_SIZE=104857600 # 100MB max DataFrame

# Query Caching
VALKEY_CACHE_ENABLED=true
VALKEY_CACHE_TTL=300                 # 5 minutes
VALKEY_CACHE_MAX_SIZE=10485760       # 10MB max result
VALKEY_CACHE_MAX_ROWS=100000         # Max rows to cache
```

---

## Success Metrics

| Metric | Target |
|--------|--------|
| Session retrieval latency | < 50ms (p99) |
| Cache hit rate | > 60% for repeated queries |
| Session failover time | < 100ms |
| Memory overhead per session | < 10% of DataFrame size |
| Query speedup (cached) | > 10x |

---

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| Valkey memory exhaustion | Sessions lost | Max size limits, LRU eviction |
| Serialization overhead | Slow session operations | Arrow IPC (fast), local caching |
| Stale cache data | Incorrect query results | Version-based invalidation |
| Network latency to Valkey | Slow operations | Local caching, connection pooling |

---

## Future Considerations (Phase 4+)

1. **Distributed Locks**: For concurrent table operations
2. **Message Queue**: Async job processing via Valkey Streams
3. **Session Compression**: Reduce memory for large DataFrames
4. **Query Plan Caching**: Cache DuckDB query plans
5. **Cross-Region Replication**: Valkey cluster for HA
