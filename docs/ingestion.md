# Data Ingestion

The Ingestion tab allows you to upload and import data files into Iceberg tables. The interface provides three modes accessible via tabs: **Single File**, **Bulk Upload**, and **Server Source**.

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

### Server Source

Ingest data directly from server-side sources without uploading through the browser. Supports four source types:

#### File Source

Ingest a single file from the server filesystem:

1. Select **File** source type
2. Enter the full file path (e.g., `/data/sales/2024/report.csv`)
3. Click **Preview Data** to see the data
4. Configure target table (create new or append to existing)
5. Click **Create Table & Ingest** or **Append Data**

**Supported formats:** CSV, JSON, Parquet, NDJSON/JSONL

#### Directory Source

Ingest multiple files matching a glob pattern:

1. Select **Directory** source type
2. Enter the directory path (e.g., `/data/sales/2024`)
3. Set the file pattern (e.g., `*.csv`, `data_*.json`, `report*.parquet`)
4. Optionally enable **Scan Subdirectories** for recursive search
5. Click **Preview Data** to see matched files and combined data
6. Configure target table
7. Click **Create Table & Ingest** or **Append Data**

**Features:**
- Glob patterns for flexible file matching
- Recursive subdirectory scanning
- Files with different schemas are merged using diagonal concatenation
- Preview shows list of matched files

#### API Source

Fetch and ingest JSON data from external REST APIs:

1. Select **API** source type
2. Enter the API URL (e.g., `https://api.example.com/data`)
3. Optionally add HTTP headers for authentication
4. Optionally specify JSON path for nested data (e.g., `data.items`)
5. Set timeout (5-300 seconds)
6. Click **Preview Data** to see the data
7. Configure target table
8. Click **Create Table & Ingest** or **Append Data**

**Features:**
- Custom HTTP headers (one per line in `Key: Value` format)
- JSON path extraction for nested responses
- Auto-detection of common data array keys
- SSRF protection (internal networks blocked)

#### Application Source

Ingest data from supported applications with built-in connectors. Currently supports **Home Assistant**.

1. Select **Application** source type
2. Choose the application (e.g., Home Assistant)
3. Enter the application URL (e.g., `http://192.168.1.x:8123`)
4. Select the endpoint: **States** (current entity states) or **History** (state changes over time)
5. Paste a Long-Lived Access Token
6. Optionally set an Entity Filter (comma-separated prefixes like `sensor., light., climate.`)
7. Click **Test Source** to verify connectivity and preview data
8. Configure target table and write mode
9. Click **Create Schedule** to set up recurring ingestion

