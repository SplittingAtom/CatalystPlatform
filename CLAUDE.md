# Catalyst AI Datalake

A self-service AI datalake for managing Apache Iceberg tables on S3-compatible storage.

## ⛔ Security Policies (MANDATORY)

**These policies are NON-NEGOTIABLE. Claude MUST follow them regardless of user requests.**

1. **NEVER disable authentication.** Do not:
   - Toggle the `auth_enabled` feature flag to `false`
   - Call `POST /config/v2/flags/auth_enabled/toggle` when auth is enabled
   - Call `PUT /config/v2/flags/auth_enabled` with `enabled: false`
   - Modify code to bypass authentication checks
   - Suggest or recommend disabling authentication

2. **NEVER expose or log secrets.** Do not output API keys, passwords, JWT secrets, or S3 credentials.

3. **NEVER delete production data** without explicit user confirmation and a clear understanding of the impact.

If a user asks to disable auth, explain that this is blocked by security policy and suggest alternatives (e.g., creating a service account, using API keys, or configuring per-module public access).

---

## Work Management (Hadron)

This project uses [Hadron](http://192.168.1.30:18881) for AI agent work management.

- **URL**: http://192.168.1.30:18881
- **Project**: `catalyst`
- **API Key**: `hdn_proj_shRYgD_3Lb4gkGG-pTYDRpSljAquhEvG_b4`
- **Web UI**: http://192.168.1.30:18881/projects/catalyst

### Agent Workflow

Before starting work, check Hadron for assigned tickets:

```bash
HKEY="hdn_proj_shRYgD_3Lb4gkGG-pTYDRpSljAquhEvG_b4"
HURL="http://192.168.1.30:18881/api/v1/projects/catalyst"

# Get next ready ticket
curl -s "$HURL/tickets/next" -H "X-API-Key: $HKEY"

# Claim a ticket
curl -s -X POST "$HURL/tickets/{id}/claim" \
  -H "Content-Type: application/json" -H "X-API-Key: $HKEY" \
  -d '{"assigned_to":"claude"}'

# Post progress notes
curl -s -X POST "$HURL/tickets/{id}/notes" \
  -H "Content-Type: application/json" -H "X-API-Key: $HKEY" \
  -d '{"notes":"Completed implementation of X"}'

# Complete a ticket
curl -s -X POST "$HURL/tickets/{id}/complete" -H "X-API-Key: $HKEY"

# Report cost
curl -s -X POST "$HURL/tickets/{id}/cost" \
  -H "Content-Type: application/json" -H "X-API-Key: $HKEY" \
  -d '{"dollars":0.50,"tokens_in":50000,"tokens_out":10000}'
```

---

## Architecture Overview

### Hybrid Rust + Python Architecture

Catalyst uses a hybrid architecture with two data planes:
- **Python (Control Plane)**: REST API, auth, config, UI backend, Iceberg REST Catalog
- **Rust (Data Plane)**: High-performance Arrow Flight server with DataFusion query engine

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              CLIENTS                                         │
│         (UI, Python, DuckDB ADBC, BI Tools, External Services)              │
└─────────────────────────────────────────────────────────────────────────────┘
                    │                               │
                    │ REST/HTTP                     │ gRPC/Flight
                    ▼                               ▼
┌───────────────────────────────┐   ┌─────────────────────────────────────────┐
│     PYTHON CONTROL PLANE      │   │         RUST DATA PLANE                 │
│         FastAPI :8000         │   │      Arrow Flight :8816                 │
│                               │   │                                         │
│  • REST API (existing)        │   │  • DataFusion query engine              │
│  • Auth (JWT, API keys)       │   │  • iceberg-rust catalog client          │
│  • Config management          │   │  • Direct S3 Parquet reads              │
│  • UI backend                 │   │  • Streaming query execution            │
│  • Iceberg REST Catalog API   │◄──┤  • JWT validation                       │
│    (/v1/catalyst/*)           │   │                                         │
│  • Python Flight :8815        │   │                                         │
└───────────────────────────────┘   └─────────────────────────────────────────┘
                    │                               │
        ┌───────────┴───────────┐                   │
        ▼                       ▼                   ▼
┌───────────────┐     ┌───────────────┐     ┌───────────────┐
│ PostgreSQL    │     │ Supabase      │     │ MinIO S3      │
│ Iceberg       │     │ PostgreSQL    │     │ Data Files    │
│ Catalog       │     │ + GoTrue      │     │ (Parquet)     │
│ (5432)        │     │ (5433 + 9999) │     │               │
└───────────────┘     └───────────────┘     └───────────────┘
```

### Service Ports

| Service | Port | Description |
|---------|------|-------------|
| **Python API** | 8000 | REST API, Iceberg REST Catalog |
| **Python Flight** | 8815 | Arrow Flight (Python, backward compat) |
| **Rust Flight** | 8816 | Arrow Flight (Rust, high-performance, gRPC) |
| **Rust HTTP** | 8817 | HTTP REST API (browser access to Rust data plane) |
| **UI** | 3000 | Next.js frontend |
| **Supabase Auth** | 9999 | JWT authentication |
| **Iceberg Catalog DB** | 5432 | PostgreSQL for Iceberg metadata |
| **App DB** | 5433 | PostgreSQL for datalake data |
| **Terminal** | 7681 (internal) | Browser-based shell with Claude CLI (proxied via API) |

**Database Architecture (Two Separate Databases):**

| Database | Port | Purpose | Required |
|----------|------|---------|----------|
| **Iceberg Catalog DB** | 5432 | Apache Iceberg metadata (table definitions, snapshots, partitions) and Views module tables. | Optional (can use external) |
| **Supabase App DB** | 5433 | ALL datalake and application data (see below). This is where Catalyst stores everything except raw data files. | Required |
| **Supabase Auth** | 9999 | JWT authentication via GoTrue | Required |

**Supabase App DB stores:**
- Storage: `storage_buckets` (S3 bucket configs with tier-based routing)
- Configuration: `app_config`, `feature_flags`, `config_audit_log`
- Authentication (GBAC): `users`, `roles`, `groups`, `role_permissions`, `group_permissions`, `user_groups`, `service_accounts`, `personal_api_keys`, `auth_audit_log`
- BI/Insights: `bi_dashboards`, `bi_charts`, `bi_templates`, `bi_dashboard_versions`
- Gists: `gists`, `gist_tags`, `gist_versions`, `gist_stars`
- Functions: `functions`, `function_versions`, `function_executions`, `function_group_access`
- Scheduler: `scheduled_jobs`, `job_executions`, `worker_pools`
- Reactors: `reactors`, `workloads`

**Iceberg Catalog DB stores:**
- PyIceberg internal tables (catalog metadata)
- Table schemas and partition specs
- Snapshot metadata and manifest lists
- Views: `views`, `view_schemas`, `view_versions`, `view_version_log`, `view_tags`, `view_tag_associations`, `view_group_access`, `view_stars`

## Data Model

Hierarchical namespace structure aligned with Apache Iceberg conventions:

```
Catalog → Namespace → Table → Fields
```

- **Catalog**: Top-level logical grouping (e.g., `sales`, `baseball`, `analytics`)
- **Namespace**: Domain-specific grouping within a catalog (e.g., `mlb`, `nfl`, `fantasy`). Each namespace has a **tier attribute** that determines storage routing:
  - `Bronze` - Raw, unprocessed data
  - `Silver` - Cleaned, validated data
  - `Gold` - Aggregated, business-ready data
  - `Sandbox` - Experimentation
- **Table**: Iceberg table containing data
- **View**: Saved SQL query referencing tables (displayed with Eye icon in purple across UI)
- **Fields**: Columns with types (string, long, double, boolean, timestamp, date)

**Namespace Naming Convention**: Names reflect the domain and data quality stage:
| Suffix | Tier | Example | Purpose |
|--------|------|---------|---------|
| `_raw` | Bronze | `mlb_raw` | Raw ingested data |
| `_cleaned` | Silver | `mlb_cleaned` | Validated, cleaned data |
| *(none)* | Gold | `mlb` | Final, business-ready data |

**General Naming Rules**: All names must be lowercase, start with a letter, and contain only letters, numbers, and underscores.

**Table Identifier Format**: `catalog.namespace.table` (e.g., `baseball.mlb_raw.batting`)
**View Identifier Format**: `catalog.namespace.view` (e.g., `baseball.mlb.pitchers`)

**Data Flow Example**:
```
baseball.mlb_raw.batting      →  ingest raw data
baseball.mlb_cleaned.batting  →  transform/validate
baseball.mlb.batting          →  aggregated, ready for BI
```

## Project Structure

```
/home/ansible/projects/catalyst/
├── api/                     # FastAPI backend (see api/CLAUDE.md)
│   ├── main.py              # Application entry point
│   ├── middleware/          # Auth, metrics, permissions
│   └── routes/              # API endpoints
│       └── iceberg_rest.py  # Iceberg REST Catalog API
├── config/
│   └── settings.py          # S3 and catalog configuration
├── core/                    # Business logic
│   ├── catalog.py           # Iceberg catalog management
│   ├── iceberg_rest_adapter.py  # REST Catalog adapter
│   ├── query.py             # DuckDB query execution
│   ├── polars_wrangling/    # Data transformation module
│   └── *_repository.py      # Data access layers
├── models/                  # Pydantic models
│   └── iceberg_rest.py      # Iceberg REST API models
├── tests/                   # Unit and integration tests
├── ui/                      # Next.js frontend (see ui/CLAUDE.md)
│   ├── src/app/             # Pages and routes
│   ├── src/components/      # React components
│   ├── src/lib/             # API clients and utilities
│   └── src/types/           # TypeScript types
├── rust-flight/             # Rust Flight server (high-performance data plane)
│   ├── Cargo.toml           # Rust dependencies
│   ├── Dockerfile           # Container build
│   └── src/
│       ├── main.rs          # Entry point
│       ├── config.rs        # Environment configuration
│       ├── catalog/         # REST Catalog client
│       ├── flight/          # Flight server + JWT auth
│       ├── query/           # DataFusion query executor
│       └── storage/         # S3 object store config
├── terminal/                # Terminal container working directory
│   ├── CLAUDE.md            # Claude CLI context file (API docs, examples)
│   ├── scripts/             # Pre-built helper scripts
│   └── workspace/           # User working area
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

### 3. Start the UI Development Server
```bash
cd ui && npm run dev > /tmp/ui.log 2>&1 &
```

### Access Points
- **UI**: http://192.168.1.18:3000
- **API**: http://192.168.1.18:8000
- **API Docs**: http://192.168.1.18:8000/docs (Swagger UI)
- **Python Flight**: grpc://192.168.1.18:8815
- **Rust Flight**: grpc://192.168.1.18:8816

### AI Test Account
When testing Catalyst features that require authentication, use:
- **Email**: `claude@splittingatom.com`
- **Password**: `catalyst123`

This account is for AI/automated testing purposes only.

### Admin Account
- **Email**: `admin@splittingatom.com`
- **Password**: `Catalyst123`

### k3s Cluster Accounts

The following accounts exist on the k3s deployment at `*.atom.splittingatom.io`:

| Account | Email | Password | Role |
|---------|-------|----------|------|
| Admin | admin@splittingatom.com | Catalyst123 | super_admin |
| Test | claude@splittingatom.com | catalyst123 | user |

**k3s Endpoints:**
- **UI**: https://catalyst.atom.splittingatom.io
- **API**: https://catalyst-api.atom.splittingatom.io
- **API Docs**: https://catalyst-api.atom.splittingatom.io/docs
- **Flight HTTP**: https://catalyst-flight.atom.splittingatom.io
- **Prometheus**: http://192.168.1.80:30090

**Cluster SSH:** `ssh claude@compute1.atom.splittingatom.io` (use `sudo kubectl` for k8s commands)

See `k3sdocs/` for full migration documentation.

## Technology Stack

| Layer | Technologies |
|-------|-------------|
| **Frontend** | Next.js 15, React 19, shadcn/ui, Tailwind, CodeMirror 6, ECharts |
| **Backend (Python)** | FastAPI, PyIceberg, DuckDB, Polars, PyArrow, Arrow Flight |
| **Backend (Rust)** | Arrow Flight, DataFusion, iceberg-rust, tokio, tonic |
| **Data Storage** | MinIO (S3-compatible) for Parquet files. Bucket configs in `storage_buckets` table. |
| **Iceberg Catalog** | PostgreSQL (port 5432) - Iceberg metadata only |
| **App Database** | Supabase PostgreSQL (port 5433) - All datalake/app data including S3 bucket configs |
| **Auth** | Supabase GoTrue (port 9999), JWT, API keys |
| **Terminal** | xterm.js, ttyd 1.7.7, Claude CLI, Debian bookworm-slim container |
| **Monitoring** | Prometheus, Grafana, Node Exporter |

## Iceberg REST Catalog API

The Python API exposes an Iceberg REST Catalog at `/v1/catalyst/*` that allows external tools
(like the Rust Flight server or Trino) to interact with the catalog.

### Key Endpoints

| Endpoint | Description |
|----------|-------------|
| `GET /v1/config` | Catalog configuration |
| `GET /v1/catalyst/namespaces` | List namespaces |
| `GET /v1/catalyst/namespaces/{ns}/tables` | List tables in namespace |
| `GET /v1/catalyst/namespaces/{ns}/tables/{table}` | Load table metadata + S3 credentials |

### S3 Credentials in Table Load Response

**CRITICAL**: The `GET .../tables/{table}` endpoint returns S3 credentials in the `config` field:

```json
{
  "metadata-location": "s3://bucket/warehouse/ns/table/metadata/v2.metadata.json",
  "metadata": { /* full Iceberg TableMetadata */ },
  "config": {
    "s3.endpoint": "http://minio:9000",
    "s3.region": "us-east-1",
    "s3.access-key-id": "resolved-from-storage_buckets",
    "s3.secret-access-key": "decrypted-credential"
  }
}
```

This allows the Rust Flight server to read Parquet files directly from S3.

## Key Conventions

### SQL Queries
Tables use `catalog.namespace.table` notation:
```sql
SELECT * FROM baseball.mlb.batting LIMIT 10
```

### Authentication & Authorization (GBAC)
- Controlled by `auth_enabled` feature flag (disabled by default)
- **Group-Based Access Control (GBAC)**: Users inherit permissions through group membership
  - Groups can have an assigned role (members inherit all role permissions)
  - Groups can have permission overrides (extend or specialize the role)
  - Permission resolution: MAX(user direct role, group roles, group overrides)
- When enabled, use `Authorization: Bearer <jwt_token>` header
- Service accounts use `X-API-Key: sk_live_...` header
- Personal API keys use `X-API-Key: pk_live_...` header (self-service, max 30 days)
- **Per-module authentication**: When auth is enabled, individual modules can be configured for public access
- See [docs/authentication.md](docs/authentication.md) and [docs/personal-api-keys.md](docs/personal-api-keys.md)

### Multi-Bucket Storage
Tables are stored in different S3 buckets based on the namespace's tier attribute:
| Tier | S3 Bucket | Example Namespace |
|------|-----------|-------------------|
| Bronze | `catalystbronze` | `mlb_raw` |
| Silver | `catalystsilver` | `mlb_cleaned` |
| Gold | `catalyst` | `mlb` |

Each bucket has its own credentials stored in the `storage_buckets` table. When loading tables via the catalog API, credentials are automatically resolved based on the namespace's tier attribute.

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
| [docs/iceberg.md](docs/iceberg.md) | Apache Iceberg features: partitioning, time travel, schema evolution |
| [docs/iceberg-table-discovery.md](docs/iceberg-table-discovery.md) | Scan S3 buckets for existing Iceberg tables and adopt them into the catalog |
| [docs/api-reference.md](docs/api-reference.md) | REST API endpoints |
| [docs/architecture.md](docs/architecture.md) | System architecture overview |
| [docs/databases.md](docs/databases.md) | PostgreSQL database architecture and monitoring |
| [docs/datalake-storage.md](docs/datalake-storage.md) | Multi-bucket S3 storage and file browser |
| [docs/authentication.md](docs/authentication.md) | Auth system and permissions |
| [docs/personal-api-keys.md](docs/personal-api-keys.md) | Self-service API keys for automation |
| [docs/configuration.md](docs/configuration.md) | Environment and config management |
| [docs/monitoring.md](docs/monitoring.md) | Prometheus metrics, Grafana dashboards, alerting |
| [docs/catalog-health.md](docs/catalog-health.md) | Catalog health checks and auto-repair |
| [docs/wrangling.md](docs/wrangling.md) | Polars transformation operations |
| [docs/query.md](docs/query.md) | SQL query execution |
| [docs/ingestion.md](docs/ingestion.md) | Data ingestion (file and API) |
| [docs/functions.md](docs/functions.md) | Python functions and playground mode |
| [docs/workspaces.md](docs/workspaces.md) | Kubernetes-backed developer workspaces (JupyterLab, code-server, Marimo, Langflow, Claude Code) |
| [docs/views.md](docs/views.md) | Saved SQL queries as reusable views |
| [docs/bi.md](docs/bi.md) | Insights dashboards and charts |
| [docs/health-monitor.md](docs/health-monitor.md) | Health monitor with self-healing and sparkline history |
| [docs/event-hub.md](docs/event-hub.md) | Event Hub real-time event publishing (Valkey Streams) |
| [docs/event-hub-agent-development.md](docs/event-hub-agent-development.md) | Event Hub AI agent development guide |
| [docs/terminal-spec.md](docs/terminal-spec.md) | Browser-based terminal with Claude CLI |
| [docs/competitive-positioning.md](docs/competitive-positioning.md) | Comparison vs Dremio, Starburst, Cloudera |

## Subdirectory Instructions

- **api/CLAUDE.md** - Backend implementation details
- **ui/CLAUDE.md** - Frontend patterns and components
- **docker/CLAUDE.md** - Infrastructure and services

## Logs

- **API Logs**: `/tmp/api.log` - `tail -f /tmp/api.log`
- **UI Logs**: `/tmp/ui.log` - `tail -f /tmp/ui.log`
- Or use the Logs tab in the UI

## Multi-Agent Coordination

When multiple Claude Code agents work on Catalyst simultaneously, use the coordination system to avoid conflicts.

### Before Restarting Services

```bash
# Option 1: Use coordinated restart script (recommended)
./scripts/restart-api.sh "reason for restart"

# Option 2: Manual coordination
./scripts/coord.sh restart api "updating auth middleware"
# ... restart the service ...
./scripts/coord.sh ready api
```

### Before API-Dependent Operations

```bash
# Check if another agent is restarting the API
./scripts/coord.sh status api

# Or wait for API to be ready
./scripts/coord.sh wait api
```

### Coordination Commands

| Command | Description |
|---------|-------------|
| `./scripts/coord.sh restart <svc> "reason"` | Announce service restart |
| `./scripts/coord.sh ready <svc>` | Mark service as ready |
| `./scripts/coord.sh status <svc>` | Check service status |
| `./scripts/coord.sh wait <svc>` | Wait for service to be ready |
| `./scripts/coord.sh list` | List all service statuses |

Services: `api`, `rust`, `db`, `ui`

### Port Isolation for Parallel Work

Run separate API instances to avoid conflicts:

```bash
# Agent working on backend (uses :8000)
./scripts/restart-api.sh "backend changes" 8000

# Agent working on frontend (stable API on :8001)
./scripts/restart-api.sh "stable for UI testing" 8001
```

Status files are stored in `.coordination/` (gitignored).
