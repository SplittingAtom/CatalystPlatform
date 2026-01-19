# Workload Scheduler

## Overview

A centralized scheduling service for running automated workloads across all Catalyst modules. The scheduler manages cron-based job execution for data transformation pipelines, ingestion jobs, scheduled queries, and custom scripts. It provides a unified interface for scheduling, monitoring, and managing all automated data operations.

## Goals

1. **Unified Scheduling**: Single service for all workload types across modules
2. **Cron-based Triggers**: Standard cron expressions for flexible scheduling
3. **Dependency Management**: Define execution order and dependencies between jobs
4. **Monitoring & Alerting**: Track job status, failures, and send notifications
5. **Resource Management**: Control concurrency and prioritization
6. **Audit Trail**: Complete history of job executions

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              Scheduler Service                               │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐              │
│  │  Job Registry   │  │  Cron Engine    │  │  Executor Pool  │              │
│  │                 │  │                 │  │                 │              │
│  │  - Pipelines    │  │  - Parse cron   │  │  - Workers      │              │
│  │  - Ingestions   │  │  - Next run     │  │  - Concurrency  │              │
│  │  - Queries      │  │  - Trigger jobs │  │  - Retries      │              │
│  │  - Scripts      │  │                 │  │                 │              │
│  └────────┬────────┘  └────────┬────────┘  └────────┬────────┘              │
│           │                    │                    │                        │
│           └────────────────────┼────────────────────┘                        │
│                                │                                             │
│                    ┌───────────▼───────────┐                                │
│                    │    Job Queue (Redis)   │                                │
│                    └───────────────────────┘                                │
└─────────────────────────────────────────────────────────────────────────────┘
                                │
        ┌───────────────────────┼───────────────────────┐
        ▼                       ▼                       ▼
┌───────────────┐       ┌───────────────┐       ┌───────────────┐
│   Wrangling   │       │   Ingestion   │       │     Query     │
│   Pipelines   │       │     Jobs      │       │    Reports    │
└───────────────┘       └───────────────┘       └───────────────┘
```

## Workload Types

### 1. Wrangling Pipelines

Execute saved visual pipeline transformations.

```json
{
  "type": "pipeline",
  "config": {
    "pipeline_id": "uuid-of-saved-pipeline",
    "parameters": {
      "date_filter": "{{ execution_date }}"
    }
  }
}
```

### 2. Ingestion Jobs

Scheduled data imports from files or APIs.

```json
{
  "type": "ingestion",
  "config": {
    "source_type": "api",
    "source_url": "https://api.example.com/data",
    "headers": { "Authorization": "Bearer {{ secrets.api_key }}" },
    "json_path": "data.records",
    "target_table": "app.bronze.api_data",
    "mode": "append"
  }
}
```

### 3. Query Reports

Execute SQL queries and export results.

```json
{
  "type": "query",
  "config": {
    "sql": "SELECT region, SUM(revenue) FROM sales.gold.summary GROUP BY region",
    "output": {
      "type": "table",
      "target": "reports.gold.regional_summary",
      "mode": "overwrite"
    }
  }
}
```

### 4. Custom Scripts

Run arbitrary Python scripts for complex operations.

```json
{
  "type": "script",
  "config": {
    "script_path": "/scripts/custom_etl.py",
    "arguments": ["--date", "{{ execution_date }}"],
    "timeout_seconds": 3600
  }
}
```

## Data Model

### Database Schema

```sql
-- Scheduled jobs registry
CREATE TABLE scheduled_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    description TEXT,

    -- Job definition
    workload_type VARCHAR(50) NOT NULL,  -- 'pipeline', 'ingestion', 'query', 'script'
    config JSONB NOT NULL,

    -- Schedule
    schedule_cron VARCHAR(100) NOT NULL,
    schedule_timezone VARCHAR(50) DEFAULT 'UTC',

    -- State
    enabled BOOLEAN DEFAULT TRUE,
    next_run_at TIMESTAMP,
    last_run_at TIMESTAMP,
    last_run_status VARCHAR(20),

    -- Resource limits
    priority INTEGER DEFAULT 5,           -- 1 (highest) to 10 (lowest)
    timeout_seconds INTEGER DEFAULT 3600,
    max_retries INTEGER DEFAULT 3,
    retry_delay_seconds INTEGER DEFAULT 60,

    -- Dependencies (optional)
    depends_on UUID[],                    -- Jobs that must complete first

    -- Notifications
    notify_on_failure BOOLEAN DEFAULT TRUE,
    notify_on_success BOOLEAN DEFAULT FALSE,
    notification_channels TEXT[],         -- 'email:user@example.com', 'slack:#channel'

    -- Metadata
    tags TEXT[],
    created_by VARCHAR(255),
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX idx_jobs_enabled ON scheduled_jobs(enabled, next_run_at);
CREATE INDEX idx_jobs_type ON scheduled_jobs(workload_type);
CREATE INDEX idx_jobs_tags ON scheduled_jobs USING GIN(tags);

