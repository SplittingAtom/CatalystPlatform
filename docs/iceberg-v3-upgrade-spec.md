# Iceberg v2 to v3 Upgrade Spec

## Context

Catalyst is built against Iceberg Table Format v2 (PyIceberg `>=0.6.0`, iceberg-rust `0.4`). The v3 spec (finalized in Iceberg 1.10.0, Sept 2025) introduces deletion vectors, row lineage, nanosecond timestamps, variant/geo types, default column values, and multi-arg partition transforms. This spec defines the upgrade across all three layers (Python, Rust, UI) in 6 independently deployable phases, gated behind a feature flag so v3 table creation can be enabled incrementally while maintaining full backward compatibility with existing v2 tables.

## v3 Features Summary

| v3 Feature | Description | Impact |
|------------|-------------|--------|
| Deletion vectors | Roaring bitmaps in Puffin files replace positional delete files | High - major perf improvement for high-churn workloads |
| Row lineage | Mandatory `_row_id` + `_last_updated_sequence_number` per row | High - enables CDC, audit trails |
| `variant` type | Semi-structured/JSON with rich binary encoding | Medium |
| `geometry` / `geography` types | Native geospatial types | Low-Medium |
| Nanosecond timestamps | `timestamp_ns`, `timestamptz_ns` | Medium |
| `unknown` type | Null-only columns, promotable to any type | Low |
| Default column values | Literal defaults without backfilling | Medium |
| Multi-arg partition transforms | e.g., `bucket(16, country, city)` | Medium |
| Table encryption keys | Key storage + snapshot `key-id` | Low-Medium |

## Current State

### Python Layer
- **PyIceberg** `>=0.6.0` (v2-native)
- **`core/catalog.py`**: TYPE_MAP missing types (uuid, decimal, fixed, time, timestamptz); no format-version config; `table.delete()` uses v2 positional deletes; hardcoded partition field IDs (1000+i); incomplete ALLOWED_TYPE_WIDENINGS
- **`core/iceberg_rest_adapter.py`**: `_build_metadata_dict` missing `last-row-id` (v3 required); `_build_snapshots_dict` missing `first-row-id`; scan planning has no DV awareness; `_serialize_data_file` no `nan_value_counts`; `_parse_iceberg_schema_to_pyiceberg` only handles TYPE_MAP types
- **`models/iceberg_rest.py`**: `IcebergTableMetadata` missing `last_row_id`, `statistics`; `IcebergSnapshot` missing `first_row_id`; `DataFileInfo` no DV fields; no `StatisticsFile` model
- **`api/routes/iceberg_rest.py`**: No format-version negotiation; table metadata caching stores incomplete v3 metadata
- **`core/query.py`**: `scan.to_arrow()` needs DV support from PyIceberg; DuckDB reads via PyIceberg scan
- **`config/settings.py`**: No format-version configuration

### Rust Layer
- **iceberg-rust `0.4`** + **iceberg-datafusion `0.4`** (v2 only)
- **`catalog/rest.rs`**: `format_version` read but never branched on; no delete file handling (delegated to iceberg-datafusion)
- **`query/executor.rs`**: Two paths - native Iceberg via iceberg-datafusion (primary) and Parquet glob fallback; `iceberg::spec::TableMetadata` in 0.4 can't parse v3
- **`flight/server.rs`**: `iceberg_type_to_arrow` missing `timestamp_ns`, `timestamptz_ns`, `variant`, `geometry`; **timestamptz bug** (maps to timezone-naive Arrow Timestamp)
- Arrow 53, DataFusion 43, object_store 0.11

### UI Layer
- **`types/tables.ts`**: `ICEBERG_DATA_TYPES` missing decimal, time, fixed, list, map, struct; `ALLOWED_TYPE_WIDENINGS` incomplete
- **`table-panel.tsx`**: No format-version display; no sequence_number in snapshots
- **`add-column-dialog.tsx`**: Only flat type select, no complex type support
- **`api.ts`**: `FullTableInfo` missing `format_version`, `sequence_number` per snapshot
- No UI for branches/tags, statistics, deletion vectors

### Tests
- All fixtures hardcode `format_version=2`
- No deletion vector tests
- Type mapping tests cover only 8 primitive types
- No row lineage tests

---

## Phase 1: Foundation (Dependencies, Config, Type Gaps)

