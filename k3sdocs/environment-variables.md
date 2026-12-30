# Environment Variable Mapping

How environment variables changed from Docker Compose to Kubernetes.

## Docker Compose → k8s Service DNS

| Variable | Docker Compose Value | k8s Value |
|----------|---------------------|-----------|
| CATALOG_PG_HOST | localhost / postgres | postgres |
| CATALOG_PG_PORT | 5432 | 5432 |
| APP_DB_HOST | localhost / supabase-db | supabase-db |
| APP_DB_PORT | 5433 (host) → 5432 (container) | 5432 |
| VALKEY_HOST | localhost / valkey | valkey |
| VALKEY_PORT | 6379 | 6379 |
| S3_ENDPOINT | http://minio:9000 | http://192.168.1.5:9000 |
| ICEBERG_REST_URI | http://api:8000/v1/catalyst | http://api:8000/v1/catalyst |
| SHIELD_URL | http://localhost:8818 | http://shield:8818 |
| CORS_ALLOWED_ORIGINS | http://192.168.1.18:3000 | https://catalyst.atom.splittingatom.io |
| PLATFORM_URL | 192.168.1.18 | catalyst-api.atom.splittingatom.io |
| SUPABASE_URL | http://192.168.1.18:9999 | http://supabase-auth:9999 |
| GOTRUE_SITE_URL | http://192.168.1.18:3000 | https://catalyst.atom.splittingatom.io |
| API_EXTERNAL_URL | http://192.168.1.18:9999 | http://supabase-auth:9999 |

## Key Differences

### APP_DB_PORT
In Docker Compose, the Supabase DB was exposed on host port 5433 (mapped to container port 5432). In k8s, the service exposes port 5432 directly. The API deployment uses `APP_DB_PORT=5432`.

### S3_ENDPOINT
MinIO remains external at 192.168.1.5. Pods in k3s with flannel networking can reach LAN addresses directly — no `extra_hosts` needed.

### FLIGHT_RUST_* Variables
**Critical:** Kubernetes auto-injects env vars for every Service in the namespace. The `flight-rust` service generates `FLIGHT_RUST_PORT=tcp://...` which collides with the app expecting an integer. The API and scheduler-worker deployments explicitly set `FLIGHT_RUST_PORT=8816` to override.

