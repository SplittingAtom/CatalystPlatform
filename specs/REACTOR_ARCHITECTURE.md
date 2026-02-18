# Remote Reactor Architecture

## Overview

Remote Reactors are stateless worker services that process data workloads dispatched from the Catalyst API. They operate as "factories" - receiving work packages, executing transformations, and returning results exclusively through Catalyst APIs.

## Design Principles

1. **API-Only Communication** - Reactors never access databases or storage directly
2. **Stateless Workers** - No local state; all state managed by Catalyst API
3. **Push Model** - Catalyst dispatches work to reactors (not pull/polling)
4. **Location Agnostic** - Can run anywhere with network access to Catalyst API
5. **Horizontally Scalable** - Add more reactors to increase throughput

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         Catalyst AI Datalake                                 │
│                                                                             │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                         Catalyst API                                 │   │
│  │                                                                      │   │
│  │  ┌──────────────┐  ┌──────────────┐  ┌──────────────────────────┐  │   │
│  │  │  Scheduler   │  │  Dispatcher  │  │  Workload Manager        │  │   │
│  │  │              │  │              │  │                          │  │   │
│  │  │ - Cron eval  │─▶│ - Select     │─▶│ - Package workload       │  │   │
│  │  │ - Due jobs   │  │   reactor   │  │ - Track execution        │  │   │
│  │  │ - Manual     │  │ - Health     │  │ - Store results          │  │   │
│  │  │   triggers   │  │   routing    │  │ - Handle timeouts        │  │   │
│  │  └──────────────┘  └──────────────┘  └──────────────────────────┘  │   │
│  │                                                                      │   │
│  │  ┌──────────────────────────────────────────────────────────────┐   │   │
│  │  │                    Reactor Registry                          │   │   │
│  │  │  - Registered reactors    - Capabilities (CPU, GPU, memory)  │   │   │
│  │  │  - Health status           - Current load                     │   │   │
│  │  │  - Last heartbeat          - Supported job types              │   │   │
│  │  └──────────────────────────────────────────────────────────────┘   │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                    ┌─────────────────┼─────────────────┐
                    │                 │                 │
                    ▼                 ▼                 ▼
          ┌─────────────────┐ ┌─────────────────┐ ┌─────────────────┐
          │ Remote Reactor │ │ Remote Reactor │ │ Remote Reactor │
          │ (On-prem VM)    │ │ (K8s Pod)       │ │ (Edge device)   │
          │                 │ │                 │ │                 │
          │ ┌─────────────┐ │ │ ┌─────────────┐ │ │ ┌─────────────┐ │
          │ │ HTTP Server │ │ │ │ HTTP Server │ │ │ │ HTTP Server │ │
          │ │ :9100       │ │ │ │ :9100       │ │ │ │ :9100       │ │
          │ └─────────────┘ │ │ └─────────────┘ │ │ └─────────────┘ │
          │                 │ │                 │ │                 │
          │ ┌─────────────┐ │ │ ┌─────────────┐ │ │ ┌─────────────┐ │
          │ │ Polars      │ │ │ │ Polars      │ │ │ │ Polars      │ │
          │ │ DuckDB      │ │ │ │ DuckDB      │ │ │ │ DuckDB      │ │
          │ │ PyArrow     │ │ │ │ PyArrow     │ │ │ │ PyArrow     │ │
          │ └─────────────┘ │ │ └─────────────┘ │ │ └─────────────┘ │
          └─────────────────┘ └─────────────────┘ └─────────────────┘
```

## Reactor Service

### Registration

Reactors register with Catalyst on startup and send periodic heartbeats:

```python
# POST /api/reactors/register
{
    "reactor_id": "reactor-abc123",           # Unique ID (generated or configured)
    "name": "k8s-worker-01",                # Human-readable name
    "endpoint": "http://10.0.1.50:9100",    # Callback URL for work dispatch
    "capabilities": {
        "job_types": ["query", "pipeline", "ingestion"],
        "max_concurrent_jobs": 4,
        "max_memory_mb": 8192,
        "has_gpu": false,
        "tags": ["production", "us-east"]
    },
    "version": "1.0.0"
}

