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
3. Table name is auto-generated from the filename
4. Enter domain (e.g., `sales`, `analytics`) and database (e.g., `bronze`, `silver`)
5. Click "Ingest Data" to load the data

### Bulk Upload

Upload and ingest multiple files at once. Each file becomes a separate table:

1. Drag and drop multiple files or click to select
2. Files are automatically analyzed and previewed:
   - Table names derived from filenames
   - Schema detected for each file
   - Row counts displayed
3. Configure the target location:
   - **Domain**: Top-level business domain (e.g., `sales`, `analytics`)
   - **Database**: Logical grouping (e.g., `imported`, `raw`)
   - **Quality Tier**: Data quality level (Bronze/Silver/Gold)
4. Click "Import X Tables" to ingest all files
5. View import results with success/failure summary

**Features:**
- Multi-file drag-and-drop support
- Auto-preview with table names and schemas
- Individual file removal before import
- Progress tracking during import
- Detailed results showing:
  - Successfully imported tables with row/column counts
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
- `quality` (optional): Quality tier (bronze, silver, gold). Default: bronze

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
  "total_errors": 1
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

## UI Components

- `ui/src/components/ingestion/ingestion-tab.tsx` - Main ingestion interface with tab navigation
- `ui/src/components/ingestion/bulk-upload.tsx` - Bulk upload component for multi-file ingestion

## Notes

- Tables are created automatically if they don't exist
- Schema is inferred from the first file
- Subsequent uploads must match the existing schema
- Large files are processed in batches
