# Fusion Tables Specification

## Overview

Fusion Tables are a hybrid table type that combines a **hot tier** (fast row-oriented datastore) with a **cold tier** (Apache Iceberg/Parquet) to provide low-latency ingestion and query performance for recent data while maintaining the scalability and cost efficiency of columnar storage for historical data. Data flows from hot to cold automatically via a compaction process, and queries transparently span both tiers.

This design eliminates the **small files problem** inherent to Iceberg/Parquet: instead of writing a new Parquet file for every small ingestion event, recent writes accumulate in the hot tier and are periodically flushed as a single, well-sized Parquet file.

## Goals

1. **Eliminate small files**: Buffer recent writes and compact into optimally-sized Parquet files
2. **Low-latency ingestion**: Sub-second writes to the hot tier without Iceberg commit overhead
3. **Transparent querying**: Users query `catalog.namespace.table` as usual; the system unions both tiers
4. **Automatic compaction**: A background process promotes hot-tier data to Iceberg on a configurable schedule
5. **Minimal user friction**: Fusion Tables behave like regular tables with a distinct icon in the tree

---

## Architecture

```
                        ┌──────────────────────────┐
                        │       User / Client       │
                        │   INSERT, SELECT, etc.     │
                        └────────────┬───────────────┘
                                     │
                        ┌────────────▼───────────────┐
                        │      Query Coordinator      │
                        │  (Python API / Rust Flight)  │
                        │                              │
                        │  SELECT → union(hot, cold)   │
                        │  INSERT → route to hot tier  │
                        └──────┬─────────────┬────────┘
                               │             │
                    ┌──────────▼──────┐ ┌────▼──────────────────┐
                    │    HOT TIER     │ │      COLD TIER         │
                    │   DuckDB WAL   │ │   Apache Iceberg        │
                    │                │ │   (Parquet on S3)       │
                    │ • Recent rows  │ │                         │
                    │ • Row-oriented │ │ • Historical data       │
                    │ • Fast writes  │ │ • Columnar, compressed  │
                    │ • In-process   │ │ • Partitioned           │
                    └───────┬────────┘ └────▲────────────────────┘
                            │               │
                    ┌───────▼───────────────┘──────┐
                    │     Compaction Service         │
                    │                                │
                    │  • Reads hot tier rows          │
                    │  • Writes Parquet to S3         │
                    │  • Commits to Iceberg catalog   │
                    │  • Deletes compacted rows       │
                    │  • Runs on schedule or threshold │
                    └────────────────────────────────┘
```

### Hot Tier: DuckDB

Each Fusion Table has a corresponding DuckDB table stored on local disk. DuckDB was chosen because:

- Already a dependency in Catalyst (used for query execution)
- Excellent write performance for row-oriented inserts
- ACID transactions with WAL mode
- Efficient bulk reads for compaction via Arrow export
- Low operational overhead (embedded, no separate service)

**Storage path**: `data/fusion/{catalog}/{namespace}/{table}/hot.duckdb`

### Cold Tier: Apache Iceberg

The cold tier is a standard Iceberg table managed by the existing PyIceberg catalog. No changes to the Iceberg layer are required. Compacted Parquet files land in the same S3 bucket determined by the namespace's tier attribute (Bronze/Silver/Gold).

---

## Data Model

### Database Schema (Iceberg Catalog DB, port 5432)

