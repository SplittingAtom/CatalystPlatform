# Architecture

## System Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                         Frontend (UI)                           │
│         Next.js 15 + React 19 + shadcn/ui + Tailwind           │
│                    http://PLATFORM_URL:3000                     │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                        Backend (API)                            │
│            FastAPI + PyIceberg + DuckDB + Polars               │
│                    http://PLATFORM_URL:8000                     │
│                      /metrics (Prometheus)                      │
└─────────────────────────────────────────────────────────────────┘
                              │
        ┌─────────────┬───────┼───────┬─────────────┬─────────────┐
        ▼             ▼       ▼       ▼             ▼             ▼
┌───────────────┐ ┌───────┐ ┌─────┐ ┌───────────────┐ ┌─────────────────┐
│ PostgreSQL    │ │Valkey │ │MinIO│ │ Supabase      │ │ Terminal        │
│ Iceberg       │ │       │ │ S3  │ │ PostgreSQL    │ │ ttyd + Claude   │
│ Catalog       │ │(6379) │ │     │ │ + GoTrue      │ │ CLI (7681 int.) │
│ (5432)        │ └───────┘ └─────┘ │ (5433 + 9999) │ └─────────────────┘
└───────────────┘                   └───────────────┘
                                                      ┌───────────────┐
                                                      │ Monitoring    │
                                                      │ Prometheus    │
                                                      │ Grafana       │
                                                      │ (9090 + 3001) │
                                                      └───────────────┘
