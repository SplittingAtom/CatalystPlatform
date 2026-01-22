# Catalyst Data Platform

A self-service data platform for managing Apache Iceberg tables on S3-compatible storage.

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                         Frontend (UI)                           │
│         Next.js 15 + React 19 + shadcn/ui + Tailwind           │
│                    http://192.168.1.18:3000                     │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                        Backend (API)                            │
│            FastAPI + PyIceberg + DuckDB + Polars               │
│                    http://192.168.1.18:8000                     │
│                      /metrics (Prometheus)                      │
└─────────────────────────────────────────────────────────────────┘
                              │
        ┌─────────────────────┼─────────────────────┐
        ▼                     ▼                     ▼
┌───────────────┐     ┌───────────────┐     ┌───────────────┐
│ PostgreSQL    │     │ MinIO S3      │     │ Supabase      │
│ Iceberg       │     │ Data Files    │     │ PostgreSQL    │
│ Catalog       │     │ (Parquet)     │     │ + GoTrue      │
│ (5432)        │     │               │     │ (5433 + 9999) │
└───────────────┘     └───────────────┘     └───────────────┘
```

**Database Architecture:**
- **Iceberg Catalog DB** (port 5432): PyIceberg metadata only. Can be user-provided or deployed by Catalyst.
- **Supabase DB** (port 5433): All application data (config, auth, BI, gists). Required for Catalyst.
- **Supabase Auth** (port 9999): JWT authentication via GoTrue.

## Data Model

Hierarchical namespace structure aligned with SQL conventions:

```
Database → Schema → Table → Fields
```

- **Database**: Top-level logical grouping (e.g., `sales`, `baseball`, `analytics`)
- **Schema**: Namespace within a database, typically with quality tier:
  - `bronze` - Raw, unprocessed data
  - `silver` - Cleaned, validated data
  - `gold` - Aggregated, business-ready data
- **Table**: Iceberg table containing data
- **Fields**: Columns with types (string, long, double, boolean, timestamp, date)

**Naming Convention**: All names must be lowercase, start with a letter, and contain only letters, numbers, and underscores.

**Table Identifier Format**: `database.schema.table` (e.g., `baseball.bronze.batting`)

## Project Structure

```
/home/ansible/projects/catalyst/
├── api/                     # FastAPI backend (see api/CLAUDE.md)
│   ├── main.py              # Application entry point
│   ├── middleware/          # Auth, metrics, permissions
│   ├── notebook/            # Jupyter kernel management
│   └── routes/              # API endpoints
├── config/
│   └── settings.py          # S3 and catalog configuration
├── core/                    # Business logic
│   ├── catalog.py           # Iceberg catalog management
│   ├── query.py             # DuckDB query execution
│   ├── polars_wrangling/    # Data transformation module
│   └── *_repository.py      # Data access layers
├── models/                  # Pydantic models
├── tests/                   # Unit and integration tests
├── ui/                      # Next.js frontend (see ui/CLAUDE.md)
│   ├── src/app/             # Pages and routes
│   ├── src/components/      # React components
│   ├── src/lib/             # API clients and utilities
│   └── src/types/           # TypeScript types
├── docker/                  # Infrastructure (see docker/CLAUDE.md)
├── docs/                    # Documentation
│   ├── api-reference.md     # REST API endpoints
│   ├── authentication.md    # Auth system details
│   ├── configuration.md     # Config management
│   └── ...
├── docker-compose.yml       # Container orchestration
├── .env                     # API environment (secrets - not in git)
└── .env.example             # Template for .env
```

## Quick Start

### 1. Start Infrastructure
```bash
cd /home/ansible/projects/catalyst
docker compose up -d
```

### 2. Start the API Server
```bash
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2 > /tmp/api.log 2>&1 &
```

**Notes**:
- `POLARS_RTCOMPAT=1` required for CPU compatibility on some systems
- `--workers 2` required for notebook functionality (kernel makes HTTP calls back to API)

### 3. Start the UI Development Server
```bash
cd ui && npm run dev > /tmp/ui.log 2>&1 &
```

### Access Points
- **UI**: http://192.168.1.18:3000
- **API**: http://192.168.1.18:8000
- **API Docs**: http://192.168.1.18:8000/docs (Swagger UI)

### AI Test Account
When testing Catalyst features that require authentication, use:
- **Email**: `claude@splittingatom.com`
- **Password**: `catalyst123`

This account is for AI/automated testing purposes only.

## Technology Stack

| Layer | Technologies |
|-------|-------------|
| **Frontend** | Next.js 15, React 19, shadcn/ui, Tailwind, CodeMirror 6, ECharts |
| **Backend** | FastAPI, PyIceberg, DuckDB, Polars, PyArrow |
| **Storage** | MinIO (S3), PostgreSQL (catalog + app data) |
| **Auth** | Supabase GoTrue, JWT, API keys |
| **Monitoring** | Prometheus, Grafana, Node Exporter |

## Key Conventions

### SQL Queries
Tables use `database.schema.table` notation:
```sql
SELECT * FROM baseball.bronze.batting LIMIT 10
```

### Authentication
- Controlled by `auth_enabled` feature flag (disabled by default)
- When enabled, use `Authorization: Bearer <jwt_token>` header
- Service accounts use `X-API-Key: sk_live_...` header
- Personal API keys use `X-API-Key: pk_live_...` header (self-service, max 30 days)
- See [docs/authentication.md](docs/authentication.md) and [docs/personal-api-keys.md](docs/personal-api-keys.md)

### Configuration
- Environment variables in `.env` (use `.env.example` as template)
- Database-backed config via `/config/v2/*` endpoints
- See [docs/configuration.md](docs/configuration.md)

### API Response Format
All data endpoints return JSON with columnar data:
```json
{
  "schema": [{"name": "player_id", "type": "string"}],
  "data": {"player_id": ["abc", "def"], "year": [2020, 2021]},
  "row_count": 2,
  "total_count": 5000
}
```

## Documentation

| Document | Description |
|----------|-------------|
| [docs/api-reference.md](docs/api-reference.md) | REST API endpoints |
| [docs/authentication.md](docs/authentication.md) | Auth system and permissions |
| [docs/personal-api-keys.md](docs/personal-api-keys.md) | Self-service API keys for automation |
| [docs/configuration.md](docs/configuration.md) | Environment and config management |
| [docs/wrangling.md](docs/wrangling.md) | Polars transformation operations |
| [docs/query.md](docs/query.md) | SQL query execution |
| [docs/ingestion.md](docs/ingestion.md) | Data ingestion (file and API) |
| [docs/notebook.md](docs/notebook.md) | Jupyter notebook integration |
| [docs/bi.md](docs/bi.md) | Insights dashboards and charts |

## Subdirectory Instructions

- **api/CLAUDE.md** - Backend implementation details
- **ui/CLAUDE.md** - Frontend patterns and components
- **docker/CLAUDE.md** - Infrastructure and services

## Logs

- **API Logs**: `/tmp/api.log` - `tail -f /tmp/api.log`
- **UI Logs**: `/tmp/ui.log` - `tail -f /tmp/ui.log`
- Or use the Logs tab in the UI
