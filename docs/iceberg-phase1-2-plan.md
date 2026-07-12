# Iceberg Features Implementation Plan: Phase 1 & 2

**Status**: Phase 2 Backend Complete (UI pending)
**Target**: Bring Catalyst table capabilities to full Iceberg V2 compliance

---

## Overview

| Phase | Features | Effort | Status |
|-------|----------|--------|--------|
| **Phase 1** | Partitioning + Time Travel | 2-3 weeks | Complete |
| **Phase 2** | Schema Evolution + Row-Level Operations | 3-4 weeks | Backend Complete, UI Pending |

**Total Estimated Effort**: 5-7 weeks

---

# Phase 1: Performance Foundation

## 1.1 Partitioning Support

### Problem Statement
The `partition_by` field exists in `models/catalog.py` but is **never used**. Tables are created without partition specs, causing full table scans on every query.

### Deliverables

#### Backend Changes

| File | Change | Priority |
|------|--------|----------|
| `models/catalog.py` | Add `PartitionTransform` enum | P0 |
| `models/catalog.py` | Add `PartitionField` dataclass | P0 |
| `models/catalog.py` | Update `Table.partition_by` type | P0 |
| `core/catalog.py` | Add `_build_partition_spec()` method | P0 |
| `core/catalog.py` | Wire partition spec into `create_table()` | P0 |
| `core/catalog.py` | Wire partition spec into `create_table_from_arrow()` | P0 |
| `core/catalog.py` | Add `get_partition_spec()` method | P1 |
| `api/routes/tables.py` | Add `PartitionFieldDefinition` Pydantic model | P0 |
| `api/routes/tables.py` | Update `CreateTableRequest` for partitions | P0 |
| `api/routes/tables.py` | Add `GET /{table}/partitions` endpoint | P1 |

#### Tasks

```
[ ] 1.1.1 Create PartitionTransform enum
    - Values: identity, year, month, day, hour, bucket, truncate
    - Location: models/catalog.py

[ ] 1.1.2 Create PartitionField dataclass
    - Fields: source_column, transform, transform_arg, name
    - Add validation for bucket/truncate requiring transform_arg
    - Add to_spec_string() for human-readable format
    - Add from_string() classmethod for parsing "year(created_at)"

[ ] 1.1.3 Update Table model
    - Change partition_by from list[str] to list[PartitionField]
    - Add __post_init__ to convert string specs to PartitionField

[ ] 1.1.4 Implement _build_partition_spec() in Catalog
    - Map PartitionField to PyIceberg PartitionField
    - Handle all transform types
    - Validate source columns exist in schema
    - Return PartitionSpec or None

[ ] 1.1.5 Wire partition spec into create_table()
    - Call _build_partition_spec() before table creation
    - Pass partition_spec to PyIceberg create_table()
    - Store partition.spec in table properties for visibility

[ ] 1.1.6 Wire partition spec into create_table_from_arrow()
    - Same logic as create_table()
    - Handle Arrow schema field IDs

[ ] 1.1.7 Add get_partition_spec() method
    - Read partition spec from existing table
    - Return list of field definitions with transforms

[ ] 1.1.8 Create API Pydantic models
    - PartitionFieldDefinition with source_column, transform, transform_arg
    - Update TableDefinition to include partition_by

[ ] 1.1.9 Update POST /tables endpoint
    - Parse partition_by from request
    - Convert to PartitionField objects
    - Pass to create_table()

[ ] 1.1.10 Add GET /tables/{namespace}/{table}/partitions endpoint
    - Return partition spec for existing table
    - Include is_partitioned boolean

[ ] 1.1.11 Write unit tests
    - test_partition_field_from_string_identity()
    - test_partition_field_from_string_year()
    - test_partition_field_from_string_bucket()
    - test_partition_field_from_string_truncate()
    - test_partition_field_invalid_transform()
    - test_build_partition_spec()
    - test_build_partition_spec_invalid_column()

[ ] 1.1.12 Write integration tests
    - test_create_partitioned_table_api()
    - test_get_partition_spec_api()
    - test_ingest_to_partitioned_table()
```

#### API Examples