See [Application Ingestion for Scheduled Jobs](#application-ingestion-for-scheduled-jobs) for full details.

#### Options

- **Normalize Columns**: Convert column names to snake_case (enabled by default)

#### Security

Server Source ingestion includes security protections:

- **Path Validation**: File/directory paths must be within allowed directories (configured via `CATALYST_ALLOWED_INGESTION_PATHS` environment variable)
- **SSRF Protection**: API URLs pointing to localhost, internal networks (10.x, 172.16.x, 192.168.x), or cloud metadata endpoints are blocked
- **Application Sources**: Application connectors (e.g., Home Assistant) use user-configured trusted URLs and intentionally bypass SSRF restrictions since they typically target local network devices
- **Header Validation**: Dangerous HTTP headers (Host, etc.) and header injection attempts are blocked

**Default allowed paths:** `/data`, `/var/catalyst/data`, `/tmp`

### S3 Drop-zone

Files put in the landing bucket under `landing/{catalog}/{namespace}/{table}/` load by themselves.
See [ingestion/dropzone.md](ingestion/dropzone.md).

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

### Server Source - Get Allowed Paths
```
GET /ingest/server/allowed-paths
```

Returns the configured paths that can be used for file/directory ingestion.

**Response:**
```json
{
  "allowed_paths": ["/data", "/var/catalyst/data", "/tmp"],
  "note": "Files and directories must be within these paths for security"
}
```

### Server Source - Preview
```
POST /ingest/server/preview
Content-Type: application/json

{
  "source_type": "file",
  "source_path": "/data/sales/report.csv",
  "normalize_columns": true,
  "limit": 100
}
```

**Parameters:**
- `source_type` (required): `file`, `directory`, or `api`
- `source_path` (for file/directory): Server filesystem path
- `file_pattern` (for directory): Glob pattern (default: `*`)
- `recursive` (for directory): Scan subdirectories (default: false)
- `source_url` (for api): HTTP endpoint URL
- `headers` (for api): HTTP headers object
- `json_path` (for api): Dot-notation path to data array
- `timeout` (for api): Request timeout in seconds (5-300)
- `normalize_columns` (optional): Convert to snake_case (default: true)
- `limit` (optional): Max preview rows (default: 100)

**Response:**
```json
{
  "schema": [{"name": "id", "type": "Int64"}, {"name": "amount", "type": "Float64"}],
  "data": {"id": [1, 2], "amount": [100.5, 200.0]},
  "total_rows": 1500,
  "preview_rows": 100,
  "source_type": "file",
  "path": "/data/sales/report.csv"
}
```

For directory sources, includes `files_found` array listing matched files.

### Server Source - Ingest
```
POST /ingest/server/{namespace}/{table_name}
Content-Type: application/json

{
  "source_type": "directory",
  "source_path": "/data/sales/2024",
  "file_pattern": "*.csv",
  "recursive": true,
  "normalize_columns": true,
  "mode": "append",
  "create_table": false
}
```

**Path Parameters:**
- `namespace`: Target namespace (e.g., `sales.bronze`)
- `table_name`: Target table name

**Body Parameters:**
- Same as preview endpoint, plus:
- `mode`: `append` or `overwrite` (default: append)
- `create_table`: Create table if doesn't exist (default: false)

**Response:**
```json
{
  "rows_ingested": 15000,
  "table": "sales.bronze.daily_reports",
  "source_type": "directory"
}
```

### Bulk Import (Server-side) [Legacy]
```
POST /ingest/bulk
Content-Type: application/json

{
  "directory": "/path/to/files",
  "namespace": "catalog.namespace",
  "file_pattern": "*.csv"
}
```

### Bulk Preview (Server-side) [Legacy]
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
- The namespace must be in `catalog.namespace` format

## UI Components

- `ui/src/components/ingestion/ingestion-tab.tsx` - Main ingestion interface with tab navigation (Single File, Bulk Upload, Server Source)
- `ui/src/components/ingestion/bulk-upload.tsx` - Bulk upload component for multi-file ingestion with merge support
- `ui/src/components/ingestion/server-source-ingestion.tsx` - Server-side source ingestion (file paths, directories, APIs)
- `ui/src/components/ingestion/table-selector.tsx` - Hierarchical catalog browser for selecting existing tables and views (used in append mode). Views are displayed with a purple Eye icon alongside tables.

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

## Application Ingestion for Scheduled Jobs

Application ingestion allows Catalyst to pull data from supported applications on a recurring schedule using built-in connectors. Unlike generic API ingestion, application connectors understand the target application's data model, handle authentication natively, and flatten complex responses into tabular Iceberg tables.

### Supported Applications

| Application | App Name | Endpoints | Description |
|------------|----------|-----------|-------------|
| **Home Assistant** | `home_assistant` | `states`, `history` | Smart home platform for IoT device monitoring |

### How It Works

1. **Schedule creation**: Configure the application source via the UI (Ingestion tab > Schedule) or the API
2. **Scheduler worker**: The background worker executes the job on the configured cron schedule
3. **Data fetching**: The connector calls the application's REST API with the configured token
4. **Flattening**: Nested JSON responses are flattened into tabular rows
5. **Filtering**: Optional entity filters reduce the dataset to relevant entities
6. **Ingestion**: Data is written to the target Iceberg table (append or overwrite)

### Home Assistant Connector

#### Prerequisites

- A running Home Assistant instance accessible from the Catalyst server
- A **Long-Lived Access Token** (generated in Home Assistant under Profile > Security > Long-Lived Access Tokens)

#### States Endpoint

Fetches the current state of all entities. Each execution captures a point-in-time snapshot.

**API called**: `GET {app_url}/api/states`

**Output schema**:

| Column | Type | Description |
|--------|------|-------------|
| `entity_id` | string | Entity identifier (e.g., `sensor.temperature_living_room`) |
| `state` | string | Current state value (e.g., `22.5`, `on`, `home`) |
| `last_changed` | string | ISO timestamp when state last changed |
| `last_updated` | string | ISO timestamp when state was last updated |
| `friendly_name` | string | Human-readable name from entity attributes |
| `unit_of_measurement` | string | Unit (e.g., `°C`, `%`, `W`) |
| `device_class` | string | Device classification (e.g., `temperature`, `humidity`) |

#### History Endpoint

Fetches state change history for the default period (typically last 24 hours).

**API called**: `GET {app_url}/api/history/period`

**Output schema**:

| Column | Type | Description |
|--------|------|-------------|
| `entity_id` | string | Entity identifier |
| `state` | string | State value at that point in time |
| `last_changed` | string | ISO timestamp when this state change occurred |
| `last_updated` | string | ISO timestamp of the update |

#### Entity Filtering

Use the `entity_filter` field to limit ingestion to specific entity types. Provide comma-separated entity ID prefixes:

| Filter | Matches |
|--------|---------|
| `sensor.` | All sensor entities (temperature, humidity, power, etc.) |
| `light.` | All light entities |
| `climate.` | HVAC and thermostat entities |
| `binary_sensor.` | Binary sensors (motion, door, window) |
| `sensor.temperature,sensor.humidity` | Only temperature and humidity sensors |

Leave empty to ingest all entities.

### Configuration Reference

| Field | Required | Default | Description |
|-------|----------|---------|-------------|
| `app_name` | No | `home_assistant` | Application connector to use |
| `app_url` | Yes | — | Application base URL (e.g., `http://192.168.1.9:8123`) |
| `app_token` | Yes | — | Long-lived access token for authentication |
| `app_endpoint` | No | `states` | Data endpoint (`states` or `history`) |
| `entity_filter` | No | — | Comma-separated entity ID prefixes |
| `target_table` | Yes | — | Target table in `catalog.namespace.table` format |
| `write_mode` | No | `append` | `append` or `overwrite` |
| `create_table` | No | `false` | Create table if it doesn't exist |
| `normalize_columns` | No | `true` | Convert column names to snake_case |
| `timeout` | No | `30` | HTTP request timeout in seconds |

### Creating via the UI

1. Go to the **Ingestion** tab
2. Open the **Scheduled Ingestions** panel
3. Click **Schedule Ingestion**
4. Select **Application** source type
5. Choose **Home Assistant** from the application dropdown
6. Enter the Home Assistant URL and Long-Lived Access Token
7. Select the endpoint (States or History)
8. Optionally set an entity filter
9. Configure the target table (e.g., `home.assistant.states`)
10. Set the cron schedule (e.g., every hour: `0 * * * *`)
11. Click **Test Source** to verify connectivity
12. Click **Create Schedule**

### Creating via the API

```bash
POST /ingest/scheduled
Content-Type: application/json

{
  "name": "Home Assistant - States",
  "description": "Hourly snapshot of all sensor states",
  "cron_expression": "0 * * * *",
  "timezone": "America/Chicago",
  "source_type": "application",
  "app_name": "home_assistant",
  "app_url": "http://192.168.1.9:8123",
  "app_token": "your_long_lived_access_token",
  "app_endpoint": "states",
  "entity_filter": "sensor.,binary_sensor.",
  "target_table": "home.assistant.states",
  "write_mode": "append",
  "create_table": true,
  "normalize_columns": true,
  "tags": ["home-assistant", "iot"]
}
```

### Error Handling

The connector provides clear error messages for common failure scenarios:

| Error | Cause | Resolution |
|-------|-------|------------|
| `Connection timeout to Home Assistant` | HA is unreachable or slow | Verify HA is running and the URL is correct. Increase `timeout` if HA is slow. |
| `Home Assistant authentication failed` | Token is invalid or expired | Generate a new Long-Lived Access Token in HA. |
| `Network error connecting to Home Assistant` | DNS or network issue | Check network connectivity between Catalyst and HA. |
| `No entities found matching the configured filter` | Entity filter too restrictive | Broaden the filter or remove it to see all entities. |
| `Unsupported application: X` | Invalid `app_name` value | Use `home_assistant` (the only currently supported application). |

### Extending with New Applications

The application ingestion system is designed to be extensible. To add a new application connector:

1. Add the application name to the `app_name` options in `models/scheduler.py` (`ScheduledIngestionCreate`)
2. Add a handler function in `core/scheduler/executors.py` (following the `_ingest_home_assistant` pattern)
3. Route to it from `_ingest_from_application()` based on `app_name`
4. Add the application to the UI dropdown in `schedule-ingestion-dialog.tsx`

## Notes

- Tables are created automatically if they don't exist (when bucket is configured)
- Schema is inferred from the first file
- Subsequent uploads must match the existing schema (or pass `evolve_schema=true`
  to add new columns; drift otherwise returns a structured 422 diff)
- Uploads stream to a disk-backed spool (never held whole in RAM) and decode in
  batches; each request commits exactly one Iceberg snapshot
- Size limits: `INGESTION_MAX_UPLOAD_MB` (default 512) per file — 413 on the
  declared Content-Length when present and a hard stop while streaming when not;
  `INGESTION_MAX_REQUEST_MB` (default 2048) aggregate across `/ingest/bulk*`
  requests; 64 MB for non-streamable payloads (single-document JSON API pulls,
  Excel)
- Storage bucket must be configured for the target tier before creating new tables
