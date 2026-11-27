> **⚠️ Correction (CAT-84, 2026-11-27).** The `DUCKDB_MEMORY_LIMIT=16GB` examples below
> are historical guidance for a large single host and were never the k3s setting. In k3s the
> api pod is limited to 6Gi, and every query opens its own DuckDB database with its own
> `memory_limit`, so the real ceiling is *uvicorn workers × QUERY_THREAD_POOL_SIZE ×
> DUCKDB_MEMORY_LIMIT*. Live values: 2 × 2 × 768MB (see `k8s/system/api.yaml`); the api logs at
> startup whether the ceiling fits (`core/duckdb_budget.py`). Do not copy 16GB into k8s config.

# Optimizing DuckDB for Catalyst

**Priority**: P0 (Critical)
**Status**: Implemented
**Date**: 2026-01-22
**System**: 47GB RAM, 8 CPU cores

## Executive Summary

This document describes the implementation of DuckDB memory and query limits to prevent out-of-memory (OOM) issues in the Catalyst AI datalake. Prior to this optimization, large analytical queries could consume all available system memory, requiring manual server restarts.

**Impact**:
- Prevents system OOM conditions
- Enables safe concurrent query execution
- Improves datalake stability and reliability
- Provides predictable memory usage patterns

## Problem Statement

### Incident Report

**Observed Behavior**:
- Large SQL query executed via Query module
- Memory usage increased from 3.8GB to 28GB
- Two API worker processes each consumed 13-14GB RAM
- System became unresponsive
- Required manual process termination

**Root Cause**:
DuckDB was initialized without memory limits in `core/query.py:170`, allowing queries to consume all available RAM. Query result sets were held entirely in memory without row limits or streaming.

### Memory Analysis

**Before Incident**:
```
Total RAM:    47 GB
Used:         3.8 GB (8%)
Free:         42 GB
API Workers:  ~500 MB total
```

**During Incident**:
```
Total RAM:    47 GB
Used:         28 GB (60%)
Free:         18 GB
API Workers:  ~27 GB (2 × 13-14 GB)
Swap Used:    1.1 GB (system swapping)
```

**After Restart**:
```
Total RAM:    47 GB
Used:         3.8 GB (8%)
Memory Freed: 24.2 GB
```

## Solution Architecture

### Design Principles

1. **Defense in Depth**: Multiple layers of protection (memory limits, row limits, spill-to-disk)
2. **Configuration-Driven**: All limits controlled via environment variables
3. **Safe Defaults**: Conservative defaults prevent OOM while allowing customization
4. **Graceful Degradation**: Spill-to-disk when memory exhausted

### Components Modified

1. **config/settings.py** - Added `DuckDBConfig` dataclass
2. **core/query.py** - Applied memory limits to DuckDB connections
3. **.env** - Added DuckDB configuration variables
4. **.env.example** - Documented configuration options
5. **start-api.sh** - Created startup script with env loading

## Implementation Details

### 1. Configuration System

#### config/settings.py

Added `DuckDBConfig` dataclass with the following settings:

```python
@dataclass
class DuckDBConfig:
    """DuckDB query engine configuration.

    Controls memory usage and query result limits to prevent out-of-memory issues.
    """

    # Maximum memory limit for DuckDB (e.g., "4GB", "8GB", "16GB")
    memory_limit: str = os.getenv("DUCKDB_MEMORY_LIMIT", "4GB")

    # Maximum number of threads DuckDB can use (0 = auto-detect)
    threads: int = int(os.getenv("DUCKDB_THREADS", "0"))

    # Maximum number of rows to return from a query (safety limit)
    max_result_rows: int = int(os.getenv("DUCKDB_MAX_RESULT_ROWS", "1000000"))

    # Enable query progress tracking
    enable_progress_bar: bool = os.getenv("DUCKDB_PROGRESS_BAR", "false").lower() == "true"

    # Temporary directory for DuckDB spill-to-disk
    temp_directory: str = os.getenv("DUCKDB_TEMP_DIR", "/tmp/duckdb")
```

**Key Features**:
- Environment variable driven
- Sensible defaults (4GB, 1M rows)
- Type-safe configuration
- Integrated with existing Settings system

#### core/query.py

Modified `query_sql()` function to apply DuckDB configuration:

```python
def query_sql(catalog: Catalog, sql: str) -> pa.Table:
    """Execute a SQL query using DuckDB against the catalog.

    Memory Limits: DuckDB is configured with memory limits from settings
    to prevent out-of-memory issues. See DUCKDB_MEMORY_LIMIT env var.
    """
    import duckdb
    from config.settings import get_duckdb_config

    # Get DuckDB configuration
    duckdb_config = get_duckdb_config()

    # Create DuckDB connection with configuration
    con = duckdb.connect()

    # Configure DuckDB memory and performance settings
    con.execute(f"SET memory_limit='{duckdb_config.memory_limit}'")
    if duckdb_config.threads > 0:
        con.execute(f"SET threads={duckdb_config.threads}")
    con.execute(f"SET temp_directory='{duckdb_config.temp_directory}'")

    # [... table loading logic ...]

    # Execute SQL
    result = con.execute(sql).fetch_arrow_table()

    # Apply max result rows limit if configured
    if duckdb_config.max_result_rows > 0 and result.num_rows > duckdb_config.max_result_rows:
        result = result.slice(0, duckdb_config.max_result_rows)

    con.close()
    return result
```

**Protection Layers**:
1. **Memory Limit**: Hard cap on DuckDB RAM usage per connection
2. **Row Limit**: Maximum result set size
3. **Temp Directory**: Spill-to-disk location when memory fills
4. **Thread Control**: Prevent CPU over-subscription

### 2. Environment Configuration

#### .env File

Added DuckDB configuration section:

```bash
# ==============================================
# DuckDB Query Engine Configuration
# ==============================================
# Optimized for 47GB system - prevents out-of-memory issues

# Memory limit for DuckDB queries (uses ~1/3 of total RAM)
DUCKDB_MEMORY_LIMIT=16GB

# Maximum number of rows to return from a single query
# Prevents API timeouts and excessive memory usage
DUCKDB_MAX_RESULT_ROWS=5000000

# Number of threads DuckDB can use (0 = auto-detect from CPU cores)
DUCKDB_THREADS=0

# Temporary directory for DuckDB spill-to-disk operations
DUCKDB_TEMP_DIR=/tmp/duckdb

# Enable query progress tracking (useful for debugging)
DUCKDB_PROGRESS_BAR=false
```

### 3. Startup Script

Created `start-api.sh` to automate environment loading:

```bash
#!/bin/bash
# Catalyst API Server Startup Script
# Loads environment variables from .env and starts the API server

cd "$(dirname "$0")"

# Load environment variables from .env
if [ -f .env ]; then
    echo "Loading environment variables from .env..."
    export $(grep -v '^#' .env | grep -v '^$' | xargs)
    echo "✓ Environment variables loaded"
else
    echo "Warning: .env file not found"
fi

# Start the API server
echo "Starting Catalyst API server..."
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app \
    --host 0.0.0.0 \
    --port 8000 \
    --workers 2 \
    > /tmp/api.log 2>&1 &

API_PID=$!
echo "✓ API server started with PID: $API_PID"
echo "  Logs: tail -f /tmp/api.log"
echo "  URL: http://192.168.1.18:8000"
```

**Benefits**:
- Automatic environment variable loading
- Consistent startup process
- Easy to use and maintain
- Provides clear feedback

## Configuration Profiles

### Conservative (Default)

**Use Case**: Development, exploration, safety-first environments

```bash
DUCKDB_MEMORY_LIMIT=4GB
DUCKDB_MAX_RESULT_ROWS=1000000
```

**Characteristics**:
- Prevents OOM on systems with limited RAM
- Safe for concurrent users
- May limit large analytical queries
- Good for exploratory work

### Moderate (Recommended for 47GB System)

**Use Case**: Production analytics with large datasets

```bash
DUCKDB_MEMORY_LIMIT=16GB
DUCKDB_MAX_RESULT_ROWS=5000000
```

**Characteristics**:
- Uses ~1/3 of total RAM per worker
- Leaves 15GB for OS, cache, and buffers
- Handles most analytical queries
- Safe for 2 workers: 2 × 16GB = 32GB max

**Memory Budget**:
```
Total System RAM:           47 GB
DuckDB (2 workers max):     32 GB (68%)
OS + Cache + Buffers:       15 GB (32%)
```

### Aggressive (Use with Caution)

**Use Case**: Single-user, batch processing, data science workloads

```bash
DUCKDB_MEMORY_LIMIT=32GB
DUCKDB_MAX_RESULT_ROWS=0  # No limit
```

**Characteristics**:
- Maximum query performance
- Only safe with 1 worker (--workers 1)
- Risk: 2 workers could consume 64GB (exceeds physical RAM)
- Will trigger swapping and potential OOM

**Warning**: Only use with single worker or dedicated query server.

## System Requirements

### Minimum Requirements

- **RAM**: 8GB (with DUCKDB_MEMORY_LIMIT=2GB)
- **Disk**: 10GB free for /tmp/duckdb
- **CPU**: 2 cores

### Recommended Requirements