-- Job execution history
CREATE TABLE job_executions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id UUID REFERENCES scheduled_jobs(id) ON DELETE CASCADE,

    -- Execution details
    started_at TIMESTAMP NOT NULL,
    completed_at TIMESTAMP,
    status VARCHAR(20) NOT NULL,         -- 'pending', 'running', 'success', 'failed', 'cancelled', 'timeout'
    triggered_by VARCHAR(50) NOT NULL,   -- 'scheduler', 'manual', 'dependency', 'api'

    -- Results
    rows_affected INTEGER,
    output_location VARCHAR(500),
    error_message TEXT,
    error_stack TEXT,

    -- Metrics
    duration_ms INTEGER,
    memory_used_mb INTEGER,

    -- Logs
    execution_log TEXT,

    -- Retry tracking
    attempt_number INTEGER DEFAULT 1,
    parent_execution_id UUID              -- Links retry to original execution
);

CREATE INDEX idx_executions_job ON job_executions(job_id, started_at DESC);
CREATE INDEX idx_executions_status ON job_executions(status);
CREATE INDEX idx_executions_time ON job_executions(started_at DESC);

-- Job dependencies tracking
CREATE TABLE job_dependencies (
    job_id UUID REFERENCES scheduled_jobs(id) ON DELETE CASCADE,
    depends_on_job_id UUID REFERENCES scheduled_jobs(id) ON DELETE CASCADE,
    required_status VARCHAR(20) DEFAULT 'success',  -- 'success', 'any'
    PRIMARY KEY (job_id, depends_on_job_id)
);

-- Notification templates
CREATE TABLE notification_templates (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    channel_type VARCHAR(50) NOT NULL,   -- 'email', 'slack', 'webhook'
    template JSONB NOT NULL,
    created_at TIMESTAMP DEFAULT NOW()
);
```

### TypeScript Interfaces

```typescript
interface ScheduledJob {
  id: string;
  name: string;
  description?: string;

  // Job definition
  workload_type: 'pipeline' | 'ingestion' | 'query' | 'script';
  config: PipelineConfig | IngestionConfig | QueryConfig | ScriptConfig;

  // Schedule
  schedule_cron: string;
  schedule_timezone: string;
  enabled: boolean;
  next_run_at?: string;
  last_run_at?: string;
  last_run_status?: ExecutionStatus;

  // Resource limits
  priority: number;
  timeout_seconds: number;
  max_retries: number;
  retry_delay_seconds: number;

  // Dependencies
  depends_on?: string[];

  // Notifications
  notify_on_failure: boolean;
  notify_on_success: boolean;
  notification_channels: string[];

  // Metadata
  tags: string[];
  created_by?: string;
  created_at: string;
  updated_at: string;
}

interface JobExecution {
  id: string;
  job_id: string;
  started_at: string;
  completed_at?: string;
  status: ExecutionStatus;
  triggered_by: 'scheduler' | 'manual' | 'dependency' | 'api';

  rows_affected?: number;
  output_location?: string;
  error_message?: string;

  duration_ms?: number;
  attempt_number: number;
}

type ExecutionStatus = 'pending' | 'running' | 'success' | 'failed' | 'cancelled' | 'timeout';
```

## API Endpoints

### Job Management

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/scheduler/jobs` | List all scheduled jobs |
| `GET` | `/scheduler/jobs/{id}` | Get job details |
| `POST` | `/scheduler/jobs` | Create new scheduled job |
| `PUT` | `/scheduler/jobs/{id}` | Update job |
| `DELETE` | `/scheduler/jobs/{id}` | Delete job |
| `POST` | `/scheduler/jobs/{id}/enable` | Enable job |
| `POST` | `/scheduler/jobs/{id}/disable` | Disable job |

### Job Execution

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/scheduler/jobs/{id}/run` | Trigger immediate execution |
| `GET` | `/scheduler/jobs/{id}/executions` | Get execution history |
| `GET` | `/scheduler/executions/{id}` | Get execution details |
| `POST` | `/scheduler/executions/{id}/cancel` | Cancel running execution |
| `GET` | `/scheduler/executions/{id}/logs` | Stream execution logs |

### Scheduler Control

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/scheduler/status` | Scheduler health and stats |
| `POST` | `/scheduler/pause` | Pause all scheduling |
| `POST` | `/scheduler/resume` | Resume scheduling |
| `GET` | `/scheduler/queue` | View pending executions |

