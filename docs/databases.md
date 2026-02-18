# Database Architecture

Catalyst uses **two separate PostgreSQL databases** with distinct purposes. This separation ensures clean boundaries between Apache Iceberg metadata and AI datalake application data.

## Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         Catalyst AI Datalake                                 │
│                                                                             │
│  ┌───────────────────────────────┐    ┌───────────────────────────────────┐│
│  │     Iceberg Catalog DB        │    │      Application DB (Supabase)    ││
│  │         Port 5432             │    │            Port 5433              ││
│  │                               │    │                                   ││
│  │  • Table schemas              │    │  • Users, Roles, Groups           ││
│  │  • Partition specs            │    │  • Storage bucket configs         ││
│  │  • Snapshot metadata          │    │  • Feature flags & config         ││
│  │  • Manifest lists             │    │  • BI dashboards & charts         ││
│  │  • PyIceberg internal         │    │  • Gists & functions              ││
│  │                               │    │  • Scheduler jobs & reactors      ││
│  └───────────────────────────────┘    └───────────────────────────────────┘│
│              │                                        │                     │
│              │ PyIceberg                              │ FastAPI             │
│              ▼                                        ▼                     │
│  ┌───────────────────────────────────────────────────────────────────────┐ │
│  │                         Catalyst API Server                            │ │
│  └───────────────────────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Database Summary

| Database | Port | Purpose | Docker Container | Required |
|----------|------|---------|------------------|----------|
| **Iceberg Catalog DB** | 5432 | Apache Iceberg metadata ONLY | `catalyst-postgres` | Yes (or external) |
| **Application DB** | 5433 | ALL datalake and application data | `catalyst-supabase-db` | Yes |
| **Supabase Auth** | 9999 | JWT authentication (GoTrue) | `catalyst-supabase-auth` | Yes |

---

## Iceberg Catalog Database (Port 5432)

### Purpose

This database is exclusively used by **PyIceberg** to store Apache Iceberg catalog metadata. It contains no application data and can be replaced with an external Iceberg catalog if desired.

### What It Stores

| Type | Description |
|------|-------------|
| **Table Definitions** | Schema, column names, data types |
| **Partition Specs** | How tables are partitioned |
| **Snapshot Metadata** | Point-in-time table versions |
| **Manifest Lists** | References to Parquet data files in S3 |
| **PyIceberg Internal Tables** | Internal catalog management |

### Configuration

```bash
# Environment variables in .env
CATALOG_PG_HOST=localhost
CATALOG_PG_PORT=5432
CATALOG_PG_DATABASE=iceberg_catalog
CATALOG_PG_USER=catalyst
CATALOG_PG_PASSWORD=your_password
```

### Schema Initialization

The catalog schema is created automatically by PyIceberg on first connection. The initialization script is located at:

```
docker/postgres/init/01-init-catalog.sql
```

### Typical Table Counts

A healthy Iceberg catalog database typically has **2-5 internal tables** created by PyIceberg, plus metadata for each user-created Iceberg table.

### When to Use External Catalog

You may want to use an external Iceberg catalog if:
- You have an existing Iceberg deployment (AWS Glue, Hive Metastore, etc.)
- You need to share the catalog across multiple applications
- You want managed catalog services from cloud providers

---

## Application Database (Port 5433)

### Purpose

This is the **Supabase PostgreSQL** database that stores ALL datalake and application data. It's the primary database for Catalyst's own functionality.

### What It Stores

| Category | Tables | Description |
|----------|--------|-------------|
| **Authentication** | `users`, `roles`, `groups`, `user_groups`, `role_permissions`, `group_permissions` | Group-Based Access Control (GBAC) |
| **API Access** | `service_accounts`, `personal_api_keys`, `auth_audit_log` | Service and personal API key management |
| **Storage** | `storage_buckets`, `storage_bucket_history`, `namespace_bucket_overrides` | Multi-bucket S3 configuration |
| **Configuration** | `app_config`, `feature_flags`, `config_audit_log` | Database-backed config with versioning |
| **BI/Insights** | `bi_dashboards`, `bi_charts`, `bi_templates`, `bi_dashboard_versions` | Dashboard and chart definitions |
| **Gists** | `gists`, `gist_tags`, `gist_tag_associations`, `gist_versions`, `gist_stars` | Code snippet storage |
| **Functions** | `functions`, `function_versions`, `function_executions`, `function_group_access` | Python function execution |
| **Scheduler** | `scheduled_jobs`, `job_executions`, `worker_pools` | Cron-based job scheduling |
| **Reactors** | `reactors`, `workloads` | Distributed workload processing |
| **Security** | `endpoint_auth_policies` | Per-module authentication settings |

### Configuration

```bash
# Environment variables in .env
APP_DB_HOST=localhost
APP_DB_PORT=5433
APP_DB_DATABASE=supabase
APP_DB_USER=supabase
APP_DB_PASSWORD=your_password

# Alternative variable names (legacy compatibility)
SUPABASE_DB_HOST=localhost
SUPABASE_DB_PORT=5433
SUPABASE_DB_PASSWORD=your_password
```

### Schema Initialization

Application schemas are created by initialization scripts in:

```
docker/supabase/init/
├── 01-catalyst-app-schema.sql      # Core auth, config, BI, gists, functions
├── 02-storage-schema.sql           # Multi-bucket storage configuration
├── 03-endpoint-security-schema.sql # Per-module authentication policies
├── 04-scheduler-schema.sql         # Scheduled jobs and executions
└── 05-reactors-schema.sql          # Reactor workload management
```

