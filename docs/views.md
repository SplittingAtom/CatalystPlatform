# Views Module

The Views module allows you to create, manage, and execute saved SQL queries as reusable objects within the Catalyst catalog hierarchy. Views follow the [Apache Iceberg View Specification](https://iceberg.apache.org/view-spec/) for metadata structure and semantics.

## Prerequisites

### Feature Flag

The Views module requires the `views_enabled` feature flag to be enabled. Without this flag, all Views endpoints return 404.

**Enable via SQL:**
```sql
INSERT INTO public.feature_flags (flag_key, enabled, description)
VALUES ('views_enabled', true, 'Enable Views module for saved SQL queries')
ON CONFLICT (flag_key) DO UPDATE SET enabled = true;
```

**Check status:**
```bash
curl http://localhost:8000/api/views/health
# Returns: {"status": "healthy", "database": "connected", "feature_enabled": true}
```

### Authentication

All Views endpoints require authentication. Ensure you have a valid JWT token or API key.

## Overview

Views are saved SQL queries that:
- Exist within the catalog hierarchy (`catalog.namespace.view_name`)
- Have full version history with restore capability
- Support visibility levels (private/group/public) for collaboration
- Include tagging for discovery and organization
- Track execution metrics

### Catalog Hierarchy

Views exist at the same level as Tables within a Namespace:

```
Catalog → Namespace → [Tables | Views]

baseball
  └─ bronze
      ├─ Tables
      │   ├─ batting
      │   └─ pitching
      └─ Views
          ├─ top_hitters
          └─ career_stats
```

### View Identifier Format

```
{catalog}.{namespace}.{view_name}
```

Example: `baseball.bronze.top_hitters`

## Naming Convention

All identifiers (catalog, namespace, view name) must follow Iceberg naming rules:
- Lowercase letters, numbers, and underscores only
- Must start with a letter
- Pattern: `^[a-z][a-z0-9_]*$`
- Maximum length: 128 characters

**Tag naming:**
- Lowercase alphanumeric with hyphens
- Pattern: `^[a-z0-9][a-z0-9-]*$`
- Maximum length: 50 characters
- Maximum 10 tags per view

## Visibility Levels

| Level | Who Can Read | Who Can Execute | Who Can Edit/Delete |
|-------|--------------|-----------------|---------------------|
| `private` | Owner only | Owner only | Owner only |
| `group` | Owner + group members | Owner + group members | Owner only |
| `public` | Everyone | Everyone | Owner only |

## REST API

### Health Check

#### GET /api/views/health

Check module health and feature flag status.

**Response:**
```json
{
  "status": "healthy",
  "database": "connected",
  "feature_enabled": true
}
```

### View CRUD

#### GET /api/views

List views with filtering and pagination.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `scope` | string | `all` | Filter scope: `all`, `my`, `starred`, `public` |
| `catalog` | string | - | Filter by catalog name |
| `namespace` | string | - | Filter by namespace name |
| `visibility` | string | - | Filter by visibility: `private`, `group`, `public` |
| `tags` | string | - | Comma-separated tag names |
| `search` | string | - | Full-text search in name/description |
| `starred_only` | boolean | `false` | Only show starred views |
| `page` | integer | `1` | Page number (1-based) |
| `limit` | integer | `20` | Results per page (1-1000) |
| `sort_by` | string | `updated` | Sort field: `updated`, `created`, `name`, `stars`, `executions` |
| `sort_order` | string | `desc` | Sort direction: `asc`, `desc` |

**Response:**
```json
{
  "views": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440000",
      "view_uuid": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
      "name": "top_hitters",
      "catalog": "baseball",
      "namespace": "bronze",
      "identifier": "baseball.bronze.top_hitters",
      "description": "Top batting averages by season",
      "version": 3,
      "owner_id": "user-uuid",
      "owner_name": "Claude",
      "visibility": "public",
      "groups": [],
      "is_starred": true,
      "star_count": 5,
      "execution_count": 42,
      "tags": [
        {"id": "tag-uuid", "name": "batting"},
        {"id": "tag-uuid", "name": "statistics"}
      ],
      "created_at": "2025-01-26T10:30:00Z",
      "updated_at": "2025-01-27T14:15:00Z"
    }
  ],
  "total": 42,
  "page": 1,
  "limit": 20,
  "has_more": true
}
```

#### POST /api/views

Create a new view.

**Request:**
```json
{
  "name": "top_hitters",
  "catalog": "baseball",
  "namespace": "bronze",
  "sql": "SELECT player_id, year AS season, ROUND(h::DOUBLE / ab, 3) AS batting_avg FROM baseball.bronze.batting WHERE ab > 100 ORDER BY batting_avg DESC",
  "description": "Top batting averages by season",
  "visibility": "private",
  "group_ids": [],
  "tags": ["batting", "statistics"]
}
```

**Response:** Full `View` object (status 201)

#### GET /api/views/{view_id}

Get view details by ID.

**Response:**
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "view_uuid": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "name": "top_hitters",
  "catalog": "baseball",
  "namespace": "bronze",
  "identifier": "baseball.bronze.top_hitters",
  "sql": "SELECT player_id, year AS season, ROUND(h::DOUBLE / ab, 3) AS batting_avg FROM baseball.bronze.batting WHERE ab > 100 ORDER BY batting_avg DESC",
  "description": "Top batting averages by season",
  "schema": [
    {"id": 1, "name": "player_id", "type": "string", "required": true, "doc": null},
    {"id": 2, "name": "season", "type": "long", "required": true, "doc": null},
    {"id": 3, "name": "batting_avg", "type": "double", "required": false, "doc": null}
  ],
  "version": 3,
  "owner_id": "user-uuid",
  "owner_name": "Claude",
  "visibility": "public",
  "groups": [],
  "is_starred": true,
  "star_count": 5,
  "execution_count": 42,
  "tags": [
    {"id": "tag-uuid", "name": "batting"},
    {"id": "tag-uuid", "name": "statistics"}
  ],
  "created_at": "2025-01-26T10:30:00Z",
  "updated_at": "2025-01-27T14:15:00Z"
}
```

#### PUT /api/views/{view_id}

Update a view. Creates a new version if SQL changes.

**Request:**
```json
{
  "sql": "SELECT player_id, year AS season, ROUND(h::DOUBLE / ab, 3) AS batting_avg FROM baseball.bronze.batting WHERE ab > 100 ORDER BY batting_avg DESC LIMIT 100",
  "description": "Top 100 batting averages by season (rounded)",
  "visibility": "public",
  "tags": ["batting", "statistics", "top-100"],
  "change_reason": "Added LIMIT and rounded batting average"
}
```

**Response:** Updated `View` object

#### DELETE /api/views/{view_id}

Delete a view (owner only).

**Response:**
```json
{
  "message": "View deleted successfully"
}
```

### Version Management

#### GET /api/views/{view_id}/versions

Get version history for a view.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `limit` | integer | `50` | Max versions to return (1-100) |

**Response:**
```json
{
  "view_id": "550e8400-e29b-41d4-a716-446655440000",
  "current_version": 3,
  "versions": [
    {
      "version_id": 3,
      "sql": "SELECT ... LIMIT 100",
      "schema_id": 1,
      "change_type": "update",
      "created_by": "user-uuid",
      "created_by_name": "Claude",
      "created_at": "2025-01-27T14:15:00Z",
      "change_reason": "Added LIMIT and rounded batting average"
    },
    {
      "version_id": 2,
      "sql": "SELECT ... WHERE ab > 50",
      "schema_id": 1,
      "change_type": "update",
      "created_by": "user-uuid",
      "created_by_name": "Claude",
      "created_at": "2025-01-27T10:30:00Z",
      "change_reason": "Lowered AB threshold"
    },
    {
      "version_id": 1,
      "sql": "SELECT ... WHERE ab > 100",
      "schema_id": 1,
      "change_type": "create",
      "created_by": "user-uuid",
      "created_by_name": "Claude",
      "created_at": "2025-01-26T10:30:00Z",
      "change_reason": null
    }
  ]
}
```

#### POST /api/views/{view_id}/restore/{version_id}

Restore a view to a previous version. Creates a new version with the restored SQL.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `reason` | string | - | Optional reason for restore |

**Response:** Updated `View` object with new version (change_type: `restore`)

### Schema and Data

#### GET /api/views/{view_id}/schema

Get the current schema of a view.

**Response:**
```json
[
  {"id": 1, "name": "player_id", "type": "string", "required": true, "doc": null},
  {"id": 2, "name": "season", "type": "long", "required": true, "doc": null},
  {"id": 3, "name": "batting_avg", "type": "double", "required": false, "doc": null}
]
```

#### GET /api/views/{view_id}/data

Execute the view and return results.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `limit` | integer | `1000` | Row limit (1-10000) |

**Response:**
```json
{
  "schema": [
    {"name": "player_id", "type": "string"},
    {"name": "season", "type": "long"},
    {"name": "batting_avg", "type": "double"}
  ],
  "data": {
    "player_id": ["player1", "player2", "player3"],
    "season": [2023, 2023, 2022],
    "batting_avg": [0.345, 0.332, 0.328]
  },
  "row_count": 3,
  "truncated": false
}
```

### Star Operations

#### POST /api/views/{view_id}/star

Star (favorite) a view.

**Response:**
```json
{
  "message": "View starred successfully",
  "star_count": 6
}
```

#### DELETE /api/views/{view_id}/star

Unstar a view.

**Response:**
```json
{
  "message": "View unstarred successfully",
  "star_count": 5
}
```

### Tag Operations

#### GET /api/views/tags/suggestions

Get tag suggestions for autocomplete.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `prefix` | string | - | Tag prefix to search |
| `limit` | integer | `10` | Max suggestions (1-50) |

**Response:**
```json
[
  {"name": "batting", "usage_count": 15},
  {"name": "baseball", "usage_count": 12}
]
```

#### GET /api/views/tags/popular

Get most popular tags.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `limit` | integer | `20` | Max tags (1-50) |

**Response:**
```json
[
  {"name": "statistics", "usage_count": 25},
  {"name": "batting", "usage_count": 15},
  {"name": "pitching", "usage_count": 10}
]
```

### Namespace Listing

#### GET /api/views/catalog/{catalog}/{namespace}

List all views in a specific namespace.

**Response:**
```json
{
  "views": [...],
  "total": 5,
  "page": 1,
  "limit": 20,
  "has_more": false
}
```

## Schema Inference

When you create or update a view, Catalyst automatically infers the schema from your SQL query using DuckDB's `DESCRIBE` functionality. This means:

1. The SQL is validated for syntax
2. Referenced tables are loaded from the Iceberg catalog
3. The output schema (column names and types) is extracted
4. Types are mapped from DuckDB to Iceberg format

### Type Mappings

| DuckDB Type | Iceberg Type |
|-------------|--------------|
| VARCHAR, CHAR, TEXT | string |
| INTEGER, INT, SMALLINT, TINYINT | int |
| BIGINT, HUGEINT | long |
| DOUBLE, FLOAT8 | double |
| FLOAT, REAL | float |
| BOOLEAN | boolean |
| DATE | date |
| TIMESTAMP | timestamp |
| TIMESTAMPTZ | timestamptz |
| TIME | time |
| DECIMAL, NUMERIC | decimal |
| UUID | uuid |
| BLOB, BYTEA | binary |

## Version History

Every SQL change creates a new immutable version. Versions track:

- **version_id**: Incrementing version number
- **sql**: The SQL text at that version
- **schema_id**: Schema version (may change if columns change)
- **change_type**: `create`, `update`, or `restore`
- **created_by**: User who made the change
- **created_at**: Timestamp of the change
- **change_reason**: Optional explanation for the change

### Restore Behavior

Restoring to a previous version:
1. Does NOT delete history
2. Creates a NEW version with the old SQL
3. Records `change_type: restore` for audit purposes
4. Re-infers schema (in case referenced tables changed)

## Examples

### Create a View

```bash
curl -X POST http://localhost:8000/api/views \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "career_batting_leaders",
    "catalog": "baseball",
    "namespace": "gold",
    "sql": "SELECT player_id, SUM(h) as career_hits, SUM(hr) as career_hr, ROUND(AVG(h::DOUBLE / ab), 3) as career_avg FROM baseball.bronze.batting GROUP BY player_id HAVING SUM(ab) > 1000 ORDER BY career_hits DESC LIMIT 100",
    "description": "Career batting leaders with minimum 1000 at-bats",
    "visibility": "public",
    "tags": ["career", "leaders", "batting"]
  }'