```

## Services and Ports

| Service | Container Name | Port | Description |
|---------|---------------|------|-------------|
| **Frontend** | - | 3000 | Next.js UI development server |
| **API** | - | 8000 | FastAPI backend with Uvicorn |
| **Iceberg Catalog DB** | catalyst-postgres | 5432 | PostgreSQL for Iceberg metadata |
| **Application DB** | catalyst-supabase-db | 5433 | Supabase PostgreSQL for app data |
| **Auth Service** | catalyst-supabase-auth | 9999 | GoTrue authentication service |
| **Valkey** | catalyst-valkey | 6379 | Distributed state (rate limiting, circuit breakers) |
| **Prometheus** | catalyst-prometheus | 9090 | Metrics collection |
| **Grafana** | catalyst-grafana | 3001 | Metrics visualization |
| **Node Exporter** | catalyst-node-exporter | 9100 | Host metrics exporter |
| **Terminal** | catalyst-terminal | 7681 (internal) | Browser-based shell with Claude CLI |
| **Shield** | catalyst-shield | 8818 | Data policy engine (Go microservice) |
| **Rust Flight** | catalyst-flight-rust | 8816 (gRPC), 8817 (HTTP) | High-performance Arrow Flight + DataFusion |
| **MinIO** | - | 9000/9001 | S3-compatible storage (optional, external S3 supported) |

## Database Architecture

The platform uses **two separate PostgreSQL databases** with distinct purposes. For comprehensive database documentation, see [Database Architecture](databases.md).

### Iceberg Catalog Database (Port 5432)

Stores **ONLY** Apache Iceberg catalog metadata:
- Table definitions and schemas
- Partition specifications
- Snapshot metadata and manifest lists
- PyIceberg internal tables

**This database contains NO application data.** It can be user-provided or deployed by Catalyst.

```bash
CATALOG_PG_HOST=localhost
CATALOG_PG_PORT=5432
CATALOG_PG_DATABASE=iceberg_catalog
CATALOG_PG_USER=catalyst
CATALOG_PG_PASSWORD=catalyst_secret
CATALOG_DB_BACKEND=postgresql
```

### Application Database (Port 5433) - Supabase

Stores **ALL platform and application data**:

| Category | Tables |
|----------|--------|
| **Storage** | `storage_buckets`, `storage_bucket_history`, `namespace_bucket_overrides` |
| **Configuration** | `app_config`, `feature_flags`, `config_audit_log` |
| **Authentication** | `users`, `roles`, `groups`, `role_permissions`, `group_permissions`, `user_groups` |
| **API Access** | `service_accounts`, `personal_api_keys`, `auth_audit_log` |
| **BI/Insights** | `bi_dashboards`, `bi_charts`, `bi_templates`, `bi_dashboard_versions` |
| **Gists** | `gists`, `gist_tags`, `gist_tag_associations`, `gist_versions`, `gist_stars` |
| **Scheduler** | `scheduled_jobs`, `job_executions`, `worker_pools` |
| **Data Policies** | `data_policies`, `policy_principals`, `policy_audit_log` |
| **Reactors** | `reactors`, `workloads` |

```bash
APP_DB_HOST=localhost
APP_DB_PORT=5433
APP_DB_DATABASE=supabase
APP_DB_USER=supabase
APP_DB_PASSWORD=supabase_secret
```

**This database is REQUIRED for Catalyst to function.**

## Technology Stack

### Frontend
| Technology | Version | Purpose |
|------------|---------|---------|
| Next.js | 15 | React framework |
| React | 19 | UI library |
| shadcn/ui | - | Component library |
| Tailwind CSS | 3 | Styling |
| Radix UI | - | Headless components |
| Lucide React | - | Icons |
| next-themes | - | Theme management |
| @dnd-kit | - | Drag and drop |
| ECharts | - | Charts and visualizations |
| CodeMirror | 6 | SQL editor |

### Backend
| Technology | Version | Purpose |
|------------|---------|---------|
| FastAPI | - | Web framework |
| PyIceberg | - | Iceberg Python library |
| DuckDB | - | SQL query engine |
| Polars | - | High-performance DataFrames |
| PyArrow | - | Arrow data format |
| Uvicorn | - | ASGI server |
| psycopg2 | - | PostgreSQL driver |

### Storage
| Technology | Purpose |
|------------|---------|
| MinIO | S3-compatible object storage for Parquet files |
| PostgreSQL (5432) | Iceberg catalog metadata only |
| Supabase PostgreSQL (5433) | All platform/application data |

### Authentication
| Technology | Purpose |
|------------|---------|
| Supabase GoTrue (9999) | JWT authentication service |
| Personal API Keys | Self-service keys (max 30 days) |
| Service Accounts | Long-lived API keys for automation |

### Distributed State
| Technology | Purpose |
|------------|---------|
| Valkey (6379) | Redis-compatible distributed state management |
| Rate Limiting | Sliding window rate limits shared across workers |
| Circuit Breakers | Distributed circuit breaker state |

### Terminal
| Technology | Purpose |
|------------|---------|
| ttyd (1.7.7) | WebSocket-based terminal server in Docker container |
| xterm.js | Browser terminal emulator (UI) |
| Claude CLI | AI-assisted shell for data operations |
| Debian bookworm-slim | Container base image with bash, curl, jq, python3, git, ripgrep |

### Rust Data Plane
| Technology | Version | Purpose |
|------------|---------|---------|
| Arrow Flight | - | gRPC-based data transport protocol |
| DataFusion | - | SQL query engine for Parquet files |
| iceberg-rust | - | REST Catalog client |
| tokio | - | Async runtime |
| tonic | - | gRPC framework |
| object_store | - | S3 Parquet file access |

### Shield (Data Policy Engine)
| Technology | Version | Purpose |
|------------|---------|---------|
| Go | 1.24 | Shield microservice language |
| chi | v5 | HTTP router |
| pgx | v5 | PostgreSQL driver |
| golang-jwt | v5 | JWT validation |

### Monitoring
| Technology | Purpose |
|------------|---------|
| Prometheus | Metrics collection |
| Grafana | Metrics visualization |
| Node Exporter | Hardware/OS metrics |

## Shield Microservice

Shield is a standalone Go microservice that enforces data access policies, column masking, and row-level filtering. It runs on port 8818 and is called by the Rust Flight server during query execution.

```
┌─────────────────────────────────────────────────────────────────┐
│                    Rust Flight Server (:8816)                     │
│                                                                   │
│  SQL Query → Extract Tables → POST /evaluate → Apply Policies    │
└──────────────────────────────┬────────────────────────────────────┘
                               │ HTTP (port 8818)
                               ▼