# Response
{
    "registered": true,
    "reactor_id": "reactor-abc123",
    "heartbeat_interval_seconds": 30,
    "api_token": "ext_abc123..."            # Token for reactor→API calls
}
```

### Heartbeat

```python
# POST /api/reactors/{reactor_id}/heartbeat
{
    "status": "idle",                       # idle, busy, draining
    "current_jobs": 1,
    "memory_used_mb": 2048,
    "cpu_percent": 45.2,
    "jobs_completed": 127,
    "jobs_failed": 3,
    "uptime_seconds": 86400
}
```

### Work Dispatch (API → Reactor)

Catalyst pushes workloads to reactors via HTTP POST:

```python
# POST http://{reactor_endpoint}/workloads
{
    "workload_id": "wl-789xyz",
    "execution_id": "exec-456def",          # Links to job_executions table
    "job_type": "pipeline",
    "priority": "normal",                   # low, normal, high, critical
    "timeout_seconds": 3600,

    # Data retrieval instructions
    "input": {
        "type": "table",
        "source": "baseball.bronze.batting",
        "filters": {"year": {"gte": 2000}}, # Optional pre-filter
        "columns": ["player_id", "year", "team", "hits", "at_bats"],
        "limit": null                        # null = all rows
    },

    # Operations to perform
    "operations": [
        {"op": "filter", "column": "at_bats", "condition": "gt", "value": 100},
        {"op": "derive", "name": "avg", "expression": "hits / at_bats"},
        {"op": "sort", "column": "avg", "descending": true},
        {"op": "limit", "count": 100}
    ],

    # Output instructions
    "output": {
        "type": "table",                    # table, return, both
        "target": "baseball.silver.top_batters",
        "mode": "overwrite"                 # overwrite, append
    },

    # Callback for status updates
    "callback_url": "http://catalyst:8000/api/reactors/callback",
    "api_token": "ext_abc123..."
}
```

### Reactor Response

Immediate acknowledgment:
```python
# Response to POST /workloads
{
    "accepted": true,
    "workload_id": "wl-789xyz",
    "estimated_duration_seconds": 120
}
```

### Progress Updates (Reactor → API)

```python
# POST {callback_url}/progress
{
    "workload_id": "wl-789xyz",
    "execution_id": "exec-456def",
    "reactor_id": "reactor-abc123",
    "status": "running",
    "progress_percent": 45,
    "rows_processed": 450000,
    "current_operation": "derive",
    "message": "Computing batting average"
}
```

### Completion (Reactor → API)

```python
# POST {callback_url}/complete
{
    "workload_id": "wl-789xyz",
    "execution_id": "exec-456def",
    "reactor_id": "reactor-abc123",
    "status": "success",                    # success, failed, timeout, cancelled
    "started_at": "2024-01-15T10:30:00Z",
    "completed_at": "2024-01-15T10:32:15Z",
    "duration_ms": 135000,

    "result": {
        "rows_processed": 1000000,
        "rows_output": 100,
        "output_written": true,
        "target_table": "baseball.silver.top_batters",

        # If output.type == "return" or "both", include data
        "data": {
            "schema": [...],
            "rows": [...]                   # Arrow IPC or JSON
        }
    },

    "metrics": {
        "peak_memory_mb": 1024,
        "cpu_seconds": 45.2
    }
}
```

### Failure Response

```python
# POST {callback_url}/complete
{
    "workload_id": "wl-789xyz",
    "execution_id": "exec-456def",
    "reactor_id": "reactor-abc123",
    "status": "failed",
    "error": {
        "code": "SCHEMA_MISMATCH",
        "message": "Column 'batting_avg' not found in source table",
        "operation_index": 2,
        "details": {
            "available_columns": ["player_id", "year", "hits", "at_bats"]
        }
    },
    "partial_result": null,
    "retryable": false
}
```

## Data Flow

### Option A: Data Included in Workload (Small datasets)

```
┌──────────┐                      ┌──────────┐
│ Catalyst │  POST /workloads     │ Reactor │
│   API    │  {input: {data:...}} │          │
│          │─────────────────────▶│          │
│          │                      │ Process  │
│          │  POST /complete      │          │
│          │◀─────────────────────│          │
│          │  {result: {data:...}}│          │
└──────────┘                      └──────────┘
```

### Option B: Reactor Fetches Data (Large datasets)

```
┌──────────┐                           ┌──────────┐
│ Catalyst │  POST /workloads          │ Reactor │
│   API    │  {input: {source:...}}    │          │
│          │──────────────────────────▶│          │
│          │                           │          │
│          │  GET /data/baseball...    │          │
│          │◀──────────────────────────│ Fetch    │
│          │  {data: [...]}            │          │
│          │                           │ Process  │
│          │  POST /tables/write       │          │
│          │◀──────────────────────────│ Write    │
│          │                           │          │
│          │  POST /complete           │          │
│          │◀──────────────────────────│          │
└──────────┘                           └──────────┘
```

### Option C: Streaming (Very large datasets)

```
┌──────────┐                           ┌──────────┐
│ Catalyst │  POST /workloads          │ Reactor │
│   API    │──────────────────────────▶│          │
│          │                           │          │
│          │  GET /data/stream/...     │          │
│          │◀─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─│ Stream   │
│          │  Arrow IPC chunks         │ Process  │
│          │─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─▶│          │
│          │                           │          │
│          │  POST /data/stream/write  │          │
│          │◀─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─│ Stream   │
│          │  Arrow IPC chunks         │ Write    │
│          │─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─▶│          │
│          │                           │          │
│          │  POST /complete           │          │
│          │◀──────────────────────────│          │
└──────────┘                           └──────────┘
```

## Reactor Implementation

### Minimal Reactor (Python)

```python
# reactor/main.py