```

### Execute a View

```bash
curl "http://localhost:8000/api/views/550e8400-e29b-41d4-a716-446655440000/data?limit=10" \
  -H "Authorization: Bearer $TOKEN"
```

### Update with Change Reason

```bash
curl -X PUT http://localhost:8000/api/views/550e8400-e29b-41d4-a716-446655440000 \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "sql": "SELECT player_id, SUM(h) as career_hits, SUM(hr) as career_hr, ROUND(AVG(h::DOUBLE / ab), 3) as career_avg FROM baseball.bronze.batting GROUP BY player_id HAVING SUM(ab) > 500 ORDER BY career_hits DESC LIMIT 200",
    "change_reason": "Lowered AB threshold to 500 and increased limit to 200"
  }'
```

### Search Views by Tag

```bash
curl "http://localhost:8000/api/views?tags=batting,statistics&sort_by=stars&sort_order=desc" \
  -H "Authorization: Bearer $TOKEN"
```

### Restore to Previous Version

```bash
curl -X POST "http://localhost:8000/api/views/550e8400-e29b-41d4-a716-446655440000/restore/1?reason=Rolling%20back%20to%20original%20query" \
  -H "Authorization: Bearer $TOKEN"
```

## UI Integration

Views are displayed alongside tables throughout the UI using an **Eye** icon in `text-purple-500` to distinguish them from tables (which use a Table icon).

### Components Displaying Views

| Component | Location | Description |
|-----------|----------|-------------|
| **Catalog Tab** | `catalog/catalog-tab.tsx` | Views listed under each namespace with Eye icon |
| **Query Table Tree** | `query/table-tree.tsx` | Views browsable in the tree alongside tables |
| **SQL Editor Autocomplete** | `query/sql-editor.tsx` | Views appear in SQL autocomplete suggestions |
| **Create View Dialog** | `query/create-view-dialog.tsx` | Create new View from query results with auto-populated catalog/namespace |
| **Ingestion Table Selector** | `ingestion/table-selector.tsx` | Views selectable as targets alongside tables |
| **Wrangling Source Selector** | `wrangling/visual-pipeline/visual-pipeline.tsx` | Views available as source data, labeled `[View]` in grouped dropdown |
| **Join Form** | `wrangling/visual-pipeline/operation-forms/join-form.tsx` | Browse views as join targets via catalog picker |
| **Save to Existing Form** | `wrangling/visual-pipeline/operation-forms/save-to-existing-form.tsx` | Browse views as save targets via catalog picker |
| **Concat Form** | `wrangling/visual-pipeline/operation-forms/concat-form.tsx` | Browse views to add to concat list via catalog picker |
| **Functions Gists Palette** | `functions/gists-palette.tsx` | Views available alongside tables |

### Shared Catalog Picker

The **CatalogPickerPopover** (`components/shared/catalog-picker-popover.tsx`) is a reusable popover component used by the wrangling operation forms. It provides:
- Hierarchical catalog > namespace > table/view browsing
- Search filtering across all levels
- Eye icon (purple) for views, Table icon for tables
- Database icon with quality tier colors for namespaces

### How Views Load in the UI

All UI components that display views fetch them in parallel with the catalog tree:
```typescript
const [treeResult, viewsResult] = await Promise.all([
  getCatalogTree(),           // Tables from /tables/catalog/tree
  listViews({ limit: 1000 }) // Views from /views?limit=1000
]);
```
Views are then merged into the tree structure under their respective `catalog.namespace`, creating namespace entries if they don't exist in the table tree.

## Error Codes

| Code | Description |
|------|-------------|
| 400 | Invalid request (validation error) |
| 401 | Unauthorized (no valid token) |
| 403 | Forbidden (not owner for edit/delete) |
| 404 | View not found or feature disabled |
| 409 | Conflict (duplicate view name in namespace) |

## Creating Views from Query Results

After executing a SQL query in the Query module, you can save it as a View directly from the results panel.

### Create View Button

When query results are displayed, a **Create View** button appears in the results panel header (alongside Export, Create Table, and Copy All buttons). The button uses a purple Eye icon to indicate it creates a View.

### Create View Dialog

Clicking the button opens the Create View dialog with:

1. **Catalog** - Pre-populated from the first table in your SQL query
2. **Namespace** - Pre-populated from the first table in your SQL query
3. **View Name** - Enter a name for your view (auto-focused)
4. **Description** - Optional description of what the view shows
5. **Visibility** - Choose Private (only you) or Public (anyone)
6. **SQL Preview** - Shows the query that will be saved

### Auto-Population

The dialog automatically extracts the catalog and namespace from your SQL query:

```sql
SELECT * FROM baseball.bronze.batting WHERE year = 2023
```

This would pre-populate:
- Catalog: `baseball`
- Namespace: `bronze`

You can modify these values if you want to save the view to a different location.

### Naming Rules

- All names must be lowercase
- Must start with a letter
- Only letters, numbers, and underscores allowed
- Pattern: `^[a-z][a-z0-9_]*$`

### Example

1. Execute query: `SELECT player_id, AVG(batting_avg) FROM baseball.bronze.batting GROUP BY player_id`
2. Click **Create View** in results panel
3. Dialog opens with Catalog=`baseball`, Namespace=`bronze` pre-filled
4. Enter View Name: `player_averages`
5. Select Visibility: Public
6. Click **Create View**
7. View created at `baseball.bronze.player_averages`

## Use Cases

### Data Analyst Workflow

1. Write SQL in Query interface
2. Click **Create View** to save as private view
3. Update SQL, view version history
4. Share as public when ready
5. Team members star useful views

### BI Dashboard Integration

Views can be used as data sources for BI charts:
- Stable identifier (`catalog.namespace.view`)
- Version control for auditing
- Execution tracking for usage analytics

### Data Quality Monitoring

Create views that validate data:
```sql
SELECT
  COUNT(*) as total_rows,
  COUNT(*) FILTER (WHERE player_id IS NULL) as null_player_ids,
  COUNT(*) FILTER (WHERE ab < 0) as negative_at_bats
FROM baseball.bronze.batting
WHERE year = 2023
```

Save as a view and execute periodically to monitor data quality.

## Related Documentation

- [Query Execution](./query.md) - SQL query execution details
- [Authentication](./authentication.md) - Auth system and permissions
- [API Reference](./api-reference.md) - Full API documentation
- [Views Specification](./views-spec.md) - Technical specification and Iceberg alignment
