# Storage Categories Specification

> Expand the Storage Configuration to support three distinct storage categories,
> each serving a different purpose within the Catalyst AI Datalake.

## Status

| Field | Value |
|-------|-------|
| **Status** | Proposed |
| **Created** | 2026-02-05 |
| **Issue** | TBD |

---

## Motivation

Catalyst currently manages a single class of S3 storage — Iceberg table data — through
the "Storage Buckets" configuration. As the datalake grows, two additional storage
workloads need first-class configuration:

1. **Workload Logs** — structured log output from scheduled jobs, reactor workloads,
   function executions, and pipeline runs. Centralizing log storage in a dedicated
   bucket enables retention policies, cost isolation, and future log analytics.

2. **Unstructured Data** — traditional files (PDFs, images, CSVs, ML models,
   exports) that don't fit the Iceberg table paradigm. A dedicated bucket provides
   a clear separation of concerns and purpose-built browsing/upload UX.

By giving each storage class its own configuration section, operators can:

- Route each class to different S3 buckets (cost / compliance isolation)
- Apply different credentials, regions, and lifecycle policies
- Monitor usage independently
- Avoid mixing Parquet warehouse data with logs or arbitrary files

---

## Current State

### UI (Configurations > Storage)

```
Storage Configuration
├── Buckets          ← S3 bucket CRUD, tier assignment, priority
└── Namespace Overrides  ← namespace → bucket routing
```

### Database (`storage_buckets` table)

Stores bucket definitions with tier-based routing (bronze, silver, gold, sandbox).
All buckets today serve Iceberg table data exclusively.

### API (`/storage/*`)

Full CRUD, connectivity testing, S3 file browser, namespace resolution.

---

## Proposed Design

### Terminology Change

| Before | After |
|--------|-------|
| Storage Buckets | **Iceberg Storage** |
| *(new)* | **Workload Logs Storage** |
| *(new)* | **Unstructured Data Storage** |

The top-level "Storage" tab in Configurations remains; the inner sub-tabs expand
from two to four:

```
Storage Configuration
├── Iceberg Storage         ← renamed from "Buckets" (existing functionality)
├── Namespace Overrides     ← unchanged
├── Workload Logs Storage   ← NEW
└── Unstructured Data       ← NEW
```

### Storage Category Enum

A new `storage_category` concept distinguishes bucket purpose:

| Category | Value | Description |
|----------|-------|-------------|
| Iceberg Storage | `iceberg` | Parquet files for Apache Iceberg tables (existing) |
| Workload Logs | `logs` | Structured log output from jobs, reactors, functions |
| Unstructured Data | `unstructured` | Traditional files, documents, exports, ML models |

---

## Phase 1: Database Schema

### Option A — Single Table with Category Column (Recommended)

Add a `category` column to the existing `storage_buckets` table:

```sql
-- New enum type
CREATE TYPE storage_category AS ENUM ('iceberg', 'logs', 'unstructured');

-- Add column with default for backward compatibility
ALTER TABLE storage_buckets
  ADD COLUMN category storage_category NOT NULL DEFAULT 'iceberg';

-- Index for filtering
CREATE INDEX idx_storage_buckets_category ON storage_buckets(category);
```

**Rationale**: All three categories share the same underlying S3 configuration
(endpoint, region, credentials, bucket name). Reusing the table avoids schema
duplication and allows the existing CRUD API, connectivity testing, S3 browser,
and audit history to work for all categories with minimal changes.

### Category-Specific Defaults

| Field | Iceberg | Logs | Unstructured |
|-------|---------|------|--------------|
| `tiers` | Required (bronze/silver/gold/sandbox) | Ignored (no tier routing) | Ignored (no tier routing) |
| `warehouse_prefix` | `warehouse` | `logs` | `data` |
| `priority` | 1-1000 | N/A (single bucket per purpose) | N/A |
| Namespace Overrides | Yes | No | No |

### Logs-Specific Metadata (JSONB)

The `metadata` JSONB column can store category-specific settings:

```json
{
  "retention_days": 90,
  "log_format": "jsonl",
  "compression": "gzip",
  "partition_by": "date"
}
```

### Unstructured-Specific Metadata (JSONB)

```json
{
  "max_file_size_mb": 500,
  "allowed_extensions": ["pdf", "csv", "json", "png", "jpg", "parquet", "zip"],
  "public_read": false
}
```

