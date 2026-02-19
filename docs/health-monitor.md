# Health Monitor

System-level health checks with self-healing capabilities and 48-hour uptime history. Monitors critical infrastructure (API liveness, S3 connectivity) on configurable cron schedules, automatically attempts repairs when failures exceed thresholds, and exposes a sparkline-based UI for at-a-glance status.

## Overview

The health monitor provides:
- **Periodic health checks** — Configurable cron schedules per monitor (default: every 5 minutes)
- **Self-healing** — Automatic repair actions when consecutive failures exceed a threshold
- **48-hour sparkline** — Visual uptime history with 30-minute bucket granularity (96 bars)
- **Heal audit log** — Full trail of heal attempts with success/failure/skipped status
- **Rate limiting** — Cooldown and hourly cap on heal attempts to prevent loops
- **Prometheus metrics** — Counters, histograms, and gauges for all check and heal activity
- **Plugin architecture** — Add new checks by creating a class and decorating with `@register_check`

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    APScheduler (Background)                  │
│  ┌──────────────────┐  ┌──────────────────────────────────┐ │
│  │ api_liveness     │  │ s3_connectivity                  │ │
│  │ */5 * * * *      │  │ */10 * * * *                     │ │
│  └────────┬─────────┘  └────────┬─────────────────────────┘ │
│           │                     │                           │
│           └─────────┬───────────┘                           │
│                     ▼                                       │
│           HealthMonitorRunner                               │
│           ┌─────────────────────────────────┐               │
│           │ 1. get_check(check_key)         │               │
│           │ 2. check.run(config_overrides)  │               │
│           │ 3. Record event + metrics       │               │
│           │ 4. Pass → reset failures        │               │
│           │    Fail → increment failures    │               │
│           │         → heal if threshold met │               │
│           └─────────────────────────────────┘               │
│                     │                                       │
│           ┌─────────┴─────────┐                             │
│           ▼                   ▼                             │
│    health_monitor_events   health_heal_log                  │
│    (Supabase App DB)       (Supabase App DB)                │
└─────────────────────────────────────────────────────────────┘
```

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health-monitor` | GET | List all monitors with 48h sparklines and summary counts |
| `/health-monitor/module-health` | GET | Infrastructure health (DB connection, scheduler status) |
| `/health-monitor/{id}` | GET | Single monitor with sparkline |
| `/health-monitor/{id}` | PATCH | Update monitor configuration |
| `/health-monitor/{id}/trigger` | POST | Manually trigger a health check run |
| `/health-monitor/{id}/heal-log` | GET | Heal audit trail (paginated, default 20) |

## Built-in Checks

### API Liveness (`api_liveness`)

Verifies the API server is responding by hitting `GET /health/simple`.

| Setting | Default |
|---------|---------|
| Schedule | `*/5 * * * *` (every 5 minutes) |
| Endpoint | `http://localhost:8000/health/simple` |
| Timeout | 5 seconds |
| Healing | Yes — kills uvicorn, restarts, verifies response |

**Heal behavior:**
1. Sends `SIGTERM` to all uvicorn processes
2. Waits 2 seconds for graceful shutdown
3. Spawns new uvicorn process (`--host 0.0.0.0 --port 8000 --workers 2`)
4. Waits 3 seconds, verifies the API responds with HTTP 200

### S3 Storage Connectivity (`s3_connectivity`)

Checks that all enabled S3 buckets are reachable via `head_bucket`.

| Setting | Default |
|---------|---------|
| Schedule | `*/10 * * * *` (every 10 minutes) |
| Timeout | 10 seconds |
| Healing | No |

Tests each enabled bucket individually and reports `pass_count/fail_count` per bucket. Also updates the circuit breaker state for each bucket (`s3_{bucket_name}`).

## Configuration

Each monitor has configurable settings that can be updated via `PATCH /health-monitor/{id}`:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `enabled` | boolean | `true` | Enable/disable the monitor |
| `cron_expression` | string | `*/5 * * * *` | 5-field cron schedule |
| `consecutive_failure_threshold` | int | `3` | Failures before healing triggers |
| `heal_cooldown_seconds` | int | `300` | Minimum seconds between heal attempts |
| `max_heals_per_hour` | int | `5` | Maximum heal attempts per rolling hour |
| `config_overrides` | object | `{}` | Check-specific settings (endpoint, timeout, etc.) |

### Example: Update Monitor Configuration

```bash
curl -X PATCH http://192.168.1.18:8000/health-monitor/1 \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"cron_expression": "*/2 * * * *", "consecutive_failure_threshold": 5}'
```

## Quick Start

### Check All Monitors