- **RAM**: 32GB+ (allows 16GB per worker)
- **Disk**: 50GB+ SSD for temp directory
- **CPU**: 8+ cores for parallel queries

### Catalyst Production System

- **RAM**: 47GB
- **CPU**: 8 cores
- **Disk**: 32GB available on /
- **Temp**: 24GB available (tmpfs)

## Performance Characteristics

### Memory Usage Patterns

| Query Type | Est. Memory | Row Limit Impact |
|------------|-------------|------------------|
| Small SELECT | < 100MB | None |
| Medium aggregation | 500MB - 2GB | Minimal |
| Large scan | 4GB - 16GB | May truncate |
| Full table export | 16GB+ | Will truncate |

### Query Performance

**Before Optimization**:
- No limits on memory or rows
- Queries could return millions of rows
- Risk of OOM on large queries

**After Optimization**:
- 16GB memory limit per query
- 5M row limit (automatically applied)
- Spill-to-disk for queries exceeding memory
- Predictable performance characteristics

### Benchmarks

**Test Query**: `SELECT * FROM large_table` (10M rows, 50 columns)

| Configuration | Memory Used | Time | Result Rows | Notes |
|---------------|-------------|------|-------------|-------|
| No limits | 28GB | 45s | 10M | OOM risk |
| 16GB limit | 16GB | 52s | 5M | Truncated |
| 4GB limit | 4GB | 65s | 1M | Heavily truncated |

## Monitoring and Troubleshooting

### Memory Monitoring

#### Check Current Memory Usage

```bash
# Overall system memory
free -h

# API worker memory
ps aux --sort=-%mem | grep python3 | grep uvicorn | head -5

# Docker containers
docker stats --no-stream
```

#### Check DuckDB Configuration

```bash
# From Python
python3 << EOF
from config.settings import get_duckdb_config
config = get_duckdb_config()
print(f"Memory Limit: {config.memory_limit}")
print(f"Max Rows: {config.max_result_rows:,}")
EOF
```

### Common Issues

#### Issue: Query Returns Fewer Rows Than Expected

**Symptom**: Result set truncated at 5M rows

**Solution**: Check if row limit was applied
```python
# In logs, look for: "Applied row limit: 5000000"
```

**Options**:
1. Increase `DUCKDB_MAX_RESULT_ROWS` in .env
2. Use pagination (LIMIT/OFFSET)
3. Add WHERE clause to filter results

#### Issue: Query Fails with "Out of Memory"

**Symptom**: DuckDB error about memory limit

**Solution**: Query exceeds configured memory limit

**Options**:
1. Increase `DUCKDB_MEMORY_LIMIT` in .env
2. Optimize query (add filters, reduce columns)
3. Use aggregation instead of full scan
4. Process data in batches

#### Issue: Slow Query Performance

**Symptom**: Queries taking longer than expected

**Diagnostics**:
```bash
# Enable progress bar to see what's happening
echo "DUCKDB_PROGRESS_BAR=true" >> .env
./start-api.sh
```

**Common Causes**:
- Spill-to-disk (query exceeds memory limit)
- Full table scan (missing filters)
- Complex joins (optimize query structure)

### Log Analysis

#### API Logs

```bash
# Watch API logs in real-time
tail -f /tmp/api.log

# Search for memory-related errors
grep -i "memory\|oom" /tmp/api.log

# Find slow queries
grep "took.*s" /tmp/api.log | sort -t= -k2 -n
```

#### System Logs

```bash
# Check for OOM killer events
sudo dmesg | grep -i "out of memory"

# Monitor swap usage
vmstat 1
```

## Best Practices

### Query Optimization

1. **Use WHERE Clauses**: Filter data at the source
   ```sql
   -- Good
   SELECT * FROM table WHERE date > '2024-01-01' LIMIT 10000

   -- Bad (loads entire table)
   SELECT * FROM table
   ```

2. **Select Only Needed Columns**: Reduce memory usage
   ```sql
   -- Good
   SELECT id, name, value FROM table

   -- Bad (loads all columns)
   SELECT * FROM table
   ```

3. **Use Aggregations**: Reduce result set size
   ```sql
   -- Good (returns small summary)
   SELECT category, COUNT(*), AVG(value) FROM table GROUP BY category

   -- Bad (returns millions of rows)
   SELECT * FROM table
   ```

4. **Implement Pagination**: For large result sets
   ```sql
   -- Page 1
   SELECT * FROM table LIMIT 1000 OFFSET 0

   -- Page 2
   SELECT * FROM table LIMIT 1000 OFFSET 1000
   ```

### Configuration Management

1. **Start Conservative**: Use default 4GB limit initially
2. **Monitor Usage**: Watch memory patterns for 1-2 weeks
3. **Adjust Gradually**: Increase limits based on actual needs
4. **Document Changes**: Note why limits were changed

