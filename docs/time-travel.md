# Time Travel

Apache Iceberg maintains a history of table snapshots, enabling time travel queries and data recovery. Catalyst provides full access to these capabilities.

## Overview

Every write operation to an Iceberg table creates a new snapshot. Snapshots are immutable and form a history chain, allowing you to:

- Query data as it existed at any point in time
- Compare data between different versions
- Recover from accidental deletes or bad data
- Audit data changes over time

## Snapshot Concepts

| Term | Description |
|------|-------------|
| **Snapshot** | An immutable view of the table at a point in time |
| **Snapshot ID** | Unique identifier for a snapshot (large integer) |
| **Current Snapshot** | The snapshot visible in normal queries |
| **Parent Snapshot** | The snapshot this one was derived from |
| **Operation** | Type of write that created the snapshot (append, overwrite, delete) |

## Query by Snapshot ID

Query data as it existed at a specific snapshot.

### API

```http
GET /data/{catalog}/{namespace}/{table}?snapshot_id={id}&limit=1000
```

**Example:**
```bash
curl "http://localhost:8000/data/baseball/mlb/batting?snapshot_id=7083832144994534029&limit=100"
```

### UI

1. Navigate to **Catalog** tab
2. Select a table
3. Go to **Snapshots** tab
4. Click **Time Travel** button
5. Select a snapshot from the dropdown
6. Click **Query Historical Data**

## Query by Timestamp

Query data as it existed at a specific time. Iceberg finds the snapshot that was current at that timestamp.

### API

```http
GET /data/{catalog}/{namespace}/{table}?as_of={timestamp}&limit=1000
```

**Example:**
```bash
# Query data as of January 15, 2024
curl "http://localhost:8000/data/baseball/mlb/batting?as_of=2024-01-15T12:00:00&limit=100"
```

### UI

1. Navigate to **Catalog** tab
2. Select a table
3. Go to **Snapshots** tab
4. Click **Time Travel** button
5. Select **By Timestamp** tab
6. Enter or select a date/time
7. Click **Query Historical Data**

## Rollback Procedure

Rollback reverts the table's current snapshot to a previous one. Data written after the target snapshot becomes invisible but is not deleted.

### API

```http
POST /tables/{namespace}/{table_name}/rollback
Content-Type: application/json

{
  "snapshot_id": 7083832144994534029
}
```

**Response:**
```json
{
  "table": "baseball.mlb.batting",
  "previous_snapshot_id": 8194943255105645040,
  "current_snapshot_id": 7083832144994534029,
  "rolled_back_to": 7083832144994534029,
  "success": true
}
```

### UI

1. Navigate to **Catalog** tab
2. Select a table
3. Go to **Snapshots** tab
4. Click **Rollback** button
5. Select target snapshot from dropdown
6. Review snapshot details (timestamp, operation, record count)
7. Check confirmation box
8. Click **Rollback**

### Recovery After Rollback

After rollback, the "newer" snapshots still exist. You can roll forward by:

1. Noting the snapshot ID of the data you want to recover
2. Rolling back to that newer snapshot
3. Or querying that snapshot via time travel

## Viewing Snapshots

### API

```http
GET /tables/{namespace}/{table_name}/snapshots
```

**Response:**
```json
{
  "snapshots": [
    {
      "snapshot_id": 7083832144994534029,
      "parent_snapshot_id": null,
      "timestamp_ms": 1700000000000,
      "operation": "append",
      "summary": {
        "total-records": "1000",
        "total-files-size": "45678"
      }
    },
    {
      "snapshot_id": 8194943255105645040,
      "parent_snapshot_id": 7083832144994534029,
      "timestamp_ms": 1700100000000,
      "operation": "append",
      "summary": {
        "total-records": "2000",
        "total-files-size": "91234"
      }
    }
  ],
  "table": "baseball.mlb.batting"
}
```

### UI

1. Navigate to **Catalog** tab
2. Select a table
3. Go to **Snapshots** tab
4. View the snapshot history table showing:
   - Snapshot ID
   - Timestamp
   - Operation type
   - Record count
   - File size

## Use Cases

### 1. Audit Data Changes

Track what data looked like before a specific change:

```bash
# Find the snapshot before the problematic write
curl "http://localhost:8000/tables/catalog/ns/table/snapshots"

# Query data at that snapshot
curl "http://localhost:8000/data/catalog/ns/table?snapshot_id=12345&limit=1000"
```

### 2. Recover from Accidental Delete

```bash
# 1. Find the snapshot before the delete
curl "http://localhost:8000/tables/catalog/ns/table/snapshots"

# 2. Rollback to pre-delete snapshot
curl -X POST "http://localhost:8000/tables/catalog/ns/table/rollback" \
  -H "Content-Type: application/json" \
  -d '{"snapshot_id": 12345}'
```

### 3. Compare Data Between Versions

Use the Time Travel Viewer to:
1. Query data at snapshot A
2. Note the row count
3. Query data at snapshot B
4. Compare the differences

### 4. Reproduce Historical Analysis

When you need to reproduce an analysis from a specific date:

```bash
# Query data as it was on the analysis date
curl "http://localhost:8000/data/catalog/ns/table?as_of=2024-01-15T00:00:00"
```

### 5. Investigate Data Quality Issues

When bad data is detected:

1. Identify when the issue was introduced (check snapshot timestamps)
2. Query data before and after to identify the problematic write
3. Either rollback or use the historical data to fix forward

## Snapshot Operations Summary

| Operation | Creates Snapshot | Snapshot Type |
|-----------|------------------|---------------|
| INSERT/APPEND | Yes | `append` |
| OVERWRITE | Yes | `overwrite` |
| DELETE rows | Yes | `delete` |
| UPDATE rows | Yes | `overwrite` |
| Schema evolution | No | - |
| Rollback | Yes | `rollback` (sets current pointer) |

## Best Practices

1. **Regular Snapshots**: Normal write operations automatically create snapshots
2. **Monitor Snapshot Count**: Many snapshots increase metadata size; use compaction
3. **Test Rollbacks**: Practice rollback procedures before you need them
4. **Document Critical Snapshots**: Note snapshot IDs before major changes
5. **Retention Policy**: Old snapshots can be expired to save storage

## Limitations

- Time travel requires the snapshot to still exist (not expired)
- Querying very old snapshots may be slower (more metadata to read)
- Rollback changes the current snapshot but doesn't delete data
- Snapshot metadata is stored in the catalog database

## Related Documentation

- [Schema Evolution](./schema-evolution.md) - Changing table structure
- [Catalog Health](./catalog-health.md) - Table maintenance and compaction
- [Query](./query.md) - SQL query execution