### Request/Response Examples

**Create Scheduled Job**:
```json
POST /scheduler/jobs
{
  "name": "Daily Customer ETL",
  "description": "Transform raw customer data to silver layer",
  "workload_type": "pipeline",
  "config": {
    "pipeline_id": "550e8400-e29b-41d4-a716-446655440000"
  },
  "schedule_cron": "0 6 * * *",
  "schedule_timezone": "America/New_York",
  "priority": 3,
  "timeout_seconds": 1800,
  "max_retries": 2,
  "notify_on_failure": true,
  "notification_channels": ["email:data-team@company.com"],
  "tags": ["etl", "customers", "daily"]
}
```

**Response**:
```json
{
  "id": "123e4567-e89b-12d3-a456-426614174000",
  "name": "Daily Customer ETL",
  "workload_type": "pipeline",
  "schedule_cron": "0 6 * * *",
  "next_run_at": "2024-01-20T06:00:00Z",
  "enabled": true,
  "created_at": "2024-01-19T14:30:00Z",
  ...
}
```

**Trigger Manual Run**:
```json
POST /scheduler/jobs/{id}/run
{
  "parameters": {
    "date_override": "2024-01-15"
  },
  "skip_dependencies": false
}
```

**Get Execution Logs** (streaming):
```
GET /scheduler/executions/{id}/logs?follow=true

Content-Type: text/event-stream

data: {"timestamp": "2024-01-19T14:30:01Z", "level": "INFO", "message": "Starting pipeline execution"}
data: {"timestamp": "2024-01-19T14:30:02Z", "level": "INFO", "message": "Loading source table: sales.bronze.customers"}
data: {"timestamp": "2024-01-19T14:30:15Z", "level": "INFO", "message": "Filter applied: 1,543 rows remaining"}
...
```

## UI Components