from fastapi import FastAPI, BackgroundTasks
from pydantic import BaseModel
import httpx
import polars as pl

app = FastAPI()
catalyst_client: httpx.AsyncClient = None

class Workload(BaseModel):
    workload_id: str
    execution_id: str
    job_type: str
    input: dict
    operations: list[dict]
    output: dict
    callback_url: str
    api_token: str
    timeout_seconds: int = 3600

@app.on_event("startup")
async def startup():
    global catalyst_client
    catalyst_client = httpx.AsyncClient(timeout=300)
    await register_with_catalyst()

@app.post("/workloads")
async def receive_workload(workload: Workload, background_tasks: BackgroundTasks):
    """Receive and process a workload."""
    background_tasks.add_task(process_workload, workload)
    return {"accepted": True, "workload_id": workload.workload_id}

async def process_workload(workload: Workload):
    """Execute the workload and report results."""
    try:
        # 1. Fetch input data from Catalyst API
        df = await fetch_data(workload)

        # 2. Apply operations
        df = apply_operations(df, workload.operations)

        # 3. Write output if needed
        if workload.output["type"] in ("table", "both"):
            await write_output(workload, df)

        # 4. Report success
        await report_completion(workload, "success", df)

    except Exception as e:
        await report_completion(workload, "failed", error=str(e))

async def fetch_data(workload: Workload) -> pl.DataFrame:
    """Fetch data from Catalyst API."""
    headers = {"Authorization": f"Bearer {workload.api_token}"}

    response = await catalyst_client.post(
        f"{workload.callback_url.rsplit('/', 1)[0]}/query/sql",
        headers=headers,
        json={"sql": f"SELECT * FROM {workload.input['source']}"}
    )
    data = response.json()
    return pl.DataFrame(data["data"])

def apply_operations(df: pl.DataFrame, operations: list[dict]) -> pl.DataFrame:
    """Apply transformation operations."""
    for op in operations:
        if op["op"] == "filter":
            df = df.filter(pl.col(op["column"]) > op["value"])
        elif op["op"] == "derive":
            df = df.with_columns(eval(f"pl.col('{op['expression']}')").alias(op["name"]))
        elif op["op"] == "sort":
            df = df.sort(op["column"], descending=op.get("descending", False))
        elif op["op"] == "limit":
            df = df.head(op["count"])
        # ... more operations
    return df

async def write_output(workload: Workload, df: pl.DataFrame):
    """Write results back to Catalyst."""
    headers = {"Authorization": f"Bearer {workload.api_token}"}

    await catalyst_client.post(
        f"{workload.callback_url.rsplit('/', 1)[0]}/tables/{workload.output['target']}/write",
        headers=headers,
        json={
            "data": df.to_dict(),
            "mode": workload.output["mode"]
        }
    )

