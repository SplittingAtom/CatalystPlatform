# Catalyst Architecture Codemap

**Generated:** 2026-02-15
**Source:** Automated codebase scan

---

## System Architecture

```
Clients (Browser, CLI, BI Tools, External Services)
         |                          |
         | REST/HTTP                | gRPC/Flight
         v                          v
+---------------------------+  +---------------------------+
| Python Control Plane      |  | Rust Data Plane           |
| FastAPI :8000             |  | Arrow Flight :8816        |
|                           |  | HTTP REST :8817           |
| - 38 API route modules    |  |                           |
| - 6 middleware layers     |  | - DataFusion query engine |
| - Auth (JWT, API keys)    |  | - iceberg-rust client     |
| - Iceberg REST Catalog    |<-| - Direct S3 Parquet reads |
| - Event Hub (SSE/WH)     |  | - JWT validation          |
| - Python Flight :8815    |  | - Shield integration      |
+---------------------------+  +---------------------------+
         |         |                    |
   +-----+----+----+----+--------------+
   v          v         v              v
+--------+ +--------+ +--------+ +--------+
|Iceberg | |Supabase| | MinIO  | | Valkey |
|Cat. DB | |App DB  | | S3     | | 6379   |
| 5432   | | 5433   | |Parquet | |Streams |
+--------+ |Auth    | +--------+ |RateLimit|
           | 9999   |            +--------+
           +--------+
```

## Service Ports

| Service | Port | Description |
|---------|------|-------------|
| UI (Next.js) | 3000 | Frontend application |
| Python API | 8000 | REST API, Iceberg REST Catalog |
| Python Flight | 8815 | Arrow Flight (backward compat) |
| Rust Flight | 8816 | Arrow Flight (gRPC) |
| Rust HTTP | 8817 | HTTP REST API |
| Iceberg Catalog DB | 5432 | PostgreSQL — Iceberg metadata |
| Supabase App DB | 5433 | PostgreSQL — all platform data |
| Supabase Auth | 9999 | JWT authentication (GoTrue) |
| Valkey | 6379 | Rate limiting, circuit breakers, Event Hub streams |
| Prometheus | 9090 | Metrics collection |
| Grafana | 3001 | Metrics dashboards |
| AlertManager | 9093 | Alert routing |

## Module Dependency Graph

```
api/routes/* ──> core/* ──> models/*
                  |
                  +──> config/settings.py
                  +──> core/base_repository.py (all repos inherit)
                  +──> core/db_pool.py
                  +──> core/valkey_client.py

Key flows:
  routes/query.py ──> core/query.py ──> core/catalog.py ──> S3/Iceberg
  routes/ingestion.py ──> core/ingestion.py ──> core/catalog.py
  routes/event_hub.py ──> core/event_hub.py ──> Valkey Streams
  routes/polars.py ──> core/polars_wrangling/{session,executor,codegen}
  routes/bi.py ──> core/bi_repository.py ──> core/query.py
  routes/scheduler.py ──> core/scheduler_repository.py ──> core/scheduler/*
  routes/iceberg_rest.py ──> core/iceberg_rest_adapter.py ──> core/catalog.py
```

## Two-Database Architecture

| Database | Port | Stores |
|----------|------|--------|
| **Iceberg Catalog DB** | 5432 | `iceberg_namespace_properties`, `iceberg_tables`, `fusion_tables`, `compaction_history`, `views`, `view_schemas`, `view_versions`, `view_tags`, `view_stars` |
| **Supabase App DB** | 5433 | `app_config`, `feature_flags`, `audit_log`, `users`, `roles`, `groups`, `service_accounts`, `bi_dashboards`, `bi_charts`, `gists`, `scheduled_jobs`, `job_executions`, `worker_pools`, `reactors`, `workloads`, `storage_buckets`, `functions`, `query_history`, `event_subscriptions`, `webhook_deliveries`, `collections`, `data_policies` |

Cross-DB references: Views in Catalog DB reference `user_id`/`group_id` from App DB by UUID (no enforced FKs).

## Background Services

| Service | Module | Purpose |
|---------|--------|---------|
| Event Hub Trimmer | `core/event_hub_trimmer.py` | Periodic `XTRIM` on Valkey streams (5 min) |
| Webhook Delivery Worker | `core/webhook_delivery_worker.py` | Poll + deliver webhook events with HMAC signing |
| Catalog Health Scheduler | `core/catalog_health_scheduler.py` | Daily health checks (2 AM) |
| Cron Scheduler | `core/scheduler/cron_scheduler.py` | Job scheduling and execution |

## Key Design Patterns

- **Repository pattern**: All DB access via `*_repository.py` inheriting `BaseRepository`
- **GBAC**: Group-Based Access Control — permissions resolved as MAX(user role, group roles, overrides)
- **Multi-bucket storage**: Tier-based S3 routing (Bronze/Silver/Gold) via `storage_buckets` table
- **Hybrid config**: Database-first with env var fallback (`HybridConfigLoader`)
- **Event-driven**: Valkey Streams for real-time events, webhook fanout for external delivery
