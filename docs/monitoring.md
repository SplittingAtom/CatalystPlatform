# Monitoring & Observability

Catalyst includes comprehensive monitoring via Prometheus metrics and Grafana dashboards.

## Architecture

```
┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│  Catalyst API   │     │  PostgreSQL     │     │  Node Exporter  │
│  :8000/metrics  │     │  Exporters      │     │  :9100          │
└────────┬────────┘     └────────┬────────┘     └────────┬────────┘
         │                       │                       │
         └───────────────────────┼───────────────────────┘
                                 │
                          ┌──────▼──────┐
                          │  Prometheus │
                          │  :9090      │
                          └──────┬──────┘
                                 │
                   ┌─────────────┼─────────────┐
                   │             │             │
            ┌──────▼──────┐ ┌────▼────┐ ┌──────▼──────┐
            │  Grafana    │ │ Alerts  │ │ AlertManager│
            │  :3001      │ │ Rules   │ │  :9093      │
            └─────────────┘ └─────────┘ └─────────────┘
```

## Access Points

| Service | URL | Purpose |
|---------|-----|---------|
| Grafana | http://192.168.1.18:3001 | Dashboards and visualization |
| Prometheus | http://192.168.1.18:9090 | Metrics storage and queries |
| AlertManager | http://192.168.1.18:9093 | Alert routing and notifications |
| API Metrics | http://192.168.1.18:8000/metrics | Raw Prometheus metrics |

## Application Metrics

The Catalyst API exposes metrics at `/metrics` in Prometheus format.

### HTTP Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `catalyst_http_requests_total` | Counter | method, endpoint, status | Total HTTP requests |
| `catalyst_http_request_duration_seconds` | Histogram | method, endpoint | Request latency |

### Catalog Metrics

| Metric | Type | Description |
|--------|------|-------------|
| `catalyst_catalog_tables_total` | Gauge | Total tables in the Iceberg catalog |
| `catalyst_catalog_namespaces_total` | Gauge | Total namespaces in the catalog |

### Catalog Health Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `catalyst_catalog_health_checks_total` | Counter | check_type, status | Total health checks by type and result |
| `catalyst_catalog_health_check_duration_seconds` | Histogram | check_type | Health check duration |
| `catalyst_catalog_issues_total` | Gauge | severity | Open issues by severity |
| `catalyst_catalog_repairs_total` | Counter | action, status, dry_run | Repair attempts |
| `catalyst_catalog_health_status` | Gauge | - | Overall status (0=unknown, 1=healthy, 2=warning, 3=error) |

See [catalog-health.md](catalog-health.md) for full health check system documentation.

### Query Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `catalyst_query_executions_total` | Counter | status | SQL query executions (success/error) |
| `catalyst_query_duration_seconds` | Histogram | - | Query execution duration |

### Ingestion Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `catalyst_ingestions_total` | Counter | source_type, status | Ingestion operations by type |
| `catalyst_ingestion_rows_total` | Counter | namespace, table | Rows ingested per table |

### Wrangling Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `catalyst_wrangling_sessions_active` | Gauge | - | Active Polars wrangling sessions |
| `catalyst_wrangling_operations_total` | Counter | operation_type | Wrangling operations executed |

### Event Hub Metrics

Requires the `event_hub_enabled` feature flag. See [Event Hub](event-hub.md) for full documentation.

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `catalyst_events_published_total` | Counter | stream, event_type | Total events published to the Event Hub |
| `catalyst_events_publish_errors_total` | Counter | stream | Total Event Hub publish errors |
| `catalyst_events_stream_length` | Gauge | stream | Current length of each Event Hub stream (updated on health check) |

## PostgreSQL Metrics

Both PostgreSQL databases are monitored via `postgres_exporter`.

### Exporters

| Database | Exporter Port | Job Name |
|----------|---------------|----------|
| Iceberg Catalog (5432) | 9187 | postgres-catalog |
| App Database (5433) | 9188 | postgres-app |

### Key Metrics

| Metric | Description |
|--------|-------------|
| `pg_up` | Database connectivity (1=up, 0=down) |
| `pg_database_size_bytes` | Database size in bytes |
| `pg_stat_activity_count` | Active connections |
| `pg_stat_database_xact_commit` | Committed transactions |
| `pg_stat_database_xact_rollback` | Rolled back transactions |
| `pg_stat_database_blks_hit` | Buffer cache hits |
| `pg_stat_database_blks_read` | Disk reads |
| `pg_stat_database_tup_fetched` | Rows fetched |
| `pg_stat_database_tup_inserted` | Rows inserted |
| `pg_stat_database_tup_updated` | Rows updated |
| `pg_stat_database_tup_deleted` | Rows deleted |

### Cache Hit Ratio

Calculate cache hit ratio with:
```promql
pg_stat_database_blks_hit / (pg_stat_database_blks_hit + pg_stat_database_blks_read)
```

A healthy database should have >95% cache hit ratio.

## Infrastructure Metrics

Node Exporter provides system-level metrics:

| Metric | Description |
|--------|-------------|
| `node_cpu_seconds_total` | CPU time by mode |
| `node_memory_MemTotal_bytes` | Total memory |
| `node_memory_MemAvailable_bytes` | Available memory |
| `node_filesystem_size_bytes` | Filesystem size |
| `node_filesystem_avail_bytes` | Available disk space |
| `node_network_receive_bytes_total` | Network received |
| `node_network_transmit_bytes_total` | Network transmitted |
| `node_load1`, `node_load5`, `node_load15` | System load averages |