```sql
CREATE TABLE fusion_tables (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    catalog_name    TEXT NOT NULL,
    namespace       TEXT NOT NULL,
    table_name      TEXT NOT NULL,
    hot_tier_path   TEXT NOT NULL,                             -- path to DuckDB hot tier file

    -- Compaction configuration
    compaction_strategy   TEXT NOT NULL DEFAULT 'both',        -- 'row_count', 'time_based', 'both'
    row_threshold         INTEGER NOT NULL DEFAULT 50000,      -- compact after N rows in hot tier
    time_threshold_hours  INTEGER NOT NULL DEFAULT 6,          -- compact after N hours
    target_file_size_mb   INTEGER NOT NULL DEFAULT 128,        -- target Parquet file size

    -- Hot tier state
    hot_row_count         BIGINT NOT NULL DEFAULT 0,
    hot_size_bytes        BIGINT NOT NULL DEFAULT 0,           -- on-disk size of DuckDB file
    hot_oldest_timestamp  TIMESTAMPTZ,                         -- oldest row in hot tier
    last_compaction_at    TIMESTAMPTZ,

    -- Metadata
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by      UUID,  -- references users(id) in Supabase App DB (cross-DB, not enforced by FK)
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE (catalog_name, namespace, table_name)
);

CREATE TABLE compaction_history (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    fusion_table_id UUID NOT NULL REFERENCES fusion_tables(id) ON DELETE CASCADE,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at    TIMESTAMPTZ,
    status          TEXT NOT NULL DEFAULT 'running',  -- 'running', 'completed', 'failed'
    rows_compacted  BIGINT,
    parquet_bytes   BIGINT,
    parquet_path    TEXT,                              -- S3 path of generated file
    error_message   TEXT,
    duration_ms     INTEGER
);

CREATE INDEX idx_fusion_tables_lookup
    ON fusion_tables (catalog_name, namespace, table_name);

CREATE INDEX idx_compaction_history_table
    ON compaction_history (fusion_table_id, started_at DESC);
```

### Identifying Fusion Tables

A table is a Fusion Table if it has a row in `fusion_tables`. The catalog tree API and query engine check this registry to determine routing behavior.

---

## API Endpoints

All endpoints are under `/api/fusion/` and require authentication when `auth_enabled` is true.

### Table Management

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/fusion/tables` | Create a Fusion Table |
| `GET` | `/api/fusion/tables` | List all Fusion Tables (filterable by catalog/namespace) |
| `GET` | `/api/fusion/tables/{id}` | Get Fusion Table by UUID |
| `PATCH` | `/api/fusion/tables/{id}` | Update compaction settings |
| `DELETE` | `/api/fusion/tables/{id}` | Drop a Fusion Table (removes DB record + hot tier) |
| `GET` | `/api/fusion/health` | Check Fusion module health |

### Data Operations

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/fusion/tables/{id}/ingest` | Insert rows into the hot tier |
| `POST` | `/api/fusion/tables/{id}/compact` | Trigger manual compaction |
| `GET` | `/api/fusion/tables/{id}/compactions` | Compaction history |
| `GET` | `/api/fusion/tables/{catalog}/{namespace}/{table}/hot-data` | Hot tier data as Arrow IPC stream |

### Create Fusion Table Request

The Fusion Table must reference an **existing** Iceberg table. The schema is extracted automatically from the Iceberg table — no manual schema definition needed.

```json
{
  "catalog": "sales",
  "namespace": "bronze",
  "table_name": "events",
  "compaction_strategy": "both",
  "row_threshold": 100000,
  "time_threshold_hours": 4,
  "target_file_size_mb": 128
}
```

This creates:
1. An entry in the `fusion_tables` registry
2. A DuckDB database at `data/fusion/sales/bronze/events/hot.duckdb` with schema derived from the Iceberg table
3. The existing Iceberg table becomes the cold tier (no data duplication)

### Status Response

```json
{
  "catalog": "sales",
  "namespace": "bronze",
  "table_name": "events",
  "table_type": "fusion",
  "hot_tier": {
    "row_count": 23847,
    "oldest_row": "2026-02-14T08:12:33Z",
    "size_bytes": 4821504
  },
  "cold_tier": {
    "snapshot_count": 12,
    "total_records": 5842910,
    "total_size_bytes": 748912640
  },
  "compaction": {
    "strategy": "both",
    "row_threshold": 100000,
    "time_threshold_hours": 4,
    "last_compaction_at": "2026-02-14T06:00:00Z",
    "next_scheduled_at": "2026-02-14T10:00:00Z"
  }
}
```

---

## Query Execution

### Transparent Query Merging (Implemented in Phase 2)

When a query references a Fusion Table, the query engine automatically unions the hot and cold tiers. This is invisible to the user — no SQL changes required.

**User writes:**
```sql
SELECT event_type, COUNT(*)
FROM sales.bronze.events
WHERE timestamp > '2026-02-01'
GROUP BY event_type
```