┌─────────────────────────────────────────────────────────────────┐
│                     Shield (:8818)                                │
│                                                                   │
│  ┌──────────────┐  ┌──────────────┐  ┌───────────────────────┐  │
│  │   Policy     │  │   Masking    │  │   Row Filter          │  │
│  │   Evaluator  │  │   Engine     │  │   Engine              │  │
│  │              │  │              │  │                       │  │
│  │  - access    │  │  - redact    │  │  - WHERE injection   │  │
│  │  - deny      │  │  - hash     │  │  - variable subst.   │  │
│  │  - priority  │  │  - nullify  │  │  - ${user.id}        │  │
│  │              │  │  - partial  │  │  - ${user.groups}    │  │
│  └──────────────┘  └──────────────┘  └───────────────────────┘  │
│                                                                   │
│  ┌──────────────┐  ┌──────────────┐  ┌───────────────────────┐  │
│  │  LRU Cache   │  │  Audit Log   │  │   JWT Middleware      │  │
│  │  (3 caches)  │  │  (buffered)  │  │   (HMAC)              │  │
│  └──────────────┘  └──────────────┘  └───────────────────────┘  │
└──────────────────────────────┬────────────────────────────────────┘
                               │ psycopg/pgx
                               ▼
┌─────────────────────────────────────────────────────────────────┐
│              Supabase PostgreSQL (:5433)                          │
│     data_policies, policy_principals, policy_audit_log           │
└─────────────────────────────────────────────────────────────────┘
```

### Policy Types

| Type | Purpose | Effect |
|------|---------|--------|
| **Access** | Allow or deny table access | `allow` / `deny` (deny-overrides) |
| **Masking** | Obscure column values post-query | `redact`, `hash`, `nullify`, `partial` |
| **Row Filter** | Restrict visible rows per user | WHERE clause injection with variable substitution |

### Masking Functions

| Function | Output | Description |
|----------|--------|-------------|
| `redact` | `"***"` | Replaces all non-null values |
| `hash` | `"a1b2c3..."` | SHA-256 with configurable length (1-64) and salt |
| `nullify` | `NULL` | Replaces all values, preserves original data type |
| `partial` | `"****5678"` | Shows last N characters, masks rest |

### Fail-Open Architecture

Shield itself returns errors to callers on failure. The **Rust Flight ShieldClient** implements fail-open: if Shield is unreachable or returns an error, queries proceed with no masking or row filters applied. This prevents Shield outages from blocking all queries.

### Caching

Three independent in-memory LRU caches with configurable TTL (default: 300 seconds):
- **Access cache** - evaluation results per user+groups+table
- **Masking cache** - masking directives per user+groups+table
- **Row filter cache** - row filter directives per user+groups+table

Each cache holds up to 10,000 entries. All three are invalidated on any policy create/update/delete.

### Audit Logging

Policy evaluations are logged asynchronously to the `policy_audit_log` table in the Supabase database. Entries are batched (default: 50) and flushed every 5 seconds.

## Rust Flight Data Plane

The Rust-based Arrow Flight server provides high-performance query execution using DataFusion. It communicates with the Python API's Iceberg REST Catalog to discover tables and obtain S3 credentials.

### Query Flow with Shield Integration

```
1. Parse SQL → extract catalog.namespace.table references
2. If Shield enabled + user JWT present:
   a. Extract user_id, user_groups, is_super_admin from JWT
   b. POST to Shield /evaluate with table list
   c. Denied tables → return error
   d. Collect masking + row filter directives
3. Apply row filters PRE-query (inject WHERE subqueries)
4. Transform SQL (dot notation → underscores for DataFusion)
5. Register tables via REST Catalog → S3 credentials → Parquet
6. Execute query via DataFusion
7. Apply column masking POST-query to result batches
8. Stream results back to client
```

### Shield Client Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `SHIELD_URL` | `http://localhost:8818` | Shield service URL |
| `SHIELD_ENABLED` | `false` | Enable policy evaluation |

## Valkey (Distributed State)

Valkey is a Redis-compatible in-memory data store (Linux Foundation fork) used for distributed state management across API workers.

### Feature Areas

