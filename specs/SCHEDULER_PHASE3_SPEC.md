# Scheduler Phase 3: Background Execution with Dramatiq

## Overview

Implement background job execution for the Catalyst Scheduler using Dramatiq with PostgreSQL as the message broker. This enables scheduled jobs to run automatically based on their cron expressions without blocking the API.

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                            Catalyst AI Datalake                              │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  ┌───────────────────┐                      ┌───────────────────┐          │
│  │      FastAPI      │                      │   Dramatiq Worker │          │
│  │                   │                      │                   │          │
│  │  - REST API       │   Queue Jobs         │  - Poll queue     │          │
│  │  - Job CRUD       │─────────────────────▶│  - Execute jobs   │          │
│  │  - Manual trigger │                      │  - Update status  │          │
│  │  - UI backend     │                      │  - Handle retries │          │
│  └─────────┬─────────┘                      └─────────┬─────────┘          │
│            │                                          │                     │
│            │         ┌───────────────────┐            │                     │
│            │         │    Scheduler      │            │                     │
│            │         │    (APScheduler)  │            │                     │
│            │         │                   │            │                     │
│            │         │  - Cron trigger   │────────────┘                     │
│            │         │  - Queue due jobs │                                  │
│            │         └─────────┬─────────┘                                  │
│            │                   │                                            │
│            └───────────────────┼────────────────────────────────────────┐   │
│                                ▼                                        │   │
│                      ┌───────────────────┐                              │   │
│                      │    PostgreSQL     │                              │   │
│                      │    (Supabase)     │                              │   │
│                      │                   │                              │   │
│                      │  - scheduled_jobs │◀─────────────────────────────┘   │
│                      │  - job_executions │                                  │
│                      │  - dramatiq_queue │ (new)                            │
│                      └───────────────────┘                                  │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Components

### 1. Dramatiq Broker (PostgreSQL)

Use `dramatiq-pg` to store task queue in PostgreSQL.

**New Table**: `dramatiq_queue`
```sql
CREATE TABLE IF NOT EXISTS dramatiq_queue (
    id BIGSERIAL PRIMARY KEY,
    queue_name VARCHAR(255) NOT NULL DEFAULT 'default',
    message_id UUID NOT NULL UNIQUE,
    message_data JSONB NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    scheduled_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    retries INTEGER DEFAULT 0
);

CREATE INDEX idx_dramatiq_queue_status ON dramatiq_queue(status, queue_name);
CREATE INDEX idx_dramatiq_queue_scheduled ON dramatiq_queue(scheduled_at) WHERE status = 'pending';
```

### 2. Cron Scheduler (APScheduler)

Lightweight scheduler that checks for due jobs and queues them.

```python
# core/scheduler/cron_scheduler.py

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

class CronScheduler:
    """Polls scheduled_jobs table and queues due jobs."""

    def __init__(self, check_interval: int = 60):
        self.scheduler = BackgroundScheduler()
        self.check_interval = check_interval

    def start(self):
        self.scheduler.add_job(
            self._check_due_jobs,
            trigger=IntervalTrigger(seconds=self.check_interval),
            id='check_due_jobs',
            replace_existing=True
        )
        self.scheduler.start()

    def _check_due_jobs(self):
        """Find jobs where next_run_at <= NOW() and queue them."""
        due_jobs = self._get_due_jobs()
        for job in due_jobs:
            execute_job.send(str(job.id))
            self._update_next_run(job)
```

### 3. Dramatiq Actors (Task Handlers)

```python
# core/scheduler/tasks.py

import dramatiq
from dramatiq_pg import PostgresBroker

broker = PostgresBroker(database_url=DATABASE_URL)
dramatiq.set_broker(broker)

@dramatiq.actor(
    max_retries=3,
    min_backoff=1000,
    max_backoff=60000,
    time_limit=3600000,  # 1 hour
)
def execute_job(job_id: str):
    """Execute a scheduled job."""
    repo = SchedulerRepository(DATABASE_URL)
    job = repo.get_job(UUID(job_id))

    if not job:
        return

    # Create execution record
    execution = repo.create_execution(
        job_id=job.id,
        trigger_type=TriggerType.SCHEDULED
    )

    try:
        # Start execution
        repo.start_execution(execution.id)

        # Route to appropriate handler
        result = execute_job_by_type(job)

        # Mark success
        repo.complete_execution(
            execution.id,
            status=ExecutionStatus.SUCCESS,
            output=result
        )

    except Exception as e:
        # Mark failure
        repo.complete_execution(
            execution.id,
            status=ExecutionStatus.FAILED,
            error_message=str(e)
        )
        raise  # Re-raise for Dramatiq retry logic
```

