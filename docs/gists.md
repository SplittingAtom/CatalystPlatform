# Gists Module

The Gists module provides versioned, tagged code snippet management for Catalyst. Gists store SQL queries, Python scripts, and other code with full version history, visibility controls, and deep integration across the Query, Insights, Functions, and Wrangling modules.

## Prerequisites

### Feature Flag

The Gists module requires the `gists_enabled` feature flag. Without this flag, all Gists endpoints return 404.

**Enable via SQL:**
```sql
INSERT INTO public.feature_flags (flag_key, enabled, description)
VALUES ('gists_enabled', true, 'Enable Gists module for code snippets')
ON CONFLICT (flag_key) DO UPDATE SET enabled = true;
```

**Check status:**
```bash
curl http://localhost:8000/gists/health
# Returns: {"status": "healthy", "database": "connected", "feature_enabled": true}
```

### Authentication

All Gists endpoints (except `/gists/health`) require a valid JWT token or API key.

```bash
# Using JWT
curl -H "Authorization: Bearer <jwt_token>" http://localhost:8000/gists

# Using API key
curl -H "X-API-Key: sk_live_..." http://localhost:8000/gists
```

## Overview

Gists are code snippets that:
- Support 12 languages with syntax highlighting
- Have full version history with restore capability
- Support visibility levels (private, group, public)
- Include tagging for discovery and folder-based organization
- Track view counts and star counts
- Integrate with Query (saved queries), Insights (SQL palette), Functions (code palette), and Wrangling (save as gist)

## Supported Languages

| Language | Key | Description |
|----------|-----|-------------|
| SQL | `sql` | SQL queries (default) |
| Python | `python` | Python scripts |
| JavaScript | `javascript` | JavaScript code |
| TypeScript | `typescript` | TypeScript code |
| JSON | `json` | JSON documents |
| YAML | `yaml` | YAML configuration |
| Markdown | `markdown` | Markdown text |
| Bash | `bash` | Shell scripts |
| TOML | `toml` | TOML configuration |
| XML | `xml` | XML documents |
| CSV | `csv` | CSV data |
| Text | `text` | Plain text |

## API Reference

### Health Check

```
GET /gists/health
```

Returns module health status. Does not require authentication or the feature flag.

**Response:**
```json
{
  "status": "healthy",
  "database": "connected",
  "feature_enabled": true
}
```

### List Gists

```
GET /gists
```

Returns a paginated list of gists the current user can access.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `scope` | string | `my` | Filter scope: `my`, `starred`, `group`, `public` |
| `tags` | string | — | Comma-separated tag names to filter by |
| `language` | string | — | Filter by language (e.g., `sql`, `python`) |
| `search` | string | — | Full-text search across title, description, and content |
| `page` | integer | `1` | Page number (1+) |
| `limit` | integer | `20` | Results per page (1-100) |
| `sort_by` | string | `updated` | Sort field: `updated`, `created`, `title`, `stars` |
| `sort_order` | string | `desc` | Sort direction: `asc`, `desc` |

**Response:**
```json
{
  "gists": [
    {
      "id": "uuid",
      "title": "Top Hitters Query",
      "description": "Find top 10 hitters by batting average",
      "language": "sql",
      "owner_id": "uuid",
      "owner_name": "John Doe",
      "owner_email": "john@example.com",
      "visibility": "public",
      "groups": [],
      "is_starred": true,
      "star_count": 5,
      "fork_of": null,
      "version": 3,
      "view_count": 42,
      "tags": [
        { "id": "uuid", "name": "analytics", "usage_count": 12 }
      ],
      "created_at": "2026-01-15T10:00:00Z",
      "updated_at": "2026-03-01T14:30:00Z"
    }
  ],
  "total": 100,
  "page": 1,
  "limit": 20,
  "has_more": true
}
```

Note: The list response excludes the `content` field for efficiency. Fetch individual gists for full content.

