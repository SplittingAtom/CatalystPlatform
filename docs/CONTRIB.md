# Contributing to Catalyst

**Last Updated:** 2026-02-15
**Source of Truth:** `package.json`, `.env.example`, `docker-compose.yml`, `requirements.txt`

---

## Table of Contents

1. [Development Environment Setup](#1-development-environment-setup)
2. [Available Scripts](#2-available-scripts)
3. [Environment Variables](#3-environment-variables)
4. [Architecture Overview](#4-architecture-overview)
5. [Development Workflow](#5-development-workflow)
6. [Testing Procedures](#6-testing-procedures)
7. [Code Style and Conventions](#7-code-style-and-conventions)
8. [Commit and PR Guidelines](#8-commit-and-pr-guidelines)

---

## 1. Development Environment Setup

### Prerequisites

| Dependency | Version | Purpose |
|------------|---------|---------|
| Docker Engine | 24.0+ | Container orchestration |
| Docker Compose | v2+ | Multi-service management |
| Python | 3.11+ | API backend |
| Node.js | 20+ | UI frontend |
| Git | 2.40+ | Version control |

### Step-by-Step Setup

**1. Clone the repository:**

```bash
cd /home/$USER/projects
git clone <repository-url> catalyst
cd catalyst
```

**2. Create environment file:**

```bash
cp .env.example .env
```

Edit `.env` and fill in required values. At minimum, set:
- `SUPABASE_JWT_SECRET` -- Generate with `openssl rand -base64 32` (min 32 chars)
- `S3_ENDPOINT`, `S3_ACCESS_KEY`, `S3_SECRET_KEY` -- Your S3 storage credentials
- `PLATFORM_URL` -- Your host IP (default: `192.168.1.18`)

**3. Start infrastructure (Docker services):**

```bash
docker compose up -d
```

This starts: PostgreSQL (Iceberg catalog, port 5432), Supabase DB + Auth (ports 5433, 9999), Valkey (port 6379), Prometheus (9090), Grafana (3001), AlertManager (9093), Node Exporter (9100), Rust Flight server (ports 8816, 8817), Terminal container (port 7681 internal).

**4. Install Python dependencies:**

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

**5. Start the API server:**

```bash
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2 > /tmp/api.log 2>&1 &
```

Note: `POLARS_RTCOMPAT=1` is required for CPU compatibility on some systems.

**6. Install UI dependencies and start:**

```bash
cd ui
npm install
```

Create `ui/.env.local`:

```bash
NEXT_PUBLIC_API_URL=http://192.168.1.18:8000
NEXT_PUBLIC_RUST_API_URL=http://192.168.1.18:8817
NEXT_PUBLIC_SUPABASE_URL=http://192.168.1.18:9999
NEXT_PUBLIC_SUPABASE_ANON_KEY=<your-anon-key>
```

```bash
npm run dev > /tmp/ui.log 2>&1 &
```

**7. Verify everything is running:**

```bash
curl http://localhost:8000/health          # API health
curl http://localhost:9999/health          # Supabase Auth
docker compose ps                          # All containers
```

Open http://192.168.1.18:3000 in a browser.

### Test Account

For development and automated testing:
- **Email:** `claude@splittingatom.com`
- **Password:** `CATALYST_TEST_PASSWORD` in your environment; never in the repo

### Admin Account
- **Email:** `admin@splittingatom.com`
- **Password:** held by the owner; never in the repo

---

## 2. Available Scripts

### UI Scripts (from `ui/package.json`)

| Script | Command | Description |
|--------|---------|-------------|
| `dev` | `next dev` | Start Next.js development server with hot reload on port 3000 |
| `build` | `next build` | Create optimized production build |
| `start` | `next start` | Start production server (requires `build` first) |
| `lint` | `eslint` | Run ESLint to check for code style issues |

Run from the `ui/` directory:

```bash
cd /home/ansible/projects/catalyst/ui
npm run dev       # Development
npm run build     # Production build
npm run start     # Production serve
npm run lint      # Lint check
```

### API Server Commands

| Command | Description |
|---------|-------------|
| `POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2` | Start API (development) |
| `python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2 --reload` | Start API with auto-reload |

### Docker Commands

| Command | Description |
|---------|-------------|
| `docker compose up -d` | Start all infrastructure services |
| `docker compose down` | Stop all services (preserves volumes) |
| `docker compose down -v` | Stop all and remove volumes (destroys data) |
| `docker compose ps` | Show running services |
| `docker compose logs -f <service>` | Tail logs for a service |
| `docker compose restart <service>` | Restart a specific service |
| `docker compose build catalyst-flight-rust` | Rebuild Rust Flight container |

### Database Commands

| Command | Description |
|---------|-------------|
| `docker exec -it catalyst-postgres psql -U catalyst -d iceberg_catalog` | Connect to Iceberg catalog DB |
| `docker exec -it catalyst-supabase-db psql -U supabase -d supabase` | Connect to application DB |

### Python Test Commands

| Command | Description |
|---------|-------------|
| `pytest tests/unit/` | Run unit tests |
| `pytest tests/integration/` | Run integration tests |
| `pytest tests/ --cov=api --cov=core --cov-report=term` | Run all tests with coverage |
| `pytest tests/ -k "query_history"` | Run query history tests only |
| `pytest tests/unit/test_event_hub_routes.py tests/unit/test_event_publisher*.py tests/unit/test_event_subscription*.py tests/unit/test_event_stream_access.py tests/unit/test_webhook_delivery_worker.py -v` | Run Event Hub unit tests |
| `pytest tests/unit/test_event_hub_routes.py tests/unit/test_event_publisher*.py tests/unit/test_event_subscription*.py tests/unit/test_event_stream_access.py tests/unit/test_webhook_delivery_worker.py --cov=core.event_publisher --cov=core.event_publishers --cov=core.event_subscription_repository --cov=core.event_stream_access --cov=core.webhook_delivery_worker --cov=api.routes.event_hub --cov=models.event_subscriptions --cov-report=term-missing` | Event Hub tests with coverage |

### E2E Test Commands

| Command | Description |
|---------|-------------|
| `cd ui && npx playwright test` | Run Playwright E2E tests |
| `cd ui && npx playwright test --headed` | Run E2E tests with visible browser |
| `cd ui && npx playwright show-report` | View last test report |

### Multi-Agent Coordination

When multiple developers or agents work simultaneously:

| Command | Description |
|---------|-------------|
| `./scripts/coord.sh restart api "reason"` | Announce API restart |
| `./scripts/coord.sh ready api` | Mark API as ready |
| `./scripts/coord.sh status api` | Check API status |
| `./scripts/coord.sh wait api` | Wait for API readiness |
| `./scripts/coord.sh list` | Show all service statuses |
| `./scripts/restart-api.sh "reason" [port]` | Coordinated API restart |

---

## 3. Environment Variables

All environment variables are defined in `.env.example`. Below is the complete reference, organized by category.

### Platform Configuration

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `PLATFORM_URL` | No | `192.168.1.18` | Base URL/IP for CORS, Supabase Auth, and service URLs |

### S3 Storage (Legacy/Fallback)

S3 bucket configuration is primarily stored in the database (`storage_buckets` table). These environment variables are used as fallback during initial setup.

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `S3_ENDPOINT` | Yes | `http://localhost:9000` | S3-compatible endpoint URL |
| `S3_ACCESS_KEY` | Yes | `minioadmin` | S3 access key ID |
| `S3_SECRET_KEY` | Yes | `minioadmin` | S3 secret access key |
| `S3_BUCKET` | Yes | `data` | Default S3 bucket name |
| `S3_REGION` | No | `us-east-1` | S3 region identifier |

### Iceberg Catalog Database (PostgreSQL, port 5432)

Stores only Apache Iceberg metadata (table definitions, schemas, snapshots).

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `CATALOG_NAME` | No | `catalyst` | Iceberg catalog name |
| `CATALOG_DB_BACKEND` | No | `postgresql` | Catalog backend type |
| `CATALOG_PG_HOST` | Yes | `localhost` | PostgreSQL host |
| `CATALOG_PG_PORT` | No | `5432` | PostgreSQL port |
| `CATALOG_PG_DATABASE` | No | `iceberg_catalog` | Database name |
| `CATALOG_PG_USER` | No | `catalyst` | Database user |
| `CATALOG_PG_PASSWORD` | Yes | `catalyst_secret` | Database password |

### Application Database (Supabase PostgreSQL, port 5433)

Stores all platform data: configuration, users, roles, gists, scheduler jobs.

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `APP_DB_HOST` | No | `localhost` | Application database host |
| `APP_DB_PORT` | No | `5433` | Application database port |
| `APP_DB_DATABASE` | No | `supabase` | Database name |
| `APP_DB_USER` | No | `supabase` | Database user |
| `APP_DB_PASSWORD` | Yes | `supabase_secret` | Database password |

Stores: configuration, users, roles, gists, scheduler jobs, **query history**.

### DuckDB Query Engine

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `DUCKDB_MEMORY_LIMIT` | No | `4GB` | Max memory for DuckDB queries (e.g., `4GB`, `16GB`) |
| `DUCKDB_MAX_RESULT_ROWS` | No | `1000000` | Max rows per query result; 0 = unlimited |
| `CTAS_MAX_ROWS` | No | `1000000` | Max rows one CTAS or scheduled query job may write; above it the write fails and stores nothing; 0 = unlimited |
| `DUCKDB_THREADS` | No | `0` | Thread count; 0 = auto-detect from CPU cores |
| `DUCKDB_TEMP_DIR` | No | `/mnt/duckdb-spillover` | Temp directory for spill-to-disk |
| `DUCKDB_PROGRESS_BAR` | No | `false` | Enable query progress tracking |

### Polars

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `POLARS_RTCOMPAT` | No | `1` | Set to `1` for CPU compatibility on some systems |

### Authentication

The `auth_enabled` feature flag is stored in the database. These variables configure the underlying auth service.

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `SUPABASE_URL` | If auth | `http://192.168.1.18:9999` | Supabase GoTrue endpoint URL |
| `SUPABASE_ANON_KEY` | If auth | - | Supabase anonymous key for client-side auth |
| `SUPABASE_SERVICE_KEY` | If auth | - | Supabase service role key for admin operations |
| `SUPABASE_JWT_SECRET` | If auth | - | JWT signing secret (min 32 chars). Generate: `openssl rand -base64 32` |
| `SUPABASE_DISABLE_SIGNUP` | No | `true` | Disable self-service registration |
| `FEATURE_AUTH_ENABLED` | No | `false` | Env var fallback when database is unavailable |

### Auth Session

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `AUTH_SESSION_LIFETIME` | No | `3600` | Session lifetime in seconds (default: 1 hour) |
| `AUTH_REFRESH_LIFETIME` | No | `604800` | Refresh token lifetime in seconds (default: 7 days) |
| `AUTH_API_KEY_PREFIX` | No | `sk_live_` | API key prefix for service accounts |

### Container Passwords

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `POSTGRES_PASSWORD` | Yes | `catalyst_secret` | Iceberg catalog PostgreSQL password |
| `SUPABASE_DB_PASSWORD` | Yes | `supabase_secret` | Supabase PostgreSQL password |
| `GRAFANA_PASSWORD` | No | `admin123` | Grafana admin password |

### Connection Pooling

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `DB_POOL_ENABLED` | No | `true` | Enable database connection pooling |
| `DB_POOL_MIN` | No | `2` | Minimum open connections per database |
| `DB_POOL_MAX` | No | `10` | Maximum connections per database |
| `DB_POOL_TIMEOUT` | No | `30.0` | Connection acquisition timeout (seconds) |

### Request Timeouts

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `REQUEST_TIMEOUT_ENABLED` | No | `true` | Enable request timeouts |
| `REQUEST_TIMEOUT` | No | `30.0` | Default request timeout (seconds) |
| `QUERY_TIMEOUT` | No | `120.0` | SQL query execution timeout (seconds) |
| `INGESTION_TIMEOUT` | No | `300.0` | Data ingestion timeout (seconds) |
| `FUNCTION_TIMEOUT` | No | `60.0` | Scheduler job endpoint timeout (seconds) |

### Thread Pools

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `QUERY_THREAD_POOL_SIZE` | No | `4` | Threads for query operations |
| `CATALOG_THREAD_POOL_SIZE` | No | `4` | Threads for catalog operations |

### Valkey (Redis-compatible)

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `VALKEY_HOST` | No | `localhost` | Valkey server host |
| `VALKEY_PORT` | No | `6379` | Valkey server port |
| `VALKEY_DB` | No | `0` | Valkey database number |
| `VALKEY_MAX_CONNECTIONS` | No | `20` | Connection pool size |
| `VALKEY_ENABLED` | No | `true` | Master enable switch |
| `VALKEY_RATE_LIMIT_ENABLED` | No | `true` | Enable distributed rate limiting |
| `VALKEY_CIRCUIT_BREAKER_ENABLED` | No | `true` | Enable circuit breakers |
| `VALKEY_SESSION_ENABLED` | No | `false` | Enable session storage (future) |
| `VALKEY_CACHE_ENABLED` | No | `false` | Enable query caching (future) |
| `VALKEY_SESSION_TTL` | No | `1800` | Session TTL in seconds (30 min) |
| `VALKEY_CACHE_TTL` | No | `300` | Cache TTL in seconds (5 min) |
| `VALKEY_RATE_LIMIT_WINDOW` | No | `60` | Rate limit window in seconds |

### CORS Configuration

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `CORS_ALLOWED_ORIGINS` | No | `http://192.168.1.18:3000` | Comma-separated list of allowed origins |
| `CORS_ALLOW_CREDENTIALS` | No | `true` | Allow credentials (cookies, auth headers) |

### Scheduler

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `SCHEDULER_ENABLED` | No | `true` | Enable background job execution |
| `SCHEDULER_CHECK_INTERVAL` | No | `60` | Seconds between cron checks |
| `SCHEDULER_WORKER_PROCESSES` | No | `2` | Worker processes for job execution |
| `SCHEDULER_WORKER_THREADS` | No | `10` | Threads per worker |
| `SCHEDULER_DEFAULT_TIMEOUT` | No | `3600` | Default job timeout (seconds, 1 hour) |
| `SCHEDULER_MAX_RETRIES` | No | `3` | Max retry attempts for failed jobs |

### Shield (Data Policies)

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `SHIELD_URL` | No | `http://localhost:8818` | Shield service URL (Go microservice for policy evaluation) |
| `SHIELD_TIMEOUT` | No | `5` | Shield request timeout in seconds |
| `SHIELD_ENABLED` | No | `false` | Enable Shield for the Rust Flight server (env-based toggle) |

The `data_policies` feature flag controls whether policy checks are active in the Python API. Toggle via `POST /config/v2/flags/data_policies/toggle`.

### Event Hub

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `EVENT_HUB_VALKEY_DB` | No | `1` | Valkey database number for Event Hub streams (separate from cache DB 0) |
| `EVENT_HUB_MAX_CONNECTIONS` | No | `10` | Maximum connections in the Event Hub connection pool |
| `EVENT_HUB_TRIM_INTERVAL_SECONDS` | No | `300` | Seconds between stream trim operations (5 minutes) |

The Event Hub uses Valkey Streams for real-time event publishing. Enable via feature flag: `POST /config/v2/flags/event_hub/toggle`.

### UI Environment Variables (`ui/.env.local`)

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `NEXT_PUBLIC_API_URL` | Yes | - | Python API base URL (e.g., `http://192.168.1.18:8000`) |
| `NEXT_PUBLIC_RUST_API_URL` | No | - | Rust HTTP API base URL (e.g., `http://192.168.1.18:8817`) |
| `NEXT_PUBLIC_SUPABASE_URL` | If auth | - | Supabase Auth URL (e.g., `http://192.168.1.18:9999`) |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | If auth | - | Supabase anonymous key |

---

## 4. Architecture Overview

```
                              Clients
                    (Browser, CLI, BI Tools)
                    |                     |
                    | REST/HTTP           | gRPC/Flight
                    v                     v
     +---------------------------+  +---------------------------+
     | Python Control Plane      |  | Rust Data Plane           |
     | FastAPI :8000             |  | Arrow Flight :8816        |
     |                           |  | HTTP REST :8817           |
     | - REST API                |  |                           |
     | - Auth (JWT, API keys)    |  | - DataFusion query engine |
     | - Config management       |  | - iceberg-rust client     |
     | - Iceberg REST Catalog    |<-| - Direct S3 Parquet reads |
     | - UI backend              |  | - JWT validation          |
     +---------------------------+  +---------------------------+
               |         |                    |
     +---------+---------+--------------------+
     v                   v                    v
 +----------+    +-----------+     +----------+
 | Iceberg  |    | Supabase  |     | MinIO S3 |
 | Catalog  |    | App DB    |     | Parquet  |
 | DB :5432 |    | :5433     |     | Files    |
 +----------+    | Auth:9999 |     +----------+
                 +-----------+
```

### Service Ports

| Service | Port | Description |
|---------|------|-------------|
| UI (Next.js) | 3000 | Frontend application |
| Python API | 8000 | REST API, Iceberg REST Catalog |
| Python Flight | 8815 | Arrow Flight (Python, backward compat) |
| Rust Flight | 8816 | Arrow Flight (gRPC, high-performance) |
| Rust HTTP | 8817 | HTTP REST API (browser access) |
| Iceberg Catalog DB | 5432 | PostgreSQL for Iceberg metadata |
| Supabase App DB | 5433 | PostgreSQL for all application data |
| Supabase Auth | 9999 | JWT authentication (GoTrue) |
| Valkey | 6379 | Rate limiting, circuit breakers |
| Prometheus | 9090 | Metrics collection |
| Grafana | 3001 | Metrics dashboards |
| AlertManager | 9093 | Alert routing |
| Node Exporter | 9100 | Host system metrics |
| PG Exporter (Catalog) | 9187 | Iceberg DB metrics |
| PG Exporter (App) | 9188 | Supabase DB metrics |

### Key Directories

```
catalyst/
+-- api/                    # FastAPI backend (routes, middleware)
+-- core/                   # Business logic (catalog, query, event_hub, webhooks)
+-- models/                 # Pydantic request/response models (including query_history)
+-- config/                 # Settings module
+-- ui/                     # Next.js 15 frontend
|   +-- src/app/            # Pages and API routes
|   +-- src/components/     # React components
|   +-- src/lib/            # API clients and utilities
|   +-- src/types/          # TypeScript types
|   +-- src/hooks/          # Custom React hooks
+-- rust-flight/            # Rust Arrow Flight server
+-- terminal/               # Terminal container working directory
+-- docker/                 # Docker configs (postgres, supabase, prometheus, grafana, etc.)
+-- tests/                  # Python tests (unit, integration, e2e)
+-- docs/                   # Documentation
+-- docker-compose.yml      # Container orchestration
+-- .env.example            # Environment variable template
+-- requirements.txt        # Python dependencies
```

---

## 5. Development Workflow

### Starting Development

```bash
# 1. Start infrastructure
cd /home/ansible/projects/catalyst
docker compose up -d

# 2. Start API (background)
source venv/bin/activate
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2 > /tmp/api.log 2>&1 &

# 3. Start UI (separate terminal)
cd ui && npm run dev > /tmp/ui.log 2>&1 &
```

### Checking Logs

```bash
tail -f /tmp/api.log    # API logs
tail -f /tmp/ui.log     # UI logs
```

The Logs tab in the UI also provides a consolidated log viewer.

### Stopping Development

```bash
pkill -f uvicorn               # Stop API
pkill -f "next dev"            # Stop UI
docker compose down            # Stop infrastructure (keeps data)
```

### API Development

- Routes live in `api/routes/`. Each file registers an `APIRouter`.
- New routes must be registered in `api/main.py`.
- Middleware is in `api/middleware/` (auth, metrics, permissions).
- Business logic goes in `core/`. Data access uses `*_repository.py` pattern.
- Pydantic models go in `models/`.
- Public endpoints (no auth required) must be added to `PUBLIC_ENDPOINTS` in `api/middleware/auth.py`.

### UI Development

- **Framework:** Next.js 15 (App Router) + React 19
- **Component library:** shadcn/ui + Radix primitives
- **Styling:** Tailwind CSS 4
- **Icons:** lucide-react (use `h-4 w-4` sizing convention)
- **Charts:** ECharts 6 (tree-shaken)
- **Editors:** CodeMirror 6 (SQL, Python, JSON, YAML, XML, Markdown)
- **DnD:** @dnd-kit/core + @dnd-kit/sortable
- **Themes:** Light, Dark, Tokyo Night

Components are organized by feature domain (`catalog/`, `query/`, `ingestion/`, `scheduler/`, etc.) with shared reusable components in `shared/`.

### Rust Flight Development

The Rust data plane lives in `rust-flight/`. After changes:

```bash
docker compose build catalyst-flight-rust
docker compose restart catalyst-flight-rust
```

---

## 6. Testing Procedures

### Test Structure

```
tests/
+-- unit/           # Fast, isolated unit tests
+-- integration/    # Tests with database/service dependencies
+-- e2e/            # End-to-end browser tests (Python Playwright)
+-- conftest.py     # Shared fixtures

ui/tests/
+-- e2e/            # Frontend E2E tests (Playwright for Node)
```

### Running Tests

**Python unit tests:**

```bash
cd /home/ansible/projects/catalyst
source venv/bin/activate
pytest tests/unit/ -v
```

**Python integration tests (requires running services):**

```bash
pytest tests/integration/ -v
```

**Python tests with coverage:**

```bash
pytest tests/ --cov=api --cov=core --cov-report=term --cov-report=html
```

Target: 80% minimum coverage.

**UI E2E tests:**

```bash
cd /home/ansible/projects/catalyst/ui
npx playwright test
```

**UI E2E with visible browser:**

```bash
npx playwright test --headed
```

### Writing Tests

- **Unit tests** go in `tests/unit/`. Test individual functions and utilities in isolation.
- **Integration tests** go in `tests/integration/`. Test API endpoints with real database connections.
- **E2E tests** go in `tests/e2e/` (Python) or `ui/tests/e2e/` (TypeScript/Playwright).
- Follow TDD: write the test first, verify it fails, implement, verify it passes.
- Use fixtures from `tests/conftest.py` for shared setup.

---

## 7. Code Style and Conventions

### General

- Prefer immutability: create new objects instead of mutating existing ones.
- Keep files small and focused: 200-400 lines typical, 800 lines maximum.
- Functions should be under 50 lines.
- No deep nesting beyond 4 levels.
- Always handle errors with try/catch and meaningful messages.
- No `console.log` in committed code (use proper logging).
- No hardcoded secrets or credentials.

### Python

- Type hints on all function signatures.
- Pydantic models for API request/response schemas.
- Repository pattern for data access.
- Parameterized SQL queries (never string interpolation).

### TypeScript/React

- TypeScript strict mode.
- Named exports (not default exports) for components.
- Custom hooks in `hooks/` directory.
- API client functions in `lib/`.
- Shared types in `types/`.
- Use `sonner` toast for user-facing error notifications.
- Use `useErrorHandler` hook for standardized error handling.

### Naming Conventions

- **Tables:** `catalog.namespace.table` (e.g., `baseball.mlb.batting`)
- **Namespaces:** lowercase, letters/numbers/underscores, start with letter
- **Tier suffixes:** `_raw` (Bronze), `_cleaned` (Silver), none (Gold)
- **API keys:** `sk_live_` prefix (service accounts), `pk_live_` prefix (personal)

### SQL

- Tables referenced as `catalog.namespace.table` in queries.
- API returns columnar JSON: `{ schema: [...], data: {...}, row_count: N }`.

---

## 8. Commit and PR Guidelines

### Commit Message Format

```
<type>: <description>

<optional body>
```

**Types:**

| Type | Use When |
|------|----------|
| `feat` | Adding a new feature |
| `fix` | Fixing a bug |
| `refactor` | Code restructuring without behavior change |
| `docs` | Documentation only |
| `test` | Adding or updating tests |
| `chore` | Build, config, tooling changes |
| `perf` | Performance improvements |
| `ci` | CI/CD pipeline changes |

### Pull Request Process

1. Create a feature branch from `main`.
2. Make changes following code style guidelines.
3. Run tests and ensure they pass.
4. Run linting: `cd ui && npm run lint`.
5. Write a clear PR title (under 70 characters) and description.
6. Include a test plan with specific verification steps.

### Security Checklist (Before Every Commit)

- [ ] No hardcoded secrets (API keys, passwords, tokens)
- [ ] All user inputs validated
- [ ] SQL queries use parameterized values
- [ ] Error messages do not leak sensitive data
- [ ] Authentication is never disabled (security policy)

---

## Related Documentation

| Document | Description |
|----------|-------------|
| [README.md](README.md) | Documentation index and quick reference |
| [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) | Full deployment procedures |
| [RUNBOOK.md](RUNBOOK.md) | Operations runbook for monitoring and incidents |
| [architecture.md](architecture.md) | Detailed system architecture |
| [authentication.md](authentication.md) | Auth system and GBAC permissions |
| [configuration.md](configuration.md) | Database-backed configuration system |
| [api-reference.md](api-reference.md) | Complete API endpoint reference |
