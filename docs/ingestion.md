# Data Ingestion

The Ingestion tab allows you to upload and import data files into Iceberg tables. The interface provides two modes accessible via tabs: **Single File** and **Bulk Upload**.

## Supported File Formats

- **CSV** - Comma-separated values
- **JSON** - JSON arrays or newline-delimited JSON
- **Parquet** - Apache Parquet columnar format

## Features

### Single File Upload

Upload and ingest a single file with full preview capabilities:

1. Drag and drop a file or click to select from your computer
2. Preview the data before ingestion (schema and sample rows)
3. Choose import mode:
   - **Create New Table**: Creates a new table with the data
   - **Append to Existing**: Adds data to an existing table
4. For new tables: enter Database, Schema, and Table name
5. For appending: select target table from the catalog tree
6. Click "Create Table & Ingest" or "Append Data"

**Import Modes:**
- **Create New Table**: Table name is auto-generated from filename. Enter domain (e.g., `sales`) and schema (e.g., `bronze`)
- **Append to Existing**: Browse and select from existing tables in the catalog. Schema must be compatible with the file being uploaded

### Bulk Upload

Upload and ingest multiple files at once with flexible import options:

1. Drag and drop multiple files or click to select
2. Files are automatically analyzed and previewed:
   - Table names derived from filenames
   - Schema detected for each file
   - Row counts displayed
3. Choose import mode (when 2+ files selected):
   - **Separate Tables**: Each file becomes its own table
   - **Merge into One**: All files combined into a single table

#### Separate Tables Mode

Each file is imported as a separate table:

1. Configure the target location:
   - **Database**: Top-level business domain (e.g., `sales`, `analytics`)
   - **Schema**: Logical grouping (e.g., `imported`, `raw`)
   - **Quality Tier**: Data quality level (Bronze/Silver/Gold)
2. Click "Import X Tables" to ingest all files
3. View import results with success/failure summary

#### Merge into One Mode

All files are concatenated and imported into a single table:

1. Choose target mode:
   - **Create New**: Creates a new table with merged data
   - **Append to Existing**: Appends merged data to an existing table
2. For new tables: enter Database, Schema, and Table name
3. For appending: select target table from the catalog tree
4. Click "Merge X Files into New Table" or "Append X Files to Table"

**Note:** When merging files, schemas should be compatible. PyArrow will attempt to promote types when possible (e.g., int to float).

**Features:**
- Multi-file drag-and-drop support
- Auto-preview with table names and schemas
- Individual file removal before import
- Progress tracking during import
- Merge multiple files into one table
- Append to existing tables
- Detailed results showing:
  - Successfully imported tables with row/column counts
  - Per-file row counts when merging
  - Failed imports with error messages

### Bulk Import (Server-side)

Import multiple files from a directory on the server:

1. Enter the directory path on the server
2. Preview discovered files and their schemas
3. Configure import options
4. Execute bulk import

### API Import

Fetch and ingest JSON data from external REST API endpoints:

1. Enter the API endpoint URL
2. (Optional) Add HTTP headers for authentication (API keys, Bearer tokens)
3. (Optional) Specify JSON path to extract data from nested responses (e.g., `data.items`)
4. Click "Preview Data" to see the data structure
5. Choose target namespace or create a new table
6. Click "Ingest Data" to import

**Features:**
- Custom HTTP headers for API authentication
- JSON path extraction for nested data structures
- Automatic field name conversion (camelCase → snake_case)
- Nested arrays/objects are stored as JSON strings
- Auto-detection of common data array keys (`data`, `results`, `items`, `records`, `rows`)

**Example APIs:**
- `https://wizard-world-api.herokuapp.com/Elixirs` - Harry Potter wizard data
- `https://jsonplaceholder.typicode.com/users` - Sample user data
- Any REST API returning JSON arrays

## API Endpoints

### Preview File
```
POST /ingest/preview
Content-Type: multipart/form-data

file: <file>
```