### ICEBERG_DEFAULT_FORMAT_VERSION (optional, default 2)
Format version applied when an Iceberg REST `createTable` omits
`format-version`. Explicit `format-version` on the request (field or table
property) wins. Requesting v3 additionally requires the `iceberg_v3_writes`
feature flag — and is currently rejected with a clear 400 regardless,
because PyIceberg 0.11.x cannot write v3 tables
(apache/iceberg-python#1551); existing v2 tables upgrade via the
table-maintenance format-version endpoint instead.

### ICEBERG_STRICT_IDENTIFIERS (optional, default off)
The Iceberg REST surface accepts arbitrary UTF-8 identifiers per the spec.
Set `ICEBERG_STRICT_IDENTIFIERS=true` on the `api` deployment to opt in to
Catalyst's legacy naming discipline (lowercase, letter-first, `[a-z0-9_]`)
as a governance policy for namespaces and tables created via `/v1/*`.
Baseline safety rules (non-empty, ≤255 chars, no control characters, no
dots inside a component) apply in both modes.

### Token introspection (CAT-197)
`flight-rust` validates every credential (JWT, `sk_live_`, `pk_live_`) through
the api's `POST /auth/introspect`. Contract and full table:
[`docs/external-integration/auth-introspection.md`](../docs/external-integration/auth-introspection.md).

| Variable | Deployment | Default | Notes |
|----------|------------|---------|-------|
| `FLIGHT_AUTH_MODE` | flight-rust | `introspection` | `local_jwt` = deprecated one-release fallback (local HS256, needs `SUPABASE_JWT_SECRET`, no API keys) |
| `INTROSPECTION_URL` | flight-rust | `$PYTHON_API_URL/auth/introspect` | |
| `INTROSPECTION_CACHE_TTL_SECONDS` | flight-rust | `30` | 1..=60; this is the revocation latency on top of the api's 30 s |
| `INTROSPECTION_CACHE_MAX_ENTRIES` | flight-rust | `10000` | |
| `INTROSPECTION_TIMEOUT_MS` | flight-rust | `3000` | timeout denies the request |
| `INTROSPECT_RATE_LIMIT_PER_MINUTE` / `_PER_HOUR` | api | `600` / `20000` | per client IP |
| `DIRECTORY_RATE_LIMIT_PER_MINUTE` / `_PER_HOUR` | api | `300` / `6000` | service directory (`GET /auth/directory/*`), per caller |

Deploy the api image serving `/auth/introspect` before a flight-rust image in
`introspection` mode, or Flight denies every request (fail closed).

## Secrets (via secretKeyRef)

These values are stored in the `catalyst-secrets` Kubernetes Secret and injected via `valueFrom.secretKeyRef`:

| Secret Key | Used In |
|------------|---------|
| POSTGRES_PASSWORD | api, postgres-exporter-catalog |
| SUPABASE_DB_PASSWORD | api, scheduler-worker, supabase-auth, shield, postgres-exporter-app |
| SUPABASE_JWT_SECRET | api, supabase-auth, flight-rust |
| SUPABASE_ANON_KEY | api |
| SUPABASE_SERVICE_KEY | api |
| S3_ACCESS_KEY | api |
| S3_SECRET_KEY | api |

## Build-time Variables (UI)

These are compiled into the Next.js client bundle during `docker build`:

| Variable | Value |
|----------|-------|
| NEXT_PUBLIC_API_URL | https://catalyst-api.atom.splittingatom.io |
| NEXT_PUBLIC_RUST_API_URL | https://catalyst-flight.atom.splittingatom.io |
| NEXT_PUBLIC_SUPABASE_URL | https://catalyst-api.atom.splittingatom.io |
| NEXT_PUBLIC_SUPABASE_ANON_KEY | (from secrets) |

Changing these requires rebuilding the UI image.

## Event Hub Evolution Variables (API / drain / MCP)

All optional — defaults shown. Set on the `api` Deployment (the drain
and MCP server run in-process).

| Variable | Default | Purpose |
|----------|---------|---------|
| `EVENT_LOG_NAMESPACE` | `catalyst.system` | Iceberg namespace for the event log (first segment must not be `system` — DuckDB reserved) |
| `EVENT_LOG_TABLE` | `events` | Event-log table name |
| `EVENT_LOG_TIER` | `bronze` | Storage tier for bucket routing |
| `EVENT_LOG_FLUSH_INTERVAL_SECONDS` | `60` | Drain flush interval |
| `EVENT_LOG_FLUSH_BATCH_SIZE` | `1000` | Drain flush batch size |
| `EVENT_LOG_READ_COUNT` | `500` | Entries per XREADGROUP call |
| `EVENT_LOG_EXCLUDED_STREAMS` | *(empty)* | Extra comma-separated streams never persisted to the lake. `events:auth` is always excluded and cannot be removed (CAT-208) |
| `EVENT_LOG_CONSUMER_GROUP` | `event-log-drain` | Consumer group name on events:all |
| `MCP_PROXY_BASE_URL` | `http://127.0.0.1:8000` | API base the MCP tools proxy to |
| `MCP_PROXY_TIMEOUT_SECONDS` | `120` | Proxy request timeout |
| `MCP_ALLOWED_HOSTS` | *(unset)* | Comma-separated Host allowlist; enables MCP DNS-rebinding protection when set |
| `MCP_HOST` / `MCP_PORT` | `0.0.0.0` / `8819` | Standalone `python -m mcp_server.main` bind address |

Related feature flags (app DB): `event_hub_enabled`, `event_log_enabled`,
`event_hub_age_trim_enabled` (requires the drain's backfill marker before
MINID trims run; `events:serving` and `events:compute` are trimmed by age without
it), `mcp_enabled`.
