# Catalyst Backend Codemap

**Generated:** 2026-02-15
**Source:** Automated codebase scan

---

## API Routes (38 modules)

| File | Prefix | Key Endpoints |
|------|--------|---------------|
| `analytics.py` | `/analytics` | Cache stats, share links, CSV/Excel export |
| `api_keys.py` | `/api-keys` | Personal API key CRUD |
| `audit.py` | `/audit` | Audit trail, resource/user/error logs |
| `auth.py` | `/auth` | Login, refresh, logout, current user, permissions |
| `bi.py` | `/bi` | Dashboard/chart CRUD, execute, preview, filters |
| `catalog_health.py` | `/catalog/health` | Health checks, issue tracking, repair |
| `collections.py` | `/collections` | Collection hierarchy, dashboard membership |
| `config.py` | `/config` | S3 config, Postgres status |
| `config_backup.py` | `/config/catalog-backup` | Catalog backup/restore |
| `config_v2.py` | `/config/v2` | Config CRUD, feature flags, audit log |
| `data.py` | `/data` | Table data GET/POST, schema, column stats |
| `data_policies.py` | `/data-policies` | Policy CRUD, cache invalidation |
| `databases.py` | `/databases` | DB status, backup/restore |
| `domains.py` | `/api/domains` | Domain/entity CRUD, relationships |
| `endpoint_security.py` | `/endpoint-security` | Per-module auth mode config |
| `event_hub.py` | `/event-hub` | Health, publish, read, subscriptions, SSE |
| `functions.py` | `/functions` | Function CRUD, playground, invoke |
| `fusion.py` | `/api/fusion` | Fusion table CRUD, compaction |
| `gists.py` | `/gists` | Code snippet CRUD, stars, versions |
| `groups.py` | `/groups` | Group CRUD, member management |
| `health.py` | *(root)* | `/health`, `/info`, `/logs`, storage |
| `iceberg_rest.py` | `/v1` | Iceberg REST Catalog spec |
| `infrastructure.py` | `/infrastructure` | Container/stack status and logs |
| `ingestion.py` | `/ingest` | CSV/JSON/Parquet/bulk/API ingest |
| `metrics.py` | *(root)* | `GET /metrics` Prometheus scrape |
| `namespaces.py` | `/namespaces` | Namespace list/create |
| `polars.py` | `/polars` | Wrangling session/execute/save/codegen |
| `query.py` | `/query` | SQL execution, CTAS, explain |
| `query_history.py` | `/query-history` | Query history CRUD, analytics |
| `reactors.py` | `/reactors` | Reactor registry, workload dispatch |
| `roles.py` | `/roles` | Role CRUD |
| `scheduler.py` | `/scheduler` | Job CRUD, cron validation, workers |
| `service_accounts.py` | `/service-accounts` | Service account CRUD |
| `storage.py` | `/storage` | Bucket CRUD, S3 browser |
| `table_maintenance.py` | `/maintenance` | Table health, snapshot management |
| `tables.py` | `/tables` | Table list/create/schema/snapshots |
| `terminal.py` | `/terminal` | Config files, WebSocket proxy |
| `users.py` | `/users` | User CRUD, permissions |
| `views.py` | `/views` | View CRUD, versions, stars |

## Middleware (6 layers)

| File | Purpose |
|------|---------|
| `auth.py` | JWT/API key validation, public endpoint bypass |
| `permissions.py` | GBAC dependency functions (`require_auth`, `require_access`, etc.) |
| `metrics.py` | Prometheus request counting and latency |
| `rate_limit.py` | In-memory + Valkey distributed rate limiting |
| `security_headers.py` | X-Content-Type-Options, X-Frame-Options, etc. |
| `timeout.py` | Per-route request timeouts |

## Core Modules

### Catalog & Iceberg

| Module | Purpose |
|--------|---------|
| `catalog.py` | Iceberg catalog management, multi-bucket support |
| `iceberg_rest_adapter.py` | Iceberg REST-compatible wrapper |
| `catalog_auditor.py` | Audit logging for catalog operations |
| `catalog_backup.py` | Backup/restore with encryption |
| `catalog_health.py` | Health monitoring with auto-repair |
| `catalog_metrics.py` | Prometheus decorators for catalog ops |
| `table_health_analyzer.py` | Table metadata health analysis |
| `table_maintenance.py` | Snapshot expiration, health analysis |

### Query & Data

| Module | Purpose |
|--------|---------|
| `query.py` | DuckDB SQL execution against Iceberg tables |
| `ingestion.py` | Data ingestion (CSV, JSON, Parquet, API) |
| `fusion_hot_tier.py` | DuckDB hot-tier for Fusion Tables |
| `fusion_compaction.py` | Hot tier → Iceberg compaction |
| `view_sql_generator.py` | SQL generation from domain entities |

### Wrangling