**Engine executes (conceptually):**
```sql
SELECT event_type, COUNT(*) FROM (
    -- Cold tier: Iceberg/Parquet scanned via PyIceberg
    SELECT * FROM iceberg_scan('sales.bronze.events')
    UNION ALL
    -- Hot tier: DuckDB local file read via FusionHotTier
    SELECT * FROM hot_tier_scan('sales.bronze.events')
) combined
WHERE timestamp > '2026-02-01'
GROUP BY event_type
```

### Implementation Details (core/query.py)

The merge happens inside `_setup_duckdb_with_tables()`:

```
1. Load fusion table identifiers via _get_fusion_identifiers()
   - Feature-flag gated (fusion_enabled must be on)
   - Fail-safe: returns empty dict on any error
   - Calls FusionRepository.list_all_identifiers() → dict[str, str]
     mapping "catalog.namespace.table" → hot_tier_path

2. For each table loaded from Iceberg into DuckDB:
   a. Check if table identifier is in fusion_identifiers dict
   b. If yes:
      - Read hot tier via FusionHotTier(path).read_all_as_arrow()
      - Align schema via _align_arrow_schema():
        · Reorder columns to match cold tier
        · Fill missing columns with NULLs
        · Cast mismatched types (fall back to NULLs on failure)
      - Register hot tier as temp view in DuckDB
      - CREATE OR REPLACE TABLE ... AS SELECT * FROM cold UNION ALL SELECT * FROM hot
      - Drop temp view
   c. If merge fails: log warning, continue with cold-only (fail-safe)

3. Regular (non-fusion) tables are loaded unchanged
```

### Hot-Data Arrow IPC Endpoint

For external consumers (e.g. Rust Flight server), the Python API exposes hot tier data via HTTP:

```
GET /api/fusion/tables/{catalog}/{namespace}/{table}/hot-data
```

| Status | Description |
|--------|-------------|
| `200` | Arrow IPC stream body + `X-Arrow-Row-Count` header |
| `204` | Hot tier is empty (no content) |
| `404` | Not a fusion table |

The response uses `application/vnd.apache.arrow.stream` content type and can be deserialized directly into Arrow RecordBatches.

### Rust Flight Server Integration (Deferred)

The Rust Flight server integration is deferred to a future phase. It would require adding `reqwest` as a dependency and async HTTP calls within the DataFusion executor. For now, the Python query path handles all fusion table merging. The hot-data endpoint is available for when Rust integration is implemented.

---

## Compaction

### Compaction Process

```
1. Acquire advisory lock on the fusion_table row (SELECT ... FOR UPDATE)
2. Read all rows from DuckDB hot tier (ordered by ingestion time)
3. Convert to Arrow RecordBatches
4. Write Parquet file(s) to S3, targeting `target_file_size_mb`
5. Commit new data files to the Iceberg table via PyIceberg
6. On successful Iceberg commit:
   a. DELETE compacted rows from DuckDB (by rowid range)
   b. Update fusion_tables metadata (hot_row_count, last_compaction_at)
   c. Insert compaction_history record
7. Release lock
```

### Compaction Triggers

| Strategy | Trigger | Description |
|----------|---------|-------------|
| `threshold` | Row count | Compact when `hot_row_count >= row_threshold` |
| `scheduled` | Time-based | Compact when `now() - hot_oldest_timestamp >= time_threshold_hours` |
| `both` | Either | Compact when either condition is met (recommended) |

### Integration with Scheduler

Compaction runs as a scheduled job using the existing `scheduled_jobs` infrastructure:

```json
{
  "job_type": "fusion_compaction",
  "schedule": "*/5 * * * *",
  "config": {
    "scan_all": true
  }
}
```

Every 5 minutes, the compaction job scans `fusion_tables` for any table meeting its compaction criteria and runs compaction for each.

### Failure Handling

- If compaction fails after writing Parquet but before Iceberg commit: orphaned Parquet files are cleaned up
- If compaction fails after Iceberg commit but before DuckDB delete: next compaction detects overlap via timestamp watermark and deduplicates
- A `_fusion_watermark` table property on the Iceberg table tracks the latest compacted timestamp to prevent duplicate data

---

## UI Changes

### Table Tree Icon

Fusion Tables use a distinct icon to differentiate them from regular Iceberg tables and views.

| Item Type | Icon | Color | Source |
|-----------|------|-------|--------|
| Regular Table | `Table2` | default | lucide-react |
| View | `Eye` | purple-500 | lucide-react |
| **Fusion Table** | `Zap` | amber-500 | lucide-react |