| Feature | Valkey DB | Toggle | Description |
|---------|-----------|--------|-------------|
| Rate Limiting | 0 | `VALKEY_RATE_LIMIT_ENABLED` | Sliding window rate limits shared across workers |
| Circuit Breakers | 0 | `VALKEY_CIRCUIT_BREAKER_ENABLED` | Distributed circuit breaker state |
| Event Hub | 1 | `event_hub_enabled` (feature flag) | Valkey Streams for real-time event publishing |
| Sessions | 0 | `VALKEY_SESSION_ENABLED` | Distributed sessions (future) |
| Cache | 0 | `VALKEY_CACHE_ENABLED` | Query result caching (future) |

### Event Hub Streams

The Event Hub uses Valkey Streams (DB 1) for real-time event publishing. There are 10 platform event streams:

| Stream | Events |
|--------|--------|
| `events:catalog` | Namespace/table create, drop, update |
| `events:schema` | Column add, drop, rename, type changes |
| `events:ingestion` | File/API ingestion start, complete, error |
| `events:query` | Query execute, CTAS operations |
| `events:auth` | Login, logout, permission changes |
| `events:config` | Config/flag create, update, delete, toggle |
| `events:storage` | Bucket create, update, delete |
| `events:wrangling` | Session start, operation execute, save |
| `events:scheduler` | Job create, execute, complete, error |
| `events:system` | Health changes, service start/stop |

See [Event Hub Guide](event-hub.md) for consumer development patterns.

### Circuit Breaker State Machine

```
CLOSED ──[failures >= threshold within window]──► OPEN
                                                    │
OPEN ────[elapsed >= recovery_timeout]───────► HALF_OPEN
                                                    │
HALF_OPEN ──[successes >= threshold]─────────► CLOSED
HALF_OPEN ──[any failure]────────────────────► OPEN
```

Default configuration: 5 failures within 60s opens the circuit, 30s recovery timeout, 3 consecutive successes to close. All state is coordinated via Valkey hash keys (`circuit:<name>`).

### Graceful Degradation

When Valkey is unavailable, all features fall back to in-memory implementations:
- Rate limits become per-worker (not shared across uvicorn workers)
- Circuit breakers use local process state
- Event Hub events are silently dropped
- Health endpoint reports Valkey as degraded (not unhealthy)

## Terminal Service

The Terminal provides a browser-based shell with Claude CLI integration, accessible from the UI.

### Architecture

```
┌──────────────┐     ┌────────────────────┐     ┌────────────────────┐
│   Browser    │     │   Python API       │     │  Terminal          │
│   xterm.js   │────►│   WebSocket Proxy  │────►│  ttyd (7681)      │
│              │     │   (:8000)          │     │  + Claude CLI      │
└──────────────┘     └────────────────────┘     └────────────────────┘
```

- **ttyd 1.7.7**: WebSocket-based terminal server with `--once` flag (each connection gets a fresh bash process)
- **Claude CLI**: `@anthropic-ai/claude-code` installed globally for AI-assisted data operations
- **Auth**: JWT validated by API proxy (not by ttyd). Terminal access requires `super_admin` role when auth is enabled.
- **Secrets**: `ANTHROPIC_API_KEY` mounted as Docker secret file (not environment variable) to prevent exposure via `env` command

### Container Security

| Setting | Value |
|---------|-------|
| `security_opt` | `no-new-privileges:true` |
| `cap_drop` | ALL |
| `cap_add` | CHOWN, SETUID, SETGID |
| Memory limit | 1GB (256MB reserved) |
| CPU limit | 1.0 (0.25 reserved) |
| User | Non-root `catalyst` (uid 1000) |

## S3 Storage Configuration

S3 bucket configuration is stored in the **database** (`storage_buckets` table), not environment variables.

### Multi-Bucket Architecture

```sql
-- storage_buckets table supports:
- Multiple S3 endpoints (multi-region, multi-account)
- Per-bucket credentials
- Tier-based routing (bronze → bucket A, gold → bucket B)
- Namespace overrides
- Priority-based selection
```

### Configuration via Database

