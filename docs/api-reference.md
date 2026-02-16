# API Reference

Complete reference for all Catalyst API endpoints.

Base URL: `http://192.168.1.18:8000`

## Health & Info

### GET /health
Health check endpoint with comprehensive system status.

**Response:**
```json
{
  "status": "healthy",
  "checks": {
    "app_db": {
      "healthy": true,
      "error": null
    },
    "catalog_db": {
      "healthy": true,
      "error": null
    },
    "valkey": {
      "enabled": true,
      "healthy": true,
      "host": "localhost",
      "port": 6379,
      "version": "7.2.4",
      "memory_used": "1.06M",
      "error": null,
      "features": {
        "rate_limit": true,
        "circuit_breaker": true,
        "session": false,
        "cache": false
      }
    }
  },
  "pool": {
    "config": {
      "min_connections": 2,
      "max_connections": 10,
      "acquisition_timeout": 30.0
    },
    "app_db": {
      "initialized": true,
      "stats": {
        "acquired": 4,
        "released": 4,
        "errors": 0
      }
    },
    "catalog_db": {
      "initialized": true,
      "stats": {
        "acquired": 4,
        "released": 4,
        "errors": 0
      }
    }
  },
  "circuits": {
    "database": {
      "name": "database",
      "state": "closed",
      "failure_count": 0,
      "retry_after": null,
      "distributed": true
    }
  }
}
```

**Status Values:**
| Field | Values | Description |
|-------|--------|-------------|
| `status` | `healthy`, `degraded`, `unhealthy` | Overall health status |
| `checks.*.healthy` | boolean | Individual service health |
| `circuits.*.state` | `closed`, `open`, `half_open` | Circuit breaker state |

**Notes:**
- `healthy`: All critical services operational
- `degraded`: Non-critical services (Valkey) unavailable but system functional
- `unhealthy`: Critical services (databases) unavailable

### GET /info
Platform configuration info.

**Response:**
```json
{
  "s3_endpoint": "http://192.168.1.5:9000",
  "warehouse": "s3://data/warehouse",
  "bucket": "data"
}
```

### GET /logs
Get application logs.

**Parameters:**
| Name | Type | Default | Description |
|------|------|---------|-------------|
| lines | int | 100 | Number of lines (max 1000) |
| source | string | "api" | Log source: "api" or "ui" |

**Response:**
```json
{
  "lines": ["log line 1", "log line 2"],
  "count": 2,
  "source": "api"
}
```

### GET /logs/workload
Get workload audit logs (admin only).

**Parameters:**
| Name | Type | Default | Description |
|------|------|---------|-------------|
| lines | int | 100 | Number of entries (max 1000) |

**Response:**
```json
{
  "lines": [
    {
      "timestamp": "2026-01-17T06:05:02Z",
      "user_email": "admin@example.com",
      "module": "Query",
      "action": "executed SQL query"
    }
  ],
  "count": 1,
  "source": "workload"
}
```

### GET /storage
Get S3 storage size and object count for the default bucket.

**Response:**
```json
{
  "bucket": "data",
  "total_bytes": 1048576,
  "object_count": 42,
  "size": {
    "value": 1.0,
    "unit": "MB",
    "formatted": "1.00 MB"
  }
}
```

### GET /storage/breakdown
Get storage breakdown by bucket.

**Response:**
```json
{
  "multi_bucket_enabled": true,
  "total_bytes": 5242880,
  "total_objects": 150,
  "total_size": {
    "value": 5.0,
    "unit": "MB",
    "formatted": "5.00 MB"
  },
  "buckets": [
    {
      "bucket_id": "uuid",
      "bucket": "gold-bucket",
      "name": "Gold Tier Storage",
      "tiers": ["gold"],
      "is_default": true,
      "status": "active",
      "total_bytes": 3145728,
      "object_count": 100,
      "size": {
        "value": 3.0,
        "unit": "MB",
        "formatted": "3.00 MB"
      },
      "error": null
    },
    {
      "bucket_id": "uuid",
      "bucket": "bronze-bucket",
      "name": "Bronze Tier Storage",
      "tiers": ["bronze", "silver"],
      "is_default": false,
      "status": "active",
      "total_bytes": 2097152,
      "object_count": 50,
      "size": {
        "value": 2.0,
        "unit": "MB",
        "formatted": "2.00 MB"
      },
      "error": null
    }
  ]
}
```

**Note:** The `multi_bucket_enabled` field is always `true` (kept for backward compatibility).

### GET /storage/buckets/{bucket_id}/browse
Browse files and folders within an S3 bucket.

**Parameters:**
| Name | Type | Default | Description |
|------|------|---------|-------------|
| prefix | string | "" | Folder path to list (relative to warehouse_prefix) |
| max_keys | int | 100 | Items per page (1-1000) |
| continuation_token | string | null | Pagination token from previous response |

**Response:**
```json
{
  "bucket_id": "uuid",
  "bucket_name": "catalyst-prod-data",
  "display_name": "Production Data Lake",
  "prefix": "bronze/customers/",
  "metrics": {
    "total_bytes": 1073741824,
    "total_objects": 1234,
    "size": {"value": 1.0, "unit": "GB", "formatted": "1.00 GB"},
    "tiers": ["bronze", "silver"],
    "status": "active"
  },
  "folders": [
    {"name": "2024", "prefix": "bronze/customers/2024/"}
  ],
  "objects": [
    {
      "key": "bronze/customers/data-001.parquet",
      "name": "data-001.parquet",
      "size": 47395635,
      "size_formatted": {"value": 45.2, "unit": "MB", "formatted": "45.20 MB"},
      "last_modified": "2026-01-15T10:30:00Z",
      "etag": "\"d41d8cd98f00b204e9800998ecf8427e\"",
      "storage_class": "STANDARD"
    }
  ],
  "is_truncated": true,
  "next_continuation_token": "abc123...",
  "key_count": 100
}
```

