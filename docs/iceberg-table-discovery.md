# Iceberg Table Discovery

Scan existing S3 buckets for Apache Iceberg tables and adopt them into the catalog
without rewriting any data. Useful when:

- Migrating tables written by another Iceberg engine (Spark, Trino, Flink, Dremio)
- Recovering the catalog after a catalog-DB restore that lost some registrations
- Onboarding a new bucket that already contains tables

The adoption process only registers pointers to existing `metadata.json` files —
no Parquet or manifest files are moved or rewritten.

## Overview

Discovery happens in two phases:

1. **Scan** — walk a bucket's warehouse prefix, find every `*/metadata/*.metadata.json`,
   and cross-reference the derived identifiers against the current catalog. Tables
   already registered are flagged; new tables are candidates for adoption.
2. **Adopt** — call PyIceberg `register_table(identifier, metadata_location)` for each
   selected table, creating its namespace on demand.

Scan is read-only. Adopt writes only to the catalog metadata DB; the underlying S3
data is untouched.

## Requirements

- The bucket must have S3 credentials stored in `storage_buckets`
  (so the API can list objects and PyIceberg can read metadata.json).
- The bucket's `category` should be `iceberg`. Other categories are filtered out of
  the discovery UI.
- The `warehouse_prefix` should point at the root that contains your
  `namespace/table/metadata/…` layout.

## Namespace & Table Derivation

The scanner identifies a table as "any directory containing a `metadata/` subdirectory
with one or more `*.metadata.json` files." Path segments between the warehouse prefix
and the final table directory are joined with `.` to form the dotted namespace.

```
s3://sandbox/warehouse/test/christest/nyc_taxi_yellowcab2022/metadata/v3-abc.metadata.json
                      └────── namespace ──────┘ └── table ──┘
                      test.christest            nyc_taxi_yellowcab2022
```

For each table directory the scanner picks the metadata file with the most recent
`LastModified` timestamp — that is the current snapshot state Iceberg will read from.

## UI Workflow

1. Configurations → **Catalog** tab → **Discover Iceberg Tables** card.
2. Find the bucket you want to scan and click **Scan**.
3. The dialog lists every table found in the bucket. Each row shows:
   - Namespace and table name
   - Status badge — **New** (candidate for import) or **Registered** (already in the catalog, disabled)
   - Object size of the current metadata file
   - Full `s3://` location of the metadata file on line 2
4. **New** rows are pre-selected. Adjust with row checkboxes or the header
   "Select all" checkbox.
5. Click **Import Selected (N)**. After registration the scan re-runs and newly
   registered rows flip to the Registered badge.

Per-table failures do not abort the batch — each row reports its own success/error
and is listed in the result alert.

## API Reference

Both endpoints are mounted under `/storage/buckets/{bucket_id}/…` and require a
logged-in session (admins in practice, since the Configurations page is admin-gated).

### POST `/storage/buckets/{bucket_id}/scan-iceberg`

Scans the bucket and returns all discovered tables with registration status.

**Response** (`ScanIcebergTablesResponse`):

```json
{
  "bucket_id": "89789c5b-ba67-4576-9cd8-01f5030cb49f",
  "bucket_name": "sandbox",
  "warehouse_prefix": "warehouse",
  "total_discovered": 1,
  "already_registered_count": 0,
  "new_count": 1,
  "tables": [
    {
      "namespace": "test.christest",
      "table_name": "nyc_taxi_yellowcab2022",
      "metadata_location": "s3://sandbox/warehouse/test/christest/nyc_taxi_yellowcab2022/metadata/v3-abc.metadata.json",
      "size_bytes": 4821,
      "last_modified": "2026-04-16T19:05:03Z",
      "already_registered": false
    }
  ]
}
```

The default request timeout for this endpoint is 300 seconds
(`STORAGE_SCAN_TIMEOUT` env var) because large buckets require paginated listing.

### POST `/storage/buckets/{bucket_id}/adopt-iceberg`

Registers selected tables into the catalog.

**Request** (`AdoptIcebergTablesRequest`):

```json
{
  "tables": [
    {
      "namespace": "test.christest",
      "table_name": "nyc_taxi_yellowcab2022",
      "metadata_location": "s3://sandbox/warehouse/test/christest/nyc_taxi_yellowcab2022/metadata/v3-abc.metadata.json"
    }
  ]
}
```

**Response** (`AdoptIcebergTablesResponse`):

```json
{
  "adopted_count": 1,
  "failed_count": 0,
  "results": [
    { "identifier": "test.christest.nyc_taxi_yellowcab2022", "success": true, "error": null }
  ]
}
```

Adoption uses the bucket's own S3 credentials (not the default catalog credentials)
so PyIceberg can validate the metadata file when registering.

## Implementation Notes

- **Backend**: `core/storage_repository.py::scan_for_iceberg_tables` handles the S3
  walk; `core/catalog.py::register_table` wraps PyIceberg's `register_table` with a
  namespace auto-create and bucket-scoped catalog instance.
- **Models**: `models/storage.py` — `DiscoveredIcebergTable`,
  `ScanIcebergTablesResponse`, `AdoptIcebergTablesRequest`,
  `AdoptIcebergTablesResponse`.
- **Routes**: `api/routes/storage.py` — `scan_bucket_for_iceberg_tables`,
  `adopt_iceberg_tables`.
- **UI**: `ui/src/components/storage/iceberg-table-discovery.tsx`, mounted in
  `ui/src/app/configurations/page.tsx` under the Catalog tab.
- **Audit**: Each successful adopt emits a `register_table` audit event
  (`CatalogOperationType.REGISTER_TABLE`).

## Troubleshooting

**`Request timed out after 30.0 seconds`**
The scan endpoint is configured with a 300s timeout via path-suffix matching. If you
still hit the default 30s limit, your deployment is running an older API image —
redeploy after pulling `api/middleware/timeout.py`.

**`Forbidden` when adopting**
PyIceberg couldn't read the metadata.json at registration time. This usually means
the bucket's stored S3 credentials are wrong, revoked, or point at an endpoint that
can't reach the bucket. Re-test the bucket from the Storage tab's **Test** action,
then retry the adopt.

**Scan returns 0 tables despite known Iceberg tables in the bucket**
The scanner looks for `metadata/` subdirectories directly under the warehouse prefix.
If your table layout uses a different structure (e.g., Glue-managed tables with a
flat key layout), the scanner won't recognize them. Check that
`{bucket}/{warehouse_prefix}/{namespace}/{table}/metadata/*.metadata.json` matches
your actual keys.

**Namespace ends up flat (`test_christest.table`) when I expected nested**
Path segments between the warehouse prefix and the table directory are joined with
`.` as-is. If your on-disk namespace path uses underscores or mixed separators, the
derived identifier will reflect that. Rename the directory in S3 before scanning to
fix the layout, or adopt under the literal name and migrate later.

**I adopted a table and want to remove it from the catalog only**
`DELETE /namespaces/{namespace}/tables/{table}?purge=false` drops the catalog entry
without touching S3 data.
