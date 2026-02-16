# Catalyst Operations Runbook

**Last Updated:** 2026-02-15
**Source of Truth:** `docker-compose.yml`, `.env.example`, `docker/prometheus/alerts.yml`

---

## Table of Contents

1. [Service Overview](#1-service-overview)
2. [Deployment Procedures](#2-deployment-procedures)
3. [Monitoring and Alerts](#3-monitoring-and-alerts)
4. [Common Issues and Fixes](#4-common-issues-and-fixes)
5. [Rollback Procedures](#5-rollback-procedures)
6. [Backup and Recovery](#6-backup-and-recovery)
7. [Scaling](#7-scaling)
8. [Health Check Commands](#8-health-check-commands)

---

## 1. Service Overview

### Service Inventory

| Service | Container | Port | Health Check | Restart Policy |
|---------|-----------|------|--------------|----------------|
| Iceberg Catalog DB | `catalyst-postgres` | 5432 | `pg_isready` (10s interval) | unless-stopped |
| Supabase App DB | `catalyst-supabase-db` | 5433 | `pg_isready` (10s interval) | unless-stopped |
| Supabase Auth | `catalyst-supabase-auth` | 9999 | HTTP `/health` (10s interval) | unless-stopped |
| Valkey | `catalyst-valkey` | 6379 | `valkey-cli ping` (10s interval) | unless-stopped |
| Prometheus | `catalyst-prometheus` | 9090 | - | unless-stopped |
| AlertManager | `catalyst-alertmanager` | 9093 | - | unless-stopped |
| Node Exporter | `catalyst-node-exporter` | 9100 | - | unless-stopped |
| PG Exporter (Catalog) | `catalyst-postgres-exporter-catalog` | 9187 | - | unless-stopped |
| PG Exporter (App) | `catalyst-postgres-exporter-app` | 9188 | - | unless-stopped |
| Grafana | `catalyst-grafana` | 3001 | - | unless-stopped |
| Rust Flight | `catalyst-flight-rust` | 8816, 8817 | Binary healthcheck (30s interval) | unless-stopped |
| Terminal | `catalyst-terminal` | 7681 (internal) | HTTP curl (10s interval) | unless-stopped |
| Python API | (host process) | 8000 | `GET /health` | manual / systemd |
| UI (Next.js) | (host process) | 3000 | HTTP response | manual / systemd |

### Dependency Graph

```
supabase-auth  -->  supabase-db
postgres_exporter_catalog  -->  postgres
postgres_exporter_app  -->  supabase-db
prometheus  -->  alertmanager
grafana  -->  prometheus
catalyst-flight-rust  -->  api (via host-gateway)
Python API  -->  postgres, supabase-db, supabase-auth, valkey
UI  -->  Python API
```

### Startup Order

1. `postgres` (Iceberg Catalog DB)
2. `supabase-db` (Application DB)
3. `supabase-auth` (depends on supabase-db healthy)
4. `valkey`
5. `alertmanager`
6. `prometheus` (depends on alertmanager)
7. `grafana` (depends on prometheus)
8. `node_exporter`, `postgres_exporter_catalog`, `postgres_exporter_app`
9. `catalyst-flight-rust`
10. `catalyst-terminal`
11. Python API (host process, after databases are ready)
12. UI (host process, after API is ready)

---

## 2. Deployment Procedures

### 2.1 Full Deployment (Fresh Install)

```bash
cd /home/ansible/projects/catalyst

# 1. Configure environment
cp .env.example .env
# Edit .env -- set SUPABASE_JWT_SECRET, S3 credentials, passwords

# 2. Start infrastructure
docker compose up -d

# 3. Wait for databases
until docker exec catalyst-postgres pg_isready -U catalyst -d iceberg_catalog 2>/dev/null; do sleep 2; done
until docker exec catalyst-supabase-db pg_isready -U supabase -d supabase 2>/dev/null; do sleep 2; done
until curl -sf http://localhost:9999/health > /dev/null 2>&1; do sleep 2; done
echo "Infrastructure ready"

# 4. Install Python dependencies
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt

# 5. Start API
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app \
  --host 0.0.0.0 --port 8000 --workers 2 > /tmp/api.log 2>&1 &
echo $! > /tmp/api.pid

# 6. Start UI
cd ui && npm install && npm run dev > /tmp/ui.log 2>&1 &
echo $! > /tmp/ui.pid

# 7. Verify
curl -sf http://localhost:8000/health && echo "API OK"
curl -sf http://localhost:3000 > /dev/null && echo "UI OK"
```

### 2.2 Rolling Update (Code Changes)

**API update (zero-downtime not supported with single instance):**

```bash
cd /home/ansible/projects/catalyst

# Coordinate with other agents/developers
./scripts/coord.sh restart api "deploying code update"

# Stop existing API
pkill -f uvicorn

# Pull latest code
git pull origin main

# Install any new dependencies
source venv/bin/activate
pip install -r requirements.txt

# Start API
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app \
  --host 0.0.0.0 --port 8000 --workers 2 > /tmp/api.log 2>&1 &

# Mark ready
./scripts/coord.sh ready api
```

**UI update:**

```bash
cd /home/ansible/projects/catalyst/ui

# Stop existing UI
pkill -f "next dev"

# Pull latest and install deps
git pull origin main
npm install

# Development
npm run dev > /tmp/ui.log 2>&1 &

# Production
npm run build && npm run start > /tmp/ui.log 2>&1 &
```

**Rust Flight update:**

```bash
cd /home/ansible/projects/catalyst
docker compose build catalyst-flight-rust
docker compose restart catalyst-flight-rust
```

### 2.3 Infrastructure Update (Docker Services)

```bash
cd /home/ansible/projects/catalyst

# Update specific service
docker compose pull <service>
docker compose up -d <service>

# Update all services
docker compose pull
docker compose up -d
```

### 2.4 Database Schema Migration

Schema init scripts are in:
- `docker/postgres/init/` -- Iceberg Catalog DB
- `docker/supabase/init/` -- Supabase App DB
- `docker/supabase/migrations/` -- Incremental migrations (e.g., `add_query_history.sql`)

To apply new init scripts on an existing database, execute them manually:

```bash
# App DB migration (example: query history)
docker exec -i catalyst-supabase-db psql -U supabase -d supabase < docker/supabase/migrations/add_query_history.sql

# App DB migration (generic)
docker exec -i catalyst-supabase-db psql -U supabase -d supabase < docker/supabase/migrations/<migration>.sql

# Catalog DB migration
docker exec -i catalyst-postgres psql -U catalyst -d iceberg_catalog < docker/postgres/init/<script>.sql
```

---

## 3. Monitoring and Alerts

### 3.1 Monitoring Access Points

| Service | URL | Credentials |
|---------|-----|-------------|
| Grafana | http://192.168.1.18:3001 | admin / `GRAFANA_PASSWORD` from `.env` |
| Prometheus | http://192.168.1.18:9090 | None |
| AlertManager | http://192.168.1.18:9093 | None |
| API Metrics | http://192.168.1.18:8000/metrics | None |
| API Health | http://192.168.1.18:8000/health | None |

### 3.2 Key Grafana Dashboard

**Catalyst Platform Monitor:** `http://192.168.1.18:3001/d/catalyst-platform`

Sections: System Overview, CPU and Load, Memory, Disk, Network, PostgreSQL Databases, Catalyst API.

### 3.3 Alert Rules

#### API Alerts (`catalyst-api`)

| Alert | Severity | Condition | Action |
|-------|----------|-----------|--------|
| APIWorkerDown | Critical | API unreachable for 30s | Check API process: `ps aux \| grep uvicorn`. Restart if needed. Check `/tmp/api.log` for errors. |
| HighErrorRate | Warning | >5% HTTP 5xx errors for 2m | Check `/tmp/api.log` for stack traces. Look for database connectivity issues. |
| QueryFailureRate | Warning | >10% query failures for 2m | Check DuckDB memory limits. Verify S3 connectivity. Check catalog DB health. |
| SlowResponseTime | Warning | p95 latency >5s for 5m | Check database connection pool utilization. Look for long-running queries. Consider increasing `DUCKDB_MEMORY_LIMIT`. |
| APINoTraffic | Warning | No requests for 10m | Verify API is running. Check if this is expected (maintenance window). |

#### Infrastructure Alerts (`catalyst-infrastructure`)

| Alert | Severity | Condition | Action |
|-------|----------|-----------|--------|
| DatabasePoolExhausted | Critical | API up but no metrics | Restart API. Check `DB_POOL_MAX` setting. Look for connection leaks. |
| HighMemoryUsage | Warning | >90% memory for 5m | Check for memory leaks. Consider increasing DuckDB memory limit or reducing workers. Kill runaway processes. |
| HighCPUUsage | Warning | >90% CPU for 5m | Identify heavy queries. Check wrangling sessions. Consider reducing worker count. |
| DiskSpaceLow | Warning | <10% disk free for 5m | Clean up old logs, Docker images. Check DuckDB temp directory. Remove unused Parquet files. |

#### Database Alerts (`catalyst-databases`)

| Alert | Severity | Condition | Action |
|-------|----------|-----------|--------|
| IcebergCatalogDBDown | Critical | Catalog DB unreachable for 30s | `docker restart catalyst-postgres`. Check disk space. Check `docker logs catalyst-postgres`. |
| AppDBDown | Critical | App DB unreachable for 30s | `docker restart catalyst-supabase-db`. Check disk space. Check `docker logs catalyst-supabase-db`. |
| CatalogDBHighConnections | Warning | >80 connections for 5m | Check for connection leaks. Increase `DB_POOL_MAX` if appropriate. Restart API to reset pool. |
| AppDBHighConnections | Warning | >80 connections for 5m | Same as CatalogDBHighConnections. |
| CatalogDBLowCacheHit | Warning | <90% cache hit for 10m | Consider increasing `shared_buffers` in PostgreSQL. Check for table bloat. Run `VACUUM ANALYZE`. |
| AppDBLowCacheHit | Warning | <90% cache hit for 10m | Same as CatalogDBLowCacheHit. |
| ValkeyDown | Warning | Valkey unreachable for 30s | `docker restart catalyst-valkey`. Check memory limits. Check `docker logs catalyst-valkey`. |

### 3.4 Useful PromQL Queries

**API request rate:**
```promql
sum(rate(catalyst_http_requests_total[5m]))
```

**Error rate percentage:**
```promql
sum(rate(catalyst_http_requests_total{status=~"5.."}[5m])) / sum(rate(catalyst_http_requests_total[5m])) * 100
```

**p95 latency:**
```promql
histogram_quantile(0.95, sum(rate(catalyst_http_request_duration_seconds_bucket[5m])) by (le))
```

**Database cache hit ratio:**
```promql
pg_stat_database_blks_hit{datname="iceberg_catalog"} / (pg_stat_database_blks_hit{datname="iceberg_catalog"} + pg_stat_database_blks_read{datname="iceberg_catalog"})
```

**Memory usage percentage:**
```promql
(1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)) * 100
```

**Active wrangling sessions:**
```promql
catalyst_wrangling_sessions_active
```

### 3.5 Configuring Alert Notifications

Edit `docker/alertmanager/alertmanager.yml`:

**Slack:**
```yaml
receivers:
  - name: 'default'
    slack_configs:
      - api_url: 'https://hooks.slack.com/services/xxx/yyy/zzz'
        channel: '#catalyst-alerts'
        send_resolved: true
```

**Email:**
```yaml
global:
  smtp_smarthost: 'smtp.example.com:587'
  smtp_from: 'alerts@example.com'
  smtp_auth_username: 'user'
  smtp_auth_password: 'password'
receivers:
  - name: 'default'
    email_configs:
      - to: 'oncall@example.com'
        send_resolved: true
```

After editing:
```bash
docker compose restart alertmanager
```

---

## 4. Common Issues and Fixes

### 4.1 API Not Responding

**Symptoms:** UI shows "Failed to Fetch" or red API status indicator.

**Diagnosis:**
```bash
# Is the process running?
ps aux | grep uvicorn

# Check the port
sudo lsof -i :8000

# Read recent logs
tail -50 /tmp/api.log
```

**Fixes:**

| Cause | Fix |
|-------|-----|
| Process crashed | Restart: `POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2 > /tmp/api.log 2>&1 &` |
| Port already in use | Kill existing: `pkill -f uvicorn`, then restart |
| Import error / dependency missing | `source venv/bin/activate && pip install -r requirements.txt` |
| Database unreachable | Check Docker containers: `docker compose ps` |

### 4.2 UI Not Loading

**Symptoms:** Browser shows blank page or connection refused on port 3000.

**Diagnosis:**
```bash
ps aux | grep next
tail -50 /tmp/ui.log
```

**Fixes:**

| Cause | Fix |
|-------|-----|
| Process not running | `cd /home/ansible/projects/catalyst/ui && npm run dev > /tmp/ui.log 2>&1 &` |
| Missing dependencies | `cd ui && npm install` |
| Missing `.env.local` | Create `ui/.env.local` with `NEXT_PUBLIC_API_URL=http://192.168.1.18:8000` |
| Port conflict | `pkill -f "next dev"` then restart |

### 4.3 Database Connection Failures

**Symptoms:** API returns 500 errors, logs show connection refused or timeout.

**Diagnosis:**
```bash
# Check container status
docker compose ps

# Test Iceberg Catalog DB
docker exec catalyst-postgres pg_isready -U catalyst -d iceberg_catalog

# Test App DB
docker exec catalyst-supabase-db pg_isready -U supabase -d supabase

# Check container logs
docker logs catalyst-postgres --tail 20
docker logs catalyst-supabase-db --tail 20
```

**Fixes:**

| Cause | Fix |
|-------|-----|
| Container stopped | `docker compose start postgres supabase-db` |
| Container in restart loop | `docker logs <container> --tail 50` to find cause. Often disk full or corrupt data. |
| Out of connections | Restart API to reset connection pool. Consider increasing `DB_POOL_MAX`. |
| Disk full | Clear space: `docker system prune -f`, clean old logs. |

### 4.4 Authentication Failures

**Symptoms:** Login fails, 401 errors, "Invalid token" messages.

**Diagnosis:**
```bash
# Check auth status
curl http://localhost:8000/auth/status

# Check Supabase health
curl http://localhost:9999/health

# Check Supabase logs
docker logs catalyst-supabase-auth --tail 30
```

**Fixes:**

| Cause | Fix |
|-------|-----|
| Supabase Auth container down | `docker compose restart supabase-auth` |
| JWT secret mismatch | Ensure `SUPABASE_JWT_SECRET` is identical in `.env` and Supabase config. Restart both API and Supabase Auth. |
| Expired tokens | Client-side: log out and log back in. Check `AUTH_SESSION_LIFETIME`. |
| CORS blocking | Check `CORS_ALLOWED_ORIGINS` includes the UI origin. |

### 4.5 S3/MinIO Connection Issues

**Symptoms:** Ingestion fails, queries return "table not found" for tables that exist in catalog.

**Diagnosis:**
```bash
# Test S3 connectivity (from API host)
curl -sf http://192.168.1.5:9000/minio/health/live && echo "MinIO OK"

# Check bucket access
aws s3 ls --endpoint-url $S3_ENDPOINT s3://$S3_BUCKET/ 2>&1
```

**Fixes:**

| Cause | Fix |
|-------|-----|
| MinIO unreachable | Check MinIO host/network. Verify `S3_ENDPOINT` in `.env`. |
| Invalid credentials | Verify `S3_ACCESS_KEY` and `S3_SECRET_KEY`. Check `storage_buckets` table for per-bucket creds. |
| Bucket doesn't exist | Create bucket via MinIO console or `aws s3 mb --endpoint-url $S3_ENDPOINT s3://bucket-name`. |

### 4.6 Query Errors (DuckDB)

**Symptoms:** Queries fail with memory errors, timeout, or NaN serialization errors.

**Fixes:**

| Cause | Fix |
|-------|-----|
| Out of memory | Reduce `DUCKDB_MEMORY_LIMIT` or add more RAM. Use `LIMIT` in queries. |
| Query timeout | Increase `QUERY_TIMEOUT` (default: 120s). Optimize query. |
| NaN in results | API auto-sanitizes NaN to `null`. If issue persists, check source data. |
| Table not found | Verify table exists: `curl http://localhost:8000/namespaces/<catalog>/<ns>/tables`. Check S3 connectivity. |

### 4.7 Rust Flight Server Issues

**Symptoms:** DataFusion queries fail, Rust backend toggle shows errors.

**Diagnosis:**
```bash
docker logs catalyst-flight-rust --tail 30
curl -sf http://localhost:8817/health && echo "Rust HTTP OK"
```

**Fixes:**

| Cause | Fix |
|-------|-----|
| Container not running | `docker compose start catalyst-flight-rust` |
| Cannot reach Python API | Verify `extra_hosts: api:host-gateway` in docker-compose. Check API is running. |
| JWT validation failing | Ensure `SUPABASE_JWT_SECRET` matches between Rust and Python configs. |
| Build failure | `docker compose build catalyst-flight-rust` and check build output. |

### 4.8 Valkey (Redis) Issues

**Symptoms:** Rate limiting not working, circuit breaker errors in logs.

**Diagnosis:**
```bash
docker exec catalyst-valkey valkey-cli ping
docker logs catalyst-valkey --tail 20
```

**Fixes:**

| Cause | Fix |
|-------|-----|
| Container stopped | `docker compose start valkey` |
| Memory limit hit | Check `maxmemory` setting (default: 256mb). Valkey uses LRU eviction. |
| Connection refused | Verify `VALKEY_HOST` and `VALKEY_PORT` in `.env`. |

### 4.9 Terminal Not Connecting

**Symptoms:** Terminal panel shows "connecting..." indefinitely.

**Diagnosis:**
```bash
docker logs catalyst-terminal --tail 20
curl -sf http://localhost:7681/ > /dev/null && echo "ttyd OK"
```

**Fixes:**

| Cause | Fix |
|-------|-----|
| Container not running | `docker compose start terminal` |
| API proxy not working | Check `api/routes/terminal.py` is registered. Verify terminal feature flag is enabled. |
| Auth handshake failing | Check browser console for WebSocket errors. Verify JWT is valid. |

### 4.10 Event Hub / Webhook Delivery Issues

**Symptoms:** Events not publishing, webhook deliveries stuck in `pending`, SSE streams not receiving events.

**Diagnosis:**
```bash
# Check if Event Hub feature flag is enabled
curl -sf http://localhost:8000/config/v2/flags | python3 -c "import sys,json; flags=json.load(sys.stdin); print('event_hub:', next((f for f in flags if f.get('key')=='event_hub'), 'NOT FOUND'))"

# Check Event Hub health
curl -sf http://localhost:8000/event-hub/health | python3 -m json.tool

# Check Valkey connectivity (Event Hub uses Valkey Streams)
docker exec catalyst-valkey valkey-cli ping

# Check pending webhook deliveries (in App DB)
docker exec catalyst-supabase-db psql -U supabase -d supabase -c "SELECT status, COUNT(*) FROM webhook_deliveries GROUP BY status;"

# Check API logs for webhook worker errors
grep -i "webhook\|delivery" /tmp/api.log | tail -20
```

**Fixes:**

| Cause | Fix |
|-------|-----|
| Feature flag disabled | Enable via API: `curl -X POST http://localhost:8000/config/v2/flags/event_hub/toggle` |
| Valkey down | `docker compose restart valkey`. Event Hub requires Valkey for streams. |
| Webhook deliveries stuck | Check `webhook_deliveries` table for `exhausted` status. Verify webhook URLs are reachable. |
| Webhook delivery worker not running | The worker starts automatically with the API. Restart API to reset. |
| HMAC signature mismatch | Verify `webhook_secret` matches between subscription and receiving endpoint. |
| Deliveries exhausted (max retries) | Default: 5 retries with exponential backoff (10s, 40s, 160s, 640s, 2560s). Reset delivery status in DB if endpoint was temporarily down. |

---

## 5. Rollback Procedures

### 5.1 Code Rollback

```bash
cd /home/ansible/projects/catalyst

# Identify the commit to roll back to
git log --oneline -10

# Roll back to specific commit
git checkout <commit-hash>

# Restart services
pkill -f uvicorn
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app \
  --host 0.0.0.0 --port 8000 --workers 2 > /tmp/api.log 2>&1 &

cd ui
pkill -f "next dev"
npm install
npm run dev > /tmp/ui.log 2>&1 &
```

### 5.2 Docker Image Rollback

```bash
# List available images
docker images | grep catalyst

# Stop and remove current container
docker compose stop <service>
docker compose rm <service>

# Edit docker-compose.yml to pin to previous image version
# Then recreate
docker compose up -d <service>
```

### 5.3 Database Rollback

**Restore from backup (destructive -- replaces all data):**

```bash
# Iceberg Catalog DB
docker exec -i catalyst-postgres pg_restore -U catalyst -d iceberg_catalog --clean < catalog_backup.dump

# Application DB
docker exec -i catalyst-supabase-db pg_restore -U supabase -d supabase --clean < supabase_backup.dump
```

**Rollback a specific schema migration:**

If a migration script added tables, reverse it manually:

```bash
docker exec -it catalyst-supabase-db psql -U supabase -d supabase -c "DROP TABLE IF EXISTS <table_name> CASCADE;"
```

### 5.4 Configuration Rollback

Feature flags and app config have audit logs:

```bash
# Check config audit log
curl http://localhost:8000/config/v2/audit-log | python3 -m json.tool

# Revert a feature flag
curl -X POST http://localhost:8000/config/v2/flags/<flag_key>/toggle
```

---

## 6. Backup and Recovery

### 6.1 What to Back Up

| Component | Priority | Frequency | Method |
|-----------|----------|-----------|--------|
| Supabase App DB (5433) | Critical | Daily | `pg_dump` |
| Iceberg Catalog DB (5432) | Critical | Daily | `pg_dump` |
| S3/MinIO data | Critical | Daily incremental | `mc mirror` or S3 sync |
| `.env` file | High | After changes | File copy |
| Grafana dashboards | Low | Weekly | Grafana export API |

### 6.2 Database Backup Commands

**Supabase Application DB:**
```bash
# Create backup
docker exec catalyst-supabase-db pg_dump -U supabase -Fc supabase > /var/backups/catalyst/supabase_$(date +%Y%m%d).dump

# Restore
docker exec -i catalyst-supabase-db pg_restore -U supabase -d supabase --clean < /var/backups/catalyst/supabase_YYYYMMDD.dump
```

**Iceberg Catalog DB:**
```bash
# Create backup
docker exec catalyst-postgres pg_dump -U catalyst -Fc iceberg_catalog > /var/backups/catalyst/catalog_$(date +%Y%m%d).dump

# Restore
docker exec -i catalyst-postgres pg_restore -U catalyst -d iceberg_catalog --clean < /var/backups/catalyst/catalog_YYYYMMDD.dump
```

### 6.3 S3 Data Backup

```bash
# Using MinIO client
mc alias set catalyst http://192.168.1.5:9000 $S3_ACCESS_KEY $S3_SECRET_KEY
mc mirror catalyst/ /var/backups/catalyst/s3/

# Using AWS CLI
aws s3 sync --endpoint-url $S3_ENDPOINT s3://$S3_BUCKET /var/backups/catalyst/s3/
```

### 6.4 Automated Backup Script

```bash
#!/bin/bash
# /home/ansible/scripts/catalyst-backup.sh
BACKUP_DIR=/var/backups/catalyst/$(date +%Y%m%d)
mkdir -p "$BACKUP_DIR"

echo "Backing up Supabase App DB..."
docker exec catalyst-supabase-db pg_dump -U supabase -Fc supabase > "$BACKUP_DIR/supabase.dump"

echo "Backing up Iceberg Catalog DB..."
docker exec catalyst-postgres pg_dump -U catalyst -Fc iceberg_catalog > "$BACKUP_DIR/catalog.dump"

echo "Backing up .env..."
cp /home/ansible/projects/catalyst/.env "$BACKUP_DIR/env.backup"

echo "Backup complete: $BACKUP_DIR"
ls -lh "$BACKUP_DIR"

# Prune backups older than 30 days
find /var/backups/catalyst/ -maxdepth 1 -type d -mtime +30 -exec rm -rf {} \;
```

Add to crontab: `0 2 * * * /home/ansible/scripts/catalyst-backup.sh >> /var/log/catalyst-backup.log 2>&1`

### 6.5 Disaster Recovery

Full recovery from scratch:

```bash
cd /home/ansible/projects/catalyst

# 1. Start infrastructure
docker compose up -d postgres supabase-db
sleep 30

# 2. Restore databases
docker exec -i catalyst-postgres pg_restore -U catalyst -d iceberg_catalog --clean < catalog_backup.dump
docker exec -i catalyst-supabase-db pg_restore -U supabase -d supabase --clean < supabase_backup.dump

# 3. Restore .env
cp env.backup .env

# 4. Start remaining services
docker compose up -d

# 5. Restore S3 data
mc mirror /var/backups/catalyst/s3/ catalyst/

# 6. Start API and UI
source venv/bin/activate
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2 > /tmp/api.log 2>&1 &
cd ui && npm run dev > /tmp/ui.log 2>&1 &

# 7. Verify
curl http://localhost:8000/health
```

---

## 7. Scaling

### 7.1 Vertical Scaling

| Component | Tunable | Default | Scaling Guidance |
|-----------|---------|---------|------------------|
| API workers | `--workers N` in uvicorn | 2 | 2x CPU cores for I/O-bound, 1x for CPU-bound |
| DuckDB memory | `DUCKDB_MEMORY_LIMIT` | 4GB | Set to 25-50% of available RAM |
| DuckDB threads | `DUCKDB_THREADS` | auto | Defaults to CPU core count |
| DB connections | `DB_POOL_MAX` | 10 | 5 per API worker (2 DBs) |
| Query threads | `QUERY_THREAD_POOL_SIZE` | 4 | Match worker count |
| Valkey memory | `maxmemory` in docker-compose | 256mb | Increase for high-traffic rate limiting |
| Terminal container | `deploy.resources.limits` | 1G RAM, 1 CPU | Increase for heavy CLI usage |

### 7.2 Horizontal Scaling

The API is stateless (except in-memory wrangling sessions) and can run multiple instances behind a load balancer:

```bash
# Instance 1
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2

# Instance 2
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8001 --workers 2
```

Limitations when scaling horizontally:
- Wrangling sessions are in-memory (not shared between instances). Enable `VALKEY_SESSION_ENABLED=true` when available.
- Each instance needs its own connection pool to both databases.

### 7.3 Resource Sizing Guide

| Scale | Users | API Workers | RAM | CPU | DB Pool |
|-------|-------|-------------|-----|-----|---------|
| Small | <100 | 2 | 8 GB | 4 cores | 10 |
| Medium | 100-1K | 4-6 | 16 GB | 8 cores | 20 |
| Large | 1K-10K | 8-16 | 32+ GB | 16+ cores | 40 |

---

## 8. Health Check Commands

### Quick Health Check Script

```bash
#!/bin/bash
echo "=== Catalyst Health Check ==="
echo ""

echo "--- Docker Services ---"
docker compose -f /home/ansible/projects/catalyst/docker-compose.yml ps --format 'table {{.Name}}\t{{.Status}}'
echo ""

echo "--- API ---"
API_HEALTH=$(curl -sf http://localhost:8000/health 2>&1)
echo "Health: ${API_HEALTH:-UNREACHABLE}"

echo "--- Supabase Auth ---"
AUTH_HEALTH=$(curl -sf http://localhost:9999/health 2>&1)
echo "Health: ${AUTH_HEALTH:-UNREACHABLE}"

echo "--- Databases ---"
echo "Catalog DB: $(docker exec catalyst-postgres pg_isready -U catalyst -d iceberg_catalog 2>&1)"
echo "App DB: $(docker exec catalyst-supabase-db pg_isready -U supabase -d supabase 2>&1)"
echo "Valkey: $(docker exec catalyst-valkey valkey-cli ping 2>&1)"

echo "--- Rust Flight ---"
RUST_HEALTH=$(curl -sf http://localhost:8817/health 2>&1)
echo "Health: ${RUST_HEALTH:-UNREACHABLE}"

echo "--- Monitoring ---"
echo "Prometheus: $(curl -sf http://localhost:9090/-/healthy 2>&1 && echo 'OK' || echo 'UNREACHABLE')"
echo "Grafana: $(curl -sf http://localhost:3001/api/health 2>&1 | head -c 50)"
echo ""

echo "--- Process Check ---"
echo "API (uvicorn): $(pgrep -f uvicorn > /dev/null && echo 'RUNNING' || echo 'NOT RUNNING')"
echo "UI (next): $(pgrep -f 'next dev\|next start' > /dev/null && echo 'RUNNING' || echo 'NOT RUNNING')"
```

### Individual Service Checks

```bash
# API health
curl -sf http://localhost:8000/health | python3 -m json.tool

# API info (version, uptime)
curl -sf http://localhost:8000/info | python3 -m json.tool

# Auth status (enabled/disabled, user count)
curl -sf http://localhost:8000/auth/status | python3 -m json.tool

# Feature flags
curl -sf http://localhost:8000/config/v2/flags | python3 -m json.tool

# Prometheus targets
curl -sf http://localhost:9090/api/v1/targets | python3 -m json.tool

# Raw API metrics
curl -sf http://localhost:8000/metrics

# Database sizes
docker exec catalyst-postgres psql -U catalyst -d iceberg_catalog -c "SELECT pg_size_pretty(pg_database_size('iceberg_catalog'));"
docker exec catalyst-supabase-db psql -U supabase -d supabase -c "SELECT pg_size_pretty(pg_database_size('supabase'));"
```

### Log Locations

| Component | Location | Command |
|-----------|----------|---------|
| Python API | `/tmp/api.log` | `tail -f /tmp/api.log` |
| UI (Next.js) | `/tmp/ui.log` | `tail -f /tmp/ui.log` |
| Iceberg Catalog DB | Docker logs | `docker logs catalyst-postgres --tail 50` |
| Supabase App DB | Docker logs | `docker logs catalyst-supabase-db --tail 50` |
| Supabase Auth | Docker logs | `docker logs catalyst-supabase-auth --tail 50` |
| Valkey | Docker logs | `docker logs catalyst-valkey --tail 50` |
| Rust Flight | Docker logs | `docker logs catalyst-flight-rust --tail 50` |
| Terminal | Docker logs | `docker logs catalyst-terminal --tail 50` |
| Prometheus | Docker logs | `docker logs catalyst-prometheus --tail 50` |
| Grafana | Docker logs | `docker logs catalyst-grafana --tail 50` |

---

## Related Documentation

| Document | Description |
|----------|-------------|
| [CONTRIB.md](CONTRIB.md) | Developer setup and contribution guide |
| [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) | Full deployment procedures |
| [monitoring.md](monitoring.md) | Detailed metrics and Grafana dashboards |
| [authentication.md](authentication.md) | Auth system and GBAC permissions |
| [databases.md](databases.md) | Database architecture and monitoring |
| [catalog-health.md](catalog-health.md) | Catalog health checks and auto-repair |
| [configuration.md](configuration.md) | Database-backed configuration and feature flags |
