# Catalyst Documentation

Welcome to the Catalyst documentation.

## Quick Start

1. Start Infrastructure:
   ```bash
   cd /home/ansible/projects/catalyst
   docker compose up -d
   ```

2. Start the API server:
   ```bash
   cd /home/ansible/projects/catalyst
   POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2 > /tmp/api.log 2>&1 &
   ```

3. Start the UI:
   ```bash
   cd /home/ansible/projects/catalyst/ui
   npm run dev > /tmp/ui.log 2>&1 &
   ```

4. Access the application:
   - Login: http://192.168.1.18:3000/login
   - UI: http://192.168.1.18:3000
   - Admin: http://192.168.1.18:3000/admin
   - API: http://192.168.1.18:8000
   - API Docs: http://192.168.1.18:8000/docs

5. Create first user (becomes admin automatically)

## Documentation Index

### Features
- [Iceberg Tables](iceberg.md) - Partitioning, time travel, schema evolution, row-level operations
- [Ingestion](ingestion.md) - Upload and import data files
- [Wrangling](wrangling.md) - Data transformation pipeline
- [Query](query.md) - SQL query interface and visual builder
- [Views](views.md) - Saved SQL queries as reusable views
- [Functions](functions.md) - Python functions for data processing
- [Terminal](terminal-spec.md) - Browser-based terminal with Claude CLI
- [Logs](logs.md) - Application log viewer
- [Catalog Health](catalog-health.md) - Health checks, issue tracking, and auto-repair

### Reference
- [Architecture](architecture.md) - System design and technology stack
- [Databases](databases.md) - PostgreSQL database architecture and monitoring
- [Configuration](configuration.md) - Database-backed configuration, feature flags, and audit logging
- [Datalake Storage](datalake-storage.md) - Multi-bucket S3 storage management and tier-based routing
- [Authentication](authentication.md) - Supabase auth and RBAC
- [API Reference](api-reference.md) - Complete API endpoint documentation
- [Monitoring](monitoring.md) - Prometheus metrics, Grafana dashboards, and alerting

### Operations
- [Contributing](CONTRIB.md) - Development setup, available scripts, environment variables, testing
- [Operations Runbook](RUNBOOK.md) - Deployment, monitoring, common issues, rollback procedures
- [Deployment Guide](DEPLOYMENT_GUIDE.md) - Full deployment from scratch

### Strategy
- [Competitive Positioning](competitive-positioning.md) - Comparison vs Dremio, Starburst, Cloudera
- [Catalog Roadmap](CatalystCatalogNextSteps.md) - Strategic enhancement roadmap

## Feature Overview

| Feature | Description |
|---------|-------------|
| **Iceberg Tables** | Partitioning, time travel, schema evolution, row-level operations |
| **Ingestion** | Upload CSV, JSON, Parquet files to Iceberg tables |
| **Wrangling** | Filter, sort, select, rename, drop columns with Polars |
| **Query** | Visual query builder and SQL editor with DuckDB |
| **Views** | Saved SQL queries with versioning, collaboration, and tagging |
| **Functions** | Python functions with playground mode for data processing |
| **Storage** | Multi-bucket S3 management with tier-based routing and file browser |
| **Terminal** | Browser-based shell with Claude CLI for AI-assisted data operations |
| **Logs** | Real-time API, UI, and Workload log viewer |

## Key Concepts

### Table Naming
Tables follow the format: `catalog.namespace.table`

Examples:
- `baseball.imported.batting`
- `sales.raw.orders`
- `mlb.lahman.people`

### Quality Tiers
- **bronze** - Raw data
- **silver** - Cleaned data
- **gold** - Business-ready data

### SQL Table Names
In SQL queries, use either format:
```sql
-- Dotted (auto-converted)
SELECT * FROM baseball.imported.batting

-- Underscore
SELECT * FROM baseball_imported_batting
```

## Configuration

Catalyst uses a database-backed configuration system with environment variable fallback. See [Configuration](configuration.md) for complete documentation.

### Quick Reference

```bash
# S3 Storage
S3_ENDPOINT=http://192.168.1.5:9000
S3_ACCESS_KEY=your_access_key
S3_SECRET_KEY=your_secret_key
S3_BUCKET=data

# PostgreSQL Catalog
CATALOG_DB_BACKEND=postgresql
CATALOG_PG_HOST=localhost
CATALOG_PG_PORT=5432
CATALOG_PG_DATABASE=iceberg_catalog
CATALOG_PG_USER=catalyst
CATALOG_PG_PASSWORD=catalyst_secret
```

### UI Configuration
Create `ui/.env.local`:
```bash
NEXT_PUBLIC_API_URL=http://192.168.1.18:8000
```

### Configuration Management API

All configuration can be managed via the `/config/v2` API:
- View/edit configs in the UI: Configurations > App Config
- Feature flags: Configurations > Feature Flags
- Audit trail: Configurations > Audit Log

**New features MUST use the configuration system.** See [Configuration](configuration.md) for guidelines.

## Troubleshooting

### API Not Responding
```bash
# Check if running
ps aux | grep uvicorn

# Check logs
tail -f /tmp/api.log

# Restart
pkill -f uvicorn
python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 > /tmp/api.log 2>&1 &
```

### UI Not Loading
```bash
# Check if running
ps aux | grep next

# Check logs
tail -f /tmp/ui.log

# Restart
pkill -f "next dev"
cd /home/ansible/projects/catalyst/ui
npm run dev > /tmp/ui.log 2>&1 &
```

### "Failed to Fetch" Error
1. Verify API is running: `curl http://192.168.1.18:8000/health`
2. Check `ui/.env.local` has correct API URL
3. Restart UI after changing environment

### Query Returns NaN Error
NaN values in data cause JSON serialization errors. The API sanitizes these to `null` automatically.