Returns schema information and sample rows.

### Ingest CSV
```
POST /ingest/{namespace}/{table_name}/csv
Content-Type: multipart/form-data

file: <csv_file>
```

### Ingest JSON
```
POST /ingest/{namespace}/{table_name}/json
Content-Type: multipart/form-data

file: <json_file>
```

### Ingest Parquet
```
POST /ingest/{namespace}/{table_name}/parquet
Content-Type: multipart/form-data

file: <parquet_file>
```

### Bulk Upload (Browser)
```
POST /ingest/bulk?domain={domain}&database={database}&quality={quality}
Content-Type: multipart/form-data

files: <file1>, <file2>, ...
```

**Query Parameters:**
- `domain` (required): Target domain name
- `database` (required): Target database name
- `quality` (optional): Quality tier (bronze, silver, gold, sandbox). Default: bronze

**Prerequisites:**
- An S3 bucket must be configured for the specified quality tier (or a default bucket must exist)

**Response:**
```json
{
  "domain": "sales",
  "database": "imported",
  "quality": "bronze",
  "imported": [
    {"file": "orders.csv", "table": "sales.imported.orders", "rows": 1500, "columns": 8}
  ],
  "errors": [
    {"file": "bad.csv", "error": "Invalid CSV format"}
  ],
  "total_tables": 1,
  "total_errors": 1,
  "storage": {
    "bucket_name": "catalyst-data",
    "warehouse_path": "s3://catalyst-data/warehouse",
    "resolution_method": "tier"
  }
}
```

**Error Response (no bucket configured):**
```json
{
  "detail": "No S3 bucket configured for tier 'bronze'. Please configure a storage bucket..."
}
```

### Bulk Upload Preview (Browser)
```
POST /ingest/bulk/preview
Content-Type: multipart/form-data

files: <file1>, <file2>, ...
```

**Response:**
```json
{
  "previews": [
    {
      "file": "orders.csv",
      "table_name": "orders",
      "schema": [{"name": "id", "type": "long"}, {"name": "customer", "type": "string"}],
      "rows": 1500,
      "columns": 8
    }
  ]
}
```

### Bulk Merge (Browser)
```
POST /ingest/bulk/merge?domain={domain}&database={database}&table_name={table}&quality={quality}&mode={mode}
Content-Type: multipart/form-data

files: <file1>, <file2>, ...
```

Merges multiple files into a single table.

**Query Parameters:**
- `domain` (required): Target domain name
- `database` (required): Target database/schema name
- `table_name` (required): Target table name
- `quality` (optional): Quality tier (bronze, silver, gold, sandbox). Default: bronze
- `mode` (optional): Write mode - `overwrite` (default) or `append`

**Prerequisites:**
- An S3 bucket must be configured for the specified quality tier (or a default bucket must exist)

**Response:**
```json
{
  "domain": "nyc",
  "database": "taxi",
  "table": "nyc.taxi.yellow_trips",
  "quality": "gold",
  "total_rows": 15000,
  "total_columns": 20,
  "files_merged": 3,
  "file_details": [
    {"file": "jan_2024.parquet", "rows": 5000},
    {"file": "feb_2024.parquet", "rows": 5000},
    {"file": "mar_2024.parquet", "rows": 5000}
  ],
  "errors": []
}
```

**Notes:**
- When `mode=overwrite`, the existing table is dropped and recreated with the merged data schema
- When `mode=append`, data is appended to the existing table (schema must be compatible)
- Files are concatenated using PyArrow with automatic type promotion where possible

### Bulk Import (Server-side)
```
POST /ingest/bulk
Content-Type: application/json

{
  "directory": "/path/to/files",
  "namespace": "domain.database",
  "file_pattern": "*.csv"
}
```

### Bulk Preview (Server-side)
```
POST /ingest/bulk/preview
Content-Type: application/json

{
  "directory": "/path/to/files",
  "file_pattern": "*.csv"
}
```