### Typical Table Counts

A healthy Application database typically has **40-50 tables** covering all datalake functionality.

---

## Monitoring Database Health

### Databases Tab in UI

Navigate to **Configurations > Databases** to view real-time health and metrics:

- **Overall Status**: healthy / degraded / unhealthy
- **Connection Status**: online / offline for each database
- **Metrics**: version, uptime, active connections, database size, table counts
- **Refresh**: Manual refresh button for on-demand status checks

### API Endpoint

```http
GET /databases/status
```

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
        "version": "PostgreSQL 16.1 ...",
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
      "role": "Datalake and application data",
      "host": "localhost",
      "port": 5433,
      "database": "supabase",
      "status": "online",
      "connection_time_ms": 9.43,
      "metrics": {
        "version": "PostgreSQL 15.15 ...",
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

### Metrics Collected

| Metric | SQL Query |
|--------|-----------|
| Version | `SELECT version()` |
| Uptime | `SELECT EXTRACT(EPOCH FROM (now() - pg_postmaster_start_time()))` |
| Active Connections | `SELECT count(*) FROM pg_stat_activity WHERE state = 'active'` |
| Max Connections | `SHOW max_connections` |
| Database Size | `SELECT pg_database_size(current_database())` |
| Table Count | `SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'` |

---

## Connection Troubleshooting

### Iceberg Catalog DB Issues

```bash
# Check if container is running
docker ps | grep catalyst-postgres

# Test direct connection
psql -h localhost -p 5432 -U catalyst -d iceberg_catalog -c "SELECT 1"

# Check environment variables
cat .env | grep CATALOG_PG

# View container logs
docker logs catalyst-postgres --tail 100
```

### Application DB Issues

```bash
# Check if container is running
docker ps | grep catalyst-supabase-db

# Test direct connection
psql -h localhost -p 5433 -U supabase -d supabase -c "SELECT 1"

# Check environment variables
cat .env | grep APP_DB

# View container logs
docker logs catalyst-supabase-db --tail 100
```

### Common Issues

| Issue | Symptom | Solution |
|-------|---------|----------|
| Database offline | Status shows "offline" | Check Docker container is running |
| Connection timeout | Long connection times | Check network/firewall settings |
| Authentication failed | "password authentication failed" | Verify credentials in .env |
| Too many connections | High active connection count | Check for connection leaks, increase max_connections |

---

## Backup and Restore

### Using the UI

Navigate to **Configurations > Databases** and click the **Backups** button for any database:

1. **Create Backup**: Click "Create Backup" to generate a new pg_dump backup
2. **View Backups**: See all available backups with timestamps and sizes
3. **Restore**: Click the upload icon to restore from a backup (confirmation required)
4. **Delete**: Remove old backups to free up disk space

Backups are stored in the `backups/` directory at the project root.

### API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/databases/{db_id}/backups` | GET | List available backups |
| `/databases/{db_id}/backup` | POST | Create a new backup |
| `/databases/{db_id}/restore` | POST | Restore from a backup file |
| `/databases/{db_id}/backups/{filename}` | DELETE | Delete a backup file |

**Create Backup:**
```bash
curl -X POST http://localhost:8000/databases/iceberg_catalog/backup
```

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
  "duration_seconds": 0.14
}
```

**Restore from Backup:**
```bash
curl -X POST http://localhost:8000/databases/iceberg_catalog/restore \
  -H "Content-Type: application/json" \
  -d '{"filename": "iceberg_catalog_20260125_201500.sql"}'
```

### Manual Backup Commands

If needed, you can also use pg_dump/psql directly:

**Iceberg Catalog DB:**
```bash
# Backup
pg_dump -h localhost -p 5432 -U catalyst iceberg_catalog > iceberg_catalog_backup.sql

# Restore
psql -h localhost -p 5432 -U catalyst -d iceberg_catalog < iceberg_catalog_backup.sql
```

**Application DB:**
```bash
# Backup
pg_dump -h localhost -p 5433 -U supabase supabase > app_db_backup.sql

# Restore
psql -h localhost -p 5433 -U supabase -d supabase < app_db_backup.sql
```

### Requirements

- PostgreSQL client tools (`pg_dump`, `psql`) must be installed
- Install on Debian/Ubuntu: `sudo apt-get install postgresql-client`

---

## Docker Compose Services

```yaml
# Iceberg Catalog Database
catalyst-postgres:
  image: postgres:16
  ports:
    - "5432:5432"
  environment:
    POSTGRES_DB: iceberg_catalog
    POSTGRES_USER: catalyst
    POSTGRES_PASSWORD: ${CATALOG_PG_PASSWORD}

# Application Database (Supabase)
catalyst-supabase-db:
  image: postgres:15
  ports:
    - "5433:5432"
  environment:
    POSTGRES_DB: supabase
    POSTGRES_USER: supabase
    POSTGRES_PASSWORD: ${APP_DB_PASSWORD}
```

---

## Related Documentation

- [Architecture Overview](architecture.md) - System-wide architecture
- [Configuration Management](configuration.md) - Database-backed configuration
- [Authentication](authentication.md) - User authentication and GBAC
- [API Reference](api-reference.md) - Complete API documentation
