# Apache Iceberg Support

Catalyst is built on Apache Iceberg, providing enterprise-grade data lake capabilities including ACID transactions, schema evolution, and time travel queries.

## Overview

Apache Iceberg is an open table format designed for huge analytic datasets. Catalyst leverages Iceberg through PyIceberg to provide:

| Feature | Description | Status |
|---------|-------------|--------|
| **Table Management** | Create, read, update, delete Iceberg tables | ✅ Implemented |
| **Partitioning** | Partition transforms for query optimization | ✅ Implemented |
| **Time Travel** | Query historical data and rollback | ✅ Implemented |
| **Schema Evolution** | Add, drop, rename, update columns safely | ✅ Implemented |
| **Row-Level Operations** | Delete and overwrite filtered rows | ✅ Implemented |

## Table Naming Convention

All tables use a three-level naming hierarchy:

```
catalog.namespace.table
```

**Examples:**
- `baseball.bronze.batting` - Bronze tier batting data
- `analytics.gold.daily_sales` - Gold tier aggregated sales
- `mlb.imported.players` - Imported player records

**Naming Rules:**
- Names must be lowercase
- Start with a letter
- Contain only letters, numbers, and underscores
- No spaces or special characters

---

## Partitioning

Partitioning improves query performance by organizing data into logical groups. When you query a partitioned table, Iceberg prunes partitions that don't match your filter, reducing I/O.

### Partition Transforms

| Transform | Syntax | Description | Best For |
|-----------|--------|-------------|----------|
| `identity` | `column` | Exact value | Country, status codes |
| `year` | `year(column)` | Extract year | Event logs |
| `month` | `month(column)` | Extract year-month | Monthly reports |
| `day` | `day(column)` | Extract year-month-day | Daily metrics |
| `hour` | `hour(column)` | Extract hour | High-volume events |
| `bucket` | `bucket(N, column)` | Hash into N buckets | High-cardinality IDs |
| `truncate` | `truncate(W, column)` | Truncate to width W | ZIP codes, prefixes |

### Creating Partitioned Tables

**API Request:**
```bash
curl -X POST "http://192.168.1.18:8000/tables" \
  -H "Content-Type: application/json" \
  -d '{
    "catalog": {"name": "analytics"},
    "namespace": {"name": "events", "quality": "bronze"},
    "table": {
      "name": "user_events",
      "fields": [
        {"name": "event_id", "data_type": "string"},
        {"name": "user_id", "data_type": "string"},
        {"name": "event_time", "data_type": "timestamp"},
        {"name": "country", "data_type": "string"}
      ],
      "partition_by": [
        {"source_column": "event_time", "transform": "day"},
        {"source_column": "country"}
      ]
    }
  }'
```

### Viewing Partition Specification

```bash
curl "http://192.168.1.18:8000/tables/analytics/events/user_events/partitions"
```

**Response:**
```json
{
  "table": "analytics.events.user_events",
  "partition_spec": [
    {
      "field_id": 1000,
      "source_column": "event_time",
      "transform": "day",
      "name": "event_time_day"
    },
    {
      "field_id": 1001,
      "source_column": "country",
      "transform": "identity",
      "name": "country"
    }
  ],
  "is_partitioned": true
}
```

### Partition Transform Examples

**Time-based partitioning for event data:**
```json
{
  "partition_by": [
    {"source_column": "event_time", "transform": "day"}
  ]
}
```

**Multi-level partitioning:**
```json
{
  "partition_by": [
    {"source_column": "year", "transform": "identity"},
    {"source_column": "region"}
  ]
}
```

**Bucket partitioning for high-cardinality columns:**
```json
{
  "partition_by": [
    {"source_column": "user_id", "transform": "bucket", "transform_arg": 16}
  ]
}
```

---

## Time Travel

Iceberg maintains a complete history of table changes through snapshots. Time travel enables querying historical data and recovering from mistakes.

### Viewing Snapshots

```bash
curl "http://192.168.1.18:8000/tables/baseball/bronze/batting/snapshots"
```