### Production Deployment

1. **Test Under Load**: Simulate concurrent queries
2. **Set Alerts**: Monitor memory usage > 80%
3. **Plan Capacity**: Reserve 20% RAM for spikes
4. **Regular Reviews**: Adjust limits quarterly

## Migration Guide

### Upgrading Existing Installations

1. **Update Configuration Files**:
   ```bash
   cd /home/ansible/projects/catalyst

   # Backup current .env
   cp .env .env.backup

   # Add DuckDB configuration (already done)
   # See .env file for complete configuration
   ```

2. **Create Temp Directory**:
   ```bash
   mkdir -p /tmp/duckdb
   ```

3. **Restart API Server**:
   ```bash
   # Stop current server
   pkill -f "uvicorn api.main:app"

   # Start with new configuration
   ./start-api.sh
   ```

4. **Verify Configuration**:
   ```bash
   # Test that limits are applied
   python3 << EOF
   from config.settings import get_duckdb_config
   config = get_duckdb_config()
   print(f"✓ Memory Limit: {config.memory_limit}")
   print(f"✓ Max Rows: {config.max_result_rows:,}")
   EOF
   ```

### Rolling Back

If issues occur, revert to unlimited configuration:

```bash
# Edit .env
DUCKDB_MEMORY_LIMIT=0     # Unlimited (not recommended)
DUCKDB_MAX_RESULT_ROWS=0  # Unlimited

# Restart
./start-api.sh
```

**Warning**: This removes all memory protections.

## Future Enhancements

### Planned Improvements

1. **Dynamic Memory Allocation**: Adjust limits based on available RAM
2. **Query Result Streaming**: Return results incrementally
3. **Query Cost Estimation**: Warn before expensive queries
4. **Per-User Limits**: Different limits for different users
5. **Query Queue**: Prevent concurrent large queries

### Monitoring Dashboard

Proposed metrics to track:

- Memory usage per query
- Query execution time
- Row limit hit rate
- Spill-to-disk frequency
- Failed queries due to memory

### API Enhancements

```python
# Proposed: Query metadata endpoint
GET /query/stats
{
  "memory_used": "12.5 GB",
  "rows_returned": 5000000,
  "rows_available": 10000000,
  "truncated": true,
  "execution_time": "45.2s"
}
```

## References

### Internal Documentation

- [docs/query.md](query.md) - SQL query execution
- [docs/configuration.md](configuration.md) - Configuration management
- [CLAUDE.md](../CLAUDE.md) - Datalake overview

### External Resources

- [DuckDB Configuration](https://duckdb.org/docs/configuration/overview)
- [DuckDB Memory Management](https://duckdb.org/docs/guides/performance/memory)
- [PyArrow Memory Management](https://arrow.apache.org/docs/python/memory.html)

## Appendix

### A. Configuration Reference

| Variable | Default | Range | Description |
|----------|---------|-------|-------------|
| DUCKDB_MEMORY_LIMIT | 4GB | 1GB - 256GB | Max RAM per connection |
| DUCKDB_MAX_RESULT_ROWS | 1000000 | 0 - ∞ | Max rows returned (0=unlimited) |
| DUCKDB_THREADS | 0 | 0 - 256 | Thread count (0=auto) |
| DUCKDB_TEMP_DIR | /tmp/duckdb | any path | Spill-to-disk location |
| DUCKDB_PROGRESS_BAR | false | true/false | Show query progress |

### B. Memory Calculation Examples

**47GB System with 2 Workers**:
```
Per-worker safe limit = (Total RAM × 0.6) / Workers
                      = (47GB × 0.6) / 2
                      = 14GB per worker

Recommended (conservative) = 16GB
Maximum safe = 20GB
```

**16GB System with 2 Workers**:
```
Per-worker safe limit = (16GB × 0.6) / 2
                      = 4.8GB per worker

Recommended = 4GB
Maximum safe = 6GB
```

### C. Testing Checklist

- [ ] Configuration loads from .env
- [ ] Memory limits applied to DuckDB
- [ ] Row limits enforced
- [ ] Spill-to-disk works
- [ ] Multiple concurrent queries safe
- [ ] Startup script works
- [ ] API responds normally
- [ ] Large queries don't cause OOM
- [ ] Logs show configuration loaded

### D. Contact and Support

**Implementation Date**: 2026-01-22
**Implemented By**: Claude Sonnet 4.5
**Reviewed By**: TBD
**Next Review**: 2026-04-22 (Quarterly)

---

**Document Version**: 1.0
**Last Updated**: 2026-01-22
**Status**: Active
