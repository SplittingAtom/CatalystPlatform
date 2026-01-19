# Catalyst Documentation

Welcome to the Catalyst documentation.

## Quick Start

1. Start Supabase (authentication):
   ```bash
   cd /home/ansible/projects/explorer/docker
   docker-compose -f docker-compose.supabase.yml up -d
   ```

2. Start the API server:
   ```bash
   cd /home/ansible/projects/explorer
   python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 > /tmp/api.log 2>&1 &
   ```

3. Start the UI:
   ```bash
   cd /home/ansible/projects/explorer/ui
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
- [Ingestion](ingestion.md) - Upload and import data files
- [Wrangling](wrangling.md) - Data transformation pipeline
- [Query](query.md) - SQL query interface and visual builder
- [Notebook](notebook.md) - JupyterLab interactive Python notebook
- [Logs](logs.md) - Application log viewer

### Reference
- [Authentication](authentication.md) - Supabase auth and RBAC
- [API Reference](api-reference.md) - Complete API endpoint documentation
- [Architecture](architecture.md) - System design and technology stack

## Feature Overview

| Feature | Description |
|---------|-------------|
| **Ingestion** | Upload CSV, JSON, Parquet files to Iceberg tables |
| **Wrangling** | Filter, sort, select, rename, drop columns with Polars |
| **Query** | Visual query builder and SQL editor with DuckDB |
| **Notebook** | JupyterLab Python notebooks |
| **Logs** | Real-time API, UI, and Workload log viewer |

## Key Concepts

### Table Naming
Tables follow the format: `domain.database.table`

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

### Environment Variables
```bash
S3_ENDPOINT=http://192.168.1.5:9000
S3_ACCESS_KEY=your_access_key
S3_SECRET_KEY=your_secret_key
S3_BUCKET=data
CATALOG_DB_PATH=/path/to/catalog.db
```

### UI Configuration
Create `ui/.env.local`:
```bash
NEXT_PUBLIC_API_URL=http://192.168.1.18:8000
```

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
cd /home/ansible/projects/explorer/ui
npm run dev > /tmp/ui.log 2>&1 &
```

### "Failed to Fetch" Error
1. Verify API is running: `curl http://192.168.1.18:8000/health`
2. Check `ui/.env.local` has correct API URL
3. Restart UI after changing environment

### Query Returns NaN Error
NaN values in data cause JSON serialization errors. The API sanitizes these to `null` automatically.