```bash
# Configure via UI: Storage settings
# Configure via API: /storage/buckets

# Environment variables are FALLBACK only for initial setup
S3_ENDPOINT=http://localhost:9000
S3_ACCESS_KEY=minioadmin
S3_SECRET_KEY=minioadmin
```

## Platform URL Configuration

The `PLATFORM_URL` environment variable sets the base URL for the platform:

```bash
PLATFORM_URL=192.168.1.18
```

This is used for:
- CORS allowed origins
- Supabase Auth URL defaults
- Reactor callback URLs
- Prometheus scrape targets

## Data Model

### Namespace Hierarchy
```
Database (e.g., baseball, sales, analytics)
└── Schema (e.g., bronze, silver, gold)
    └── Table (e.g., batting, people, pitching)
        └── Fields (columns with types)
```

### Quality Tiers
- **bronze** - Raw, unprocessed data
- **silver** - Cleaned, validated data
- **gold** - Aggregated, business-ready data

### Naming Convention
- Lowercase only
- Start with a letter
- Letters, numbers, underscores allowed
- Format: `catalog.namespace.table`

## Data Flow

### Ingestion Flow
```
File Upload → Parse → Validate Schema → Convert to Arrow → Write to Iceberg → Update Catalog
```

### Query Flow
```
SQL Query → Parse Table Names → Load Iceberg Tables → Register in DuckDB → Execute → Sanitize NaN → Return JSON
```

### Wrangling Flow
```
Start Session → Load Table → Apply Operations → Preview → Undo/Redo → Save to Table
```

## Key Design Decisions

### SQL Execution with DuckDB
DuckDB is used for SQL queries because:
- Fast in-memory analytics
- Native Arrow support
- No server required
- SQL standard compliant

### Three-Level Table Names
Tables use `catalog.namespace.table` notation matching Apache Iceberg standards. DuckDB is configured with matching catalog/namespace hierarchy.

### NaN Handling
Float NaN and Infinity values are sanitized to `null` before JSON serialization to prevent client-side errors.

### Polars for Wrangling
Polars was chosen for data wrangling because:
- High performance (Rust-based)
- Expressive API
- Native Arrow support
- Lazy evaluation support

## Security

### Current Implementation
- Supabase GoTrue authentication with JWT
- **Group-Based Access Control (GBAC)**: Users inherit permissions through group membership
  - Groups can have an assigned role (members inherit all role permissions)
  - Groups can have override permissions (extend or specialize the role)
  - Permission resolution: MAX(user role, group roles, group overrides)
- Module-level permissions (none/reader/contributor)
- Personal API keys with 30-day max expiration
- Service accounts for automation
- CORS configured per PLATFORM_URL
- IdP integration ready (idp_id, idp_source fields for future SCIM sync)

### JWT Configuration
```bash
# REQUIRED when auth enabled (min 32 characters)
SUPABASE_JWT_SECRET=your-secret-here
```

### Production Recommendations
- Use strong JWT secrets (generate with `openssl rand -base64 32`)
- Enable auth_enabled feature flag
- Configure specific CORS origins
- Use HTTPS in production
- Rotate API keys regularly

## Directory Structure

