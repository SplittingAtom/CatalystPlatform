# Neutron Catalog Health Checks & Auto-Repair

Catalyst Neutron includes a comprehensive health monitoring system for the Iceberg catalog with automated issue detection and optional repair capabilities.

## Overview

The catalog health system provides:
- **Automated health checks** - Detect issues with databases, S3 buckets, namespaces, and tables
- **Issue tracking** - Persistent tracking with deduplication and severity classification
- **Auto-repair** - Automated fixes for common issues (with dry-run mode)
- **Prometheus metrics** - Full observability integration
- **Scheduled checks** - Optional daily health checks (requires APScheduler)

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/catalog/health` | GET | Overall health status summary |
| `/catalog/health/run` | POST | Trigger manual health check |
| `/catalog/health/runs` | GET | List recent health check runs |
| `/catalog/health/runs/{id}` | GET | Get run details with all results |
| `/catalog/health/issues` | GET | List detected issues |
| `/catalog/health/issues/{id}` | GET | Get issue details |
| `/catalog/health/issues/{id}/resolve` | POST | Manually resolve an issue |
| `/catalog/health/repair` | POST | Repair issues (dry_run=true default) |
| `/catalog/health/repair/history` | GET | Repair audit trail |
| `/catalog/health/module-health` | GET | Health of the monitoring module itself |

## Health Check Types

| Check Type | Description | Expensive? |
|------------|-------------|------------|
| `database_connectivity` | Verify catalog database is accessible | No |
| `bucket_connectivity` | Test S3 bucket connections for all configured buckets | No |
| `namespace_consistency` | Verify namespace properties (quality tier) exist | No |
| `table_accessibility` | Check all tables can be loaded with valid snapshots | No |
| `snapshot_integrity` | Verify snapshot manifests are accessible | Yes |
| `orphan_detection` | Find orphaned metadata entries | Yes (Phase 2) |

**Expensive checks** take longer and are only run when explicitly requested.

## Quick Start

### Check Health Status

```bash
curl http://192.168.1.18:8000/catalog/health
```

Response:
```json
{
  "status": "healthy",
  "last_check_at": "2024-01-15T02:00:00Z",
  "last_check_status": "healthy",
  "next_scheduled_check": "2024-01-16T02:00:00Z",
  "open_issues_count": 0,
  "critical_issues_count": 0,
  "error_issues_count": 0,
  "warning_issues_count": 0,
  "checks_enabled": true,
  "scheduler_running": true
}
```

### Run Manual Health Check

```bash
curl -X POST http://192.168.1.18:8000/catalog/health/run \
  -H "Content-Type: application/json" \
  -d '{"include_expensive_checks": false}'
```

Response includes detailed results for each check:
```json
{
  "id": 1,
  "status": "warning",
  "total_checks": 44,
  "passed_checks": 41,
  "warning_checks": 3,
  "failed_checks": 0,
  "duration_ms": 1780,
  "results": [
    {
      "check_type": "database_connectivity",
      "status": "healthy",
      "message": "Database connected. Found 5 namespaces.",
      "duration_ms": 32
    },
    {
      "check_type": "namespace_consistency",
      "status": "warning",
      "message": "Namespace 'nyc.taxi' is missing quality tier property",
      "resource_identifier": "nyc.taxi"
    }
  ]
}
```

### View Detected Issues

```bash
curl "http://192.168.1.18:8000/catalog/health/issues?include_resolved=false"
```

Response:
```json
{
  "issues": [
    {
      "id": 1,
      "check_type": "namespace_consistency",
      "severity": "warning",
      "resource_identifier": "nyc.taxi",
      "title": "Namespace 'nyc.taxi' is missing quality tier property",
      "suggested_action": "Run 'refresh_namespace_properties' repair to set quality tier based on namespace name",
      "detection_count": 3,
      "is_resolved": false
    }
  ],
  "total_count": 1
}
```

### Repair Issues (Dry Run)

Always test with dry-run first:

```bash
curl -X POST http://192.168.1.18:8000/catalog/health/repair \
  -H "Content-Type: application/json" \
  -d '{"dry_run": true}'
```

Response shows what would be changed:
```json
{
  "dry_run": true,
  "total_repairs": 1,
  "successful_repairs": 1,
  "results": [
    {
      "issue_id": 1,
      "repair_action": "refresh_namespace_properties",
      "status": "completed",
      "resource_identifier": "nyc.taxi",
      "before_state": {"properties": {"exists": "true"}},
      "after_state": {"properties": {"exists": "true", "quality": "bronze"}},
      "dry_run": true
    }
  ]
}
```

### Apply Repairs

After reviewing dry-run results:

```bash
curl -X POST http://192.168.1.18:8000/catalog/health/repair \
  -H "Content-Type: application/json" \
  -d '{"dry_run": false, "initiated_by": "admin@example.com"}'
