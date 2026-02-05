# Docker Infrastructure

Containerized infrastructure for the Catalyst Data Platform.

## Structure

```
docker/
├── prometheus/
│   └── prometheus.yml       # Prometheus scrape config
├── grafana/
│   └── provisioning/        # Datasources and dashboards
├── postgres/
│   └── init/
│       └── 01-init-catalog.sql  # Iceberg catalog tables
├── supabase/
│   └── init/
│       ├── 00-create-auth-schema.sql  # GoTrue auth schema
│       └── 01-catalyst-app-schema.sql # App tables
├── terminal/
│   ├── Dockerfile           # Terminal container (Debian + Node.js + ttyd + Claude CLI)
│   ├── .bashrc              # Shell profile with Catalyst aliases
│   └── entrypoint.sh        # Loads secrets from files, starts ttyd
├── scripts/
│   └── create-admin-user.sh # Initial admin user setup
└── README.md
```

## Services

| Service | Container | Port | Purpose |
|---------|-----------|------|---------|
| PostgreSQL | catalyst-postgres | 5432 | Iceberg catalog metadata |
| Supabase DB | catalyst-supabase-db | 5433 | Application database |
| Supabase Auth | catalyst-supabase-auth | 9999 | Authentication (GoTrue) |
| Prometheus | catalyst-prometheus | 9090 | Metrics collection |
| Node Exporter | catalyst-node-exporter | 9100 | Hardware/OS metrics |
| Grafana | catalyst-grafana | 3001 | Metrics visualization |
| Terminal | catalyst-terminal | 7681 (internal) | Browser shell with Claude CLI (proxied via API) |

## Quick Start

```bash
cd /home/ansible/projects/catalyst
docker compose up -d
```

## Access Points

- **Prometheus**: http://192.168.1.18:9090
- **Grafana**: http://192.168.1.18:3001 (admin/admin)
- **Supabase Auth**: http://192.168.1.18:9999
- **PostgreSQL**: localhost:5432 (catalyst/catalyst_secret)
- **Supabase DB**: localhost:5433 (supabase/supabase_secret)

## Terminal Container

The terminal container provides a browser-based shell with Claude CLI for AI-assisted data operations.

**Architecture**: UI (xterm.js) → Python API WebSocket proxy → ttyd (container)

**Key design decisions**:
- **No host port binding by default** — only accessible via `catalyst-network` through the API proxy. For development (API on host), use `docker-compose.dev.yml` to expose `127.0.0.1:7681`
- **ttyd `--once` flag** — each WebSocket connection spawns a fresh bash process (user isolation)
- **File-based secrets** — ANTHROPIC_API_KEY mounted at `/run/secrets/anthropic_api_key` (not env var)
- **First-message auth** — JWT sent as first WebSocket frame, not in URL query params
- **Container security** — `no-new-privileges`, `cap_drop: ALL`, only CHOWN/SETUID/SETGID added
- **Resource limits** — 1G memory, 1 CPU max; 256M memory, 0.25 CPU reserved
- **super_admin access** — Terminal access restricted to super_admin role when auth is enabled

**Environment**:
```bash
CATALYST_API_URL=http://api:8000    # API accessible via catalyst-network
CATALYST_RUST_URL=http://catalyst-flight-rust:8817
ANTHROPIC_API_KEY_FILE=/path/to/key # Mount path for API key file secret
```

**Shell aliases** (defined in `.bashrc`):
- `chealth` / `cinfo` — Public API endpoints (no auth required)
- `cquery`, `ctables`, `cnamespaces` — Auth-requiring endpoints (set `CATALYST_TOKEN` first)

## Database Architecture

The platform uses **two separate PostgreSQL databases** with distinct purposes:

### 1. Iceberg Catalog Database (port 5432)

Stores Apache Iceberg catalog metadata and Views module:
- Table definitions and schemas
- Partition specifications
- Snapshot metadata and manifest lists
- PyIceberg internal tables
- Views tables: `views`, `view_schemas`, `view_versions`, `view_version_log`, `view_tags`, `view_tag_associations`, `view_group_access`, `view_stars`