### Preview API Endpoint
```
POST /ingest/api/preview
Content-Type: application/json

{
  "url": "https://api.example.com/data",
  "headers": {
    "Authorization": "Bearer your-token",
    "X-API-Key": "your-api-key"
  },
  "json_path": "data.items",
  "limit": 100
}
```

**Parameters:**
- `url` (required): The API endpoint URL
- `headers` (optional): HTTP headers for authentication
- `json_path` (optional): Dot-notation path to data array (e.g., `data`, `results.items`)
- `limit` (optional): Maximum rows to preview (default: 100)

### Ingest from API
```
POST /ingest/{namespace}/{table_name}/api
Content-Type: application/json

{
  "url": "https://api.example.com/data",
  "headers": {
    "Authorization": "Bearer your-token"
  },
  "json_path": "data.items",
  "mode": "append",
  "create_table": true
}
```

**Parameters:**
- `url` (required): The API endpoint URL
- `headers` (optional): HTTP headers for authentication
- `json_path` (optional): Dot-notation path to data array
- `mode` (optional): `append` (default) or `overwrite`
- `create_table` (optional): If `true`, creates the table from the data schema if it doesn't exist

**Prerequisites (when `create_table: true`):**
- An S3 bucket must be configured for the bronze tier (or a default bucket must exist)
- The namespace must be in `domain.database` format

## UI Components

- `ui/src/components/ingestion/ingestion-tab.tsx` - Main ingestion interface with tab navigation and single file upload
- `ui/src/components/ingestion/bulk-upload.tsx` - Bulk upload component for multi-file ingestion with merge support
- `ui/src/components/ingestion/table-selector.tsx` - Hierarchical catalog browser for selecting existing tables (used in append mode)

## Storage Bucket Requirements

Before ingesting data that creates new tables, an S3 bucket must be configured for the target quality tier. This validation ensures data has a proper storage location before processing begins.

### How Bucket Resolution Works

When creating new tables during ingestion, the system resolves the storage bucket in this order:

1. **Namespace Override**: Check if a specific bucket is configured for the namespace pattern (e.g., `sales.*`)
2. **Tier-Based Routing**: Use a bucket configured for the quality tier (bronze, silver, gold, sandbox)
3. **Default Bucket**: Fall back to the bucket marked as default

### Error Handling

If no bucket is configured, the ingestion will fail with a 400 error before processing files:

```json
{
  "detail": "No S3 bucket configured for tier 'gold'. Please configure a storage bucket before ingesting data. Currently configured tiers: bronze, silver. Use the Storage management UI or POST /storage/buckets API to configure a bucket with this tier, or set a default bucket."
}
```

### Configuring Storage Buckets

Configure storage buckets via:

- **UI**: Settings → Storage (requires admin permissions)
- **API**: `POST /storage/buckets` endpoint

Example bucket configuration:
```json
{
  "name": "Production Gold Data",
  "bucket_name": "catalyst-gold",
  "endpoint": "http://minio:9000",
  "region": "us-east-1",
  "tiers": ["gold"],
  "priority": 50,
  "warehouse_prefix": "warehouse",
  "is_default": false
}
```

### Affected Endpoints

The following endpoints validate bucket configuration before proceeding:

- `POST /ingest/bulk` - Bulk import (creates new tables)
- `POST /ingest/bulk/merge` - Bulk merge import (creates or overwrites tables)
- `POST /ingest/{namespace}/{table_name}/api` with `create_table: true`

Note: Simple ingestion endpoints (CSV, JSON, Parquet) that ingest to existing tables do not require this validation since the table already has a storage location.

## Notes

- Tables are created automatically if they don't exist (when bucket is configured)
- Schema is inferred from the first file
- Subsequent uploads must match the existing schema
- Large files are processed in batches
- Storage bucket must be configured for the target tier before creating new tables