### Scheduler Tab (Main View)

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  Scheduler                                           [+ New Job] [⏸ Pause]  │
├─────────────────────────────────────────────────────────────────────────────┤
│  Filter: [All Types ▼] [All Tags ▼] [Search...              ]              │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  ┌─ Jobs ─────────────────────────────────────────────────────────────────┐ │
│  │ ☑ Daily Customer ETL          pipeline   0 6 * * *    ● Success  6:00  │ │
│  │ ☑ Hourly API Ingestion        ingestion  0 * * * *    ● Running  14:00 │ │
│  │ ☑ Weekly Sales Report         query      0 9 * * 1    ● Success  Mon   │ │
│  │ ☐ Legacy Migration (disabled) script     0 2 * * *    ○ Disabled       │ │
│  └────────────────────────────────────────────────────────────────────────┘ │
│                                                                             │
│  ┌─ Upcoming Runs ────────────────────────────────────────────────────────┐ │
│  │ 15:00  Hourly API Ingestion                                    [Run ▶] │ │
│  │ 16:00  Hourly API Ingestion                                    [Run ▶] │ │
│  │ 06:00  Daily Customer ETL                                      [Run ▶] │ │
│  └────────────────────────────────────────────────────────────────────────┘ │
│                                                                             │
│  ┌─ Recent Executions ────────────────────────────────────────────────────┐ │
│  │ 14:00  Hourly API Ingestion   ● Running     2m 15s    [Logs] [Cancel]  │ │
│  │ 13:00  Hourly API Ingestion   ● Success     1m 42s    [Logs]           │ │
│  │ 06:00  Daily Customer ETL     ● Success     8m 23s    [Logs]           │ │
│  │ 05:55  Nightly Cleanup        ✗ Failed      0m 12s    [Logs] [Retry]   │ │
│  └────────────────────────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Job Configuration Dialog

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  Create Scheduled Job                                              [✕]     │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  Name:        [Daily Customer ETL                              ]           │
│  Description: [Transform raw customer data to silver layer     ]           │
│                                                                             │
│  ┌─ Workload ───────────────────────────────────────────────────────────┐  │
│  │ Type: (●) Pipeline  ( ) Ingestion  ( ) Query  ( ) Script            │  │
│  │                                                                       │  │
│  │ Pipeline: [Clean Customer Data              ▼] [Edit Pipeline]       │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
│  ┌─ Schedule ───────────────────────────────────────────────────────────┐  │
│  │ Cron: [0] [6] [*] [*] [*]    At 06:00 every day                     │  │
│  │       min hr  day mon dow                                            │  │
│  │                                                                       │  │
│  │ Timezone: [America/New_York                 ▼]                       │  │
│  │ Next 5 runs: Jan 20 06:00, Jan 21 06:00, Jan 22 06:00, ...          │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
│  ┌─ Advanced ───────────────────────────────────────────────────────────┐  │
│  │ Priority:      [3    ▼]  (1=highest, 10=lowest)                     │  │
│  │ Timeout:       [30   ] minutes                                       │  │
│  │ Retries:       [2    ] attempts                                      │  │
│  │ Retry delay:   [60   ] seconds                                       │  │
│  │                                                                       │  │
│  │ Dependencies:  [Select jobs...                            ▼]         │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
│  ┌─ Notifications ──────────────────────────────────────────────────────┐  │
│  │ ☑ Notify on failure    ☐ Notify on success                          │  │
│  │ Channels: [email:data-team@company.com                    ] [+]      │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
│  Tags: [etl] [customers] [daily] [+]                                       │
│                                                                             │
│                                            [Cancel]  [Save Job]            │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Execution Detail View

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  ← Back    Daily Customer ETL - Execution #1234                            │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  Status: ● Success                Started: Jan 19, 2024 06:00:00 EST       │
│  Duration: 8m 23s                 Completed: Jan 19, 2024 06:08:23 EST     │
│  Triggered by: Scheduler          Attempt: 1 of 3                          │
│                                                                             │
│  ┌─ Results ────────────────────────────────────────────────────────────┐  │
│  │ Rows processed: 125,432                                               │  │
│  │ Rows output: 118,765                                                  │  │
│  │ Output table: sales.silver.customers_clean                           │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
│  ┌─ Execution Log ──────────────────────────────────────────────────────┐  │
│  │ 06:00:00 INFO  Starting pipeline execution                           │  │
│  │ 06:00:01 INFO  Loading source table: sales.bronze.customers          │  │
│  │ 06:00:15 INFO  Source loaded: 125,432 rows                           │  │
│  │ 06:00:16 INFO  Applying filter: email IS NOT NULL                    │  │
│  │ 06:01:42 INFO  Filter complete: 118,765 rows remaining               │  │
│  │ 06:01:43 INFO  Applying transformation: normalize_names              │  │
│  │ 06:05:12 INFO  Transformation complete                               │  │
│  │ 06:05:13 INFO  Writing to: sales.silver.customers_clean              │  │
│  │ 06:08:22 INFO  Write complete: 118,765 rows                          │  │
│  │ 06:08:23 INFO  Pipeline execution completed successfully             │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
│                                         [Download Log]  [Re-run Job]       │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Scheduler Engine

### Core Components

#### 1. Cron Parser

Parse and evaluate cron expressions with timezone support.

```python
from croniter import croniter
from datetime import datetime
import pytz

def get_next_run(cron_expr: str, timezone: str = 'UTC') -> datetime:
    tz = pytz.timezone(timezone)
    now = datetime.now(tz)
    cron = croniter(cron_expr, now)
    return cron.get_next(datetime)
```

#### 2. Job Queue

Redis-based job queue for reliable execution.

```python
from redis import Redis
from rq import Queue

redis_conn = Redis()
scheduler_queue = Queue('scheduler', connection=redis_conn)

def enqueue_job(job: ScheduledJob) -> str:
    """Enqueue a job for execution."""
    return scheduler_queue.enqueue(
        execute_job,
        job.id,
        job_timeout=job.timeout_seconds,
        retry=Retry(max=job.max_retries, interval=job.retry_delay_seconds)
    ).id
```

#### 3. Executor

Job execution engine with type-specific handlers.

```python
class JobExecutor:
    def __init__(self):
        self.handlers = {
            'pipeline': PipelineHandler(),
            'ingestion': IngestionHandler(),
            'query': QueryHandler(),
            'script': ScriptHandler(),
        }

    def execute(self, job: ScheduledJob) -> ExecutionResult:
        handler = self.handlers[job.workload_type]
        return handler.execute(job.config)
```

#### 4. Scheduler Loop

Main loop that checks for due jobs.