**Examples:**
```bash
# List my SQL gists
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/gists?scope=my&language=sql"

# Search for gists tagged with "analytics"
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/gists?tags=analytics&scope=public"

# Full-text search
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/gists?search=batting+average&sort_by=stars"
```

### Create Gist

```
POST /gists
```

**Request Body:**
```json
{
  "title": "Top Hitters Query",
  "description": "Find top 10 hitters by batting average",
  "language": "sql",
  "content": "SELECT player_name, AVG(batting_avg) as avg\nFROM baseball.mlb.batting\nGROUP BY player_name\nORDER BY avg DESC\nLIMIT 10",
  "visibility": "private",
  "group_ids": [],
  "tags": ["analytics", "baseball"]
}
```

**Field Validation:**

| Field | Required | Constraints |
|-------|----------|-------------|
| `title` | Yes | 1-255 characters |
| `content` | Yes | Max 1 MB UTF-8 |
| `language` | No | One of the 12 supported languages (default: `sql`) |
| `description` | No | Free text |
| `visibility` | No | `private` (default), `group`, `public` |
| `group_ids` | Conditional | Required when `visibility` is `group`; max 20 groups |
| `tags` | No | Max 10 tags; each must match `^[a-z0-9][a-z0-9-]*$`, max 50 chars |

**Response:** `201 Created` with the full `Gist` object including generated `id` and `version: 1`.

### Get Gist

```
GET /gists/{gist_id}
```

Returns the full gist including content. Increments the `view_count` for non-owners.

**Response:**
```json
{
  "id": "uuid",
  "title": "Top Hitters Query",
  "description": "Find top 10 hitters by batting average",
  "language": "sql",
  "content": "SELECT player_name, AVG(batting_avg) ...",
  "owner_id": "uuid",
  "owner_name": "John Doe",
  "owner_email": "john@example.com",
  "visibility": "public",
  "groups": [
    {
      "group_id": "uuid",
      "group_name": "Data Team",
      "granted_at": "2026-01-20T09:00:00Z",
      "granted_by": "uuid"
    }
  ],
  "is_starred": false,
  "star_count": 5,
  "fork_of": null,
  "version": 3,
  "view_count": 43,
  "tags": [
    { "id": "uuid", "name": "analytics", "usage_count": 12 }
  ],
  "created_at": "2026-01-15T10:00:00Z",
  "updated_at": "2026-03-01T14:30:00Z"
}
```

**Visibility Rules:**
- **Private**: Only the owner can view
- **Group**: Owner and members of associated groups can view
- **Public**: Any authenticated user can view

### Update Gist

```
PUT /gists/{gist_id}
```

Owner-only. All fields are optional; only provided fields are updated.

**Request Body:**
```json
{
  "title": "Updated Title",
  "content": "SELECT 1",
  "language": "sql",
  "visibility": "public",
  "tags": ["sql", "updated"],
  "change_reason": "Fixed query syntax"
}
```

When `title`, `description`, `content`, or `language` changes, the `version` is automatically incremented and a snapshot is saved to the version history.

**Response:** Full `Gist` object with updated `version`.

### Delete Gist

```
DELETE /gists/{gist_id}
```

Owner-only. Permanently deletes the gist and all associated versions, tags, and stars.

**Response:**
```json
{
  "success": true,
  "message": "Gist deleted successfully"
}
```

### Star / Unstar

```
POST   /gists/{gist_id}/star    # Add star
DELETE /gists/{gist_id}/star    # Remove star
```

Both operations are idempotent. Starring a gist you already starred, or unstarring one you haven't starred, succeeds without error.

**Response:**
```json
{
  "success": true,
  "message": "Gist starred"
}
```

### Version History

```
GET /gists/{gist_id}/versions
```

Returns the version history for a gist, newest first.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `limit` | integer | `50` | Max versions to return (1-100) |