---

## Phase 2: API Changes

### New Query Parameter

All existing `/storage/buckets*` endpoints gain an optional `category` filter:

```
GET /storage/buckets?category=iceberg        ← existing behavior (default)
GET /storage/buckets?category=logs
GET /storage/buckets?category=unstructured
```

### New Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/storage/buckets?category=logs` | List log storage buckets |
| `POST` | `/storage/buckets` | Create bucket (with `category` field) |
| `GET` | `/storage/logs/config` | Get log storage routing config |
| `PUT` | `/storage/logs/config` | Update log routing preferences |
| `GET` | `/storage/unstructured/config` | Get unstructured storage config |
| `PUT` | `/storage/unstructured/config` | Update unstructured storage preferences |

### Model Changes

```python
class StorageCategory(str, Enum):
    ICEBERG = "iceberg"
    LOGS = "logs"
    UNSTRUCTURED = "unstructured"

class StorageBucketCreate(BaseModel):
    # ... existing fields ...
    category: StorageCategory = StorageCategory.ICEBERG  # backward compatible
```

### Bucket Resolution

- **Iceberg**: Unchanged — tier-based + namespace override resolution
- **Logs**: Simple lookup — `category='logs' AND status='active'` ordered by priority
- **Unstructured**: Simple lookup — `category='unstructured' AND status='active'`

---

## Phase 3: UI Changes

### Configurations > Storage Tab

The inner tab bar expands:

```
[Iceberg Storage] [Namespace Overrides] [Workload Logs] [Unstructured Data]
```

#### Iceberg Storage Tab (renamed from "Buckets")

- **No functional changes** — same table, CRUD, test connectivity, history
- Label change: "Storage Buckets" → "Iceberg Storage"
- Description: "S3 buckets for Apache Iceberg table data with tier-based routing."

#### Workload Logs Tab (new)

```
┌──────────────────────────────────────────────────────────────────────────┐
│  Workload Logs Storage                                                  │
│  Configure S3 storage for workload execution logs.                      │
│                                                                         │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │  Status: ● Not Configured                                         │  │
│  │                                                                    │  │
│  │  Workload logs will be stored in this bucket when log shipping    │  │
│  │  is enabled. Logs from scheduled jobs, reactor workloads, and     │  │
│  │  function executions will be automatically routed here.           │  │
│  │                                                                    │  │
│  │  [+ Configure Log Storage]                                        │  │
│  └────────────────────────────────────────────────────────────────────┘  │
│                                                                         │
│  Log Settings                                                           │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │  Retention:     [90 days ▼]                                       │  │
│  │  Format:        [JSONL ▼]     (JSON Lines, one event per line)    │  │
│  │  Compression:   [gzip ▼]                                         │  │
│  │  Partition By:  [Date ▼]      (logs/2026/02/05/job-123.jsonl.gz) │  │
│  └────────────────────────────────────────────────────────────────────┘  │
│                                                                         │
│  Which workloads will send logs here:                                   │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │  ☑ Scheduled Jobs        ☑ Reactor Workloads                      │  │
│  │  ☑ Function Executions   ☐ Pipeline Runs (coming soon)            │  │
│  └────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────┘
```

**Features:**
- Single bucket configuration (not a list like Iceberg)
- Log-specific settings: retention, format, compression, partitioning
- Workload source toggles (which modules ship logs)
- S3 browser integration (reuse existing `S3BrowserDialog`)
- Connectivity test button

#### Unstructured Data Tab (new)

```
┌──────────────────────────────────────────────────────────────────────────┐
│  Unstructured Data Storage                                              │
│  Configure S3 storage for files, documents, and large objects.          │
│                                                                         │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │  Status: ● Not Configured                                         │  │
│  │                                                                    │  │
│  │  This bucket stores traditional files and large objects that       │  │
│  │  don't belong in Iceberg tables — PDFs, images, CSV exports,     │  │
│  │  ML models, and other unstructured data.                          │  │
│  │                                                                    │  │
│  │  [+ Configure Unstructured Storage]                               │  │
│  └────────────────────────────────────────────────────────────────────┘  │
│                                                                         │
│  Storage Settings                                                       │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │  Max File Size:       [500 MB ▼]                                  │  │
│  │  Allowed Extensions:  [pdf, csv, json, png, jpg, zip, parquet]    │  │
│  │  Public Read Access:  [Off]                                       │  │
│  └────────────────────────────────────────────────────────────────────┘  │
│                                                                         │
│  Usage                                                                  │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │  Total Size: —          Objects: —         [Browse Files]         │  │
│  └────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────┘
```

