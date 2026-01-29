# Catalyst vs Apache Iceberg Table Spec: Gap Analysis

> Analysis of gaps between Catalyst's current table implementation and the full Apache Iceberg specification

## Executive Summary

Catalyst provides a solid foundation for Iceberg table management with complete support for basic CRUD operations, SQL querying via DuckDB, multi-bucket storage, and snapshot inspection. However, several advanced Iceberg features remain unimplemented, particularly around schema evolution, row-level mutations, partitioning, time travel, and table maintenance.

### Coverage Overview

| Category | Coverage | Priority |
|----------|----------|----------|
| Table CRUD | ✅ 100% | - |
| Data Ingestion | ✅ 100% | - |
| SQL Querying | ✅ 100% | - |
| Snapshot Metadata | ✅ 100% | - |
| Primitive Data Types | ✅ 85% | Low |
| Complex Data Types | ❌ 0% | Medium |
| Schema Evolution | ❌ 0% | **High** |
| Partitioning | ⚠️ 10% | **High** |
| Row-Level Operations | ❌ 0% | **High** |
| Time Travel | ❌ 0% | **High** |
| Table Maintenance | ❌ 0% | Medium |
| Branching & Tagging | ❌ 0% | Low |
| Format Version Features | ⚠️ 30% | Medium |

---

## Detailed Gap Analysis

### 1. Data Types

#### ✅ Supported Primitive Types

| Iceberg Type | Catalyst Support | Notes |
|--------------|------------------|-------|
| `boolean` | ✅ | Full support |
| `int` | ✅ | Full support |
| `long` | ✅ | Full support |
| `float` | ✅ | Full support |
| `double` | ✅ | Full support |
| `string` | ✅ | Full support |
| `binary` | ✅ | Full support |
| `date` | ✅ | Full support |
| `timestamp` | ✅ | Full support (with timezone) |

#### ❌ Missing Types

| Iceberg Type | Status | Impact |
|--------------|--------|--------|
| `decimal(P, S)` | ❌ Not implemented | Financial/precise calculations |
| `time` | ❌ Not implemented | Time-only values |
| `timestamptz` | ⚠️ Partial | Timezone handling inconsistent |
| `fixed(L)` | ❌ Not implemented | Fixed-length binary |
| `uuid` | ❌ Not implemented | Native UUID support |
| `list<T>` | ❌ Not implemented | Array columns |
| `map<K, V>` | ❌ Not implemented | Key-value columns |
| `struct<...>` | ❌ Not implemented | Nested objects |

**Gap Impact**: Cannot model complex nested data (JSON-like structures, arrays, maps).

---

### 2. Schema Evolution

#### Iceberg Spec Requirements

