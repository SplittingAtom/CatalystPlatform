# API Backend

FastAPI backend for the Catalyst Data Platform.

## Structure

```
api/
├── main.py              # FastAPI application entry point
├── middleware/
│   ├── auth.py          # JWT/API key authentication
│   ├── metrics.py       # Prometheus metrics
│   └── permissions.py   # Permission checking
└── routes/
    ├── health.py        # Health/info endpoints
    ├── namespaces.py    # Namespace CRUD
    ├── tables.py        # Table CRUD
    ├── ingestion.py     # Data ingestion
    ├── query.py         # SQL query execution
    ├── data.py          # RESTful data exploration
    ├── polars.py        # Polars wrangling sessions
    ├── config.py        # Legacy configuration
    ├── config_v2.py     # Database-backed configuration
    ├── storage.py       # S3 bucket management and file browser
    ├── auth.py          # Auth proxy to GoTrue
    ├── users.py         # User management
    ├── roles.py         # Role management
    ├── groups.py        # Group management
    ├── service_accounts.py  # API key management
    ├── bi.py            # Insights dashboards/charts
    ├── gists.py         # Code snippets
    ├── views.py         # Views CRUD, versioning, stars, tags
    ├── functions.py     # Python functions and playground
    └── event_hub.py     # Event Hub health and stream info
```

## Key Implementation Details

### SQL Query Execution (`core/query.py`)

The `/query/sql` endpoint uses DuckDB to execute SQL against Iceberg tables:

1. Parses SQL to extract referenced table names (supports `catalog.namespace.table`, `namespace.table`, `table`)
2. Loads only referenced tables from catalog (not all tables)
3. Creates DuckDB databases/schemas matching Iceberg hierarchy
4. Registers tables using three-level notation: `catalog.namespace.table`
5. Executes SQL directly

**Performance**: Only tables referenced in query are loaded, efficient even with large catalogs.

### NaN Handling

Float NaN/Infinity values are sanitized to `null` before JSON serialization:
```python
def sanitize_for_json(data):
    # Replace NaN/Infinity with None to prevent JSON errors
```

### Polars Wrangling System (`core/polars_wrangling/`)

Stateful data transformation with sessions:

**Sessions** (`session.py`):
- Current DataFrame state
- Operation history for undo/redo
- Source table reference
- 30-minute TTL with automatic cleanup

**Operations** (`executor.py`): 50+ transformations including:
- Filter (eq, ne, gt, lt, in, contains, regex, etc.)
- Group by with aggregations (sum, mean, min, max, count, etc.)
- Join operations (inner, left, right, outer, semi, anti)
- Window functions (sum, mean, rank over partition)
- String manipulations (lower, upper, replace, extract, etc.)
- DateTime extractions (year, month, day, hour, etc.)

**Code Generation** (`codegen.py`):
```python
import polars as pl
df = load_table("baseball.imported.batting")
df = df.filter(pl.col("year") > 2000)
df = df.sort("year", descending=True)
df = df.group_by("team").agg(pl.col("runs").sum())
```

### Pydantic Model Patterns

Use `serialization_alias` for fields that shadow BaseModel attributes:
```python
class SessionStartResponse(BaseModel):
    session_id: str
    schema_: list[dict[str, Any]] = Field(serialization_alias="schema")
    row_count: int
```

### API-Based Ingestion (`routes/ingestion.py`)

Ingesting data from external REST APIs:

1. **Data Fetching**: Uses `httpx` async client with configurable timeout
2. **Authentication**: Custom HTTP headers for API keys, Bearer tokens
3. **JSON Path Extraction**: Dot notation (e.g., `data.items.records`)
   - Auto-detects common array keys (`data`, `results`, `items`, `records`, `rows`)
4. **Data Normalization**:
   - Nested arrays/objects serialized to JSON strings
   - All records normalized to same keys (handles sparse data)
   - Field names converted from camelCase to snake_case