```bash
# Create partitioned table
POST /tables
{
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
}

# Get partition spec
GET /tables/analytics/events/user_events/partitions

# Response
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

---

## 1.2 Time Travel

### Problem Statement
Catalyst can list snapshots but cannot query historical data or rollback to previous states.

### Deliverables

#### Backend Changes

| File | Change | Priority |
|------|--------|----------|
| `core/catalog.py` | Add `get_snapshot_at_timestamp()` | P0 |
| `core/catalog.py` | Add `scan_table_at_snapshot()` | P0 |
| `core/catalog.py` | Add `rollback_table()` | P1 |
| `core/query.py` | Add `snapshot_id` and `as_of_timestamp` params | P0 |
| `api/routes/tables.py` | Add time travel params to data endpoint | P0 |
| `api/routes/tables.py` | Add `POST /{table}/rollback` endpoint | P1 |
| `api/routes/query.py` | Add time travel to SQL endpoint | P2 |

#### Tasks

```
[ ] 1.2.1 Implement get_snapshot_at_timestamp()
    - Find snapshot that was current at given timestamp
    - Convert datetime to milliseconds
    - Return snapshot_id or None

[ ] 1.2.2 Implement scan_table_at_snapshot()
    - Accept snapshot_id, columns, row_filter, limit
    - Validate snapshot exists
    - Pass snapshot_id to PyIceberg scan()
    - Return PyArrow Table

[ ] 1.2.3 Implement rollback_table()
    - Validate snapshot exists
    - Call table.manage_snapshots().rollback_to_snapshot()
    - Return result with before/after snapshot IDs

[ ] 1.2.4 Update query_table() function
    - Add snapshot_id parameter
    - Add as_of_timestamp parameter
    - Validate only one is provided
    - Resolve timestamp to snapshot_id if needed
    - Pass to scan()

[ ] 1.2.5 Update GET /tables/{table}/data endpoint
    - Add snapshot_id query param
    - Add as_of query param (ISO timestamp)
    - Parse and validate params
    - Include time travel info in response

[ ] 1.2.6 Add POST /tables/{table}/rollback endpoint
    - Accept snapshot_id in request body
    - Call rollback_table()
    - Return result with warning about data visibility

[ ] 1.2.7 Update POST /query/sql endpoint (optional)
    - Add snapshot_id and as_of to request body
    - Apply to all tables in query (if supported by DuckDB)

[ ] 1.2.8 Write unit tests
    - test_get_snapshot_at_timestamp()
    - test_get_snapshot_at_timestamp_before_table()
    - test_scan_at_snapshot()
    - test_scan_at_invalid_snapshot()
    - test_rollback_table()
    - test_rollback_invalid_snapshot()

[ ] 1.2.9 Write integration tests
    - test_time_travel_query_api()
    - test_rollback_api()
    - test_as_of_timestamp_query()
```

#### API Examples

```bash
# Get current data
GET /tables/baseball/bronze/batting/data?limit=100

# Get data at specific snapshot
GET /tables/baseball/bronze/batting/data?snapshot_id=1234567890&limit=100

# Get data as of timestamp
GET /tables/baseball/bronze/batting/data?as_of=2024-01-15T12:00:00Z&limit=100

# Rollback table
POST /tables/baseball/bronze/batting/rollback
{
  "snapshot_id": 1234567890
}

# Response
{
  "table": "baseball.bronze.batting",
  "previous_snapshot_id": 9999999999,
  "current_snapshot_id": 1234567890,
  "rolled_back_to": 1234567890,
  "success": true
}
```

---

## 1.3 TypeScript Types (Phase 1)

```
[ ] 1.3.1 Add partition types to ui/src/types/tables.ts
    - PartitionTransform type
    - PartitionField interface
    - PartitionSpec interface

[ ] 1.3.2 Add time travel types
    - TimeTravelOptions interface
    - RollbackResult interface

[ ] 1.3.3 Update API client functions
    - Add partition_by to createTable()
    - Add getPartitionSpec()
    - Add getTableData() with time travel params
    - Add rollbackTable()
```

---

## 1.4 UI Components (Phase 1)

```
[ ] 1.4.1 Partition spec display in table details
    - Show partition columns with transforms
    - Visual indicator for partitioned tables

[ ] 1.4.2 Partition builder in table creation dialog
    - Column selector with transform dropdown
    - Transform argument input for bucket/truncate

[ ] 1.4.3 Time travel controls in table data view
    - Snapshot selector dropdown
    - Date/time picker for as_of
    - "Current" button to return to latest

[ ] 1.4.4 Snapshot history with rollback
    - List snapshots with timestamps
    - Rollback button with confirmation dialog
    - Show operation type (append, overwrite, delete)