The `Zap` (lightning bolt) icon conveys speed/performance and visually distinguishes Fusion Tables at a glance.

```
▼ sales (Folder, blue)
  ▼ bronze (Hammer, amber — Bronze tier)
    ⚡ events          ← Fusion Table (Zap, amber)
    📋 orders           ← Regular Table (Table2, default)
    👁 daily_summary    ← View (Eye, purple)
```

### Tree Data Structure Changes

Extend the `CatalogTree` type to include fusion table metadata:

```typescript
interface NamespaceData {
  tables: string[];
  views: string[];
  fusionTables: string[];  // NEW: Fusion Table names
  quality?: "bronze" | "silver" | "gold" | "sandbox";
}
```

### New DraggableFusionTableItem Component

A new component `draggable-fusion-table-item.tsx` following the pattern of `draggable-table-item.tsx`:

- Renders with `Zap` icon in `amber-500`
- Expandable to show fields (same as regular tables)
- Context menu includes additional entries:
  - "View Hot Tier Status" — opens a status popover
  - "Trigger Compaction" — manually compacts
  - Standard SQL template options (SELECT, INSERT)
- Tooltip shows: row count (hot + cold), hot tier row count, last compaction time
- Drag type: `DRAG_TYPES.FUSION_TABLE` (queries resolve identically to regular tables)

### Fusion Table Status Indicator

When a Fusion Table node is expanded, show a subtle status bar below the table name:

```
⚡ events
  🔥 23,847 hot rows · Last compacted 2h ago
  ├─ event_id (string)
  ├─ event_type (string)
  ├─ payload (string)
  └─ timestamp (timestamp)
```

### Ingestion Tab Changes

The existing ingestion tab gains a new option when the target table is a Fusion Table:

- **Write Mode**: "Append to Hot Tier" (default for Fusion Tables)
- Rows are sent to `/api/fusion/.../ingest` instead of going through PyIceberg
- A small indicator shows "Data will be written to the hot tier and automatically compacted"

### Create Table Dialog

Add a toggle when creating a new table:

```
┌─────────────────────────────────────────────┐
│ Create Table                                │
│                                             │
│ Catalog:    [sales        ▾]                │
│ Namespace:  [bronze       ▾]                │
│ Table Name: [events         ]               │
│                                             │
│ Table Type:                                 │
│ ○ Standard (Iceberg)                        │
│ ● Fusion (Hot + Cold tiers)                 │
│                                             │
│ ┌─ Compaction Settings ─────────────────┐   │
│ │ Strategy:    [Both (recommended) ▾]   │   │
│ │ Row threshold:  [50,000          ]    │   │
│ │ Time threshold: [6 hours         ]    │   │
│ │ Target file size: [128 MB        ]    │   │
│ └───────────────────────────────────────┘   │
│                                             │
│                    [Cancel] [Create Table]   │
└─────────────────────────────────────────────┘
```

---

## Catalog Tree API Changes

### GET /api/catalog/tree

The existing catalog tree endpoint must indicate which tables are Fusion Tables. The response adds a `fusion_tables` array per namespace:

```json
{
  "sales": {
    "namespaces": {
      "bronze": {
        "tables": ["orders", "events"],
        "views": ["daily_summary"],
        "fusionTables": ["events"],
        "quality": "bronze"
      }
    }
  }
}
```

The `events` table appears in both `tables` (for backward compatibility) and `fusionTables` (for icon differentiation). The UI checks `fusionTables` to decide which icon to render.

---

## Converting Between Table Types

### Standard to Fusion

```
POST /api/fusion/tables/convert
{
  "catalog": "sales",
  "namespace": "bronze",
  "table_name": "events"
}
```

1. Creates the `fusion_tables` registry entry
2. Creates the hot tier DuckDB database with matching schema
3. Existing Iceberg data remains untouched (becomes the cold tier)
4. New writes go to the hot tier

### Fusion to Standard

```
POST /api/fusion/tables/{catalog}/{namespace}/{table}/freeze
```

1. Triggers a final compaction (all hot-tier data flushed to Iceberg)
2. Deletes the DuckDB database
3. Removes the `fusion_tables` registry entry
4. Table is now a standard Iceberg table