async def report_completion(workload: Workload, status: str, df: pl.DataFrame = None, error: str = None):
    """Report workload completion to Catalyst."""
    headers = {"Authorization": f"Bearer {workload.api_token}"}

    payload = {
        "workload_id": workload.workload_id,
        "execution_id": workload.execution_id,
        "status": status,
    }

    if status == "success":
        payload["result"] = {"rows_output": len(df) if df is not None else 0}
    else:
        payload["error"] = {"message": error}

    await catalyst_client.post(
        f"{workload.callback_url}/complete",
        headers=headers,
        json=payload
    )
```

### Running the Reactor

```bash
# Start reactor
CATALYST_API_URL=http://catalyst:8000 \
REACTOR_ID=exec-$(hostname) \
REACTOR_PORT=9100 \
python -m uvicorn reactor.main:app --host 0.0.0.0 --port 9100
```

## Database Schema

### New Tables

```sql
-- Reactor registry
CREATE TABLE reactors (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    reactor_id VARCHAR(255) UNIQUE NOT NULL,
    name VARCHAR(255) NOT NULL,
    endpoint VARCHAR(500) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'draining', 'offline', 'unhealthy')),
    capabilities JSONB NOT NULL DEFAULT '{}',
    version VARCHAR(50),

    -- Health tracking
    last_heartbeat_at TIMESTAMPTZ,
    current_jobs INTEGER DEFAULT 0,
    memory_used_mb INTEGER,
    cpu_percent NUMERIC(5,2),

    -- Stats
    jobs_completed INTEGER DEFAULT 0,
    jobs_failed INTEGER DEFAULT 0,

    -- Metadata
    registered_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_reactors_status ON reactors(status);
CREATE INDEX idx_reactors_heartbeat ON reactors(last_heartbeat_at);

-- Workload tracking
CREATE TABLE workloads (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workload_id VARCHAR(255) UNIQUE NOT NULL,
    execution_id UUID REFERENCES job_executions(id),
    reactor_id UUID REFERENCES reactors(id),

    status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'dispatched', 'running', 'success', 'failed', 'timeout', 'cancelled')),

    -- Workload definition
    job_type VARCHAR(50) NOT NULL,
    priority VARCHAR(20) DEFAULT 'normal',
    input JSONB NOT NULL,
    operations JSONB NOT NULL DEFAULT '[]',
    output JSONB NOT NULL,

    -- Timing
    created_at TIMESTAMPTZ DEFAULT NOW(),
    dispatched_at TIMESTAMPTZ,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    timeout_at TIMESTAMPTZ,
    duration_ms INTEGER,

    -- Results
    result JSONB,
    error JSONB,
    metrics JSONB,

    -- Progress
    progress_percent INTEGER DEFAULT 0,
    rows_processed BIGINT DEFAULT 0,
    current_operation VARCHAR(100)
);

CREATE INDEX idx_workloads_status ON workloads(status);
CREATE INDEX idx_workloads_reactor ON workloads(reactor_id);
CREATE INDEX idx_workloads_execution ON workloads(execution_id);
CREATE INDEX idx_workloads_timeout ON workloads(timeout_at) WHERE status IN ('dispatched', 'running');
```

## API Endpoints (Catalyst)

### Reactor Management

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/reactors/register` | Register new reactor |
| GET | `/reactors` | List all reactors |
| GET | `/reactors/{id}` | Get reactor details |
| POST | `/reactors/{id}/heartbeat` | Reactor heartbeat |
| POST | `/reactors/{id}/drain` | Mark reactor as draining |
| DELETE | `/reactors/{id}` | Deregister reactor |

### Workload Callbacks

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/reactors/callback/progress` | Workload progress update |
| POST | `/reactors/callback/complete` | Workload completion |

### Internal Dispatch (used by scheduler)

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/workloads/dispatch` | Create and dispatch workload |
| GET | `/workloads` | List workloads |
| GET | `/workloads/{id}` | Get workload status |
| POST | `/workloads/{id}/cancel` | Cancel workload |