```

---

# Phase 2: Data Governance

## 2.1 Schema Evolution

### Problem Statement
Schemas are immutable after table creation. No API exists to add, remove, or modify columns.

### Deliverables

#### Backend Changes

| File | Change | Priority |
|------|--------|----------|
| `core/catalog.py` | Add `add_column()` | P0 |
| `core/catalog.py` | Add `drop_column()` | P0 |
| `core/catalog.py` | Add `rename_column()` | P0 |
| `core/catalog.py` | Add `update_column()` | P1 |
| `core/catalog.py` | Add `reorder_columns()` | P2 |
| `core/catalog.py` | Add `get_schema_history()` | P1 |
| `api/routes/tables.py` | Add 6 schema evolution endpoints | P0 |

#### Tasks

```
[x] 2.1.1 Implement add_column()
    - Validate column name doesn't exist
    - Convert data_type to Iceberg type
    - Use table.update_schema() context manager
    - Support 'after' positioning
    - Return updated schema

[x] 2.1.2 Implement drop_column()
    - Validate column exists
    - Check column not used in partition spec
    - Use update_schema().delete_column()
    - Return updated schema

[x] 2.1.3 Implement rename_column()
    - Validate old column exists
    - Validate new name doesn't exist
    - Validate new name format
    - Use update_schema().rename_column()
    - Return updated schema

[x] 2.1.4 Implement update_column()
    - Support type widening (int→long, float→double)
    - Support doc update
    - Support make_optional
    - Validate type widening is allowed
    - Return updated schema

[x] 2.1.5 Implement reorder_columns()
    - Support "first" position
    - Support "after:{column}" position
    - Use move_first() or move_after()
    - Return updated schema

[x] 2.1.6 Implement get_schema_history()
    - Read all schema versions from table metadata
    - Include field IDs, names, types, docs
    - Return list of schema versions

[x] 2.1.7 Create Pydantic request models
    - AddColumnRequest
    - RenameColumnRequest
    - UpdateColumnRequest
    - ReorderColumnRequest

[x] 2.1.8 Add POST /tables/{table}/schema/columns endpoint
    - Add new column
    - Return updated schema

[x] 2.1.9 Add DELETE /tables/{table}/schema/columns/{column} endpoint
    - Drop column
    - Return updated schema

[x] 2.1.10 Add PUT /tables/{table}/schema/columns/{column}/rename endpoint
    - Rename column
    - Return updated schema

[x] 2.1.11 Add PATCH /tables/{table}/schema/columns/{column} endpoint
    - Update column properties
    - Return updated schema

[x] 2.1.12 Add PUT /tables/{table}/schema/columns/{column}/position endpoint
    - Reorder column
    - Return updated schema

[x] 2.1.13 Add GET /tables/{table}/schema/history endpoint
    - Return all schema versions
    - Include version count

[x] 2.1.14 Write unit tests
    - test_add_column()
    - test_add_column_duplicate()
    - test_drop_column()
    - test_drop_partition_column()
    - test_rename_column()
    - test_widen_int_to_long()
    - test_widen_invalid()
    - test_make_optional()
    - test_reorder_first()
    - test_reorder_after()
    - test_schema_history()

[ ] 2.1.15 Write integration tests
    - test_schema_evolution_e2e()
    - test_add_column_then_query()
    - test_schema_history_api()
```

#### API Examples

```bash
# Add column
POST /tables/baseball/bronze/batting/schema/columns
{
  "name": "batting_avg",
  "data_type": "double",
  "nullable": true,
  "doc": "Calculated batting average",
  "after": "hits"
}

# Drop column
DELETE /tables/baseball/bronze/batting/schema/columns/deprecated_field

# Rename column
PUT /tables/baseball/bronze/batting/schema/columns/old_name/rename
{
  "old_name": "old_name",
  "new_name": "new_name"
}

# Widen column type
PATCH /tables/baseball/bronze/batting/schema/columns/year
{
  "new_type": "long"
}

# Make column optional
PATCH /tables/baseball/bronze/batting/schema/columns/player_id
{
  "make_optional": true
}

# Update documentation
PATCH /tables/baseball/bronze/batting/schema/columns/runs
{
  "doc": "Total runs scored in the season"
}

# Reorder column
PUT /tables/baseball/bronze/batting/schema/columns/player_name/position
{
  "position": "first"
}