**Response:**
```json
[
  {
    "id": "uuid",
    "gist_id": "uuid",
    "version": 3,
    "title": "Top Hitters Query",
    "description": "Updated description",
    "language": "sql",
    "content": "SELECT ...",
    "change_type": "update",
    "changed_by": "uuid",
    "changed_by_name": "John Doe",
    "changed_at": "2026-03-01T14:30:00Z",
    "change_reason": "Fixed query syntax"
  },
  {
    "id": "uuid",
    "gist_id": "uuid",
    "version": 2,
    "title": "Top Hitters Query",
    "description": null,
    "language": "sql",
    "content": "SELECT ...",
    "change_type": "update",
    "changed_by": "uuid",
    "changed_by_name": "John Doe",
    "changed_at": "2026-02-15T11:00:00Z",
    "change_reason": null
  }
]
```

**Change Types:**
- `create` — Initial version when the gist was created
- `update` — Content or metadata was modified
- `restore` — A previous version was restored

### Restore Version

```
POST /gists/{gist_id}/versions/{version}/restore
```

Owner-only. Restores a previous version as the current content. This creates a new version entry with `change_type: "restore"`.

**Query Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `reason` | string | Optional reason for the restore |

**Example:**
```bash
curl -X POST -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/gists/abc123/versions/2/restore?reason=Rolling+back+broken+query"
```

**Response:** Full `Gist` object with incremented `version`.

### Tag Suggestions

```
GET /gists/tags/suggestions
```

Returns tag name suggestions for autocomplete.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `prefix` | string | `""` | Filter tags starting with this prefix |
| `limit` | integer | `10` | Max suggestions (1-50) |

**Response:**
```json
[
  { "name": "analytics", "usage_count": 12 },
  { "name": "api", "usage_count": 8 }
]
```

### Popular Tags

```
GET /gists/tags/popular
```

Returns the most-used tags across all gists.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `limit` | integer | `20` | Max tags (1-50) |

**Response:**
```json
[
  { "name": "sql", "usage_count": 45 },
  { "name": "analytics", "usage_count": 12 }
]
```

## Versioning Workflow

Every meaningful change to a gist is tracked in the version history.

### Automatic Version Tracking

The database automatically handles versioning:

1. **Create** — Version 1 is recorded with `change_type: "create"`
2. **Update** — When `title`, `description`, `content`, or `language` changes, the `version` field is incremented by a database trigger and a snapshot is saved to `gist_versions`
3. **Restore** — Restoring a previous version creates a new version with `change_type: "restore"`

Metadata-only changes (visibility, tags, group access) do **not** create new versions.

### Viewing History

```bash
# Get the last 10 versions
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/gists/{id}/versions?limit=10"
```

Each version contains the complete content at that point in time, allowing full diff comparison in the UI.

### Restoring a Previous Version

```bash
# Restore version 2
curl -X POST -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/gists/{id}/versions/2/restore?reason=Query%20was%20correct%20before"
```

After restoring, the gist's content matches version 2 but the version number is incremented (e.g., to version 5). The restore is non-destructive — versions 3 and 4 remain in the history.

## Tagging and Folders

### Tags

Tags provide categorization and discovery:

```bash
# Create a gist with tags
curl -X POST -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"title": "My Query", "content": "SELECT 1", "tags": ["analytics", "baseball"]}' \
  http://localhost:8000/gists

# Filter by tags
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/gists?tags=analytics,baseball"
```

**Tag Rules:**
- Max 10 tags per gist
- Lowercase alphanumeric and hyphens only (`^[a-z0-9][a-z0-9-]*$`)
- Max 50 characters per tag
- Tags are created automatically on first use
- `usage_count` is maintained by database triggers

### Folder Organization

Folders are implemented as tags with the `folder-` prefix:

| Folder Name | Tag | Example |
|-------------|-----|---------|
| Analytics | `folder-analytics` | Gists grouped under "Analytics" |
| Team Reports | `folder-team-reports` | Gists grouped under "Team Reports" |