### 4. Job Type Executors

```python
# core/scheduler/executors.py

def execute_job_by_type(job: Job) -> dict:
    """Route job to appropriate executor."""

    if job.job_type == JobType.QUERY:
        return execute_query_job(job)
    elif job.job_type == JobType.PIPELINE:
        return execute_pipeline_job(job)
    elif job.job_type == JobType.INGESTION:
        return execute_ingestion_job(job)
    elif job.job_type == JobType.SCRIPT:
        return execute_script_job(job)
    else:
        raise ValueError(f"Unknown job type: {job.job_type}")


def execute_query_job(job: Job) -> dict:
    """Execute a SQL query job."""
    from core.query import QueryEngine

    sql = job.config.get("sql")
    target_table = job.config.get("target_table")

    engine = QueryEngine()
    result = engine.execute(sql)

    if target_table:
        # Write results to table
        engine.write_to_table(result, target_table)

    return {
        "rows_affected": result.row_count,
        "target_table": target_table
    }


def execute_pipeline_job(job: Job) -> dict:
    """Execute a wrangling pipeline job."""
    from core.polars_wrangling import PipelineExecutor

    source_table = job.config.get("source_table")
    operations = job.config.get("operations", [])
    target_table = job.config.get("target_table")

    executor = PipelineExecutor()
    result = executor.run(source_table, operations, target_table)

    return {
        "rows_processed": result.row_count,
        "target_table": target_table
    }


def execute_ingestion_job(job: Job) -> dict:
    """Execute an ingestion job."""
    from core.ingestion import IngestFromAPI, IngestFromFile

    source_type = job.config.get("source_type")
    target_table = job.config.get("target_table")

    if source_type == "api":
        ingester = IngestFromAPI(
            url=job.config.get("source_url"),
            headers=job.config.get("headers", {}),
            json_path=job.config.get("json_path")
        )
    else:
        ingester = IngestFromFile(
            path=job.config.get("source_path")
        )

    result = ingester.ingest(target_table)

    return {
        "rows_ingested": result.row_count,
        "target_table": target_table
    }


def execute_script_job(job: Job) -> dict:
    """Execute a Python or SQL script job."""
    language = job.config.get("language", "python")
    code = job.config.get("code")

    if language == "sql":
        from core.query import QueryEngine
        engine = QueryEngine()
        result = engine.execute(code)
        return {"rows_affected": result.row_count}

    elif language == "python":
        # Sandboxed Python execution
        from core.sandbox import PythonSandbox
        sandbox = PythonSandbox()
        result = sandbox.execute(code, job.config.get("parameters", {}))
        return {"output": result}

    else:
        raise ValueError(f"Unsupported language: {language}")
```

## File Structure

```
core/
├── scheduler/
│   ├── __init__.py
│   ├── broker.py           # Dramatiq broker configuration
│   ├── tasks.py            # Dramatiq actors (@dramatiq.actor)
│   ├── executors.py        # Job type execution logic
│   ├── cron_scheduler.py   # APScheduler for cron polling
│   └── worker.py           # Worker entry point
├── scheduler_repository.py # (existing) Database operations
└── ...

scripts/
├── start_scheduler.py      # Start cron scheduler + Dramatiq worker
└── ...
```

## Database Changes

### New Table: `dramatiq_queue`

```sql
-- Add to docker/supabase/init/01-catalyst-app-schema.sql

CREATE TABLE IF NOT EXISTS dramatiq_queue (
    id BIGSERIAL PRIMARY KEY,
    queue_name VARCHAR(255) NOT NULL DEFAULT 'default',
    message_id UUID NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    message_data JSONB NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'completed', 'failed')),
    priority INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    scheduled_at TIMESTAMPTZ DEFAULT NOW(),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    retries INTEGER DEFAULT 0,
    max_retries INTEGER DEFAULT 3,
    error_message TEXT,
    worker_id VARCHAR(255)
);

CREATE INDEX idx_dramatiq_queue_pending ON dramatiq_queue(queue_name, scheduled_at)
    WHERE status = 'pending';
CREATE INDEX idx_dramatiq_queue_status ON dramatiq_queue(status);
CREATE INDEX idx_dramatiq_queue_message_id ON dramatiq_queue(message_id);

COMMENT ON TABLE dramatiq_queue IS 'Dramatiq task queue backed by PostgreSQL';
```