```bash
curl http://192.168.1.18:8000/health-monitor \
  -H "Authorization: Bearer <token>"
```

Response:
```json
{
  "monitors": [
    {
      "monitor": {
        "id": 1,
        "check_key": "api_liveness",
        "display_name": "API Liveness",
        "enabled": true,
        "cron_expression": "*/5 * * * *",
        "current_status": "passing",
        "consecutive_failures": 0,
        "last_run_at": "2026-02-19T06:30:00Z"
      },
      "sparkline": [
        {"bucket_start": "2026-02-17T06:30:00Z", "status": "no_data", "pass_count": 0, "fail_count": 0},
        {"bucket_start": "2026-02-17T07:00:00Z", "status": "pass", "pass_count": 2, "fail_count": 0}
      ],
      "uptime_percentage": 98.5
    }
  ],
  "summary": {"passing": 2, "failing": 0, "unknown": 0, "paused": 0}
}
```

### Trigger Manual Check

```bash
curl -X POST http://192.168.1.18:8000/health-monitor/1/trigger \
  -H "Authorization: Bearer <token>"
```

Response:
```json
{
  "monitor_id": 1,
  "check_key": "api_liveness",
  "result": "pass",
  "message": "API responded 200 in 26ms",
  "duration_ms": 26,
  "pass_count": 1,
  "fail_count": 0,
  "details": {"status_code": 200}
}
```

### View Heal Log

```bash
curl http://192.168.1.18:8000/health-monitor/1/heal-log?limit=10 \
  -H "Authorization: Bearer <token>"
```

Response:
```json
{
  "entries": [
    {
      "id": 1,
      "monitor_id": 1,
      "attempted_at": "2026-02-19T05:55:00Z",
      "action": "heal_api_liveness",
      "status": "success",
      "details": {"message": "API restarted and responding"},
      "error_message": null
    }
  ],
  "total_count": 1
}
```

## Self-Healing Flow

When a check fails, the system follows this flow:

1. **Increment failures** — `consecutive_failures` counter goes up by 1, status set to `failing`
2. **Check threshold** — If `consecutive_failures >= consecutive_failure_threshold` (default 3), proceed to heal
3. **Check cooldown** — If `last_heal_at` is within `heal_cooldown_seconds` (default 300s), skip
4. **Check rate limit** — If `heal_count_this_hour >= max_heals_per_hour` (default 5), skip and log as `SKIPPED`
5. **Execute heal** — Call `check.heal(config_overrides)`
6. **Record outcome** — Log to `health_heal_log` table with `SUCCESS`, `FAILURE`, or `SKIPPED` status
7. **Reset on success** — If heal succeeds, `consecutive_failures` resets to 0 and status returns to `passing`

## Sparkline

The 48-hour sparkline divides time into 96 half-hour buckets. Each bucket aggregates all check events within that window:

| Status | Color | Meaning |
|--------|-------|---------|
| `pass` | Green | All checks in bucket passed |
| `fail` | Red | All checks in bucket failed |
| `mixed` | Yellow | Bucket has both passes and failures |
| `no_data` | Gray | No checks ran in this bucket |

Events older than 72 hours are automatically pruned every 6 hours.

## Prometheus Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `catalyst_health_check_total` | Counter | `check_key`, `result` | Total check executions |
| `catalyst_health_heal_total` | Counter | `check_key`, `status` | Total heal attempts |
| `catalyst_health_check_duration_seconds` | Histogram | `check_key` | Check execution duration |
| `catalyst_health_monitor_status` | Gauge | `check_key` | Current status (1=passing, 0=failing, -1=unknown) |

## UI

The Health Monitor is accessible from **Configurations > Health Monitor** in the Catalyst UI.

### Monitor Card

Each monitor displays:
- Status indicator (green/red/yellow dot) with status badge
- Uptime percentage
- Enable/disable toggle
- Manual trigger (play) button
- 48-hour sparkline bar chart
- Expandable details: schedule, thresholds, heal log

The UI auto-refreshes every 30 seconds.

## Database Schema

All tables are in the Supabase App DB (port 5433).

### `health_monitors`

| Column | Type | Description |
|--------|------|-------------|
| `id` | BIGSERIAL | Primary key |
| `check_key` | VARCHAR(100) | Unique key matching Python check class |
| `display_name` | VARCHAR(255) | Human-readable name |
| `description` | TEXT | Description shown in UI |
| `enabled` | BOOLEAN | Whether the monitor runs on schedule |
| `cron_expression` | VARCHAR(100) | 5-field cron schedule |
| `consecutive_failure_threshold` | INT | Failures before healing |
| `heal_cooldown_seconds` | INT | Minimum seconds between heals |
| `max_heals_per_hour` | INT | Hourly heal rate limit |
| `config_overrides` | JSONB | Check-specific config |
| `current_status` | monitor_status | `passing`, `failing`, `unknown`, `paused` |
| `consecutive_failures` | INT | Current consecutive failure count |
| `last_run_at` | TIMESTAMPTZ | Last check execution time |
| `last_heal_at` | TIMESTAMPTZ | Last heal attempt time |

