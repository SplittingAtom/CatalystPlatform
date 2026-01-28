# Catalyst Views Specification

> Implementation specification for Apache Iceberg Views in Catalyst Data Platform

## Overview

This document specifies the implementation of Views in the Catalyst Data Platform, aligned with the [Apache Iceberg View Specification](https://iceberg.apache.org/view-spec/). Views provide a way to save and share SQL queries as named, reusable objects within the catalog hierarchy.

### Goals

1. **Iceberg Alignment**: Follow Apache Iceberg View spec for metadata structure and semantics
2. **Platform Integration**: Integrate seamlessly with existing Catalyst patterns (BI, Query, Wrangling)
3. **Collaboration**: Support visibility levels (private/group/public) consistent with Gists and Functions
4. **Version History**: Track changes with rollback capability
5. **Multi-Engine Support**: Store SQL with dialect metadata for future engine compatibility

### Non-Goals

- Materialized Views (future enhancement)
- Real-time view refresh/caching
- Cross-catalog view references (v1)

---

## Data Model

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

### Naming Convention

All view names must follow Iceberg naming rules:
- Lowercase letters, numbers, and underscores only
- Must start with a letter
- Pattern: `^[a-z][a-z0-9_]*$`
- Maximum length: 128 characters

---

## Metadata Structure

### View Metadata (Iceberg-Aligned)

Following the [Apache Iceberg View Spec](https://github.com/apache/iceberg/blob/main/format/view-spec.md):

```json
{
  "view-uuid": "550e8400-e29b-41d4-a716-446655440000",
  "format-version": 1,
  "location": "s3://catalyst/views/baseball/bronze/top_hitters",
  "current-version-id": 3,
  "properties": {
    "comment": "Top batting averages by season",
    "owner": "claude@splittingatom.com",
    "created-at": "2025-01-27T10:30:00Z"
  },
  "schemas": [
    {
      "schema-id": 1,
      "type": "struct",
      "fields": [
        {"id": 1, "name": "player_id", "required": true, "type": "string"},
        {"id": 2, "name": "season", "required": true, "type": "int"},
        {"id": 3, "name": "batting_avg", "required": false, "type": "double"}
      ]
    }
  ],
  "versions": [
    {
      "version-id": 3,
      "schema-id": 1,
      "timestamp-ms": 1706351400000,
      "summary": {
        "engine-name": "catalyst",
        "engine-version": "1.0.0"
      },
      "representations": [
        {
          "type": "sql",
          "sql": "SELECT player_id, year AS season, h / ab AS batting_avg FROM baseball.bronze.batting WHERE ab > 100 ORDER BY batting_avg DESC",
          "dialect": "duckdb"
        }
      ],
      "default-catalog": "baseball",
      "default-namespace": ["bronze"]
    }
  ],
  "version-log": [
    {"timestamp-ms": 1706265000000, "version-id": 1},
    {"timestamp-ms": 1706308200000, "version-id": 2},
    {"timestamp-ms": 1706351400000, "version-id": 3}
  ]
}
```

### Catalyst Extensions

Beyond the Iceberg spec, Catalyst adds platform-specific metadata:

| Field | Type | Description |
|-------|------|-------------|
| `owner_id` | UUID | User who created the view |
| `visibility` | enum | `private`, `group`, `public` |
| `group_ids` | UUID[] | Groups with access (when visibility=group) |
| `tags` | string[] | Searchable tags |
| `star_count` | int | Number of users who starred |
| `execution_count` | int | Times the view was executed |

---

## Database Schema

### Primary Tables (Supabase App DB)

```sql
-- Main views table
CREATE TABLE views (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    view_uuid UUID NOT NULL UNIQUE,  -- Iceberg view-uuid
    name VARCHAR(128) NOT NULL,
    catalog VARCHAR(128) NOT NULL,
    namespace VARCHAR(128) NOT NULL,
    description TEXT,

    -- Current state
    current_version_id INTEGER NOT NULL DEFAULT 1,
    current_schema_id INTEGER NOT NULL DEFAULT 1,

    -- Iceberg metadata location
    metadata_location TEXT,  -- S3 path to metadata JSON (optional)

    -- Catalyst extensions
    owner_id UUID NOT NULL REFERENCES users(id),
    visibility VARCHAR(20) NOT NULL DEFAULT 'private'
        CHECK (visibility IN ('private', 'group', 'public')),

    -- Metrics
    star_count INTEGER NOT NULL DEFAULT 0,
    execution_count INTEGER NOT NULL DEFAULT 0,

    -- Timestamps
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),

    -- Constraints
    UNIQUE (catalog, namespace, name)
);

-- View schemas (Iceberg schema format)
CREATE TABLE view_schemas (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    view_id UUID NOT NULL REFERENCES views(id) ON DELETE CASCADE,
    schema_id INTEGER NOT NULL,
    schema_json JSONB NOT NULL,  -- Full Iceberg schema struct
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),

    UNIQUE (view_id, schema_id)
);

-- View versions (immutable)
CREATE TABLE view_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    view_id UUID NOT NULL REFERENCES views(id) ON DELETE CASCADE,
    version_id INTEGER NOT NULL,
    schema_id INTEGER NOT NULL,

    -- Summary
    engine_name VARCHAR(50) NOT NULL DEFAULT 'catalyst',
    engine_version VARCHAR(20) NOT NULL DEFAULT '1.0.0',

    -- SQL representation
    sql_text TEXT NOT NULL,
    sql_dialect VARCHAR(50) NOT NULL DEFAULT 'duckdb',

    -- Defaults for unqualified references
    default_catalog VARCHAR(128),
    default_namespace VARCHAR(128),

    -- Audit
    created_by UUID NOT NULL REFERENCES users(id),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    change_reason TEXT,

    UNIQUE (view_id, version_id)
);

-- View versions (immutable) - extended with change_type
CREATE TYPE change_type AS ENUM ('create', 'update', 'restore');

-- Version log (tracks current-version-id changes)
CREATE TABLE view_version_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    view_id UUID NOT NULL REFERENCES views(id) ON DELETE CASCADE,
    version_id INTEGER NOT NULL,
    timestamp_ms BIGINT NOT NULL,
    changed_by UUID NOT NULL REFERENCES users(id)
);

CREATE INDEX idx_view_version_log_view_ts ON view_version_log(view_id, timestamp_ms);

-- Normalized tags table
CREATE TABLE view_tags (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(50) NOT NULL UNIQUE,
    usage_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),

    CONSTRAINT valid_tag_name CHECK (name ~ '^[a-z0-9][a-z0-9-]*$')
);

-- Tag associations (many-to-many)
CREATE TABLE view_tag_associations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    view_id UUID NOT NULL REFERENCES views(id) ON DELETE CASCADE,
    tag_id UUID NOT NULL REFERENCES view_tags(id) ON DELETE CASCADE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),

    UNIQUE (view_id, tag_id)
);

-- Group access (when visibility = 'group')
CREATE TABLE view_group_access (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    view_id UUID NOT NULL REFERENCES views(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,

    UNIQUE (view_id, group_id)
);

-- Stars (user favorites)
CREATE TABLE view_stars (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    view_id UUID NOT NULL REFERENCES views(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),

    UNIQUE (view_id, user_id)
);

-- Indexes
CREATE INDEX idx_views_owner ON views(owner_id);
CREATE INDEX idx_views_catalog_namespace ON views(catalog, namespace);
CREATE INDEX idx_views_visibility ON views(visibility);
CREATE INDEX idx_views_updated ON views(updated_at DESC);
CREATE INDEX idx_view_tags_name ON view_tags(name);
CREATE INDEX idx_view_tags_usage ON view_tags(usage_count DESC);
CREATE INDEX idx_view_tag_associations_view ON view_tag_associations(view_id);
CREATE INDEX idx_view_tag_associations_tag ON view_tag_associations(tag_id);

-- Full-text search index
CREATE INDEX idx_views_search ON views USING gin(to_tsvector('english', name || ' ' || COALESCE(description, '')));
```

---

## API Specification

### Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/views` | List views with filters |
| `POST` | `/api/views` | Create a new view |
| `GET` | `/api/views/{view_id}` | Get view details |
| `PUT` | `/api/views/{view_id}` | Update view (creates new version) |
| `DELETE` | `/api/views/{view_id}` | Delete view |
| `GET` | `/api/views/{view_id}/versions` | List version history |
| `POST` | `/api/views/{view_id}/restore/{version_id}` | Restore to version |
| `GET` | `/api/views/{view_id}/schema` | Get current schema |
| `GET` | `/api/views/{view_id}/data` | Execute view (preview) |
| `POST` | `/api/views/{view_id}/star` | Star a view |
| `DELETE` | `/api/views/{view_id}/star` | Unstar a view |
| `GET` | `/api/views/tags/suggestions` | Get tag suggestions |
| `GET` | `/api/views/tags/popular` | Get popular tags |
| `GET` | `/api/views/health` | Check module health |
| `GET` | `/api/views/catalog/{catalog}/{namespace}` | List views in namespace |

### Request/Response Models

#### ViewCreate

```json
{
  "name": "top_hitters",
  "catalog": "baseball",
  "namespace": "bronze",
  "sql": "SELECT player_id, year AS season, h / ab AS batting_avg FROM baseball.bronze.batting WHERE ab > 100 ORDER BY batting_avg DESC",
  "description": "Top batting averages by season",
  "visibility": "private",
  "tags": ["batting", "statistics"]
}
```

#### ViewUpdate

```json
{
  "sql": "SELECT player_id, year AS season, ROUND(h / ab, 3) AS batting_avg FROM baseball.bronze.batting WHERE ab > 100 ORDER BY batting_avg DESC LIMIT 100",
  "description": "Top 100 batting averages by season (rounded)",
  "change_reason": "Added LIMIT and rounded batting average"
}
```

#### View Response

```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "name": "top_hitters",
  "catalog": "baseball",
  "namespace": "bronze",
  "identifier": "baseball.bronze.top_hitters",
  "sql": "SELECT player_id, year AS season, h / ab AS batting_avg FROM baseball.bronze.batting WHERE ab > 100 ORDER BY batting_avg DESC",
  "description": "Top batting averages by season",
  "schema": [
    {"name": "player_id", "type": "string", "nullable": false},
    {"name": "season", "type": "int", "nullable": false},
    {"name": "batting_avg", "type": "double", "nullable": true}
  ],
  "version": 3,
  "owner_id": "user-uuid",
  "owner_name": "Claude",
  "visibility": "private",
  "tags": ["batting", "statistics"],
  "star_count": 5,
  "execution_count": 42,
  "is_starred": true,
  "created_at": "2025-01-26T10:30:00Z",
  "updated_at": "2025-01-27T14:15:00Z"
}
```

#### ViewList Response

```json
{
  "views": [...],
  "total": 42,
  "page": 1,
  "limit": 20,
  "has_more": true
}
```

#### ViewVersionHistory Response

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

### Query Parameters

#### GET /api/views

| Parameter | Type | Description |
|-----------|------|-------------|
| `catalog` | string | Filter by catalog |
| `namespace` | string | Filter by namespace |
| `visibility` | string | Filter by visibility |
| `owner_id` | UUID | Filter by owner |
| `tags` | string[] | Filter by tags (comma-separated) |
| `search` | string | Full-text search in name/description |
| `starred_only` | boolean | Only show starred views |
| `scope` | string | Filter scope: `all`, `my`, `starred`, `public` |
| `search` | string | Full-text search in name/description |
| `page` | int | Page number (default: 1) |
| `limit` | int | Results per page (default: 20, max: 100) |
| `sort_by` | string | Sort field: `updated`, `created`, `name`, `stars`, `executions` |
| `sort_order` | string | Sort direction: `asc`, `desc` |

---

## Pydantic Models

### Python Backend Models

```python
# models/views.py

from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, Field, field_validator
import re

class ViewVisibility(str, Enum):
    PRIVATE = "private"
    GROUP = "group"
    PUBLIC = "public"

class ChangeType(str, Enum):
    CREATE = "create"
    UPDATE = "update"
    RESTORE = "restore"

class ViewField(BaseModel):
    """Schema field in Iceberg format."""
    id: int
    name: str
    type: str
    required: bool = True
    doc: Optional[str] = None

class ViewSchema(BaseModel):
    """Iceberg schema struct."""
    schema_id: int
    type: str = "struct"
    fields: list[ViewField]

class SQLRepresentation(BaseModel):
    """SQL representation per Iceberg spec."""
    type: str = "sql"
    sql: str
    dialect: str = "duckdb"

class ViewVersion(BaseModel):
    """Immutable view version."""
    version_id: int
    schema_id: int
    timestamp_ms: int
    summary: dict[str, str]
    representations: list[SQLRepresentation]
    default_catalog: Optional[str] = None
    default_namespace: Optional[list[str]] = None

class ViewCreate(BaseModel):
    """Request model for creating a view."""
    name: str = Field(..., min_length=1, max_length=128)
    catalog: str = Field(..., min_length=1, max_length=128)
    namespace: str = Field(..., min_length=1, max_length=128)
    sql: str = Field(..., min_length=1)
    description: Optional[str] = None
    visibility: ViewVisibility = ViewVisibility.PRIVATE
    group_ids: Optional[list[UUID]] = None
    tags: list[str] = Field(default_factory=list)

    @field_validator("name", "catalog", "namespace")
    @classmethod
    def validate_identifier(cls, v: str) -> str:
        pattern = r"^[a-z][a-z0-9_]*$"
        if not re.match(pattern, v):
            raise ValueError(
                f"Invalid identifier '{v}': must be lowercase, "
                "start with a letter, and contain only letters, numbers, underscores"
            )
        return v

class ViewUpdate(BaseModel):
    """Request model for updating a view."""
    sql: Optional[str] = None
    description: Optional[str] = None
    visibility: Optional[ViewVisibility] = None
    group_ids: Optional[list[UUID]] = None
    tags: Optional[list[str]] = None
    change_reason: Optional[str] = None

class View(BaseModel):
    """Full view response model."""
    id: UUID
    view_uuid: UUID
    name: str
    catalog: str
    namespace: str
    identifier: str  # catalog.namespace.name
    sql: str
    description: Optional[str]
    schema_: list[dict] = Field(serialization_alias="schema")
    version: int
    owner_id: UUID
    owner_name: str
    visibility: ViewVisibility
    tags: list[str]
    star_count: int
    execution_count: int
    is_starred: bool = False
    created_at: datetime
    updated_at: datetime

class ViewListResponse(BaseModel):
    """Paginated view list."""
    views: list[ViewSummary]  # ViewSummary excludes sql and schema for efficiency
    total: int
    page: int
    limit: int
    has_more: bool

class ViewVersionDetail(BaseModel):
    """Version history entry."""
    version_id: int
    sql: str
    schema_id: int
    change_type: ChangeType
    created_by: UUID
    created_by_name: Optional[str]
    created_at: datetime
    change_reason: Optional[str]

class ViewVersionHistory(BaseModel):
    """Version history response."""
    view_id: UUID
    current_version: int
    versions: list[ViewVersionDetail]
```

---

## TypeScript Types

```typescript
// ui/src/types/views.ts

export enum ViewVisibility {
  PRIVATE = "private",
  GROUP = "group",
  PUBLIC = "public",
}

export interface ViewField {
  id: number;
  name: string;
  type: string;
  required: boolean;
  doc?: string;
}

export interface ViewSchema {
  schemaId: number;
  type: "struct";
  fields: ViewField[];
}

export interface ViewCreate {
  name: string;
  catalog: string;
  namespace: string;
  sql: string;
  description?: string;
  visibility?: ViewVisibility;
  groupIds?: string[];
  tags?: string[];
}

export interface ViewUpdate {
  sql?: string;
  description?: string;
  visibility?: ViewVisibility;
  groupIds?: string[];
  tags?: string[];
  changeReason?: string;
}

export interface View {
  id: string;
  viewUuid: string;
  name: string;
  catalog: string;
  namespace: string;
  identifier: string;
  sql: string;
  description?: string;
  schema: ViewField[];
  version: number;
  ownerId: string;
  ownerName: string;
  visibility: ViewVisibility;
  tags: string[];
  starCount: number;
  executionCount: number;
  isStarred: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface ViewListResponse {
  views: View[];
  total: number;
  limit: number;
  offset: number;
}

export interface ViewVersionDetail {
  versionId: number;
  sql: string;
  schemaId: number;
  createdBy: string;
  createdAt: string;
  changeReason?: string;
}

export interface ViewVersionHistory {
  viewId: string;
  currentVersion: number;
  versions: ViewVersionDetail[];
}
```

---

## Core Implementation

### ViewsRepository

```python
# core/views_repository.py

class ViewsRepository(BaseRepository):
    """Data access layer for Views."""

    def __init__(self, connection_string: str = None):
        super().__init__(connection_string, pool_type="app_db")

    def create_view(
        self,
        view: ViewCreate,
        owner_id: UUID,
        schema: list[dict]
    ) -> View:
        """Create a new view with initial version."""
        # 1. Generate UUIDs
        # 2. Insert into views table
        # 3. Insert schema into view_schemas
        # 4. Insert version into view_versions
        # 5. Insert version log entry
        # 6. Insert tags
        # 7. Return full View object

    def get_view(self, view_id: UUID, user_id: UUID = None) -> View | None:
        """Get view by ID with visibility check."""

    def get_view_by_identifier(
        self,
        catalog: str,
        namespace: str,
        name: str,
        user_id: UUID = None
    ) -> View | None:
        """Get view by catalog.namespace.name identifier."""

    def update_view(
        self,
        view_id: UUID,
        update: ViewUpdate,
        user_id: UUID,
        new_schema: list[dict] = None
    ) -> View | None:
        """Update view, creating a new version."""
        # 1. Increment version_id
        # 2. Insert new version record
        # 3. Update current_version_id
        # 4. Insert version log entry
        # 5. Update tags if changed
        # 6. Return updated View

    def delete_view(self, view_id: UUID, user_id: UUID) -> bool:
        """Delete view (owner only)."""

    def list_views(
        self,
        user_id: UUID,
        catalog: str = None,
        namespace: str = None,
        visibility: ViewVisibility = None,
        tags: list[str] = None,
        search: str = None,
        starred_only: bool = False,
        limit: int = 20,
        offset: int = 0
    ) -> tuple[list[View], int]:
        """List views with filters and pagination."""

    def get_version_history(self, view_id: UUID) -> ViewVersionHistory:
        """Get all versions of a view."""

    def restore_version(
        self,
        view_id: UUID,
        version_id: int,
        user_id: UUID
    ) -> View | None:
        """Restore view to a previous version (creates new version)."""

    def star_view(self, view_id: UUID, user_id: UUID) -> bool:
        """Toggle star on a view."""

    def execute_view(
        self,
        view_id: UUID,
        user_id: UUID,
        limit: int = 1000
    ) -> dict:
        """Execute view SQL and return results."""
        # 1. Get view and validate access
        # 2. Execute SQL via core.query.query_sql()
        # 3. Increment execution_count
        # 4. Return columnar result
```

### Schema Inference

```python
# core/views.py

import duckdb
from typing import Any

def infer_view_schema(sql: str) -> list[dict]:
    """
    Execute view SQL and infer schema from result.
    Uses DuckDB's DESCRIBE functionality.
    """
    conn = get_duckdb_connection()

    # Use DESCRIBE to get schema without full execution
    describe_sql = f"DESCRIBE ({sql})"
    result = conn.execute(describe_sql).fetchall()

    schema = []
    for i, row in enumerate(result):
        schema.append({
            "id": i + 1,
            "name": row[0],
            "type": _map_duckdb_type(row[1]),
            "required": row[2] != "YES",  # null column
            "doc": None
        })

    return schema

def _map_duckdb_type(duckdb_type: str) -> str:
    """Map DuckDB types to Iceberg types."""
    type_mapping = {
        "VARCHAR": "string",
        "INTEGER": "int",
        "BIGINT": "long",
        "DOUBLE": "double",
        "FLOAT": "float",
        "BOOLEAN": "boolean",
        "DATE": "date",
        "TIMESTAMP": "timestamp",
        "DECIMAL": "decimal",
    }
    # Handle parameterized types
    base_type = duckdb_type.split("(")[0].upper()
    return type_mapping.get(base_type, "string")
```

---

## UI Components

### Component Structure

```
ui/src/components/views/
├── views-tab.tsx              # Main tab container
├── views-list.tsx             # Searchable list with filters
├── view-card.tsx              # Card in list display
├── view-editor-dialog.tsx     # Create/edit modal
├── view-details-panel.tsx     # Side panel with details
├── view-version-history.tsx   # Version timeline
├── view-sql-editor.tsx        # CodeMirror SQL editor
└── execute-view-dialog.tsx    # Data preview modal
```

### Integration Points

1. **Catalog Tab**: Add "Views" sub-tab alongside "Tables" in namespace view
2. **Query Interface**: Views appear in autocomplete and "Saved Views" sidebar
3. **BI Charts**: Views selectable as data source (alongside raw SQL)
4. **Wrangling**: Views loadable as source data

---

## Execution Flow

### Create View

```
1. User enters name, SQL, description, visibility
2. UI calls POST /api/views with ViewCreate
3. Backend validates:
   - Name format (Iceberg rules)
   - SQL syntax (via DESCRIBE)
   - User permissions
4. Backend infers schema from SQL
5. Create records: views, view_schemas, view_versions, view_version_log
6. Return View response
```

### Execute View

```
1. User clicks "Preview" or views data tab
2. UI calls GET /api/views/{id}/data?limit=1000
3. Backend:
   - Validates user access
   - Retrieves current SQL from view_versions
   - Executes via core.query.query_sql()
   - Increments execution_count
4. Returns columnar data format (same as tables)
```

### Update View (New Version)

```
1. User modifies SQL or description
2. UI calls PUT /api/views/{id} with ViewUpdate
3. Backend:
   - current_version_id++
   - Infer new schema (may differ)
   - Insert new view_versions record
   - Insert view_version_log entry
   - Update views.current_version_id
4. Return updated View
```

### Restore Version

```
1. User selects version from history
2. UI calls POST /api/views/{id}/restore/{version_id}
3. Backend:
   - Retrieves SQL from target version
   - Creates NEW version with that SQL
   - Records in version_log (version_id may repeat)
4. Return restored View
```

---

## Access Control

### Visibility Rules

| Visibility | Who Can Read | Who Can Execute | Who Can Edit/Delete |
|------------|--------------|-----------------|---------------------|
| `private` | Owner only | Owner only | Owner only |
| `group` | Owner + group members | Owner + group members | Owner only |
| `public` | Everyone | Everyone | Owner only |

### Permission Checks

```python
def can_access_view(view: View, user_id: UUID, user_groups: list[UUID]) -> bool:
    if view.visibility == ViewVisibility.PUBLIC:
        return True
    if view.owner_id == user_id:
        return True
    if view.visibility == ViewVisibility.GROUP:
        return any(g in user_groups for g in view.group_ids)
    return False
```

---

## SQL Dialect Handling

### Current Implementation (v1)

- Primary dialect: `duckdb`
- All SQL stored as DuckDB-compatible syntax
- Execution via existing `core.query` module

### Future Multi-Dialect Support

Per Iceberg spec, views can have multiple representations:

```json
{
  "representations": [
    {"type": "sql", "sql": "SELECT ...", "dialect": "duckdb"},
    {"type": "sql", "sql": "SELECT ...", "dialect": "spark"},
    {"type": "sql", "sql": "SELECT ...", "dialect": "trino"}
  ]
}
```

Future enhancement: SQL transpilation via [SQLGlot](https://github.com/tobymao/sqlglot) for cross-engine compatibility.

---

## Migration Plan

### Database Migration

```sql
-- migrations/20250127_create_views.sql

-- Create all views tables
CREATE TABLE views (...);
CREATE TABLE view_schemas (...);
CREATE TABLE view_versions (...);
CREATE TABLE view_version_log (...);
CREATE TABLE view_tags (...);
CREATE TABLE view_group_access (...);
CREATE TABLE view_stars (...);

-- Create indexes
CREATE INDEX ...;
```

### Implementation Status

> **Status: IMPLEMENTED** - The Views module is fully implemented and available.

#### Phase 1: Core Infrastructure ✅
- [x] Database migrations (`docker/supabase/init/08-views-schema.sql`)
- [x] `models/views.py` - Pydantic models with validation
- [x] `core/views_repository.py` - Full CRUD operations
- [x] Schema inference via DuckDB DESCRIBE

#### Phase 2: API Layer ✅
- [x] `api/routes/views.py` - All REST endpoints
- [x] Integration with auth middleware
- [x] Visibility filtering in queries
- [x] Version history endpoints
- [x] Tag suggestion and popular tags endpoints

#### Phase 3: Frontend ✅
- [x] `ui/src/types/views.ts` - TypeScript types
- [x] `ui/src/lib/views-api.ts` - Full API client

#### Phase 4: Future Enhancements (Planned)
- [ ] Catalog tree: Views alongside Tables in UI
- [ ] Query interface: Views in autocomplete
- [ ] BI charts: View as data source option
- [ ] Dedicated Views management UI components

---

## Testing Requirements

### Unit Tests

```python
# tests/test_views_repository.py

def test_create_view_success():
    """Test creating a view with valid data."""

def test_create_view_invalid_name():
    """Test validation rejects invalid names."""

def test_update_view_creates_version():
    """Test update increments version."""

def test_visibility_filtering():
    """Test users only see views they have access to."""

def test_restore_version():
    """Test restoring creates new version with old SQL."""
```

### Integration Tests

```python
# tests/test_views_api.py

async def test_create_view_endpoint():
    """Test POST /api/views creates view."""

async def test_execute_view():
    """Test GET /api/views/{id}/data returns data."""

async def test_version_history():
    """Test version history endpoint returns all versions."""
```

### E2E Tests

```typescript
// e2e/views.spec.ts

test("create and execute view", async ({ page }) => {
  // Navigate to views
  // Create new view with SQL
  // Verify schema is inferred
  // Execute and verify data
});

test("version history and restore", async ({ page }) => {
  // Create view
  // Update view twice
  // Open version history
  // Restore to v1
  // Verify SQL matches v1
});
```

---

## Monitoring & Metrics

### Prometheus Metrics

```python
# New metrics for views
views_created_total = Counter("views_created_total", "Total views created")
views_executed_total = Counter("views_executed_total", "Total view executions")
view_execution_duration = Histogram(
    "view_execution_duration_seconds",
    "View execution duration",
    buckets=[0.1, 0.5, 1.0, 2.0, 5.0, 10.0]
)
```

### Logging

- View creation/update/delete events
- Execution with duration and row count
- Access denied events (audit)

---

## References

- [Views User Documentation](./views.md) - User guide with API examples
- [Apache Iceberg View Specification](https://iceberg.apache.org/view-spec/)
- [Apache Iceberg View Spec (GitHub)](https://github.com/apache/iceberg/blob/main/format/view-spec.md)
- [SQLGlot SQL Transpilation](https://github.com/tobymao/sqlglot)
- [Catalyst CLAUDE.md](../CLAUDE.md)
- [Catalyst Authentication](./authentication.md)
- [Catalyst Query Execution](./query.md)