```
/home/ansible/projects/catalyst/
├── api/                     # FastAPI backend
│   ├── main.py              # Application entry point
│   ├── middleware/          # Auth, metrics, permissions
│   └── routes/              # API endpoints
├── config/
│   └── settings.py          # Configuration management
├── core/                    # Business logic
│   ├── catalog.py           # Iceberg catalog
│   ├── query.py             # DuckDB query execution
│   ├── polars_wrangling/    # Data transformation
│   ├── *_repository.py      # Data access layers
│   └── dispatcher.py        # Reactor workload dispatch
├── models/                  # Pydantic models
├── tests/                   # Unit and integration tests
├── ui/                      # Next.js frontend
│   ├── src/app/             # Pages and routes
│   ├── src/components/      # React components
│   ├── src/lib/             # API clients
│   └── src/types/           # TypeScript types
├── shield/                  # Go microservice for data policies (port 8818)
│   ├── main.go              # Entry point, HTTP server
│   ├── config/              # Environment configuration
│   ├── api/                 # Route handlers and JWT middleware
│   ├── engine/              # Policy evaluator, masking, row filters, caches
│   ├── models/              # Data models
│   └── store/               # PostgreSQL persistence and audit log
├── rust-flight/             # Rust Flight server (port 8816/8817)
│   ├── src/main.rs          # Entry point
│   ├── src/config.rs        # Environment configuration
│   ├── src/catalog/         # REST Catalog client
│   ├── src/flight/          # Flight server + JWT auth
│   ├── src/policy/          # Shield client and models
│   ├── src/query/           # DataFusion query executor
│   └── src/storage/         # S3 object store config
├── terminal/                # Terminal working directory (mounted in container)
│   ├── CLAUDE.md            # Claude CLI context (API docs, examples)
│   ├── scripts/             # Pre-built helper scripts
│   └── workspace/           # User working area
├── docker/                  # Infrastructure
│   ├── postgres/init/       # Iceberg catalog schema
│   ├── supabase/init/       # Application schemas
│   ├── terminal/            # Terminal container (Dockerfile, .bashrc, entrypoint)
│   ├── prometheus/          # Metrics config
│   └── grafana/             # Dashboard config
├── docs/                    # Documentation
├── docker-compose.yml       # Container orchestration
├── .env                     # Secrets (not in git)
└── .env.example             # Configuration template
```

## Scalability Notes

### Current Architecture (Phase 1 & 2 Improvements)

**Connection Management:**
- Thread-safe PostgreSQL connection pooling (`core/db_pool.py`)
- Configurable pool sizes: `DB_POOL_MIN` (default: 2), `DB_POOL_MAX` (default: 10)
- Connection health checks and automatic recovery
- Separate pools for App DB and Catalog DB

**Request Handling:**
- Per-endpoint configurable request timeouts (`api/middleware/timeout.py`)
- Default timeout: 30 seconds, Query timeout: 120 seconds
- Async execution with thread pools for CPU-bound operations

**Distributed State (Valkey):**
- Rate limiting shared across all API workers
- Circuit breakers with distributed state
- Graceful degradation to in-memory when Valkey unavailable
- Feature toggles: `VALKEY_RATE_LIMIT_ENABLED`, `VALKEY_CIRCUIT_BREAKER_ENABLED`

**Rate Limiting:**
- Sliding window algorithm (300 requests/minute, 3000 requests/hour per IP/user)
- Atomic operations via Lua scripts in Valkey
- Headers: `X-RateLimit-Limit-Minute`, `X-RateLimit-Remaining-Minute`, etc.

**Circuit Breakers:**
- Prevents cascade failures to downstream services
- States: CLOSED → OPEN → HALF_OPEN → CLOSED
- Configurable: `CIRCUIT_FAILURE_THRESHOLD` (default: 5), `CIRCUIT_RECOVERY_TIMEOUT` (default: 30s)

### Scaling Options
- Multiple API replicas behind load balancer (rate limits/circuits shared via Valkey)
- Reactor system for distributed workloads
- External S3 for data storage
- Prometheus for metrics aggregation

### Valkey Configuration

```bash
# Enable/disable Valkey integration
VALKEY_ENABLED=true
VALKEY_HOST=localhost
VALKEY_PORT=6379
VALKEY_DB=0
VALKEY_PASSWORD=              # Optional
VALKEY_MAX_CONNECTIONS=20

# Feature toggles
VALKEY_RATE_LIMIT_ENABLED=true
VALKEY_CIRCUIT_BREAKER_ENABLED=true
VALKEY_SESSION_ENABLED=false   # Future: distributed sessions
VALKEY_CACHE_ENABLED=false     # Future: query caching
```

### Connection Pool Configuration

```bash
# Database connection pooling
DB_POOL_ENABLED=true
DB_POOL_MIN=2
DB_POOL_MAX=10
DB_POOL_TIMEOUT=30.0          # Acquisition timeout in seconds

# Request timeouts
REQUEST_TIMEOUT=30            # Default timeout in seconds
QUERY_TIMEOUT=120             # SQL query timeout
```