### `health_monitor_events`

| Column | Type | Description |
|--------|------|-------------|
| `id` | BIGSERIAL | Primary key |
| `monitor_id` | BIGINT | FK to `health_monitors` |
| `result` | monitor_event_result | `pass` or `fail` |
| `ran_at` | TIMESTAMPTZ | When the check ran |
| `duration_ms` | INT | Execution time in milliseconds |
| `message` | TEXT | Human-readable result |
| `details` | JSONB | Structured result data |
| `pass_count` | INT | Sub-checks that passed |
| `fail_count` | INT | Sub-checks that failed |

### `health_heal_log`

| Column | Type | Description |
|--------|------|-------------|
| `id` | BIGSERIAL | Primary key |
| `monitor_id` | BIGINT | FK to `health_monitors` |
| `attempted_at` | TIMESTAMPTZ | When the heal was attempted |
| `action` | VARCHAR(100) | Heal action name |
| `status` | heal_action_status | `success`, `failure`, `skipped` |
| `details` | JSONB | Heal result details |
| `error_message` | TEXT | Error message on failure |

## Adding a New Check

1. Create a new file in `core/health_monitor/checks/`:

```python
from core.health_monitor.base_check import BaseHealthCheck, CheckOutcome
from core.health_monitor.registry import register_check

@register_check
class MyNewCheck(BaseHealthCheck):
    check_key = "my_new_check"

    def run(self, config_overrides: dict) -> CheckOutcome:
        timeout = config_overrides.get("timeout_seconds", 5)
        # ... perform check ...
        return CheckOutcome(
            passed=True,
            message="All good",
            duration_ms=42,
        )

    def heal(self, config_overrides: dict) -> tuple[bool, str]:
        # Optional: implement self-healing
        # ... repair action ...
        return (True, "Repaired successfully")
```

2. Add a seed row to `docker/supabase/init/17-health-monitor-schema.sql`:

```sql
INSERT INTO health_monitors (check_key, display_name, description, cron_expression, config_overrides)
VALUES ('my_new_check', 'My New Check', 'Description here', '*/5 * * * *', '{}')
ON CONFLICT (check_key) DO NOTHING;
```

3. For existing deployments, insert the row directly:

```sql
INSERT INTO health_monitors (check_key, display_name, description, cron_expression, config_overrides)
VALUES ('my_new_check', 'My New Check', 'Description here', '*/5 * * * *', '{}');
```

The check is auto-discovered at runtime via the `@register_check` decorator — no manual registration needed.

## Feature Flag

The health monitor scheduler is gated by the `health_monitor_enabled` feature flag. When disabled, the scheduler does not start, but the API endpoints remain available for manual triggers and viewing history.

```bash
# Check flag status
curl http://192.168.1.18:8000/config/v2/flags/health_monitor_enabled \
  -H "Authorization: Bearer <token>"
```

## Project Structure

```
core/health_monitor/
├── __init__.py
├── base_check.py           # BaseHealthCheck abstract class + CheckOutcome
├── registry.py             # @register_check decorator + auto-discovery
├── runner.py               # HealthMonitorRunner (execute + heal coordination)
├── scheduler.py            # APScheduler integration + event pruning
├── metrics.py              # Prometheus counters/histograms/gauges
└── checks/
    ├── __init__.py
    ├── api_liveness.py     # API liveness check with uvicorn restart healing
    └── s3_connectivity.py  # S3 bucket connectivity check

core/health_monitor_repository.py   # Data access layer (Supabase App DB)
models/health_monitor.py            # Pydantic models and enums
api/routes/health_monitor.py        # FastAPI routes (/health-monitor)

docker/supabase/init/17-health-monitor-schema.sql  # DB schema + seed data

ui/src/components/health-monitor/
├── health-monitor-tab.tsx  # Main container with auto-refresh
├── monitor-row.tsx         # Expandable monitor card
├── uptime-sparkline.tsx    # 96-bar sparkline visualization
└── index.ts                # Barrel exports

ui/src/lib/health-monitor-api.ts    # Typed API client
ui/src/types/health-monitor.ts      # TypeScript interfaces

tests/unit/test_health_monitor.py   # Unit tests
ui/src/lib/__tests__/health-monitor-api.test.ts  # Frontend tests
```