| Module | Purpose |
|--------|---------|
| `polars_wrangling/session.py` | Stateful DataFrame sessions (30-min TTL) |
| `polars_wrangling/executor.py` | 50+ Polars transformations |
| `polars_wrangling/codegen.py` | Python code generation from operations |
| `pandas_wrangling/session.py` | Pandas equivalent session |
| `pandas_wrangling/executor.py` | Pandas transformations |
| `pandas_wrangling/codegen.py` | Pandas code generation |

### Event Hub

| Module | Purpose |
|--------|---------|
| `event_hub.py` | Valkey Streams wrapper (publish/read/manage) |
| `event_hub_trimmer.py` | Periodic stream trimming daemon |
| `event_publisher.py` | `publish_and_fanout()` with webhook enqueuing |
| `event_publishers.py` | Per-module safe publish helpers |
| `event_stream_access.py` | GBAC stream filtering |
| `event_subscription_repository.py` | Subscription/delivery DB access |
| `event_type_mapping.py` | Operation → stream/event_type mapping |
| `webhook_delivery_worker.py` | HMAC-signed webhook delivery daemon |

### Scheduling & Reactors

| Module | Purpose |
|--------|---------|
| `scheduler/cron_scheduler.py` | Cron-based job scheduling |
| `scheduler/broker.py` | Job distribution broker |
| `scheduler/executors.py` | Job executor implementations |
| `scheduler/worker.py` | Worker process management |
| `scheduler_repository.py` | Jobs, executions, workers DB access |
| `dispatcher.py` | Workload dispatch to remote reactors |
| `reactor_repository.py` | Reactor registry DB access |
| `workload_log_service.py` | Workload lifecycle logging |

### Auth & Permissions

| Module | Purpose |
|--------|---------|
| `auth_repository.py` | User, role, group DB management |
| `permissions.py` | GBAC resolution, `has_access()`, `ANONYMOUS_USER` |
| `api_keys.py` | Key generation and verification |
| `supabase_client.py` | Supabase GoTrue client wrapper |
| `user_api_keys_repository.py` | Personal API key management |
| `endpoint_security_repository.py` | Per-module auth policy caching |

### Infrastructure

| Module | Purpose |
|--------|---------|
| `base_repository.py` | Shared `_get_cursor()` for all repositories |
| `db_pool.py` | Thread-safe PostgreSQL connection pool |
| `valkey_client.py` | Connection-pooled Valkey client |
| `circuit_breaker.py` | Circuit breaker with optional Valkey state |
| `metrics.py` | Prometheus Counter/Histogram/Gauge definitions |

### Other Modules

| Module | Purpose |
|--------|---------|
| `bi_repository.py` | Dashboard/chart/template CRUD |
| `analytics_repository.py` | Share links, usage logs, permissions |
| `analytics_cache.py` | Valkey-backed query result cache |
| `analytics_export.py` | CSV/Excel export |
| `collections_repository.py` | Dashboard collection hierarchy |
| `config_repository.py` | DB-backed config with versioning |
| `domain_modeling_repository.py` | Domain/entity/relationship CRUD |
| `functions_repository.py` | Function definitions and versions |
| `function_executor.py` | Sandboxed Python function execution |
| `gists_repository.py` | Code snippet CRUD with versions |
| `views_repository.py` | Iceberg View CRUD with versioning |
| `query_history_repository.py` | Query history log |
| `storage_repository.py` | S3 bucket config with encrypted creds |
| `data_policies/client.py` | Shield policy client |
| `data_policies/masking.py` | Column masking logic |
| `data_policies/row_filter.py` | Row-level filtering |

## Repositories (22 total)

All inherit from `core/base_repository.py`:

`analytics_repository`, `auth_repository`, `bi_repository`, `catalog_auditor`, `catalog_health_repository`, `collections_repository`, `config_repository`, `domain_modeling_repository`, `endpoint_security_repository`, `event_subscription_repository`, `functions_repository`, `fusion_repository`, `gists_repository`, `infra_audit_repository`, `query_history_repository`, `reactor_repository`, `scheduler_repository`, `storage_repository`, `table_maintenance_repository`, `user_api_keys_repository`, `views_repository`, `workload_log_repository`

## Config (`config/settings.py`)

Single module providing all platform configuration:

**Config classes:** `S3Config`, `PlatformConfig`, `CorsConfig`, `AuthConfig`, `CatalogConfig`, `AppDbConfig`, `DuckDBConfig`, `WorkerConfig`, `ValkeyConfig`, `SchedulerConfig`, `FlightConfig`, `RustFlightConfig`, `FusionConfig`

**Key exports:** `get_settings()`, `get_hybrid_settings()`, `is_auth_enabled()`, `is_feature_enabled()`, `get_app_db_uri()`, `get_catalog_db_uri()`, `get_valkey_config()`, `invalidate_settings_cache()`

**Strategy:** `HybridConfigLoader` — database first, then environment, then defaults.