**Features:**
- Single bucket configuration
- File restrictions: max size, allowed extensions
- Public read toggle (for serving static assets)
- S3 browser integration
- Usage metrics
- Future: upload UI, presigned URL generation

### Storage Breakdown Dialog (Header)

Update the storage breakdown to group by category:

```
Storage Breakdown
├── Iceberg Storage (3 buckets)
│   ├── catalyst (Gold) — 2.4 GB, 1,234 objects
│   ├── catalystsilver (Silver) — 1.1 GB, 567 objects
│   └── catalystbronze (Bronze) — 5.2 GB, 3,456 objects
├── Workload Logs (1 bucket)
│   └── catalyst-logs — 450 MB, 12,345 objects
└── Unstructured Data (1 bucket)
    └── catalyst-files — 1.8 GB, 89 objects
```

---

## Phase 4: Integration Points

### Workload Logs Integration (Future)

Once log storage is configured, these modules will ship logs:

| Module | Log Content | Path Pattern |
|--------|------------|--------------|
| Scheduler | Job execution stdout/stderr, timing | `logs/{year}/{month}/{day}/jobs/{job_id}/{execution_id}.jsonl.gz` |
| Reactors | Workload dispatch/completion logs | `logs/{year}/{month}/{day}/reactors/{reactor_id}/{workload_id}.jsonl.gz` |
| Functions | Function execution output, errors | `logs/{year}/{month}/{day}/functions/{function_id}/{execution_id}.jsonl.gz` |
| Pipelines | Wrangling pipeline execution traces | `logs/{year}/{month}/{day}/pipelines/{session_id}.jsonl.gz` |

### Unstructured Data Integration (Future)

| Feature | Description |
|---------|-------------|
| File Upload API | `POST /storage/unstructured/upload` with multipart form |
| Presigned URLs | `GET /storage/unstructured/presign?key=...&expires=3600` |
| File Manager UI | Browse, upload, download, delete files |
| Function Attachments | Functions can read/write to unstructured storage |
| Export Target | Query results, dashboard exports saved here |

---

## Migration

### Backward Compatibility

- The `category` column defaults to `'iceberg'`, so all existing buckets
  automatically become Iceberg Storage buckets with zero migration.
- All existing API endpoints continue to work unchanged (default category filter).
- The UI rename from "Buckets" to "Iceberg Storage" is cosmetic only.

### Migration Script

```sql
-- Migration: Add storage_category enum and column
-- Safe to run on existing installations

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'storage_category') THEN
        CREATE TYPE storage_category AS ENUM ('iceberg', 'logs', 'unstructured');
    END IF;
END$$;

ALTER TABLE storage_buckets
  ADD COLUMN IF NOT EXISTS category storage_category NOT NULL DEFAULT 'iceberg';

CREATE INDEX IF NOT EXISTS idx_storage_buckets_category
  ON storage_buckets(category);
```

---

## Implementation Order

| Phase | Scope | Effort |
|-------|-------|--------|
| **1** | DB schema migration (add `category` column + enum) | Small |
| **2** | API: add `category` filter to existing endpoints, update models | Small |
| **3a** | UI: Rename "Buckets" → "Iceberg Storage", add sub-tabs | Small |
| **3b** | UI: Workload Logs config panel | Medium |
| **3c** | UI: Unstructured Data config panel | Medium |
| **3d** | UI: Update Storage Breakdown dialog grouping | Small |
| **4** | Backend: Log shipping integration (scheduler, reactors, functions) | Large |
| **5** | Backend: Unstructured file upload/download API | Large |

Phases 1-3 can be implemented independently of the future integration work in
Phases 4-5, providing the configuration foundation immediately.

---

## Open Questions

1. **Should logs and unstructured storage support multiple buckets?**
   Current design uses single-bucket per category for simplicity. Multi-bucket
   could be added later if needed.

2. **Should the S3 file browser work for all categories?**
   Recommended yes — reuse existing `S3BrowserDialog` component.

3. **Retention policy enforcement** — should Catalyst manage S3 lifecycle rules
   directly, or just document the recommended policy for operators to configure
   in their S3 provider?