See [Datalake Storage Documentation](datalake-storage.md#44-browse-bucket-contents) for detailed usage.

## Databases

### GET /databases/status
Get health and metrics for all platform PostgreSQL databases.

**Response:**
```json
{
  "databases": [
    {
      "id": "iceberg_catalog",
      "name": "Iceberg Catalog",
      "role": "Apache Iceberg metadata storage",
      "host": "localhost",
      "port": 5432,
      "database": "iceberg_catalog",
      "status": "online",
      "connection_time_ms": 8.51,
      "metrics": {
        "version": "PostgreSQL 16.1 on x86_64...",
        "uptime_seconds": 86400,
        "active_connections": 5,
        "max_connections": 100,
        "database_size_bytes": 7762403,
        "database_size_formatted": "7.40 MB",
        "tables_count": 2
      },
      "error": null
    },
    {
      "id": "app_db",
      "name": "Application DB",
      "role": "Platform and application data",
      "host": "localhost",
      "port": 5433,
      "database": "supabase",
      "status": "online",
      "connection_time_ms": 9.43,
      "metrics": {
        "version": "PostgreSQL 15.15 on x86_64...",
        "uptime_seconds": 86400,
        "active_connections": 3,
        "max_connections": 100,
        "database_size_bytes": 12407599,
        "database_size_formatted": "11.83 MB",
        "tables_count": 41
      },
      "error": null
    }
  ],
  "overall_status": "healthy",
  "checked_at": "2026-01-25T20:00:00Z"
}
```

**Status Values:**
| Field | Values | Description |
|-------|--------|-------------|
| `status` | `online`, `offline`, `degraded` | Individual database status |
| `overall_status` | `healthy`, `degraded`, `unhealthy` | All online = healthy, some offline = degraded, all offline = unhealthy |

**Metrics Collected:**
| Metric | Source |
|--------|--------|
| `version` | `SELECT version()` |
| `uptime_seconds` | `pg_postmaster_start_time()` |
| `active_connections` | `pg_stat_activity` |
| `max_connections` | `SHOW max_connections` |
| `database_size_bytes` | `pg_database_size()` |
| `tables_count` | `information_schema.tables` |

See [Database Architecture](databases.md) for detailed documentation.

### GET /databases/{db_id}/backups
List available backups for a database.

**Parameters:**
| Name | Type | Description |
|------|------|-------------|
| db_id | string | Database ID (`iceberg_catalog` or `app_db`) |

**Response:**
```json
{
  "backups": [
    {
      "filename": "iceberg_catalog_20260125_201500.sql",
      "database_id": "iceberg_catalog",
      "database_name": "Iceberg Catalog",
      "created_at": "2026-01-25T20:15:00Z",
      "size_bytes": 2770,
      "size_formatted": "2.71 KB"
    }
  ],
  "total": 1,
  "backup_dir": "/path/to/backups"
}
```

### POST /databases/{db_id}/backup
Create a new backup of the database using pg_dump.

**Response:**
```json
{
  "success": true,
  "backup": {
    "filename": "iceberg_catalog_20260125_201500.sql",
    "database_id": "iceberg_catalog",
    "database_name": "Iceberg Catalog",
    "created_at": "2026-01-25T20:15:00Z",
    "size_bytes": 2770,
    "size_formatted": "2.71 KB"
  },
  "error": null,
  "duration_seconds": 0.14
}
```

### POST /databases/{db_id}/restore
Restore database from a backup file. **Warning:** This drops all existing data.

**Request:**
```json
{
  "filename": "iceberg_catalog_20260125_201500.sql"
}
```

**Response:**
```json
{
  "success": true,
  "message": "Database restored successfully from iceberg_catalog_20260125_201500.sql",
  "error": null,
  "duration_seconds": 1.5
}
```

### DELETE /databases/{db_id}/backups/{filename}
Delete a backup file.

**Response:**
```json
{
  "success": true,
  "message": "Backup iceberg_catalog_20260125_201500.sql deleted"
}
```

## Authentication

### GET /auth/me
Get current user info.

**Response:**
```json
{
  "id": "uuid",
  "email": "user@example.com",
  "role": "admin",
  "is_active": true
}
```

### GET /auth/users
List all users (admin only).

### POST /auth/users
Create a new user (admin only).

**Request:**
```json
{
  "email": "newuser@example.com",
  "password": "securepassword"
}
```

### PUT /auth/users/{id}/role
Update user role (admin only).

**Request:**
```json
{
  "role": "editor"
}
```

### PUT /auth/users/{id}/status
Enable/disable user (admin only).

**Request:**
```json
{
  "is_active": false
}
```

## Endpoint Security

Per-module authentication policies. Requires super-admin access. See [Authentication Guide](./authentication.md#endpoint-security-per-module-authentication) for details.

### GET /endpoint-security/policies
List all endpoint policies.

**Response:**
```json
{
  "policies": [
    {
      "id": 1,
      "module": "catalog",
      "auth_mode": "key_auth",
      "description": "Browse and manage data catalog",
      "created_at": "2026-01-20T10:00:00Z",
      "updated_at": "2026-01-25T14:30:00Z",
      "updated_by": "admin@example.com"
    }
  ],
  "total": 11
}
```

### GET /endpoint-security/policies/{module}
Get policy for a specific module.

**Response:**
```json
{
  "id": 1,
  "module": "catalog",
  "auth_mode": "no_auth",
  "description": "Browse and manage data catalog",
  "created_at": "2026-01-20T10:00:00Z",
  "updated_at": "2026-01-25T14:30:00Z",
  "updated_by": "admin@example.com"
}
```

### PUT /endpoint-security/policies/{module}
Update a module's authentication policy.

**Request:**
```json
{
  "auth_mode": "no_auth",
  "reason": "Enable public catalog browsing"
}
```

**Parameters:**
| Name | Type | Required | Description |
|------|------|----------|-------------|
| auth_mode | string | Yes | `key_auth` or `no_auth` |
| reason | string | No | Reason for change (recorded in audit) |

**Response:** Updated policy object

**Errors:**
- `400` - Invalid auth_mode or protected module cannot be set to no_auth
- `403` - Requires super-admin permission
- `404` - Module not found

### POST /endpoint-security/bulk-update
Update multiple module policies at once.

**Request:**
```json
{
  "updates": [
    ["catalog", "no_auth"],
    ["query", "no_auth"],
    ["configurations", "no_auth"]
  ],
  "reason": "Enable public data access"
}
```

**Response:**
```json
{
  "success": true,
  "updated_count": 2,
  "skipped_modules": ["configurations"],
  "message": "Updated 2 policies, skipped 1 (protected)"
}
```

### GET /endpoint-security/audit
Get audit log of policy changes.

**Parameters:**
| Name | Type | Default | Description |
|------|------|---------|-------------|
| module | string | null | Filter by module name |
| limit | int | 50 | Max entries (1-100) |
| offset | int | 0 | Pagination offset |

**Response:**
```json
{
  "entries": [
    {
      "id": 1,
      "module": "catalog",
      "old_auth_mode": "key_auth",
      "new_auth_mode": "no_auth",
      "changed_by": "admin@example.com",
      "changed_at": "2026-01-25T14:30:00Z",
      "ip_address": "192.168.1.100",
      "reason": "Enable public catalog browsing"
    }
  ],
  "total": 1,
  "limit": 50,
  "offset": 0
}
```

### GET /endpoint-security/protected-modules
List modules that cannot be set to public access.

**Response:**
```json
{
  "protected_modules": ["configurations", "user_management"]
}
```

---

## Personal API Keys

Self-service API keys for programmatic access. See [Personal API Keys Guide](./personal-api-keys.md) for details.

### GET /api-keys
List all personal API keys for the current user.

**Response:**
```json
{
  "keys": [
    {
      "id": "uuid",
      "name": "my-script-key",
      "description": "For data sync",
      "key_prefix": "pk_live_abc123def456",
      "is_active": true,
      "last_used_at": "2026-01-22T14:30:00Z",
      "expires_at": "2026-01-29T12:00:00Z",
      "created_at": "2026-01-22T12:00:00Z"
    }
  ],
  "total": 1,
  "max_allowed": 3
}
```

### POST /api-keys
Create a new personal API key.

**Request:**
```json
{
  "name": "my-key",
  "description": "Optional description",
  "expires_in_days": 7
}
```

**Parameters:**
| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| name | string | Yes | - | Key name (2-100 chars, alphanumeric/spaces/underscores/hyphens) |
| description | string | No | null | Optional description |
| expires_in_days | int | No | 7 | Days until expiration (1-30) |

**Response (201 Created):**
```json
{
  "id": "uuid",
  "name": "my-key",
  "key_prefix": "pk_live_abc123def456",
  "api_key": "pk_live_abc123def456ghi789...",
  "is_active": true,
  "expires_at": "2026-01-29T12:00:00Z",
  "created_at": "2026-01-22T12:00:00Z"
}
```

**Note:** The `api_key` field is only returned on creation. Store it securely.

### GET /api-keys/{id}
Get details of a specific key.

### POST /api-keys/{id}/rotate
Rotate key (generate new secret). Returns new key like POST /api-keys.

### DELETE /api-keys/{id}
Revoke a key. Returns 204 No Content.

## Groups

Group management for GBAC (Group-Based Access Control). Requires `user_management:contributor` access.

### GET /groups
List all groups.

**Response:**
```json
{
  "groups": [
    {
      "id": "uuid",
      "name": "Data Engineers",
      "description": "Build and maintain data pipelines",
      "role_id": "uuid",
      "role_name": "Data Engineer",
      "created_at": "2026-01-20T10:00:00Z"
    }
  ],
  "total": 10
}
```

### GET /groups/{group_id}
Get a group by ID with members and permissions.

**Response:**
```json
{
  "id": "uuid",
  "name": "Data Engineers",
  "description": "Build and maintain data pipelines",
  "role_id": "uuid",
  "role": {
    "id": "uuid",
    "name": "Data Engineer",
    "description": "Role description",
    "is_default": false,
    "permissions": [
      {"module": "catalog", "access": "contributor"},
      {"module": "ingestion", "access": "contributor"}
    ]
  },
  "permissions": [],
  "members": [
    {
      "id": "uuid",
      "email": "user@example.com",
      "display_name": "User Name",
      "is_active": true,
      "is_super_admin": false,
      "role_name": null,
      "created_at": "2026-01-15T08:00:00Z"
    }
  ],
  "is_idp_managed": false,
  "idp_source": null,
  "created_at": "2026-01-20T10:00:00Z",
  "updated_at": "2026-01-25T14:30:00Z"
}
```

### POST /groups
Create a new group.

**Request:**
```json
{
  "name": "My Team",
  "description": "Team description",
  "role_id": "uuid",
  "permissions": [
    {"module": "scheduler", "access": "contributor"}
  ],
  "user_ids": ["uuid1", "uuid2"]
}
```

**Parameters:**
| Name | Type | Required | Description |
|------|------|----------|-------------|
| name | string | Yes | Unique group name (2-100 chars) |
| description | string | No | Group description |
| role_id | UUID | No | Role to assign to group (members inherit) |
| permissions | array | No | Override permissions (extend the role) |
| user_ids | array | No | Initial member user IDs |

**Response:** Full group object (201 Created)

### PUT /groups/{group_id}
Update a group.

**Request:**
```json
{
  "name": "Updated Name",
  "description": "New description",
  "role_id": "new-role-uuid",
  "permissions": [
    {"module": "logs", "access": "reader"}
  ],
  "user_ids": ["uuid1", "uuid2", "uuid3"]
}
```

To remove a role assignment, explicitly set `role_id` to `null`:
```json
{
  "role_id": null
}
```

**Response:** Updated group object

### DELETE /groups/{group_id}
Delete a group. Users are removed from the group but not deleted.

**Response:**
```json
{
  "success": true,
  "message": "Group deleted"
}
```

### POST /groups/{group_id}/members/{user_id}
Add a user to a group.

**Response:**
```json
{
  "success": true,
  "message": "User added to group 'Data Engineers'"
}
```

### DELETE /groups/{group_id}/members/{user_id}
Remove a user from a group.

**Response:**
```json
{
  "success": true,
  "message": "User removed from group 'Data Engineers'"
}
```

## Namespaces

### GET /namespaces
List all namespaces.

**Response:**
```json
{
  "namespaces": ["baseball.imported", "sales.raw", "mlb.lahman"]
}
```

### POST /namespaces
Create a new namespace.

**Request:**
```json
{
  "namespace": "catalog.namespace"
}
```

## Tables

### GET /tables
List all tables across all namespaces.

**Response:**
```json
{
  "tables": [
    "baseball.imported.batting",
    "baseball.imported.people"
  ]
}
```

### GET /tables/{namespace}
List tables in a specific namespace.

**Response:**
```json
{
  "tables": ["batting", "people", "pitching"]
}
```

### POST /tables
Create a new table.

**Request:**
```json
{
  "namespace": "catalog.namespace",
  "name": "table_name",
  "schema": [
    {"name": "id", "type": "long", "nullable": false},
    {"name": "name", "type": "string", "nullable": true}
  ]
}
```

### GET /tables/{namespace}/{table}/schema
Get table schema.

**Response:**
```json
{
  "fields": [
    {"name": "id", "type": "long", "nullable": false},
    {"name": "name", "type": "string", "nullable": true}
  ]
}
```

### GET /tables/{namespace}/{table}/metadata
Get table metadata.

**Response:**
```json
{
  "table_uuid": "abc-123",
  "location": "s3://data/warehouse/domain/database/table",
  "current_snapshot_id": 123456789,
  "properties": {}
}
```

### GET /tables/{namespace}/{table}/snapshots
Get table snapshot history.

**Response:**
```json
{
  "snapshots": [
    {
      "snapshot_id": 123456789,
      "timestamp_ms": 1705425600000,
      "manifest_list": "s3://..."
    }
  ]
}
```

### DELETE /tables/{namespace}/{table}
Drop a table (admin only).

**Response:**
```json
{"status": "dropped"}
```

## Schema Evolution

Modify table schemas without rewriting data. All operations are metadata-only and create new schema versions.

### POST /tables/{namespace}/{table}/schema/columns
Add a new column to a table.

**Request:**
```json
{
  "name": "batting_avg",
  "data_type": "double",
  "nullable": true,
  "doc": "Calculated batting average",
  "after": "hits"
}
```

**Parameters:**
| Name | Type | Required | Description |
|------|------|----------|-------------|
| name | string | Yes | Column name (lowercase, alphanumeric + underscore) |
| data_type | string | Yes | Iceberg type: string, long, int, double, float, boolean, timestamp, date, binary |
| nullable | bool | No | Allow nulls (default: true) |
| doc | string | No | Column documentation |
| after | string | No | Position after this column |

**Response:**
```json
{
  "schema": [
    {"name": "player_id", "type": "string", "nullable": true, "field_id": 1},
    {"name": "hits", "type": "long", "nullable": true, "field_id": 2},
    {"name": "batting_avg", "type": "double", "nullable": true, "field_id": 3}
  ],
  "table": "baseball.bronze.batting"
}
```

### DELETE /tables/{namespace}/{table}/schema/columns/{column}
Drop a column from a table.

**Restrictions:**
- Cannot drop columns used in the partition spec

**Response:**
```json
{
  "schema": [...],
  "table": "baseball.bronze.batting"
}
```

### PUT /tables/{namespace}/{table}/schema/columns/{column}/rename
Rename a column.

**Request:**
```json
{
  "new_name": "player_name"
}
```

**Response:**
```json
{
  "schema": [...],
  "table": "baseball.bronze.batting"
}
```

### PATCH /tables/{namespace}/{table}/schema/columns/{column}
Update column properties (type widening, documentation, nullability).

**Request:**
```json
{
  "new_type": "long",
  "doc": "Total runs scored",
  "make_optional": true
}
```

**Type Widening Rules (per Iceberg spec):**
| From | To |
|------|-----|
| int, integer | long |
| float | double |

All other type changes are rejected.

**Response:**
```json
{
  "schema": [...],
  "table": "baseball.bronze.batting"
}
```

### PUT /tables/{namespace}/{table}/schema/columns/{column}/position
Reorder a column in the schema.

**Request:**
```json
{
  "position": "first"
}
```

Or move after another column:
```json
{
  "position": "after:player_id"
}
```

**Response:**
```json
{
  "schema": [...],
  "table": "baseball.bronze.batting"
}
```

### GET /tables/{namespace}/{table}/schema/history
Get all schema versions for a table.

**Response:**
```json
{
  "table": "baseball.bronze.batting",
  "schema_count": 3,
  "schemas": [
    {
      "schema_id": 0,
      "fields": [
        {"field_id": 1, "name": "player_id", "type": "string", "nullable": true, "doc": null}
      ],
      "field_count": 1
    },
    {
      "schema_id": 1,
      "fields": [
        {"field_id": 1, "name": "player_id", "type": "string", "nullable": true, "doc": null},
        {"field_id": 2, "name": "hits", "type": "long", "nullable": true, "doc": "Total hits"}
      ],
      "field_count": 2
    }
  ]
}
```

## Row-Level Operations

Delete or overwrite specific rows in a table. All operations create new snapshots and can be rolled back.

### DELETE /tables/{namespace}/{table}/data
Delete rows matching a filter expression.

**WARNING:** This permanently deletes matching rows. Data can be recovered by rolling back to a previous snapshot.

**Request:**
```json
{
  "filter": "year < 1900",
  "confirm": true
}
```

**Parameters:**
| Name | Type | Required | Description |
|------|------|----------|-------------|
| filter | string | Yes | Filter expression (cannot be empty) |
| confirm | bool | Yes | Must be `true` to execute |

**Safety Guards:**
- Empty filter is rejected (prevents accidental full table delete)
- `confirm: true` is required
- SQL injection patterns are blocked (UNION, DROP, DELETE, etc.)

**Response:**
```json
{
  "table": "baseball.bronze.batting",
  "operation": "delete",
  "filter": "year < 1900",
  "previous_snapshot_id": 123456789,
  "snapshot_id": 987654321,
  "success": true
}
```

### PUT /tables/{namespace}/{table}/data
Overwrite rows matching a filter with new data.

**Request:**
```json
{
  "filter": "country = 'US'",
  "data": {
    "id": [1, 2, 3],
    "country": ["US", "US", "US"],
    "value": [100, 200, 300]
  }
}
```

**Parameters:**
| Name | Type | Required | Description |
|------|------|----------|-------------|
| filter | string | Yes | Filter expression identifying rows to replace |
| data | object | Yes | Columnar data format: `{"col1": [...], "col2": [...]}` |

**Response:**
```json
{
  "table": "baseball.bronze.batting",
  "operation": "overwrite",
  "filter": "country = 'US'",
  "rows_written": 3,
  "previous_snapshot_id": 123456789,
  "snapshot_id": 987654321,
  "success": true
}
```

**Example - Delete old records:**
```bash
curl -X DELETE http://192.168.1.18:8000/tables/baseball/bronze/batting/data \
  -H "Content-Type: application/json" \
  -d '{"filter": "year < 1900", "confirm": true}'
```

**Example - Replace filtered rows:**
```bash
curl -X PUT http://192.168.1.18:8000/tables/baseball/bronze/batting/data \
  -H "Content-Type: application/json" \
  -d '{
    "filter": "player_id = '\''abc123'\''",
    "data": {"player_id": ["abc123"], "hits": [150], "runs": [75]}
  }'
```

## Neutron Catalog

Catalyst Neutron catalog endpoints provide metadata about domains, databases, and tables. These endpoints automatically resolve the correct S3 bucket credentials based on the namespace's quality tier (bronze/silver/gold).

### GET /catalog/tree
Get full catalog hierarchy as a tree structure.

**Response:**
```json
{
  "baseball": {
    "databases": {
      "mlb": {
        "tables": ["batting", "pitching", "people"],
        "quality": "silver"
      }
    }
  }
}
```

### GET /catalog/domain/{domain}
Get information about a domain.

**Response:**
```json
{
  "domain": "baseball",
  "database_count": 1,
  "table_count": 27,
  "databases": [
    {"name": "mlb", "table_count": 27}
  ]
}
```

### GET /catalog/database/{domain}/{database}
Get information about a database namespace.

**Parameters:**
| Name | Type | Default | Description |
|------|------|---------|-------------|
| include_snapshots | bool | false | If true, load full table metadata (slower). If false, return table names only (fast). |

**Response (include_snapshots=false, default):**
```json
{
  "namespace": "baseball.mlb",
  "domain": "baseball",
  "database": "mlb",
  "properties": {"domain": "baseball", "quality": "silver"},
  "table_count": 27,
  "tables": [
    {"name": "batting"},
    {"name": "pitching"}
  ]
}
```

**Response (include_snapshots=true):**
```json
{
  "namespace": "baseball.mlb",
  "domain": "baseball",
  "database": "mlb",
  "properties": {"domain": "baseball", "quality": "silver"},
  "table_count": 27,
  "tables": [
    {
      "name": "batting",
      "location": "s3://catalystsilver/warehouse/baseball.mlb/batting",
      "current_snapshot_id": 4974755005658001309,
      "last_updated_ms": 1769385335314
    }
  ]
}
```

**Performance:**
- Fast path (default): ~0.08s for 27 tables
- With snapshots: ~1.7s for 27 tables

### GET /catalog/table/{domain}/{database}/{table_name}
Get comprehensive table metadata including schema and snapshots.

**Response:**
```json
{
  "identifier": "baseball.mlb.batting",
  "domain": "baseball",
  "database": "mlb",
  "table": "batting",
  "location": "s3://catalystsilver/warehouse/baseball.mlb/batting",
  "properties": {
    "quality": "silver",
    "storage.bucket": "catalystsilver",
    "storage.resolution_method": "tier"
  },
  "schema": [
    {"field_id": 1, "name": "player_id", "type": "string", "nullable": true},
    {"field_id": 2, "name": "year_id", "type": "long", "nullable": true}
  ],
  "current_snapshot_id": 4974755005658001309,
  "last_updated_ms": 1769385335314,
  "snapshot_count": 1,
  "snapshots": [
    {
      "snapshot_id": 4974755005658001309,
      "parent_snapshot_id": null,
      "timestamp_ms": 1769385335314,
      "operation": "append",
      "summary": {"added-records": "128598", "total-records": "128598"}
    }
  ]
}
```

**Note:** Table loading automatically uses the correct S3 bucket credentials based on the namespace's quality tier. The `storage.bucket` and `storage.resolution_method` properties indicate which bucket was used.

## Ingestion

### POST /ingest/preview
Preview a file before ingestion.

**Request:** `multipart/form-data` with `file`

**Response:**
```json
{
  "schema": [
    {"name": "col1", "type": "string"},
    {"name": "col2", "type": "int64"}
  ],
  "preview": [
    {"col1": "value1", "col2": 123}
  ],
  "row_count": 1000
}
```

### POST /ingest/{namespace}/{table}/csv
Ingest CSV file.

**Request:** `multipart/form-data` with `file`

### POST /ingest/{namespace}/{table}/json
Ingest JSON file.

**Request:** `multipart/form-data` with `file`

### POST /ingest/{namespace}/{table}/parquet
Ingest Parquet file.

**Request:** `multipart/form-data` with `file`

### POST /ingest/bulk
Bulk import from directory.

**Request:**
```json
{
  "directory": "/path/to/files",
  "namespace": "catalog.namespace",
  "file_pattern": "*.csv"
}
```

### POST /ingest/bulk/preview
Preview bulk import.

**Request:**
```json
{
  "directory": "/path/to/files",
  "file_pattern": "*.csv"
}
```

### POST /ingest/bulk/merge
Merge multiple files into a single table.

**Query Parameters:**
| Name | Type | Required | Description |
|------|------|----------|-------------|
| domain | string | Yes | Target domain name |
| database | string | Yes | Target database/schema name |
| table_name | string | Yes | Target table name |
| quality | string | No | Quality tier (bronze, silver, gold). Default: bronze |
| mode | string | No | Write mode: `overwrite` (default) or `append` |

**Request:** `multipart/form-data` with `files` field containing one or more files.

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

### POST /ingest/api/preview
Preview data from an external API endpoint.

**Request:**
```json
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
| Name | Type | Required | Description |
|------|------|----------|-------------|
| url | string | Yes | The API endpoint URL |
| headers | object | No | HTTP headers for authentication |
| json_path | string | No | Dot-notation path to data array (e.g., `data`, `results.items`) |
| limit | int | No | Max rows to preview (default: 100) |

**Response:**
```json
{
  "schema": [
    {"name": "id", "type": "string"},
    {"name": "name", "type": "string"},
    {"name": "ingredients", "type": "string"}
  ],
  "data": {
    "id": ["abc-123", "def-456"],
    "name": ["Item 1", "Item 2"],
    "ingredients": ["[{...}]", "[{...}]"]
  },
  "total_rows": 150,
  "preview_rows": 100
}
```

**Notes:**
- Nested arrays/objects are serialized to JSON strings
- Field names are preserved as-is in preview

### POST /ingest/{namespace}/{table}/api
Ingest data from an external API endpoint.

**Request:**
```json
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
| Name | Type | Required | Description |
|------|------|----------|-------------|
| url | string | Yes | The API endpoint URL |
| headers | object | No | HTTP headers for authentication |
| json_path | string | No | Dot-notation path to data array |
| mode | string | No | `append` (default) or `overwrite` |
| create_table | boolean | No | If `true`, creates table from data schema if it doesn't exist |

**Response:**
```json
{
  "rows_ingested": 150,
  "table": "catalog.namespace.table_name"
}
```

**Notes:**
- Field names are converted from camelCase to snake_case (e.g., `sideEffects` → `side_effects`)
- Nested arrays/objects are serialized to JSON strings
- When `create_table: true`, the table schema is derived from the actual API response (not the preview)
- All records are normalized to have the same keys to handle sparse data

## Query

### POST /query/sql
Execute SQL query using DuckDB.

**Request:**
```json
{
  "sql": "SELECT * FROM baseball_imported_batting LIMIT 10"
}
```

**Response:**
```json
{
  "schema": [
    {"name": "player_id", "type": "object"},
    {"name": "year_id", "type": "int64"}
  ],
  "data": {
    "player_id": ["player1", "player2"],
    "year_id": [2020, 2021]
  },
  "row_count": 2
}
```

### POST /query
Query with filters.

**Request:**
```json
{
  "table": "catalog.namespace.table",
  "columns": ["col1", "col2"],
  "filters": [
    {"column": "status", "operator": "=", "value": "active"}
  ],
  "limit": 100
}
```

### GET /query/{namespace}/{table}
Query table data.

**Parameters:**
| Name | Type | Default | Description |
|------|------|---------|-------------|
| limit | int | 100 | Max rows to return |

### GET /query/{namespace}/{table}/count
Get row count.

**Response:**
```json
{"count": 12345}
```

### POST /query/ctas
Create Table As Select - Execute a SQL query and save results to an Iceberg table.

**Request:**
```json
{
  "sql": "SELECT player_id, year_id, SUM(hr) as total_hr FROM baseball.bronze.batting GROUP BY player_id, year_id",
  "target_table": "analytics.silver.player_hr_summary",
  "mode": "create",
  "description": "Player home run totals by year"
}
```

**Parameters:**
| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| sql | string | Yes | - | SQL query to execute |
| target_table | string | Yes | - | Target table (catalog.namespace.table format) |
| mode | string | No | "create" | Write mode: `create`, `replace`, or `append` |
| description | string | No | null | Table description (for create mode) |

**Modes:**
| Mode | Behavior |
|------|----------|
| `create` | Creates new table (fails if exists) |
| `replace` | Drops existing table, creates new with query results |
| `append` | Adds rows to existing table (fails if not exists) |

**Table Name Format:**
- Must be `catalog.namespace.table` (three parts)
- All parts must be lowercase
- Must start with a letter
- Can only contain letters, numbers, and underscores
- Pattern: `^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$`

**Response:**
```json
{
  "success": true,
  "table": "analytics.silver.player_hr_summary",
  "rows_written": 100,
  "schema": [
    {"name": "player_id", "type": "string"},
    {"name": "year_id", "type": "int64"},
    {"name": "total_hr", "type": "int64"}
  ],
  "error": null
}
```

**Errors:**
| Status | Condition |
|--------|-----------|
| 400 | Invalid table name format |
| 400 | Table exists (create mode) |
| 400 | Table not found (append mode) |
| 400 | Query returned no rows |
| 400 | SQL execution error |
| 500 | Internal server error |

**Example - Create New Table:**
```bash
curl -X POST http://192.168.1.18:8000/query/ctas \
  -H "Content-Type: application/json" \
  -d '{
    "sql": "SELECT player_id, CAST(SUM(hr) AS BIGINT) as total_hr FROM baseball.bronze.batting GROUP BY player_id ORDER BY total_hr DESC LIMIT 10",
    "target_table": "test.silver.top_hr_players",
    "mode": "create"
  }'
```

**Example - Replace Existing Table:**
```bash
curl -X POST http://192.168.1.18:8000/query/ctas \
  -H "Content-Type: application/json" \
  -d '{
    "sql": "SELECT * FROM baseball.bronze.batting WHERE year_id >= 2020",
    "target_table": "test.silver.recent_batting",
    "mode": "replace"
  }'
```

**Example - Append to Existing Table:**
```bash
curl -X POST http://192.168.1.18:8000/query/ctas \
  -H "Content-Type: application/json" \
  -d '{
    "sql": "SELECT * FROM baseball.bronze.batting WHERE year_id = 2024",
    "target_table": "test.silver.recent_batting",
    "mode": "append"
  }'
```

## Data Exploration

RESTful data access with filtering, sorting, and pagination.

### GET /data/{domain}/{database}/{table}
Query table data with URL-based filters.

**Parameters:**

| Name | Type | Default | Description |
|------|------|---------|-------------|
| columns | string | all | Comma-separated column names |
| filter | string[] | none | Filters in format `column:operator:value` |
| sort | string | none | Comma-separated columns (prefix `-` for descending) |
| limit | int | 1000 | Max rows (1-10000) |
| offset | int | 0 | Rows to skip |

**Filter Operators:**

| Operator | Aliases | Description |
|----------|---------|-------------|
| eq | =, == | Equal |
| ne | !=, <> | Not equal |
| gt | > | Greater than |
| gte | >= | Greater than or equal |
| lt | < | Less than |
| lte | <= | Less than or equal |
| contains | like | String contains |
| startswith | | String starts with |
| endswith | | String ends with |
| in | | Value in list (comma-separated) |
| notin | | Value not in list |
| isnull | | Value is null |
| notnull | | Value is not null |
| between | | Between two values (comma-separated) |

**Examples:**
```bash
# Basic query
GET /data/test/imported/batting?limit=10

# Select columns
GET /data/test/imported/batting?columns=playerid,yearid,teamid&limit=10

# Filter: year > 2000
GET /data/test/imported/batting?filter=yearid:gt:2000&limit=10

# Multiple filters
GET /data/test/imported/batting?filter=yearid:gte:2010&filter=yearid:lte:2015

# Sort descending
GET /data/test/imported/batting?sort=-yearid&limit=10

# Combined
GET /data/baseball/bronze/batting?columns=player,year,hits&filter=year:gt:2000&sort=-hits&limit=100
```

**Response:**
```json
{
  "table": "test.imported.batting",
  "schema": [
    {"name": "playerid", "type": "string"},
    {"name": "yearid", "type": "int64"}
  ],
  "data": {
    "playerid": ["player1", "player2"],
    "yearid": [2020, 2021]
  },
  "row_count": 2,
  "total_count": 5432,
  "limit": 1000,
  "offset": 0
}
```

### POST /data/{domain}/{database}/{table}
Query with complex filters via JSON body.

**Request:**
```json
{
  "filters": [
    {"column": "yearid", "operator": "gte", "value": 2000},
    {"column": "teamid", "operator": "in", "value": ["NYY", "BOS", "LAD"]}
  ],
  "columns": ["playerid", "yearid", "teamid", "h"],
  "sort_by": ["yearid", "h"],
  "sort_desc": [true, true],
  "limit": 100,
  "offset": 0
}
```

**Response:** Same as GET endpoint.

### GET /data/{domain}/{database}/{table}/schema
Get table schema.

**Response:**
```json
{
  "table": "test.imported.batting",
  "schema": [
    {"name": "playerid", "type": "string", "nullable": true},
    {"name": "yearid", "type": "int64", "nullable": true}
  ],
  "column_count": 22
}
```

### GET /data/{domain}/{database}/{table}/stats
Get column statistics.

**Parameters:**

| Name | Type | Default | Description |
|------|------|---------|-------------|
| columns | string | all | Comma-separated column names |

**Response:**
```json
{
  "table": "test.imported.batting",
  "row_count": 5432,
  "column_stats": {
    "yearid": {
      "type": "int64",
      "count": 5432,
      "null_count": 0,
      "min": 1871,
      "max": 2023,
      "mean": 1975.5,
      "sum": 10723456
    },
    "teamid": {
      "type": "string",
      "count": 5432,
      "null_count": 12,
      "unique_count": 149,
      "sample_values": ["NYY", "BOS", "LAD", "CHC", "ATL"]
    }
  }
}
```

## Polars Wrangling

### POST /polars/session/start
Start a new wrangling session.

**Parameters:**
| Name | Type | Description |
|------|------|-------------|
| source_table | string | Table identifier (catalog.namespace.table) |
| limit | int | Preview row limit (default: 1000) |

**Response:**
```json
{
  "session_id": "uuid",
  "schema": [...],
  "row_count": 1000,
  "data": {...}
}
```

### GET /polars/session/{id}
Get session state and preview.

### DELETE /polars/session/{id}
Delete a session.

### POST /polars/session/{id}/execute
Execute operations on session.

**Request:**
```json
{
  "operations": [...],
  "preview": true,
  "limit": 1000
}
```

### POST /polars/session/{id}/undo
Undo last operation.

### POST /polars/session/{id}/reset
Reset to original data.

### POST /polars/session/{id}/save
Save to Iceberg table.

**Request:**
```json
{
  "target_table": "catalog.namespace.table",
  "mode": "overwrite"
}
```

### POST /polars/session/{id}/code
Generate Python code.

### POST /polars/pipeline
Execute pipeline without session (stateless).

**Request:**
```json
{
  "source_table": "catalog.namespace.table",
  "operations": [...],
  "limit": 1000
}
```

## Legacy Wrangling

### POST /wrangle/filter
Filter rows.

**Request:**
```json
{
  "table": "catalog.namespace.table",
  "column": "status",
  "operator": "=",
  "value": "active"
}
```

### POST /wrangle/select
Select columns.

### POST /wrangle/sort
Sort data.

### POST /wrangle/rename
Rename columns.

### POST /wrangle/drop
Drop columns.

### POST /wrangle/deduplicate
Remove duplicates.

### POST /wrangle/pipeline
Execute transformation pipeline.

## Functions

Python functions for data processing. See [Functions Guide](./functions.md) for complete documentation.

**Prerequisite:** The `functions_enabled` feature flag must be enabled. All endpoints return 404 when disabled.

### GET /functions/health
Check Functions module health.

**Response:**
```json
{
  "status": "healthy",
  "database": "connected",
  "feature_enabled": true
}
```

### POST /functions/validate
Validate function code without saving.

**Request:**
```json
{
  "code": "def my_function():\n    return 42"
}
```

**Response:**
```json
{
  "valid": true,
  "error": null,
  "warnings": []
}
```

### POST /functions/playground/parse
Parse function code to extract function name and parameters.

**Request:**
```json
{
  "code": "def hello(name: str = \"World\"):\n    return {\"message\": f\"Hello, {name}!\"}"
}
```

**Response:**
```json
{
  "function_name": "hello",
  "parameters": [
    {
      "name": "name",
      "type": "str",
      "required": false,
      "default": "World"
    }
  ],
  "docstring": null,
  "valid": true,
  "error": null
}
```

### POST /functions/playground/execute
Execute arbitrary code without saving (playground mode).

**Request:**
```json
{
  "code": "def hello(name: str = \"World\"):\n    return {\"message\": f\"Hello, {name}!\"}",
  "parameters": {
    "name": "Claude"
  }
}
```

**Response:**
```json
{
  "success": true,
  "result_type": "value",
  "data": {
    "message": "Hello, Claude!"
  },
  "execution_time_ms": 42
}
```

**Result Types:**
| Type | Description |
|------|-------------|
| `value` | Scalar value (string, number, dict, list) |
| `dataframe` | Polars/Pandas DataFrame (columnar format) |
| `error` | Execution failed |

### GET /functions
List functions with filters.

**Parameters:**
| Name | Type | Default | Description |
|------|------|---------|-------------|
| scope | string | "my" | Scope: my, group, public, all |
| status | string | null | Filter by status: enabled, disabled, error |
| search | string | null | Search in name, description, code |
| page | int | 1 | Page number |
| limit | int | 20 | Results per page (max 100) |
| sort_by | string | "updated" | Sort: updated, created, name, executions |
| sort_order | string | "desc" | Order: asc, desc |

**Response:**
```json
{
  "functions": [
    {
      "id": "uuid",
      "name": "my_function",
      "description": "Description",
      "status": "enabled",
      "visibility": "private",
      "parameter_count": 2,
      "return_type": "dataframe",
      "owner_id": "uuid",
      "owner_name": "user@example.com",
      "version": 3,
      "execution_count": 42,
      "last_executed_at": "2026-01-24T10:00:00Z",
      "created_at": "2026-01-20T08:00:00Z",
      "updated_at": "2026-01-24T09:00:00Z"
    }
  ],
  "total": 15,
  "page": 1,
  "limit": 20,
  "has_more": false
}
```

### POST /functions
Create a new function.

**Request:**
```json
{
  "name": "get_top_players",
  "description": "Get top N players by hits",
  "code": "def get_top_players(n: int = 10):\n    return query('SELECT * FROM batting ORDER BY hits DESC LIMIT ' + str(n))",
  "parameters": [
    {
      "name": "n",
      "type": "integer",
      "required": false,
      "default": 10,
      "description": "Number of players"
    }
  ],
  "return_type": "dataframe",
  "visibility": "private"
}
```

**Response:** Full function object (201 Created)

### GET /functions/{id}
Get a function by ID.

### PUT /functions/{id}
Update a function (owner only).

**Request:**
```json
{
  "code": "def updated_function():\n    return 'new code'",
  "change_reason": "Fixed bug in calculation"
}
```

### DELETE /functions/{id}
Delete a function (owner only).

### POST /functions/{id}/invoke
Invoke a function (requires enabled status).

**Request:**
```json
{
  "parameters": {
    "n": 5
  }
}
```

**Response:**
```json
{
  "success": true,
  "result_type": "dataframe",
  "schema": [
    {"name": "player_id", "type": "String"},
    {"name": "hits", "type": "Int64"}
  ],
  "data": {
    "player_id": ["p1", "p2", "p3", "p4", "p5"],
    "hits": [250, 245, 240, 235, 230]
  },
  "row_count": 5,
  "execution_time_ms": 156
}
```

### POST /functions/{id}/test
Test a function (no execution logging, owner can test disabled functions).

Same request/response as `/invoke`.

### GET /functions/{id}/versions
Get version history for a function.

**Parameters:**
| Name | Type | Default | Description |
|------|------|---------|-------------|
| limit | int | 50 | Max versions to return (max 100) |

**Response:**
```json
[
  {
    "id": "uuid",
    "function_id": "uuid",
    "version": 3,
    "code": "def my_func():\n    return 42",
    "parameters": [...],
    "change_type": "update",
    "changed_by": "uuid",
    "changed_by_name": "user@example.com",
    "changed_at": "2026-01-24T09:00:00Z",
    "change_reason": "Fixed calculation"
  }
]
```

### POST /functions/{id}/versions/{version}/restore
Restore a function to a specific version (owner only).

**Parameters:**
| Name | Type | Description |
|------|------|-------------|
| reason | string | Optional reason for restore |

**Response:** Updated function object

### GET /functions/{id}/executions
Get execution history (owner only).

**Parameters:**
| Name | Type | Default | Description |
|------|------|---------|-------------|
| limit | int | 50 | Max executions to return |
| offset | int | 0 | Offset for pagination |

**Response:**
```json
[
  {
    "id": "uuid",
    "function_id": "uuid",
    "executed_by": "uuid",
    "executed_by_name": "user@example.com",
    "parameters": {"n": 5},
    "result_type": "dataframe",
    "result_preview": "{\"data\": ...}",
    "row_count": 5,
    "execution_time_ms": 156,
    "error_message": null,
    "executed_at": "2026-01-24T10:00:00Z"
  }
]
```

---

## Business Intelligence (Insights)

Dashboard and chart management for data visualization.

### GET /bi/dashboards
List all dashboards for the current user.

**Parameters:**
| Name | Type | Default | Description |
|------|------|---------|-------------|
| include_templates | bool | false | Include template dashboards |
| limit | int | 50 | Max results (max 100) |
| offset | int | 0 | Offset for pagination |

**Response:**
```json
{
  "dashboards": [
    {
      "id": "uuid",
      "name": "Sales Dashboard",
      "description": "Monthly sales metrics",
      "owner_id": "anon:session-id",
      "chart_count": 4,
      "is_template": false,
      "is_public": false,
      "version": 1,
      "created_at": "2026-01-24T10:00:00Z",
      "updated_at": "2026-01-24T10:00:00Z"
    }
  ],
  "total": 1
}
```

### POST /bi/dashboards
Create a new dashboard.

**Request:**
```json
{
  "name": "Sales Dashboard",
  "description": "Monthly sales metrics",
  "is_public": false
}
```

### GET /bi/dashboards/{id}
Get dashboard details including global filters.

**Response:**
```json
{
  "id": "uuid",
  "name": "Sales Dashboard",
  "description": "Monthly sales metrics",
  "owner_id": "anon:session-id",
  "layout": [],
  "settings": {
    "refresh_interval": 0,
    "theme": "system",
    "columns": 12,
    "row_height": 80,
    "compact_type": "vertical"
  },
  "global_filters": [
    {
      "id": "region_filter",
      "field": "region",
      "label": "Region",
      "filter_type": "select",
      "default_value": null,
      "options": ["North", "South", "East", "West"]
    }
  ],
  "is_template": false,
  "is_public": false,
  "version": 1,
  "created_at": "2026-01-24T10:00:00Z",
  "updated_at": "2026-01-24T10:00:00Z"
}
```

### PUT /bi/dashboards/{id}
Update dashboard (including global filters).

**Request:**
```json
{
  "name": "Updated Dashboard",
  "global_filters": [
    {
      "id": "year_filter",
      "field": "year",
      "label": "Year",
      "filter_type": "select"
    },
    {
      "id": "amount_filter",
      "field": "amount",
      "label": "Amount Range",
      "filter_type": "range"
    }
  ]
}
```

### POST /bi/dashboards/{id}/filter-options
Get distinct values for a filter dropdown.

**Request:**
```json
{
  "field": "region",
  "data_source": null,
  "limit": 100
}
```

**Parameters:**
| Name | Type | Default | Description |
|------|------|---------|-------------|
| field | string | required | Column name (alphanumeric + underscore only) |
| data_source | object | null | Optional data source to query (uses first chart's source if null) |
| limit | int | 100 | Max options to return (max 1000) |

**Response:**
```json
{
  "field": "region",
  "options": ["North", "South", "East", "West"],
  "total_count": 4
}
```

### POST /bi/dashboards/{id}/execute-all
Execute all charts in a dashboard with optional filter values.

**Request:**
```json
{
  "filter_values": {
    "region_filter": "North",
    "year_filter": 2024,
    "amount_filter": {"min": 100, "max": 1000}
  }
}
```

**Response:**
```json
{
  "dashboard_id": "uuid",
  "results": {
    "chart-uuid-1": {
      "chart_id": "chart-uuid-1",
      "schema": [{"name": "month", "type": "VARCHAR"}],
      "data": {"month": ["Jan", "Feb"], "sales": [100, 200]},
      "row_count": 2,
      "cached": false,
      "executed_at": "2026-01-24T10:00:00Z"
    }
  },
  "executed_at": "2026-01-24T10:00:00Z"
}
```

### POST /bi/charts/{id}/execute
Execute a single chart's query.

**Request:**
```json
{
  "filter_values": {
    "region_filter": "North"
  },
  "limit": 10000
}
```

**Response Headers:**
| Header | Values | Description |
|--------|--------|-------------|
| X-Cache-Status | HIT, MISS, BYPASS, ERROR | Cache status |

### POST /bi/charts/{id}/attach-gist
Attach a SQL gist to a chart as its data source.

**Request:**
```json
{
  "gist_id": "uuid-of-sql-gist",
  "version": null
}
```

**Response:**
```json
{
  "chart_id": "uuid",
  "gist_id": "uuid",
  "gist_title": "Monthly Sales",
  "gist_version": 1,
  "schema": [
    {"name": "month", "type": "VARCHAR"},
    {"name": "revenue", "type": "DOUBLE"}
  ],
  "sample_data": {"month": ["Jan"], "revenue": [1000]},
  "row_count": 12
}
```

### Filter Types

Global filters support four types:

| Type | Filter Value Format | Generated SQL |
|------|---------------------|---------------|
| `select` | `"value"` or `123` | `WHERE field = 'value'` |
| `multi-select` | `["a", "b", "c"]` | `WHERE field IN ('a', 'b', 'c')` |
| `range` | `{"min": 0, "max": 100}` | `WHERE field BETWEEN 0 AND 100` |
| `date` | `{"start": "2024-01-01", "end": "2024-12-31"}` | `WHERE field >= '2024-01-01' AND field <= '2024-12-31'` |

**Notes:**
- Date values must be in `YYYY-MM-DD` format
- Range values must be numeric (integers or floats)
- All values are properly escaped to prevent SQL injection

---

## Event Hub

Real-time event publishing and stream management. Both endpoints require the `event_hub_enabled` feature flag to be enabled. See [Event Hub Guide](./event-hub.md) for full documentation.

### GET /event-hub/health
Event Hub health status including Valkey connectivity and per-stream info.

**Response:**
```json
{
  "status": "healthy",
  "valkey_connected": true,
  "streams": {
    "events:catalog": {
      "length": 42,
      "groups": 0
    },
    "events:schema": {
      "length": 15,
      "groups": 0
    }
  }
}
```

**Status Values:**
| Field | Values | Description |
|-------|--------|-------------|
| `status` | `healthy`, `unavailable` | Overall Event Hub status |
| `valkey_connected` | boolean | Whether Valkey is reachable |

**Notes:**
- Returns 404 when `event_hub_enabled` feature flag is disabled
- When Valkey is unavailable, returns `status: "unavailable"` with empty streams

### GET /event-hub/streams
List all streams with current length and retention policy.

**Response:**
```json
{
  "streams": {
    "events:catalog": {
      "max_length": 10000,
      "max_age_days": 30,
      "current_length": 42
    },
    "events:auth": {
      "max_length": 50000,
      "max_age_days": 7,
      "current_length": 0
    }
  }
}
```

**Notes:**
- Returns 404 when `event_hub_enabled` feature flag is disabled
- `current_length` is 0 when Valkey is unavailable