**Response:**
```json
{
  "table": "baseball.bronze.batting",
  "snapshots": [
    {
      "snapshot_id": 1234567890123,
      "parent_snapshot_id": null,
      "timestamp_ms": 1706817600000,
      "operation": "append",
      "summary": {
        "added-files-count": "5",
        "total-records": "50000"
      }
    },
    {
      "snapshot_id": 2345678901234,
      "parent_snapshot_id": 1234567890123,
      "timestamp_ms": 1706904000000,
      "operation": "overwrite",
      "summary": {
        "added-files-count": "3",
        "deleted-files-count": "2",
        "total-records": "48000"
      }
    }
  ],
  "current_snapshot_id": 2345678901234
}
```

### Querying Historical Data

**By snapshot ID:**
```bash
curl "http://192.168.1.18:8000/tables/baseball/bronze/batting/data?snapshot_id=1234567890123&limit=100"
```

**By timestamp (ISO format):**
```bash
curl "http://192.168.1.18:8000/tables/baseball/bronze/batting/data?as_of=2024-01-15T12:00:00Z&limit=100"
```

**Response includes time travel context:**
```json
{
  "table": "baseball.bronze.batting",
  "snapshot_id": 1234567890123,
  "schema": [...],
  "data": {...},
  "row_count": 100
}
```

### Rolling Back a Table

Rolling back reverts the table's current state to a previous snapshot. Data written after the target snapshot becomes invisible (but is not deleted).

```bash
curl -X POST "http://192.168.1.18:8000/tables/baseball/bronze/batting/rollback?snapshot_id=1234567890123"
```

**Response:**
```json
{
  "table": "baseball.bronze.batting",
  "previous_snapshot_id": 2345678901234,
  "current_snapshot_id": 1234567890123,
  "rolled_back_to": 1234567890123,
  "success": true
}
```

> **Warning:** Rollback is a destructive operation. All data written after the target snapshot will become invisible. Use time travel queries to preview data before rolling back.

---

## Schema Evolution

Iceberg supports safe schema changes that preserve data integrity and backward compatibility.

### Safe Schema Changes

| Operation | Description | Safe? |
|-----------|-------------|-------|
| Add column | Add new column (nullable by default) | ✅ |
| Drop column | Remove column (data preserved, becomes invisible) | ✅ |
| Rename column | Change column name (field ID preserved) | ✅ |
| Reorder columns | Change column position | ✅ |
| Widen type | int→long, float→double | ✅ |
| Make optional | required→nullable | ✅ |
| Update doc | Change column documentation | ✅ |

**Not Allowed (would break data):**
- Narrow type (long→int)
- Change type (string→int)
- Make required (nullable→required)

### Adding a Column

```bash
curl -X POST "http://192.168.1.18:8000/tables/baseball/bronze/batting/schema/columns" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "batting_avg",
    "data_type": "double",
    "nullable": true,
    "doc": "Calculated batting average"
  }'
```

**With position (add after specific column):**
```json
{
  "name": "batting_avg",
  "data_type": "double",
  "after": "hits"
}
```

### Dropping a Column

```bash
curl -X DELETE "http://192.168.1.18:8000/tables/baseball/bronze/batting/schema/columns/deprecated_field"
```

> **Note:** Partition columns cannot be dropped. The API will return an error if you try to drop a column used in the partition specification.

### Renaming a Column

```bash
curl -X PUT "http://192.168.1.18:8000/tables/baseball/bronze/batting/schema/columns/old_name/rename" \
  -H "Content-Type: application/json" \
  -d '{
    "new_name": "new_column_name"
  }'
```

### Updating a Column

**Widen type (int → long):**
```bash
curl -X PATCH "http://192.168.1.18:8000/tables/baseball/bronze/batting/schema/columns/year" \
  -H "Content-Type: application/json" \
  -d '{
    "new_type": "long"
  }'
```

**Update documentation:**
```bash
curl -X PATCH "http://192.168.1.18:8000/tables/baseball/bronze/batting/schema/columns/runs" \
  -H "Content-Type: application/json" \
  -d '{
    "doc": "Total runs scored in the season"
  }'
```