Per the [Iceberg Spec](https://iceberg.apache.org/spec/), schema evolution supports:

| Operation | Iceberg Spec | Catalyst |
|-----------|--------------|----------|
| Add column | ✅ Required | ❌ Not implemented |
| Drop column | ✅ Required | ❌ Not implemented |
| Rename column | ✅ Required | ❌ Not implemented |
| Reorder columns | ✅ Required | ❌ Not implemented |
| Widen type (int→long) | ✅ Required | ❌ Not implemented |
| Make column optional | ✅ Required | ❌ Not implemented |
| Update column doc | ✅ Required | ❌ Not implemented |

#### Current Behavior

```python
# Catalyst: Schemas are immutable after creation
# No API exists for schema modification
```

#### Required Implementation

```python
# PyIceberg supports schema evolution:
with table.update_schema() as update:
    update.add_column("new_col", StringType())
    update.rename_column("old_name", "new_name")
    update.delete_column("deprecated_col")
    update.move_after("col_a", "col_b")
```

**Gap Impact**: Cannot evolve table schemas without recreating tables and migrating data.

---

### 3. Partitioning

#### Iceberg Spec Requirements

Iceberg supports [hidden partitioning](https://iceberg.apache.org/spec/#partitioning) with transform functions:

| Transform | Description | Catalyst |
|-----------|-------------|----------|
| `identity` | Exact value | ❌ Model only |
| `year(ts)` | Extract year | ❌ Not implemented |
| `month(ts)` | Extract month | ❌ Not implemented |
| `day(ts)` | Extract day | ❌ Not implemented |
| `hour(ts)` | Extract hour | ❌ Not implemented |
| `bucket(N, col)` | Hash bucket | ❌ Not implemented |
| `truncate(W, col)` | Truncate value | ❌ Not implemented |

#### Current State

```python
# models/catalog.py
class Table(BaseModel):
    partition_by: list[str] = Field(default_factory=list)  # Defined but unused!

# core/catalog.py - create_table()
# partition_by is NEVER passed to PyIceberg
iceberg_table = sql_catalog.create_table(
    identifier=full_table_name,
    schema=iceberg_schema,
    # Missing: partition_spec=...
)
```

#### Required Implementation

```python
from pyiceberg.partitioning import PartitionSpec, PartitionField
from pyiceberg.transforms import DayTransform, BucketTransform

# Create partition spec
spec = PartitionSpec(
    PartitionField(source_id=1, field_id=1000, transform=DayTransform(), name="event_day"),
    PartitionField(source_id=2, field_id=1001, transform=BucketTransform(16), name="user_bucket"),
)

# Pass to table creation
sql_catalog.create_table(
    identifier=full_table_name,
    schema=iceberg_schema,
    partition_spec=spec,
)
```

**Gap Impact**:
- No partition pruning during queries (full table scans)
- Poor query performance on large tables
- Inefficient storage organization

---

### 4. Row-Level Operations (V2+ Feature)

#### Iceberg Spec Requirements

[Row-level deletes](https://iceberg.apache.org/spec/#row-level-deletes) were added in format version 2:

| Operation | Iceberg Spec | Catalyst |
|-----------|--------------|----------|
| DELETE WHERE | ✅ V2 | ❌ Not implemented |
| UPDATE WHERE | ✅ V2 | ❌ Not implemented |
| MERGE INTO (upsert) | ✅ V2 | ❌ Not implemented |
| Position deletes | ✅ V2 | ❌ Not implemented |
| Equality deletes | ✅ V2 | ❌ Not implemented |
| Deletion vectors | ✅ V3 | ❌ Not implemented |

#### Delete Strategies

| Strategy | Write Cost | Read Cost | Best For |
|----------|------------|-----------|----------|
| Copy-on-Write (COW) | High | Low | Read-heavy workloads |
| Merge-on-Read (MOR) | Low | Medium | Write-heavy workloads |

#### Current Behavior

```python
# Catalyst only supports:
table.append(df)      # Add rows
table.overwrite(df)   # Replace ALL rows

# No way to delete/update specific rows
```

#### Required Implementation

```python
# PyIceberg supports row-level operations:

# Delete specific rows
table.delete(delete_filter="category = 'obsolete'")

# Overwrite matching rows
table.overwrite(
    df,
    overwrite_filter="date >= '2024-01-01'"
)

# For MERGE/UPSERT - requires custom implementation
# PyIceberg doesn't have native MERGE support yet
```

**Gap Impact**:
- Cannot delete individual records (GDPR compliance issues)
- Cannot update records in place
- Cannot perform upsert/merge operations
- Must overwrite entire table for any modification

---

### 5. Time Travel

#### Iceberg Spec Requirements

Iceberg maintains [snapshot history](https://iceberg.apache.org/spec/#snapshots) for time travel:

| Capability | Iceberg Spec | Catalyst |
|------------|--------------|----------|
| List snapshots | ✅ | ✅ Implemented |
| Read at snapshot ID | ✅ | ❌ Not implemented |
| Read at timestamp | ✅ | ❌ Not implemented |
| Rollback to snapshot | ✅ | ❌ Not implemented |
| Cherry-pick snapshot | ✅ | ❌ Not implemented |

#### Current State

```python
# Catalyst CAN list snapshots:
snapshots = table.snapshots()  # ✅ Works

# But CANNOT query historical data:
# No API for: SELECT * FROM table AS OF snapshot_id
# No API for: SELECT * FROM table AS OF timestamp
```

#### Required Implementation

```python
# PyIceberg supports time travel:

# Read at specific snapshot
scan = table.scan(snapshot_id=123456789)
df = scan.to_arrow()

# Read at timestamp
from datetime import datetime
scan = table.scan(snapshot_id=table.snapshot_as_of_timestamp(
    datetime(2024, 1, 15, 12, 0, 0).timestamp() * 1000
).snapshot_id)

# Rollback
table.manage_snapshots().rollback_to_snapshot(snapshot_id).commit()
```

**Gap Impact**:
- Cannot audit historical data
- Cannot recover from accidental modifications
- Cannot compare data across time periods

---

### 6. Table Maintenance

#### Iceberg Spec Requirements

| Operation | Purpose | Catalyst |
|-----------|---------|----------|
| Expire snapshots | Remove old snapshots | ❌ Not implemented |
| Remove orphan files | Clean unreferenced files | ❌ Not implemented |
| Rewrite data files | Compaction | ❌ Not implemented |
| Rewrite manifests | Metadata compaction | ❌ Not implemented |

#### Current State

Catalyst has a maintenance specification (`core/maintenance.py`) but it's **not implemented**:

```python
# Defined in spec but methods not connected to PyIceberg:
class MaintenanceConfig(BaseModel):
    compact_data_files: bool = True
    expire_snapshots: bool = True
    remove_orphan_files: bool = True
    # ... configuration exists but execution doesn't
```

#### Required Implementation

```python
# Snapshot expiration
table.expire_snapshots() \
    .expire_older_than(datetime.now() - timedelta(days=7)) \
    .retain_last(10) \
    .commit()

# Orphan file cleanup
table.remove_orphan_files() \
    .older_than(datetime.now() - timedelta(days=3)) \
    .commit()

# Data file compaction
from pyiceberg.actions import RewriteDataFilesAction
RewriteDataFilesAction(table).execute()

# Manifest compaction
table.rewrite_manifests()
```

**Gap Impact**:
- Storage grows unbounded (no cleanup)
- Query performance degrades over time (many small files)
- Metadata bloat (too many manifest files)

---

### 7. Branching & Tagging (V2+ Feature)

#### Iceberg Spec Requirements

| Feature | Purpose | Catalyst |
|---------|---------|----------|
| Create branch | Isolated development | ❌ Not implemented |
| Create tag | Named snapshot reference | ❌ Not implemented |
| Switch branch | Change active branch | ❌ Not implemented |
| Fast-forward merge | Merge branch changes | ❌ Not implemented |

#### Required Implementation

```python
# Create a branch
table.manage_snapshots() \
    .create_branch("dev", table.current_snapshot().snapshot_id) \
    .commit()

# Create a tag
table.manage_snapshots() \
    .create_tag("v1.0", table.current_snapshot().snapshot_id) \
    .commit()

# Read from branch
scan = table.scan(branch="dev")
```

**Gap Impact**:
- No isolated development/testing environments
- No semantic versioning of table states
- No safe experimentation without affecting production

---

### 8. Sort Orders

#### Iceberg Spec Requirements

Tables can define [sort orders](https://iceberg.apache.org/spec/#sorting) for optimized queries:

| Feature | Iceberg Spec | Catalyst |
|---------|--------------|----------|
| Define sort order | ✅ | ❌ Not implemented |
| Sorted writes | ✅ | ❌ Not implemented |
| Sort order evolution | ✅ | ❌ Not implemented |

#### Required Implementation

```python
from pyiceberg.sorting import SortOrder, SortField, SortDirection

sort_order = SortOrder(
    SortField(source_id=1, direction=SortDirection.ASC),
    SortField(source_id=2, direction=SortDirection.DESC),
)

sql_catalog.create_table(
    identifier=name,
    schema=schema,
    sort_order=sort_order,
)
```

**Gap Impact**:
- Suboptimal query performance for range scans
- No clustering of related data

---

### 9. Table Properties Management

#### Current State

| Operation | Catalyst |
|-----------|----------|
| Read properties | ✅ Implemented |
| Set on creation | ✅ Implemented |
| Update properties | ❌ Not implemented |
| Remove properties | ❌ Not implemented |

#### Required Implementation

```python
# Update table properties
with table.update_properties() as update:
    update.set("write.format.default", "parquet")
    update.set("commit.retry.num-retries", "5")
    update.remove("deprecated.property")
```

---

### 10. Statistics

#### Iceberg Spec Requirements

Iceberg stores [column statistics](https://iceberg.apache.org/spec/#manifests) in manifests:

| Statistic | Iceberg Spec | Catalyst |
|-----------|--------------|----------|
| Column min/max | ✅ | ⚠️ Computed, not stored |
| Null count | ✅ | ⚠️ Computed, not stored |
| NaN count | ✅ | ❌ Not implemented |
| Distinct count | ✅ | ⚠️ Computed, not stored |
| Column sizes | ✅ | ❌ Not read |

#### Current Behavior

Catalyst computes statistics on-demand but doesn't use Iceberg's stored statistics for query optimization.

---

## Format Version Comparison

| Feature | V1 | V2 | V3 | Catalyst |
|---------|----|----|----|----|
| Basic table operations | ✅ | ✅ | ✅ | ✅ |
| Schema evolution | ✅ | ✅ | ✅ | ❌ |
| Partition evolution | ❌ | ✅ | ✅ | ❌ |
| Row-level deletes | ❌ | ✅ | ✅ | ❌ |
| Position delete files | ❌ | ✅ | ⚠️ Deprecated | ❌ |
| Equality delete files | ❌ | ✅ | ✅ | ❌ |
| Deletion vectors | ❌ | ❌ | ✅ | ❌ |
| Row lineage | ❌ | ❌ | ✅ | ❌ |

**Current Catalyst**: Effectively V1 feature set with some V2 metadata reading.

---

## Implementation Priority Matrix

### High Priority (Core Functionality Gaps)

| Feature | Effort | Business Impact | Recommendation |
|---------|--------|-----------------|----------------|
| **Partitioning** | Medium | High | Implement first - critical for performance |
| **Schema Evolution** | Medium | High | Essential for data governance |
| **Row-Level Deletes** | High | High | Required for GDPR/data quality |
| **Time Travel** | Low | High | Low effort, high value |

### Medium Priority (Operational Maturity)

| Feature | Effort | Business Impact | Recommendation |
|---------|--------|-----------------|----------------|
| **Table Maintenance** | Medium | Medium | Prevents storage/perf degradation |
| **Complex Types** | Medium | Medium | Enables richer data models |
| **Statistics** | Low | Medium | Query optimization |
| **Property Management** | Low | Low | Administrative convenience |

### Low Priority (Advanced Features)

| Feature | Effort | Business Impact | Recommendation |
|---------|--------|-----------------|----------------|
| **Branching/Tagging** | Medium | Low | Nice-to-have for dev workflows |
| **Sort Orders** | Low | Low | Performance optimization |
| **V3 Features** | High | Low | Future-proofing |

---

## Recommended Implementation Roadmap

### Phase 1: Performance Foundation (4-6 weeks)

1. **Partitioning Support**
   - Wire `partition_by` model field to PyIceberg
   - Support identity, year, month, day, hour transforms
   - Add partition spec to table metadata API
   - Implement partition pruning in queries

2. **Time Travel Queries**
   - Add `snapshot_id` parameter to table scan
   - Add `as_of_timestamp` parameter
   - Expose in SQL via DuckDB (if supported) or separate endpoint

### Phase 2: Data Governance (4-6 weeks)

3. **Schema Evolution**
   - Add column endpoint
   - Drop column endpoint
   - Rename column endpoint
   - Type widening support
   - Schema history tracking

4. **Row-Level Operations**
   - DELETE WHERE support
   - Overwrite with filter (partial UPDATE)
   - Choose COW vs MOR strategy

### Phase 3: Operational Excellence (4-6 weeks)

5. **Table Maintenance**
   - Implement snapshot expiration
   - Implement orphan file cleanup
   - Implement compaction (data file rewriting)
   - Add maintenance scheduling

6. **Complex Types**
   - Add decimal type support
   - Add list/array type support
   - Add map type support
   - Add struct type support

### Phase 4: Advanced Features (6-8 weeks)

7. **Branching & Tagging**
8. **Sort Orders**
9. **V3 Deletion Vectors**
10. **Statistics Integration**

---

## References

- [Apache Iceberg Specification](https://iceberg.apache.org/spec/)
- [Apache Iceberg V3 Deletion Vectors (AWS)](https://aws.amazon.com/blogs/big-data/unlock-the-power-of-apache-iceberg-v3-deletion-vectors-on-amazon-emr/)
- [Row-Level Changes: COW vs MOR (Dremio)](https://www.dremio.com/blog/row-level-changes-on-the-lakehouse-copy-on-write-vs-merge-on-read-in-apache-iceberg/)
- [Iceberg Spec Versions Explained (Cloudera)](https://community.cloudera.com/t5/Developer-Blogs/Apache-Iceberg-Key-Innovations-So-Far-and-What-s-Next-for/ba-p/413024)
- [PyIceberg Documentation](https://py.iceberg.apache.org/)