**Goal**: Upgrade dependencies, add feature flag, close type mapping gaps. No behavioral changes yet.

**Independently Deployable**: Yes. All changes are backward-compatible additions.

### 1.1 Upgrade PyIceberg

> **Correction (2026-07, CAT-69):** PyIceberg has no 1.x release — the
> `>=1.8` figures in this document conflated Apache Iceberg (Java)
> release numbers with PyIceberg's own versioning. The actual pin is
> `pyiceberg>=0.11.1,<0.12.0` (locked in `constraints.txt`). References
> below to "PyIceberg 1.8+" capabilities should be read as "a future
> PyIceberg release" — notably, 0.11.x cannot yet WRITE v3 tables
> (apache/iceberg-python#1551), though it models `TableMetadataV3` for
> reads.

**File**: `requirements.txt`
- ~~Change `pyiceberg[...]>=0.6.0` to `>=1.8.0,<2.0.0`~~ **Done as
  `>=0.11.1,<0.12.0`** (CAT-69; see correction above)
- Resolve transitive dependency conflicts (pyarrow version alignment)

### 1.2 Add `iceberg_v3_writes` feature flag

**File**: `config/settings.py`
- Add `ICEBERG_DEFAULT_FORMAT_VERSION` env var setting (default: `2`)

**File**: `core/catalog.py`
- Pass `format-version` property to PyIceberg table creation when flag is `3`

**Database**: Insert `iceberg_v3_writes` row into `feature_flags` table (default disabled)

### 1.3 Complete Python TYPE_MAP

**File**: `core/catalog.py` (lines 46-59)
- Add: `uuid`, `decimal(P,S)` (with parameter parsing), `fixed(L)`, `time`, `timestamptz`, `timestamp_ns`, `timestamptz_ns`
- Expand `ALLOWED_TYPE_WIDENINGS` (lines 63-67): add `date->timestamp`, `date->timestamptz`, `decimal` precision widening

### 1.4 Complete Python schema parser

**File**: `core/iceberg_rest_adapter.py` (lines 716-743)
- Update `_parse_iceberg_schema_to_pyiceberg` for all expanded TYPE_MAP types
- Add recursive handling for complex types: `list`, `map`, `struct`
- Add `nan_value_counts` to `_serialize_data_file` (lines 196-278)

### 1.5 Fix Rust type mappings

**File**: `rust-flight/src/flight/server.rs` (`iceberg_type_to_arrow` function)
- Add: `timestamp_ns` -> `Timestamp(Nanosecond, None)`, `timestamptz_ns` -> `Timestamp(Nanosecond, Some("UTC"))`, `uuid` -> `FixedSizeBinary(16)`, `decimal(P,S)` -> `Decimal128(P,S)`, `fixed(N)` -> `FixedSizeBinary(N)`
- **Bug fix**: `timestamptz` currently maps to `Timestamp(Microsecond, None)` -- fix to `Timestamp(Microsecond, Some("UTC"))`

### 1.6 Fix partition field ID generation

**File**: `core/catalog.py` (line 431)
- Replace hardcoded `1000 + i` with proper ID assignment respecting `last-assigned-field-id`

### 1.7 Add Rust graceful fallback for v3 tables

**File**: `rust-flight/src/catalog/rest.rs`
- If `format_version >= 3` and Rust crate doesn't support it, return clear gRPC error directing users to Python Flight (port 8815)

### Acceptance Criteria
- [ ] PyIceberg 1.8+ installs; all 15+ Iceberg types mapped in Python and Rust
- [ ] `timestamptz` Arrow conversion includes timezone
- [ ] Existing v2 tests pass; new unit tests for each added type

---

## Phase 2: Python v3 Metadata Support (Models, Adapter, REST API)

**Goal**: REST Catalog API correctly serves and consumes v3 table metadata. No write-path changes yet.

**Independently Deployable**: Yes. v2 tables unaffected; v3 metadata fields simply absent for v2 tables.

### 2.1 Update Pydantic models

**File**: `models/iceberg_rest.py`

Add to `IcebergTableMetadata` (lines 224-253):
- `last_row_id: Optional[int] = Field(None, alias="last-row-id")`
- `statistics: Optional[List[StatisticsFile]] = None`

Add to `IcebergSnapshot` (lines 189-201):
- `first_row_id: Optional[int] = Field(None, alias="first-row-id")`

New models:
- `StatisticsFile` (snapshot_id, statistics_path, file_size_in_bytes, blob_metadata)
- Update `DataFileInfo` (lines 544-604): add `nan_value_counts`, `referenced_data_file` for DVs

### 2.2 Update REST adapter metadata builder

**File**: `core/iceberg_rest_adapter.py`

- `_build_metadata_dict` (lines 915-1018): serialize `last-row-id`, `statistics` when present
- `_build_snapshots_dict` (lines 1020-1069): serialize `first-row-id` per snapshot
- `_convert_table_metadata` (lines 1071-1180): parallel Pydantic path -- same additions

### 2.3 Format-version negotiation in REST API

**File**: `api/routes/iceberg_rest.py`
- Add `X-Iceberg-Format-Version` response header on table load endpoints
- Validate `format-version` property on creation requests; return 400 if v3 requested with flag disabled
- Update metadata cache to include all v3 fields; invalidate on format upgrade

### Acceptance Criteria
- [ ] `GET .../tables/{table}` returns `last-row-id`, `statistics`, `first-row-id` for v3 tables
- [ ] v3 table creation gated by feature flag
- [ ] v2 table reads unaffected (new fields absent/null)

---

## Phase 3: Python v3 Write Path (Deletion Vectors, Row Lineage)

**Goal**: Enable v3 write operations. Most complex Python phase.

**Independently Deployable**: Yes, but only active when `iceberg_v3_writes` is enabled AND table is format-version 3.

### 3.1 Deletion vectors for v3 tables

**File**: `core/catalog.py` (`delete_rows` at line 1716, `overwrite_filtered`)
- For v3 tables, use PyIceberg's DV-aware delete API (PyIceberg 1.8+ handles DVs transparently via `table.delete()` when format-version=3)
- v2 tables continue using positional deletes unchanged

### 3.2 Row lineage tracking

**File**: `core/catalog.py`
- Verify PyIceberg auto-manages `last-row-id` and `first-row-id` on v3 table writes
- If not automatic, add explicit tracking on append operations

### 3.3 Update scan planning for DV awareness

**File**: `core/iceberg_rest_adapter.py` (`plan_table_scan`, lines 1392-1424)
- Recognize DV entries in manifest scan tasks (content type for deletion vectors)
- Include DV file references in scan planning REST response

### 3.4 Verify DuckDB query path with DVs

**File**: `core/query.py` (line 743)
- Verify `scan.to_arrow()` from PyIceberg 1.8 auto-applies deletion vectors
- If not, add explicit DV filtering before passing to DuckDB

### Acceptance Criteria
- [ ] Deleting rows from v3 table produces DVs (not positional deletes)
- [ ] `last-row-id` / `first-row-id` maintained correctly
- [ ] Queries against v3 tables with deletions return correct results
- [ ] v2 tables unaffected

---

## Phase 4: Rust Data Plane Upgrade

**Goal**: Upgrade iceberg-rust so Rust Flight can read v3 tables.

**Blocking dependency**: iceberg-rust must release a v3-capable version (likely 0.5+). Phase 1 Step 1.7 provides graceful fallback until then.

### 4.1 Upgrade Rust dependencies

**File**: `rust-flight/Cargo.toml`
- `iceberg` -> v3-capable version, `iceberg-datafusion` to match
- Align `arrow`, `datafusion`, `object_store` versions
- Fix all compilation errors from API changes

### 4.2 Update REST catalog client

**File**: `rust-flight/src/catalog/rest.rs`
- Parse v3 metadata fields (`last-row-id`, `statistics`, `first-row-id`)
- Add format-version branching where needed

### 4.3 Deletion vector support in query executor

**File**: `rust-flight/src/query/executor.rs`
- Native Iceberg path: verify iceberg-datafusion handles DVs transparently
- Parquet fallback path: either add DV application or block v3 tables from using fallback

### 4.4 v3 type support in Arrow conversion

**File**: `rust-flight/src/flight/server.rs`
- Add `variant` -> `Utf8` (JSON string), `geometry` -> `Binary` (WKB) if crate exposes them

### Acceptance Criteria
- [ ] Rust Flight parses v3 metadata and queries v3 tables correctly
- [ ] DVs applied correctly (deleted rows excluded)
- [ ] Existing v2 queries unaffected

---

## Phase 5: UI Updates

**Goal**: Surface v3 metadata and support all Iceberg types in the UI.

**Independently Deployable**: Yes. UI changes degrade gracefully if backend not yet upgraded.

### 5.1 Expand type definitions

**File**: `ui/src/types/tables.ts` (lines 384-396)
- Add to `ICEBERG_DATA_TYPES`: `uuid`, `decimal`, `time`, `fixed`, `timestamptz`, `timestamp_ns`, `timestamptz_ns`, `list`, `map`, `struct`, `variant`, `geometry`
- Update `ALLOWED_TYPE_WIDENINGS` (lines 346-350)

### 5.2 Format version display

**File**: `ui/src/components/catalog/table-panel.tsx` (Metadata tab, lines 297-373)
- Display format version badge (v2/v3)
- Show `sequence_number` in snapshot table

**File**: `ui/src/lib/api.ts` (FullTableInfo, lines 186-215)
- Add `format_version`, `last_row_id` to type; add `sequence_number` to snapshot type

### 5.3 Parameterized type support in column creation

**File**: `ui/src/components/tables/schema-evolution/add-column-dialog.tsx`
- `decimal` -> show precision/scale inputs
- `fixed` -> show length input
- `list`/`map`/`struct` -> nested type selectors (one level deep initially)

### 5.4 v3 table creation toggle

**File**: Table creation dialog component
- Format version selector (v2/v3), shown only when `iceberg_v3_writes` flag is enabled
- Warning: "v3 tables cannot be downgraded to v2"

### Acceptance Criteria
- [ ] All Iceberg types in selectors; decimal prompts for precision/scale
- [ ] Format version badge on table detail view
- [ ] v3 toggle gated by feature flag

---

## Phase 6: Tests and Validation

### 6.1 Python type mapping tests
- All 15+ types in TYPE_MAP including parameterized parsing (`decimal(10,2)`)
- Complex types (list, map, struct)
- All type widenings

### 6.2 Python v3 metadata model tests
- Serialization round-trip for `IcebergTableMetadata` with v3 fields
- Backward compat: v2 metadata without v3 fields deserializes correctly

### 6.3 v3 lifecycle integration test (new: `tests/test_v3_lifecycle.py`)
- Create v3 table -> insert -> delete (verify DVs) -> query (verify correctness) -> time travel -> schema evolution
- Mixed v2/v3 tables in same namespace

### 6.4 Update existing fixtures
- Parametrize `format_version` in: `test_iceberg_rest_create_table.py` (line 95), `test_iceberg_rest_commit.py` (line 85), `test_iceberg_rest_cache.py` (line 106), `test_iceberg_rest_performance.py` (line 102)

### 6.5 Rust tests
- Type mapping tests for all new Arrow conversions
- `timestamptz` timezone fix verification
- v3 metadata parsing after crate upgrade

### 6.6 E2E tests
- Create v3 table via UI, verify format badge, query data
- Decimal column creation with precision/scale

### 6.7 Performance benchmarks
- v3 scan performance vs v2 for equivalent data
- DV application overhead on 1M+ rows with 10% deletions

### Coverage target: 80%+ on all v3-related code

---

## Deployment Order

```
Phase 1 (Foundation) ─────────────────────────────────────
    │
    ├──> Phase 2 (Metadata) ──> Phase 3 (Write Path)
    │
    ├──> Phase 4 (Rust) [blocked on upstream crate release]
    │
    └──> Phase 5 (UI)

Phase 6 (Tests) runs in parallel with each phase
```

Phases 1-3 and 5 can proceed immediately. Phase 4 depends on iceberg-rust upstream. Step 1.7 (graceful Rust fallback) should deploy with Phase 1 to handle the transition.

## Key Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| PyIceberg 1.8 breaking API changes from 0.6 | High | Review changelog first; budget extra time in Phase 1 |
| iceberg-rust v3 release delayed | High | Python Flight (8815) as fallback; Step 1.7 gives clear error |
| DV implementation incorrect -> data loss | Critical | Rely on PyIceberg built-in DV handling; extensive integration tests |
| timestamptz fix breaks existing queries | Medium | Log warnings; consider compatibility flag |
| Complex type UI becomes unusable | Medium | Limit to one nesting level initially; iterate on feedback |