## Dependencies

Add to `requirements.txt`:
```
dramatiq>=1.15.0
dramatiq-pg>=0.11.0
apscheduler>=3.10.0
```

## Configuration

### Environment Variables

```bash
# .env

# Scheduler settings
SCHEDULER_ENABLED=true
SCHEDULER_CHECK_INTERVAL=60        # Seconds between cron checks
SCHEDULER_WORKER_PROCESSES=2       # Number of worker processes
SCHEDULER_WORKER_THREADS=10        # Threads per worker
SCHEDULER_DEFAULT_TIMEOUT=3600     # Default job timeout (seconds)
SCHEDULER_MAX_RETRIES=3            # Default max retries
```

### Scheduler Config Model

```python
# config/settings.py

class SchedulerSettings(BaseModel):
    enabled: bool = True
    check_interval: int = 60
    worker_processes: int = 2
    worker_threads: int = 10
    default_timeout: int = 3600
    max_retries: int = 3
```

## Running the Scheduler

### Development

```bash
# Terminal 1: Start API server
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000

# Terminal 2: Start scheduler worker
python3 -m dramatiq core.scheduler.tasks --processes 2 --threads 10
```

### Production (Docker)

```yaml
# docker-compose.yml

services:
  api:
    build: .
    command: uvicorn api.main:app --host 0.0.0.0 --port 8000
    # ...

  scheduler-worker:
    build: .
    command: python -m dramatiq core.scheduler.tasks --processes 2 --threads 10
    environment:
      - DATABASE_URL=${APP_DB_URI}
    depends_on:
      - supabase-db
    restart: unless-stopped
    deploy:
      replicas: 2  # Scale workers horizontally
```

### Systemd Service

```ini
# /etc/systemd/system/catalyst-scheduler.service

[Unit]
Description=Catalyst Scheduler Worker
After=network.target postgresql.service

[Service]
Type=simple
User=catalyst
WorkingDirectory=/opt/catalyst
Environment=DATABASE_URL=postgresql://...
ExecStart=/opt/catalyst/venv/bin/python -m dramatiq core.scheduler.tasks --processes 2 --threads 10
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

## API Changes

### Update Manual Trigger Endpoint

```python
# api/routes/scheduler.py

@router.post("/jobs/{job_id}/trigger", response_model=JobExecution)
def trigger_job(
    job_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_scheduler_enabled),
):
    """Manually trigger a job execution."""
    repo = get_repository()

    job = repo.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    # Create execution record with PENDING status
    execution = repo.create_execution(
        job_id=job_id,
        trigger_type=TriggerType.MANUAL,
        triggered_by=user.id if is_auth_enabled() else None
    )

    # Queue the job for background execution
    from core.scheduler.tasks import execute_job
    execute_job.send(str(job_id), str(execution.id))

    return execution
```

### New Endpoint: Worker Status

```python
@router.get("/workers")
def get_worker_status(
    _: None = Depends(require_scheduler_enabled),
):
    """Get status of scheduler workers."""
    # Query dramatiq_queue for active workers
    repo = get_repository()
    return {
        "workers": repo.get_active_workers(),
        "queue_depth": repo.get_queue_depth(),
        "running_jobs": repo.get_running_jobs_count()
    }
```

## Monitoring

### Health Check Updates

```python
# api/routes/scheduler.py

@router.get("/health", response_model=SchedulerHealth)
def scheduler_health():
    """Check Scheduler module health."""
    repo = get_repository()

    return SchedulerHealth(
        status="healthy" if repo.health_check() else "unhealthy",
        database="connected" if repo.health_check() else "disconnected",
        feature_enabled=is_scheduler_enabled(),
        scheduler_paused=repo.get_scheduler_state().is_paused,
        total_jobs=repo.get_job_count(),
        enabled_jobs=repo.get_enabled_job_count(),
        pending_executions=repo.get_pending_execution_count(),
        # New fields
        queue_depth=repo.get_queue_depth(),
        active_workers=repo.get_active_worker_count(),
        jobs_last_hour=repo.get_jobs_completed_last_hour()
    )
```

### Prometheus Metrics

```python
# core/scheduler/metrics.py

from prometheus_client import Counter, Gauge, Histogram