**Make column optional:**
```bash
curl -X PATCH "http://192.168.1.18:8000/tables/baseball/bronze/batting/schema/columns/player_id" \
  -H "Content-Type: application/json" \
  -d '{
    "make_optional": true
  }'
```

### Reordering Columns

**Move to first position:**
```bash
curl -X PUT "http://192.168.1.18:8000/tables/baseball/bronze/batting/schema/columns/player_name/position" \
  -H "Content-Type: application/json" \
  -d '{
    "position": "first"
  }'
```

**Move after another column:**
```bash
curl -X PUT "http://192.168.1.18:8000/tables/baseball/bronze/batting/schema/columns/batting_avg/position" \
  -H "Content-Type: application/json" \
  -d '{
    "position": "hits"
  }'
```

### Viewing Schema History

```bash
curl "http://192.168.1.18:8000/tables/baseball/bronze/batting/schema/history"
```

**Response:**
```json
{
  "table": "baseball.bronze.batting",
  "schema_versions": [
    {
      "schema_id": 0,
      "fields": [
        {"field_id": 1, "name": "player_id", "type": "string", "required": true},
        {"field_id": 2, "name": "year", "type": "int", "required": true},
        {"field_id": 3, "name": "hits", "type": "int", "required": false}
      ],
      "field_count": 3
    },
    {
      "schema_id": 1,
      "fields": [
        {"field_id": 1, "name": "player_id", "type": "string", "required": true},
        {"field_id": 2, "name": "year", "type": "long", "required": true},
        {"field_id": 3, "name": "hits", "type": "int", "required": false},
        {"field_id": 4, "name": "batting_avg", "type": "double", "required": false}
      ],
      "field_count": 4
    }
  ],
  "version_count": 2
}
```

---

## Row-Level Operations

Iceberg supports row-level deletes and overwrites, enabling data correction without rewriting entire tables.

### Deleting Rows

Delete rows matching a filter expression:

```bash
curl -X DELETE "http://192.168.1.18:8000/tables/baseball/bronze/batting/data" \
  -H "Content-Type: application/json" \
  -d '{
    "filter": "year < 1950",
    "confirm": true
  }'
```

**Response:**
```json
{
  "success": true,
  "operation": "delete_rows",
  "table": "baseball.bronze.batting",
  "filter": "year < 1950",
  "previous_snapshot_id": 1234567890123,
  "snapshot_id": 2345678901234
}
```

> **Safety:** The `filter` parameter is **required**. Catalyst will not allow deleting all rows without a filter to prevent accidental data loss.

### Overwriting Filtered Rows

Replace rows matching a filter with new data:

```bash
curl -X PUT "http://192.168.1.18:8000/tables/baseball/bronze/batting/data" \
  -H "Content-Type: application/json" \
  -d '{
    "filter": "year = 2024 AND team = '\''NYY'\''",
    "data": {
      "player_id": ["p001", "p002", "p003"],
      "year": [2024, 2024, 2024],
      "team": ["NYY", "NYY", "NYY"],
      "hits": [150, 120, 98]
    }
  }'
```

**Response:**
```json
{
  "success": true,
  "operation": "overwrite_filtered",
  "table": "baseball.bronze.batting",
  "filter": "year = 2024 AND team = 'NYY'",
  "rows_written": 3,
  "previous_snapshot_id": 2345678901234,
  "snapshot_id": 3456789012345
}
```

### Common Use Cases

**Correcting bad data:**
```json
{
  "filter": "import_batch = 'batch_2024_01_corrupted'",
  "confirm": true
}
```

**Replacing outdated records:**
```json
{
  "filter": "region = 'us-west' AND date = '2024-01-15'",
  "data": {
    "region": ["us-west", "us-west"],
    "date": ["2024-01-15", "2024-01-15"],
    "value": [100, 200]
  }
}
```

**Archiving old data (delete + time travel for recovery):**
```json
{
  "filter": "created_at < '2020-01-01'",
  "confirm": true
}
```

---

## Supported Data Types