```

## Issue Severity Levels

| Severity | Description | Example |
|----------|-------------|---------|
| `critical` | System is unusable | Database connection failed |
| `error` | Feature is broken | Table cannot be loaded |
| `warning` | Non-critical issue | Missing namespace property |
| `info` | Informational | Empty table (no snapshots) |

## Auto-Repair Actions

| Action | Trigger | Description |
|--------|---------|-------------|
| `refresh_namespace_properties` | Missing quality tier | Infers tier from namespace name (bronze/silver/gold) and sets property |

**Safety:** All repairs default to `dry_run=true`. You must explicitly set `dry_run=false` to apply changes.

## Scheduled Health Checks

When APScheduler is installed, health checks run automatically:
- **Default schedule:** Daily at 2:00 AM
- **Controlled by:** `catalog_health_enabled` feature flag

### Enable/Disable Scheduler

```bash
# Check feature flag status
curl http://192.168.1.18:8000/config/v2/flags/catalog_health_enabled

# Disable scheduled checks
curl -X POST http://192.168.1.18:8000/config/v2/flags/catalog_health_enabled/toggle
```

### Install APScheduler (Optional)

```bash
pip install APScheduler
```

Without APScheduler, manual health checks still work via the API.

## Prometheus Metrics

Health check metrics are exposed at `/metrics`:

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `catalyst_catalog_health_checks_total` | Counter | check_type, status | Total health checks by type and result |
| `catalyst_catalog_health_check_duration_seconds` | Histogram | check_type | Check duration in seconds |
| `catalyst_catalog_issues_total` | Gauge | severity | Open issues by severity |
| `catalyst_catalog_repairs_total` | Counter | action, status, dry_run | Repair attempts |
| `catalyst_catalog_health_status` | Gauge | - | Overall status (0=unknown, 1=healthy, 2=warning, 3=error) |

### Example Prometheus Queries

**Overall health status:**
```promql
catalyst_catalog_health_status
```

**Failed health checks in last hour:**
```promql
sum(increase(catalyst_catalog_health_checks_total{status="error"}[1h]))
```

**Open critical issues:**
```promql
catalyst_catalog_issues_total{severity="critical"}
```

**Health check duration p95:**
```promql
histogram_quantile(0.95, sum(rate(catalyst_catalog_health_check_duration_seconds_bucket[5m])) by (le, check_type))
```

## Database Schema

Health check data is stored in the Supabase App Database (port 5433):

| Table | Description |
|-------|-------------|
| `catalog_health_runs` | Health check execution history |
| `catalog_health_results` | Individual check results per run |
| `catalog_issues` | Persistent issue tracking with deduplication |
| `catalog_repair_history` | Audit trail of repair attempts |

### Apply Schema

If upgrading an existing installation:

```bash
PGPASSWORD=supabase_secret psql -h localhost -p 5433 -U supabase -d supabase \
  -f docker/supabase/init/10-catalog-health-schema.sql
```

## Configuration

### Feature Flag

The health check system is controlled by the `catalog_health_enabled` feature flag:

```sql
-- Check flag status
SELECT * FROM feature_flags WHERE flag_key = 'catalog_health_enabled';

-- Disable health checks
UPDATE feature_flags SET enabled = false WHERE flag_key = 'catalog_health_enabled';
```

### Scheduler Configuration

The scheduler is configured in `api/main.py`:

```python
start_health_scheduler(
    hour=2,      # Run at 2 AM
    minute=0,
    include_expensive_checks=False
)
```

## Troubleshooting

### Health Check Failing

1. Check module health:
   ```bash
   curl http://192.168.1.18:8000/catalog/health/module-health
   ```

2. Check API logs:
   ```bash
   tail -f /tmp/api.log | grep -i health
   ```

3. Verify database connectivity:
   ```bash
   PGPASSWORD=supabase_secret psql -h localhost -p 5433 -U supabase -d supabase \
     -c "SELECT COUNT(*) FROM catalog_health_runs"
   ```

### Scheduler Not Running

1. Verify APScheduler is installed:
   ```bash
   pip show APScheduler
   ```

2. Check feature flag:
   ```bash
   curl http://192.168.1.18:8000/config/v2/flags/catalog_health_enabled
   ```

3. Check startup logs for scheduler errors:
   ```bash
   grep -i scheduler /tmp/api.log
   ```

### Repairs Not Working

1. Always check dry-run first
2. Verify issue exists and is not resolved:
   ```bash
   curl http://192.168.1.18:8000/catalog/health/issues/1
   ```
3. Check repair history for errors:
   ```bash
   curl http://192.168.1.18:8000/catalog/health/repair/history
   ```

## Best Practices

1. **Run health checks after major changes** - Trigger a manual check after schema changes, ingestion jobs, or infrastructure updates

2. **Monitor metrics** - Set up Prometheus alerts for:
   - `catalyst_catalog_health_status > 2` (error state)
   - `catalyst_catalog_issues_total{severity="critical"} > 0`

3. **Review before repair** - Always use dry-run mode first and review the before/after states

4. **Track repair history** - Use the `initiated_by` field to track who performed repairs

5. **Schedule during low-traffic periods** - The default 2 AM schedule avoids peak usage times