# Get schema history
GET /tables/baseball/bronze/batting/schema/history
```

---

## 2.2 Row-Level Operations

### Problem Statement
Catalyst only supports `append()` and `overwrite()`. Cannot delete or update specific rows.

### Deliverables

#### Backend Changes

| File | Change | Priority |
|------|--------|----------|
| `core/catalog.py` | Add `delete_rows()` | P0 |
| `core/catalog.py` | Add `overwrite_filtered()` | P1 |
| `core/catalog.py` | Add `upsert()` (if PyIceberg supports) | P2 |
| `api/routes/tables.py` | Add `DELETE /{table}/data` endpoint | P0 |
| `api/routes/tables.py` | Add `PUT /{table}/data` endpoint | P1 |

#### Tasks

```
[x] 2.2.1 Research PyIceberg row-level support
    - Check current PyIceberg version capabilities
    - Determine COW vs MOR support
    - Document limitations

[x] 2.2.2 Implement delete_rows()
    - Accept filter expression (SQL WHERE clause)
    - Call table.delete() with filter
    - Return count of affected rows (if available)
    - Handle empty filter (reject to prevent accidental full delete)

[x] 2.2.3 Implement overwrite_filtered()
    - Accept DataFrame and filter expression
    - Use table.overwrite() with overwrite_filter
    - Return result summary

[ ] 2.2.4 Implement upsert() (if supported)
    - Accept DataFrame and key columns
    - Perform merge logic
    - Return insert/update counts

[x] 2.2.5 Add DELETE /tables/{table}/data endpoint
    - Accept filter in request body
    - Require filter to prevent accidental full delete
    - Return operation result

[x] 2.2.6 Add PUT /tables/{table}/data endpoint
    - Accept data and optional filter
    - If filter: overwrite matching rows
    - If no filter: full overwrite (existing behavior)

[x] 2.2.7 Add safety guards
    - Confirm before deleting >N rows
    - Require explicit flag for full table operations
    - Add audit logging for row-level ops

[x] 2.2.8 Write unit tests
    - test_delete_with_filter()
    - test_delete_without_filter_rejected()
    - test_overwrite_filtered()
    - test_overwrite_full()

[ ] 2.2.9 Write integration tests
    - test_delete_rows_api()
    - test_delete_then_query()
    - test_overwrite_partial_api()
```

#### API Examples

```bash
# Delete specific rows
DELETE /tables/analytics/bronze/events/data
{
  "filter": "event_date < '2023-01-01'",
  "confirm": true
}

# Response
{
  "table": "analytics.bronze.events",
  "operation": "delete",
  "filter": "event_date < '2023-01-01'",
  "success": true,
  "snapshot_id": 1234567890
}

# Overwrite matching rows
PUT /tables/analytics/bronze/events/data
{
  "filter": "country = 'US'",
  "data": {
    "columns": ["event_id", "country", "value"],
    "rows": [...]
  }
}
```

---

## 2.3 TypeScript Types (Phase 2)

```
[ ] 2.3.1 Add schema evolution types
    - AddColumnRequest interface
    - RenameColumnRequest interface
    - UpdateColumnRequest interface
    - ReorderColumnRequest interface
    - SchemaVersion interface
    - SchemaHistory interface

[ ] 2.3.2 Add row-level operation types
    - DeleteRowsRequest interface
    - OverwriteRequest interface
    - OperationResult interface

[ ] 2.3.3 Update API client functions
    - addColumn()
    - dropColumn()
    - renameColumn()
    - updateColumn()
    - reorderColumn()
    - getSchemaHistory()
    - deleteRows()
    - overwriteData()
```

---

## 2.4 UI Components (Phase 2)

```
[ ] 2.4.1 Schema editor panel
    - List columns with edit/delete buttons
    - Add column dialog
    - Rename inline edit
    - Drag-drop reorder
    - Type info with widening indicator

[ ] 2.4.2 Schema history viewer
    - Timeline of schema changes
    - Diff view between versions
    - Field additions/removals highlighted

[ ] 2.4.3 Row delete interface
    - Filter builder for delete condition
    - Preview affected rows count
    - Confirmation dialog with row count
    - Operation progress indicator

[ ] 2.4.4 Bulk update interface
    - Filter for rows to update
    - Column value editor
    - Preview and confirm