**Note:** Views are stored here alongside Iceberg metadata since they are conceptually part of the data catalog. User/group FK references are stored as plain UUIDs (not enforced via foreign keys) since those tables reside in Supabase App DB.

```bash
CATALOG_PG_HOST=localhost
CATALOG_PG_PORT=5432
CATALOG_PG_DATABASE=iceberg_catalog
CATALOG_PG_USER=catalyst
CATALOG_PG_PASSWORD=catalyst_secret
CATALOG_DB_BACKEND=postgresql
```

### 2. Application Database (port 5433) - REQUIRED

Stores **ALL platform and application data** (Supabase PostgreSQL):

| Category | Tables |
|----------|--------|
| **Storage** | `storage_buckets`, `storage_bucket_history`, `namespace_bucket_overrides` |
| **Configuration** | `app_config`, `feature_flags`, `config_audit_log` |
| **Authentication** | `users`, `roles`, `groups`, `role_permissions`, `group_permissions`, `user_groups` |
| **API Access** | `service_accounts`, `personal_api_keys`, `auth_audit_log` |
| **BI/Insights** | `bi_dashboards`, `bi_charts`, `bi_templates`, `bi_dashboard_versions` |
| **Gists** | `gists`, `gist_tags`, `gist_tag_associations`, `gist_versions`, `gist_stars` |
| **Scheduler** | `scheduled_jobs`, `job_executions`, `worker_pools` |
| **Reactors** | `reactors`, `workloads` |

```bash
APP_DB_HOST=localhost
APP_DB_PORT=5433
APP_DB_DATABASE=supabase
APP_DB_USER=supabase
APP_DB_PASSWORD=supabase_secret
```

**IMPORTANT:** This database is required for Catalyst to function. It cannot be disabled or replaced.

## Startup Options

```bash
# Option A: Use Catalyst-deployed Iceberg catalog
docker compose up -d postgres supabase-db supabase-auth

# Option B: Use external Iceberg catalog (user-provided)
docker compose up -d supabase-db supabase-auth
# Then configure CATALOG_PG_* to point to your database
```

## Prometheus Metrics

Application metrics at `/metrics`:

| Metric | Type | Description |
|--------|------|-------------|
| `catalyst_http_requests_total` | Counter | HTTP requests by method, endpoint, status |
| `catalyst_http_request_duration_seconds` | Histogram | Request latency |
| `catalyst_catalog_tables_total` | Gauge | Tables in catalog |
| `catalyst_query_executions_total` | Counter | SQL query executions |
| `catalyst_ingestions_total` | Counter | Ingestion operations |

Node Exporter metrics:
- CPU: `node_cpu_seconds_total`
- Memory: `node_memory_MemAvailable_bytes`
- Disk: `node_filesystem_avail_bytes`
- Network: `node_network_receive_bytes_total`

## Creating Initial Admin User

```bash
# With arguments
./docker/scripts/create-admin-user.sh admin@example.com "SecurePassword123!"

# Interactive
./docker/scripts/create-admin-user.sh
```

Or via Admin API:
```bash
curl -X POST http://localhost:9999/admin/users \
  -H "Authorization: Bearer $SUPABASE_SERVICE_KEY" \
  -H "Content-Type: application/json" \
  -d '{"email": "user@example.com", "password": "password", "email_confirm": true}'
```

## Environment Variables

See `.env.example` in project root for full list.

Key variables for Docker:
```bash
# Container passwords
POSTGRES_PASSWORD=catalyst_secret
SUPABASE_DB_PASSWORD=supabase_secret
GRAFANA_PASSWORD=admin

# Supabase Auth
SUPABASE_URL=http://192.168.1.18:9999
SUPABASE_ANON_KEY=your-anon-key
SUPABASE_SERVICE_KEY=your-service-key
SUPABASE_JWT_SECRET=your-super-secret-jwt-token-with-at-least-32-characters
SUPABASE_DISABLE_SIGNUP=true
```