---

## Configuration

### Default Compaction Settings

Configurable via the existing `/config/v2/` system:

| Key | Default | Description |
|-----|---------|-------------|
| `fusion.compaction.default_strategy` | `both` | Default compaction strategy |
| `fusion.compaction.default_row_threshold` | `50000` | Default row count trigger |
| `fusion.compaction.default_time_threshold_hours` | `6` | Default time trigger |
| `fusion.compaction.default_target_file_size_mb` | `128` | Default Parquet file size |
| `fusion.compaction.scan_interval_minutes` | `5` | How often to check for compaction |
| `fusion.hot_tier.base_path` | `data/fusion` | Base directory for DuckDB files |

---

## Implementation Phases

### Phase 1: Core Infrastructure ✅
- `fusion_tables` and `compaction_history` database tables
- DuckDB hot tier creation and management (`FusionHotTier` class)
- Ingest API endpoint (`POST /api/fusion/tables/{id}/ingest`)
- Manual compaction process (`POST /api/fusion/tables/{id}/compact`)
- Fusion table CRUD API (create, list, get, update, delete)
- Compaction history tracking (`GET /api/fusion/tables/{id}/compactions`)

### Phase 2: Query Integration ✅
- `_get_fusion_identifiers()`: feature-flag gated, fail-safe fusion table lookup
- `_align_arrow_schema()`: schema alignment (reorder, null-fill, type cast) for hot→cold merge
- `_setup_duckdb_with_tables()` modification: UNION ALL hot tier rows after cold tier load
- `FusionRepository.list_all_identifiers()`: lightweight query for fusion table detection
- Hot-data Arrow IPC endpoint (`GET /api/fusion/tables/{c}/{n}/{t}/hot-data`)
- Catalog tree `fusionTables` annotation in `get_catalog_tree()`
- 13 unit tests + 8 integration tests (all passing)
- **Deferred**: Rust Flight server integration (requires `reqwest` + async HTTP in executor)
- **Deferred**: Predicate pushdown to hot tier (future optimization)

### Phase 3: Automatic Compaction
- Scheduled compaction job via existing scheduler
- Threshold-based and time-based triggers
- Failure handling and retry logic

### Phase 4: UI
- `Zap` icon for Fusion Tables in the table tree
- `DraggableFusionTableItem` component with status indicator
- Create Table dialog with Fusion Table toggle
- Compaction settings panel
- Hot tier status popover

### Phase 5: Conversion & Polish
- Standard-to-Fusion and Fusion-to-Standard conversion
- Ingestion tab hot-tier routing
- Monitoring metrics (hot tier size, compaction lag, compaction duration)
- Grafana dashboard for Fusion Table health

---

## Observability

### Prometheus Metrics

| Metric | Type | Description |
|--------|------|-------------|
| `fusion_hot_tier_rows` | Gauge | Current row count in hot tier (per table) |
| `fusion_hot_tier_bytes` | Gauge | Current size of hot tier DuckDB file |
| `fusion_hot_tier_age_seconds` | Gauge | Age of oldest row in hot tier |
| `fusion_compaction_total` | Counter | Total compactions executed |
| `fusion_compaction_duration_seconds` | Histogram | Compaction duration |
| `fusion_compaction_rows_total` | Counter | Total rows compacted |
| `fusion_compaction_errors_total` | Counter | Failed compactions |

---

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| DuckDB file corruption | Data loss for uncompacted rows | WAL mode, periodic checkpoints, optional replication |
| Compaction lag under high ingest | Hot tier grows unbounded | Alert on `fusion_hot_tier_rows`, auto-scale compaction frequency |
| Query overhead from union | Slower queries vs single-tier | Hot tier is small; DuckDB scan is fast; predicate pushdown filters most rows |
| Disk space for DuckDB files | Local disk fills up | Monitor `fusion_hot_tier_bytes`, configure max hot tier size with forced compaction |
| Schema evolution mismatch | Hot and cold tier schemas diverge | Schema changes applied to both tiers atomically; ALTER TABLE updates DuckDB schema in sync |
| Duplicate rows during failed compaction | Over-counting in queries | Watermark-based dedup; compaction is idempotent via timestamp ranges |