```python
async def scheduler_loop():
    while True:
        # Find jobs due for execution
        due_jobs = await db.fetch("""
            SELECT * FROM scheduled_jobs
            WHERE enabled = TRUE
            AND next_run_at <= NOW()
            ORDER BY priority, next_run_at
        """)

        for job in due_jobs:
            # Check dependencies
            if await dependencies_satisfied(job):
                # Enqueue for execution
                await enqueue_job(job)

                # Update next run time
                next_run = get_next_run(job.schedule_cron, job.schedule_timezone)
                await db.execute("""
                    UPDATE scheduled_jobs
                    SET next_run_at = $1
                    WHERE id = $2
                """, next_run, job.id)

        await asyncio.sleep(10)  # Check every 10 seconds
```

## Implementation Phases

### Phase 1: Core Infrastructure (Week 1-2)

1. **Database Schema**
   - Create scheduled_jobs and job_executions tables
   - Migration scripts

2. **Basic API**
   - CRUD endpoints for jobs
   - Manual trigger endpoint
   - Execution history endpoint

3. **Scheduler Engine**
   - Cron parser integration
   - Basic scheduler loop
   - Job queue with Redis/RQ

4. **Pipeline Integration**
   - Connect to existing wrangling pipeline execution
   - Execution logging

### Phase 2: UI & Monitoring (Week 3)

1. **Scheduler Tab UI**
   - Job list view
   - Job creation dialog with cron builder
   - Upcoming runs preview

2. **Execution Monitoring**
   - Execution history view
   - Log viewer
   - Cancel running jobs

3. **Status Dashboard**
   - Success/failure rates
   - Execution duration trends
   - Active jobs count

### Phase 3: Advanced Features (Week 4)

1. **Ingestion Jobs**
   - Scheduled API imports
   - File-based ingestion scheduling

2. **Query Jobs**
   - SQL query scheduling
   - Output to table or file

3. **Dependencies**
   - Job dependency graph
   - Dependency-based triggering
   - Circular dependency detection

### Phase 4: Notifications & Polish (Week 5)

1. **Notifications**
   - Email notifications
   - Slack integration (optional)
   - Webhook support

2. **Resource Management**
   - Concurrency limits
   - Priority-based scheduling
   - Queue management

3. **Admin Controls**
   - Pause/resume scheduler
   - Bulk operations
   - Job templates

## Dependencies

### Backend

```
# requirements.txt additions
croniter>=2.0.0        # Cron expression parsing
redis>=5.0.0           # Job queue backend
rq>=1.15.0             # Redis Queue for job execution
rq-scheduler>=0.13.0   # Scheduled job support for RQ
pytz>=2024.1           # Timezone support
```

### Frontend

```json
{
  "cronstrue": "^2.50.0",           // Human-readable cron descriptions
  "react-cron-generator": "^2.0.0"  // Cron expression builder UI
}
```

### Infrastructure

- **Redis**: Job queue backend (can use existing if available, or add to docker-compose)

```yaml
# docker-compose.yml addition
services:
  redis:
    image: redis:7-alpine
    container_name: catalyst-redis
    ports:
      - "6379:6379"
    volumes:
      - redis_data:/data
```

## Security Considerations

1. **Secret Management**: Job configs may contain sensitive data (API keys)
   - Store secrets separately, reference by name
   - Mask secrets in logs and UI

2. **Script Execution**: Custom scripts pose security risks
   - Run in sandboxed environment
   - Limit file system access
   - Resource quotas (CPU, memory, time)

3. **Access Control** (Future)
   - Job ownership
   - Permission levels (view, edit, execute)
   - Audit logging

## Monitoring & Alerts

### Metrics (Prometheus)

```python
# Scheduler metrics
scheduler_jobs_total = Gauge('scheduler_jobs_total', 'Total scheduled jobs', ['type', 'enabled'])
scheduler_executions_total = Counter('scheduler_executions_total', 'Total executions', ['type', 'status'])
scheduler_execution_duration = Histogram('scheduler_execution_duration_seconds', 'Execution duration', ['type'])
scheduler_queue_size = Gauge('scheduler_queue_size', 'Jobs waiting in queue')
```

### Health Checks

- Scheduler loop is running
- Redis connection healthy
- Worker processes active
- No stuck jobs (running > timeout)

## Success Metrics

1. **Reliability**: 99.9% scheduled job trigger success
2. **Performance**: 95% of jobs complete within expected duration
3. **User Adoption**: 20+ scheduled jobs within 60 days
4. **Alerting**: <5 minutes to notification on failure

## Open Questions

1. Should we support event-based triggers (file arrival, table update)?
2. How should we handle timezone changes (DST transitions)?
3. Should jobs be versioned (rollback to previous config)?
4. Multi-tenant scheduling (resource isolation)?

## Related Documents

- `wrangling-visual-pipeline.md` - Pipeline definition and execution
- `CLAUDE.md` - Platform architecture overview