## Dispatcher Logic

```python
# core/dispatcher.py

class WorkloadDispatcher:
    """Dispatches workloads to available reactors."""

    async def dispatch(self, job: Job, execution: JobExecution) -> Workload:
        """Select reactor and dispatch workload."""

        # 1. Build workload from job config
        workload = self._build_workload(job, execution)

        # 2. Select best reactor
        reactor = await self._select_reactor(workload)
        if not reactor:
            raise NoReactorAvailableError("No healthy reactors available")

        # 3. Send to reactor
        response = await self._send_to_reactor(reactor, workload)

        # 4. Track dispatch
        await self._record_dispatch(workload, reactor)

        return workload

    async def _select_reactor(self, workload: Workload) -> Optional[Reactor]:
        """Select best reactor for workload."""
        reactors = await self.repo.get_healthy_reactors()

        # Filter by capability
        capable = [
            e for e in reactors
            if workload.job_type in e.capabilities.get("job_types", [])
            and e.current_jobs < e.capabilities.get("max_concurrent_jobs", 1)
        ]

        if not capable:
            return None

        # Score by: priority affinity, current load, memory available
        return min(capable, key=lambda e: e.current_jobs / e.capabilities["max_concurrent_jobs"])
```

## Security

### Reactor Authentication

1. **Registration Token** - Reactors present a pre-shared token to register
2. **API Token** - Catalyst issues per-reactor tokens with limited scope
3. **Workload Token** - Short-lived token included in each workload for callbacks

### Token Scopes

| Token | Scope | Lifetime |
|-------|-------|----------|
| Registration | `reactor:register` | Configured by admin |
| Reactor API | `reactor:heartbeat`, `data:read`, `data:write` | 24 hours (auto-refresh) |
| Workload | `workload:{id}:callback` | Job timeout + buffer |

### Network Security

- Reactors should be on private network or VPN
- HTTPS required for all reactor↔API communication
- Workload data can be encrypted at rest on reactor

## Failure Handling

### Reactor Failures

```python
# Timeout monitor (runs in Catalyst)
async def check_workload_timeouts():
    """Check for timed-out workloads."""
    timed_out = await repo.get_timed_out_workloads()

    for workload in timed_out:
        # Mark as timed out
        await repo.complete_workload(workload.id, "timeout")

        # Mark reactor as unhealthy if multiple timeouts
        reactor = await repo.get_reactor(workload.reactor_id)
        if reactor.consecutive_timeouts > 3:
            await repo.mark_reactor_unhealthy(reactor.id)
```

### Retry Strategy

```python
# In dispatcher
if workload.status == "failed" and workload.retryable:
    if workload.retry_count < job.max_retries:
        # Re-dispatch to different reactor
        await self.dispatch(job, execution, exclude_reactor=workload.reactor_id)
```

## Monitoring

### Prometheus Metrics

```python
# Catalyst API
catalyst_reactors_total{status="active|offline|unhealthy"}
catalyst_workloads_dispatched_total{job_type, reactor}
catalyst_workloads_completed_total{job_type, status}
catalyst_workload_duration_seconds{job_type}
catalyst_reactor_queue_depth{reactor}

# Reactor
reactor_workloads_received_total
reactor_workloads_completed_total{status}
reactor_workload_duration_seconds
reactor_memory_used_bytes
reactor_cpu_usage_percent
```

## Implementation Phases

### Phase 1: Core Infrastructure
- [ ] Reactor registration and heartbeat endpoints
- [ ] Workload dispatch endpoint
- [ ] Callback endpoints (progress, complete)
- [ ] Basic dispatcher with round-robin selection

### Phase 2: Reactor Service
- [ ] Minimal Python reactor
- [ ] Data fetch via Catalyst API
- [ ] Basic operations (filter, sort, limit)
- [ ] Result write-back via API

### Phase 3: Scheduler Integration
- [ ] Connect scheduled jobs to dispatcher
- [ ] Timeout monitoring
- [ ] Retry logic
- [ ] UI updates for reactor status

### Phase 4: Advanced Features
- [ ] Streaming data transfer
- [ ] GPU reactor support
- [ ] Priority queuing
- [ ] Reactor affinity rules