```

---

# Testing Strategy

## Unit Tests

| Area | Test Count | Coverage Target |
|------|------------|-----------------|
| Partition parsing | 8 | 100% |
| Partition spec building | 4 | 100% |
| Time travel | 6 | 100% |
| Schema evolution | 12 | 100% |
| Row-level ops | 6 | 100% |

## Integration Tests

| Area | Test Count | Coverage Target |
|------|------------|-----------------|
| Partitioned table E2E | 3 | Key flows |
| Time travel E2E | 3 | Key flows |
| Schema evolution E2E | 4 | Key flows |
| Row-level ops E2E | 3 | Key flows |

## Test Data

```python
# Fixture: Create test table with known data
@pytest.fixture
def partitioned_events_table():
    """Create a partitioned table with sample data for testing."""
    # Create table with day(event_time) partition
    # Insert 3 days of data
    # Return table identifier

@pytest.fixture
def table_with_snapshots():
    """Create a table with multiple snapshots for time travel testing."""
    # Create table
    # Insert data (snapshot 1)
    # Insert more data (snapshot 2)
    # Overwrite data (snapshot 3)
    # Return table identifier and snapshot IDs
```

---

# Documentation Updates

```
[x] Update docs/api-reference.md
    - Add partition endpoints
    - Add time travel parameters
    - Add schema evolution endpoints
    - Add row-level operation endpoints

[ ] Update docs/ingestion.md
    - Add partitioned table creation examples
    - Document partition pruning benefits

[ ] Create docs/schema-evolution.md
    - Safe vs unsafe schema changes
    - API examples
    - Best practices

[ ] Create docs/time-travel.md
    - Querying historical data
    - Rollback procedures
    - Snapshot management

[ ] Update CLAUDE.md
    - Add new endpoint summary
    - Update capability matrix
```

---

# Risk Assessment

| Risk | Impact | Mitigation |
|------|--------|------------|
| PyIceberg API changes | Medium | Pin version, add compatibility layer |
| DuckDB time travel support | Low | Fallback to separate endpoint |
| Row-level delete performance | Medium | Document COW overhead, add warnings |
| Schema evolution on large tables | Low | Operations are metadata-only |
| Breaking API changes | High | Version endpoints, deprecation period |

---

# Success Criteria

## Phase 1 Complete When:

- [ ] Can create partitioned tables via API
- [ ] Can query partition spec of existing tables
- [ ] Can query data at specific snapshot
- [ ] Can query data as of timestamp
- [ ] Can rollback table to previous snapshot
- [ ] All unit tests passing (>90% coverage)
- [ ] All integration tests passing
- [ ] API documentation updated
- [ ] UI shows partition info and time travel controls

## Phase 2 Complete When:

- [ ] Can add/drop/rename columns via API
- [ ] Can widen column types (int→long, float→double)
- [ ] Can view schema history
- [ ] Can delete rows with filter
- [ ] Can overwrite rows with filter
- [ ] All unit tests passing (>90% coverage)
- [ ] All integration tests passing
- [ ] API documentation updated
- [ ] UI has schema editor and delete interface

---

# Schedule

## Phase 1 (Weeks 1-3)

| Week | Focus | Deliverables |
|------|-------|--------------|
| Week 1 | Partitioning backend | Models, catalog methods, basic tests |
| Week 2 | Time travel + API | Query integration, endpoints, full tests |
| Week 3 | UI + polish | Components, docs, integration tests |

## Phase 2 (Weeks 4-7)

| Week | Focus | Deliverables |
|------|-------|--------------|
| Week 4 | Schema evolution backend | All catalog methods, unit tests |
| Week 5 | Schema evolution API | Endpoints, integration tests |
| Week 6 | Row-level operations | Delete/overwrite, safety guards |
| Week 7 | UI + polish | Schema editor, delete UI, docs |

---

# Dependencies

## External

- PyIceberg >= 0.6.0 (already installed)
- No new Python dependencies required

## Internal

- Phase 2 depends on Phase 1 completion
- UI work can parallel backend once types defined
- Documentation can parallel implementation

---

# References

- [Apache Iceberg Specification](https://iceberg.apache.org/spec/)
- [PyIceberg Documentation](https://py.iceberg.apache.org/)
- [PyIceberg Schema Evolution](https://py.iceberg.apache.org/api/#schema-evolution)
- [PyIceberg Partitioning](https://py.iceberg.apache.org/api/#partitioning)
- Catalyst gap analysis: retired 2026-07 — see docs/neutron.md "Open Iceberg REST Catalog" for the current supported surface
- [Catalyst Features Spec](./iceberg-features-spec.md)