The UI automatically:
- Extracts folder names from `folder-*` tags
- Groups gists by folder in the sidebar
- Hides folder tags from the tag display badges
- Sorts folders alphabetically ("Uncategorized" appears last)

## Visibility and Sharing

### Visibility Levels

| Level | Access | Use Case |
|-------|--------|----------|
| `private` | Owner only | Personal drafts and work-in-progress |
| `group` | Owner + group members | Team collaboration |
| `public` | All authenticated users | Shared reference queries |

### Group Sharing

When `visibility` is set to `group`, you must provide one or more `group_ids` (max 20):

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "title": "Team Query",
    "content": "SELECT ...",
    "visibility": "group",
    "group_ids": ["group-uuid-1", "group-uuid-2"]
  }' \
  http://localhost:8000/gists
```

Group access is replaced wholesale on update — providing a new `group_ids` array replaces all existing group associations.

### Scoped Listing

| Scope | Returns |
|-------|---------|
| `my` | Gists owned by the current user |
| `starred` | Gists the current user has starred |
| `group` | Gists shared with groups the current user belongs to |
| `public` | All public gists |

## Module Integrations

### Query Module — Saved Queries

SQL gists serve as saved queries in the Query tab. The "Saved Queries" panel (`saved-queries.tsx`) fetches SQL gists and displays them grouped by folder.

- Right-click a saved query to load, star, edit, or delete
- The "Save Query" dialog creates/updates SQL gists directly
- On first load, legacy localStorage queries are detected and a migration dialog is offered

### Insights Module — SQL Palette

The BI editor sidebar includes an SQL Palette that shows SQL gists as draggable data sources.

- Drag a gist onto a chart widget to attach it as the chart's data source
- The gist's SQL is automatically executed and the chart renders with the results
- Gists are grouped by folder and searchable

### Functions Module — Code Palette

The Functions editor includes a Python gists palette in the right sidebar.

- Drag a Python gist onto the editor to insert its code
- Inserted code is prefixed with a `# --- Imported from Gist ---` comment

### Wrangling Module — Save as Gist

After building a transformation pipeline, the generated Polars/Pandas code can be saved as a Python gist:

- Auto-fills title from the source table name
- Adds tags: `wrangling`, `generated`, and the engine name (`polars` or `pandas`)
- Defaults to private visibility

## Database Schema

All tables are in the Supabase App DB (port 5433, `public` schema).

### Tables

| Table | Purpose |
|-------|---------|
| `gists` | Primary gist content and metadata |
| `gist_versions` | Version history snapshots |
| `gist_tags` | Tag registry with usage counts |
| `gist_tag_associations` | Gist-to-tag many-to-many |
| `gist_stars` | User star associations |
| `gist_group_access` | Group sharing associations |

### Key Columns — `gists`

| Column | Type | Description |
|--------|------|-------------|
| `id` | UUID | Primary key |
| `title` | VARCHAR(255) | Gist title |
| `description` | TEXT | Optional description |
| `language` | ENUM | One of 12 supported languages |
| `content` | TEXT | Code content (max 1 MB) |
| `owner_id` | UUID | References `users(id)` |
| `visibility` | ENUM | `private`, `group`, `public` |
| `fork_of` | UUID | Self-reference for forked gists |
| `version` | INTEGER | Auto-incremented by trigger |
| `view_count` | INTEGER | Non-owner view counter |
| `created_at` | TIMESTAMPTZ | Creation timestamp |
| `updated_at` | TIMESTAMPTZ | Last update (auto-maintained) |

### Database Triggers

- **Version auto-increment**: Increments `version` when `title`, `description`, `content`, or `language` changes
- **Updated timestamp**: Sets `updated_at` to `NOW()` on every update
- **Tag usage count**: Maintains `gist_tags.usage_count` on association insert/delete

### Access Control Function

```sql
can_view_gist(p_user_id UUID, p_gist_id UUID) RETURNS BOOLEAN
```

Returns `true` if the user can view the gist based on ownership, visibility level, and group membership.