| Type | Description | Example Values |
|------|-------------|----------------|
| `string` | UTF-8 text | "hello", "user_123" |
| `long` | 64-bit integer | 9223372036854775807 |
| `int` / `integer` | 32-bit integer | 2147483647 |
| `double` | 64-bit floating point | 3.14159265359 |
| `float` | 32-bit floating point | 3.14 |
| `boolean` | True/False | true, false |
| `date` | Calendar date | "2024-01-15" |
| `timestamp` | Timestamp with microseconds | "2024-01-15T12:30:00Z" |
| `binary` | Binary data | (base64 encoded) |

### Type Widening Rules

These type promotions are safe and preserve all data:

| From | To |
|------|----|
| `int` | `long` |
| `float` | `double` |

---

## API Endpoints Summary

### Table Operations
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/tables` | Create table (with optional partitioning) |
| GET | `/tables/{namespace}/{table}` | Get table metadata |
| DELETE | `/tables/{namespace}/{table}` | Drop table |

### Partitioning
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/tables/{namespace}/{table}/partitions` | Get partition specification |

### Time Travel
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/tables/{namespace}/{table}/snapshots` | List all snapshots |
| GET | `/tables/{namespace}/{table}/data?snapshot_id=X` | Query at snapshot |
| GET | `/tables/{namespace}/{table}/data?as_of=ISO` | Query as of timestamp |
| POST | `/tables/{namespace}/{table}/rollback?snapshot_id=X` | Rollback to snapshot |

### Schema Evolution
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/tables/{namespace}/{table}/schema/columns` | Add column |
| DELETE | `/tables/{namespace}/{table}/schema/columns/{col}` | Drop column |
| PUT | `/tables/{namespace}/{table}/schema/columns/{col}/rename` | Rename column |
| PATCH | `/tables/{namespace}/{table}/schema/columns/{col}` | Update column |
| PUT | `/tables/{namespace}/{table}/schema/columns/{col}/position` | Reorder column |
| GET | `/tables/{namespace}/{table}/schema/history` | Schema version history |

### Row-Level Operations
| Method | Endpoint | Description |
|--------|----------|-------------|
| DELETE | `/tables/{namespace}/{table}/data` | Delete rows matching filter |
| PUT | `/tables/{namespace}/{table}/data` | Overwrite rows matching filter |

---

## Best Practices

### Partitioning Strategy

1. **Choose low-cardinality columns** for identity partitions
2. **Use time-based transforms** (day, month) for event data
3. **Use bucket transforms** for high-cardinality columns like user IDs
4. **Avoid over-partitioning** - target 100MB-1GB per partition
5. **Consider query patterns** - partition by columns used in WHERE clauses

### Schema Evolution

1. **Add columns as nullable** to avoid breaking existing data
2. **Use documentation** to track column semantics
3. **Review schema history** before making changes
4. **Test with time travel** before committing to schema changes
5. **Don't drop columns lightly** - use time travel if recovery needed

### Row-Level Operations

1. **Always use specific filters** - never delete without constraints
2. **Preview with SELECT** before DELETE - use SQL to verify affected rows
3. **Use time travel for recovery** - rollback if delete was incorrect
4. **Batch large deletes** - use date ranges to avoid huge transactions
5. **Monitor snapshot growth** - consider snapshot expiration for large tables

---

## Troubleshooting

### "Column not found" Error
- Verify column name spelling and case
- Check schema history for recent drops/renames

### "Cannot change type" Error
- Only int→long and float→double are allowed
- Other type changes require recreating the table

### "Cannot drop partition column" Error
- Partition columns cannot be removed
- Create a new table without the partition to remove it

### Snapshot Not Found
- Snapshots may be expired by maintenance
- Use snapshot list to find valid IDs
- Timestamps must be in ISO format with timezone

### Performance Issues with Time Travel
- Old snapshots may reference many small files
- Consider compaction for frequently queried historical states

---

## References

- [Apache Iceberg Specification](https://iceberg.apache.org/spec/)
- [PyIceberg Documentation](https://py.iceberg.apache.org/)
- [Catalyst API Reference](api-reference.md)