# Counters
jobs_queued_total = Counter(
    'catalyst_scheduler_jobs_queued_total',
    'Total jobs queued',
    ['job_type']
)

jobs_completed_total = Counter(
    'catalyst_scheduler_jobs_completed_total',
    'Total jobs completed',
    ['job_type', 'status']
)

# Gauges
queue_depth = Gauge(
    'catalyst_scheduler_queue_depth',
    'Current queue depth'
)

active_workers = Gauge(
    'catalyst_scheduler_active_workers',
    'Number of active workers'
)

# Histograms
job_duration_seconds = Histogram(
    'catalyst_scheduler_job_duration_seconds',
    'Job execution duration',
    ['job_type'],
    buckets=[1, 5, 10, 30, 60, 300, 600, 1800, 3600]
)
```

## Error Handling

### Retry Strategy

```python
@dramatiq.actor(
    max_retries=3,
    min_backoff=1000,      # 1 second
    max_backoff=300000,    # 5 minutes
    retry_when=should_retry
)
def execute_job(job_id: str, execution_id: str):
    ...

def should_retry(retries: int, exception: Exception) -> bool:
    """Determine if job should be retried."""
    # Don't retry validation errors
    if isinstance(exception, (ValueError, ValidationError)):
        return False

    # Don't retry if max retries exceeded
    if retries >= 3:
        return False

    # Retry transient errors
    return True
```

### Dead Letter Queue

```python
# Handle permanently failed jobs
@dramatiq.actor(queue_name="dead-letters")
def handle_dead_letter(job_id: str, execution_id: str, error: str):
    """Handle jobs that failed all retries."""
    repo = SchedulerRepository(DATABASE_URL)

    # Mark execution as permanently failed
    repo.complete_execution(
        UUID(execution_id),
        status=ExecutionStatus.FAILED,
        error_message=f"Permanently failed after retries: {error}"
    )

    # Optionally disable the job
    job = repo.get_job(UUID(job_id))
    if job and job.failure_count >= 10:
        repo.disable_job(job.id)
        # Send notification
        notify_job_disabled(job)
```

## Implementation Phases

### Phase 3A: Basic Execution (Week 1)
- [ ] Set up Dramatiq with PostgreSQL broker
- [ ] Implement `execute_job` actor
- [ ] Implement query job executor
- [ ] Update manual trigger to use queue
- [ ] Add worker health endpoint

### Phase 3B: Cron Scheduling (Week 2)
- [ ] Implement APScheduler cron poller
- [ ] Integrate with Dramatiq queue
- [ ] Handle timezone-aware scheduling
- [ ] Update `next_run_at` after execution

### Phase 3C: All Job Types (Week 3)
- [ ] Implement pipeline job executor
- [ ] Implement ingestion job executor
- [ ] Implement script job executor (sandboxed)
- [ ] Add job-specific configuration validation

### Phase 3D: Monitoring & Reliability (Week 4)
- [ ] Add Prometheus metrics
- [ ] Implement retry logic
- [ ] Add dead letter queue handling
- [ ] Update UI with execution progress
- [ ] Add worker status to health dashboard

## Testing

### Unit Tests

```python
# tests/scheduler/test_executors.py

def test_execute_query_job():
    job = Job(
        id=uuid4(),
        name="Test Query",
        job_type=JobType.QUERY,
        config={"sql": "SELECT 1 as value"},
        ...
    )

    result = execute_query_job(job)

    assert result["rows_affected"] == 1
```

### Integration Tests

```python
# tests/scheduler/test_tasks.py

def test_execute_job_actor(db_session):
    # Create a test job
    job = create_test_job(db_session, job_type=JobType.QUERY)

    # Execute synchronously for testing
    execute_job(str(job.id))

    # Verify execution was recorded
    executions = get_job_executions(job.id)
    assert len(executions) == 1
    assert executions[0].status == ExecutionStatus.SUCCESS
```

## Security Considerations

1. **Script Execution Sandbox**: Python scripts run in isolated environment
2. **SQL Injection**: Use parameterized queries in query executor
3. **Resource Limits**: Enforce timeout and memory limits per job
4. **Secret Management**: Job configs with secrets stored encrypted
5. **Network Isolation**: Workers can be isolated from external network

## Rollback Plan

If issues arise:
1. Stop scheduler workers: `systemctl stop catalyst-scheduler`
2. Jobs remain in database, no data loss
3. Manual triggers still work via API
4. Re-enable after fixes: `systemctl start catalyst-scheduler`