## Grafana Dashboard

The Catalyst Platform Monitor dashboard is available at:
```
http://192.168.1.18:3001/d/catalyst-platform
```

### Dashboard Sections

#### System Overview
- System uptime
- CPU cores
- Total memory
- Disk size
- Catalog tables count
- API request rate
- API latency (p95)

#### CPU & Load
- CPU usage gauge
- CPU usage by mode (user, system, iowait, etc.)
- System load (1m, 5m, 15m)

#### Memory
- Memory usage gauge
- Memory breakdown (used, buffers, cached, available)
- Swap usage

#### Disk
- Disk usage gauge
- Disk space by mountpoint
- Disk I/O (read/write bytes)

#### Network
- Network traffic (receive/transmit)
- Network errors and drops

#### PostgreSQL Databases
- Database status (UP/DOWN) for both Catalog and App DB
- Database sizes
- Active connections
- Cache hit ratios
- Connection trends over time
- Transaction rates (commits/rollbacks)
- Row operations (fetched/modified)
- Database size trends

#### Catalyst API
- HTTP request rate by endpoint
- HTTP latency percentiles (p50, p90, p95, p99)
- HTTP status codes distribution
- Query executions by status
- Ingestion operations by source type

## Alert Rules

AlertManager is configured with the following alert groups:

### catalyst-api

| Alert | Severity | Condition |
|-------|----------|-----------|
| APIWorkerDown | critical | API unreachable for 30s |
| HighErrorRate | warning | >5% 5xx errors for 2m |
| QueryFailureRate | warning | >10% query failures for 2m |
| SlowResponseTime | warning | p95 latency >5s for 5m |
| APINoTraffic | warning | No requests for 10m |

### catalyst-infrastructure

| Alert | Severity | Condition |
|-------|----------|-----------|
| DatabasePoolExhausted | critical | API up but no metrics |
| HighMemoryUsage | warning | >90% memory for 5m |
| HighCPUUsage | warning | >90% CPU for 5m |
| DiskSpaceLow | warning | <10% disk free for 5m |

### catalyst-databases

| Alert | Severity | Condition |
|-------|----------|-----------|
| IcebergCatalogDBDown | critical | Catalog DB unreachable for 30s |
| AppDBDown | critical | App DB unreachable for 30s |
| CatalogDBHighConnections | warning | >80 connections for 5m |
| AppDBHighConnections | warning | >80 connections for 5m |
| CatalogDBLowCacheHit | warning | <90% cache hit for 10m |
| AppDBLowCacheHit | warning | <90% cache hit for 10m |
| ValkeyDown | warning | Valkey unreachable for 30s |

## Configuring Notifications

Edit `docker/alertmanager/alertmanager.yml` to configure notification receivers.

### Slack

```yaml
receivers:
  - name: 'default'
    slack_configs:
      - api_url: 'https://hooks.slack.com/services/xxx/yyy/zzz'
        channel: '#alerts'
        send_resolved: true
```

### Email

```yaml
global:
  smtp_smarthost: 'smtp.gmail.com:587'
  smtp_from: 'alerts@example.com'
  smtp_auth_username: 'user'
  smtp_auth_password: 'password'

receivers:
  - name: 'default'
    email_configs:
      - to: 'oncall@example.com'
        send_resolved: true
```

### PagerDuty

```yaml
receivers:
  - name: 'critical'
    pagerduty_configs:
      - service_key: 'your-pagerduty-service-key'
        send_resolved: true
```

After editing, restart AlertManager:
```bash
docker compose restart alertmanager
```

## Prometheus Queries

### Common PromQL Queries

**API Request Rate:**
```promql
sum(rate(catalyst_http_requests_total[5m]))
```

**Error Rate:**
```promql
sum(rate(catalyst_http_requests_total{status=~"5.."}[5m])) / sum(rate(catalyst_http_requests_total[5m]))
```

**Query Latency p95:**
```promql
histogram_quantile(0.95, sum(rate(catalyst_http_request_duration_seconds_bucket[5m])) by (le))
```

**Database Cache Hit Ratio:**
```promql
pg_stat_database_blks_hit{datname="iceberg_catalog"} / (pg_stat_database_blks_hit{datname="iceberg_catalog"} + pg_stat_database_blks_read{datname="iceberg_catalog"})
```

**Memory Usage Percentage:**
```promql
(1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)) * 100
```

## Troubleshooting

### Metrics Not Showing

1. Check if API is running: `curl http://localhost:8000/health`
2. Check raw metrics: `curl http://localhost:8000/metrics`
3. Check Prometheus targets: http://localhost:9090/targets

### Alerts Not Firing

1. Check alert rules: http://localhost:9090/alerts
2. Check AlertManager status: http://localhost:9093/#/status
3. View AlertManager logs: `docker logs catalyst-alertmanager`

### PostgreSQL Metrics Missing

1. Check exporter health:
   ```bash
   curl http://localhost:9187/metrics | grep pg_up
   curl http://localhost:9188/metrics | grep pg_up
   ```
2. Check Prometheus targets for postgres-catalog and postgres-app jobs

### Dashboard Empty

1. Verify Prometheus datasource in Grafana
2. Check time range (default is last 1 hour)
3. Verify metrics exist: run queries in Prometheus UI first