5. **Table Creation**: When `create_table: true`, uses actual response schema

Example:
```python
POST /ingest/api/preview
{
    "url": "https://api.example.com/users",
    "headers": {"Authorization": "Bearer token123"},
    "json_path": "data.users",
    "limit": 100
}
```

### Authentication Middleware (`middleware/auth.py`)

JWT validation with Supabase JWT secret:
```python
try:
    payload = jwt.decode(token, jwt_secret, algorithms=["HS256"], audience="authenticated")
except (jwt.InvalidAudienceError, jwt.MissingRequiredClaimError):
    # GoTrue might not include 'aud' claim
    payload = jwt.decode(token, jwt_secret, algorithms=["HS256"], options={"verify_aud": False})
```

Public endpoints (always accessible):
```python
PUBLIC_ENDPOINTS = {
    "/health", "/docs", "/openapi.json", "/redoc",
    "/auth/status", "/auth/login", "/auth/refresh", "/metrics",
}
```

### Prometheus Metrics (`middleware/metrics.py`)

Exposed at `/metrics`:
| Metric | Type | Description |
|--------|------|-------------|
| `catalyst_http_requests_total` | Counter | HTTP requests by method, endpoint, status |
| `catalyst_http_request_duration_seconds` | Histogram | Request latency |
| `catalyst_catalog_tables_total` | Gauge | Tables in catalog |
| `catalyst_query_executions_total` | Counter | SQL query executions |
| `catalyst_ingestions_total` | Counter | Ingestion operations |

## Running

```bash
cd /home/ansible/projects/catalyst
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000
```

- `POLARS_RTCOMPAT=1` - CPU compatibility for Polars

### Storage Routes (`routes/storage.py`)

S3 bucket management and file browser:

**Bucket Management:**
- `GET /storage/status` - Storage system status
- `GET /storage/buckets` - List all buckets
- `POST /storage/buckets` - Create bucket
- `PUT /storage/buckets/{id}` - Update bucket
- `DELETE /storage/buckets/{id}` - Delete (disable) bucket

**S3 File Browser:**
- `GET /storage/buckets/{id}/browse` - Browse bucket contents with folder navigation

**Connectivity Testing:**
- `POST /storage/buckets/{id}/test` - Test existing bucket connectivity
- `POST /storage/test-connection` - Test connection before creating bucket

**Bucket Resolution:**
- `GET /storage/resolve` - Resolve bucket for namespace/tier
- `GET /storage/tier/{tier}` - Get bucket for specific tier

**Namespace Overrides:**
- `GET /storage/overrides` - List namespace overrides
- `POST /storage/overrides` - Create override
- `DELETE /storage/overrides/{id}` - Delete override

### Configuration V2 Routes (`routes/config_v2.py`)

Database-backed configuration with version history:

**Configuration CRUD:**
- `GET /config/v2` - List all configurations
- `POST /config/v2` - Create configuration
- `GET /config/v2/{key}` - Get configuration
- `PUT /config/v2/{key}` - Update configuration
- `DELETE /config/v2/{key}` - Delete configuration

**Status & Debugging:**
- `GET /config/v2/status` - System status (DB health, cache stats)
- `GET /config/v2/status/sources` - Show where each config value was loaded from (database/environment/default)
- `POST /config/v2/reload` - Invalidate cache

**History & Rollback:**
- `GET /config/v2/{key}/history` - Version history
- `POST /config/v2/{key}/rollback` - Rollback to version

**Feature Flags:**
- `GET /config/v2/flags` - List all flags
- `POST /config/v2/flags` - Create flag
- `GET /config/v2/flags/{key}` - Get flag
- `PUT /config/v2/flags/{key}` - Update flag
- `POST /config/v2/flags/{key}/toggle` - Toggle flag
- `DELETE /config/v2/flags/{key}` - Delete flag

## API Documentation

See [docs/api-reference.md](../docs/api-reference.md) for full endpoint documentation.
