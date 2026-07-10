# Catalyst Event Hub Specification

**Status**: Draft
**Date**: 2026-02-15
**Infrastructure**: Valkey 7.2 (already deployed)

---

## 1. Overview

The Catalyst Event Hub is a centralized publish/subscribe system built on Valkey Streams that enables:

1. **Platform Events** — Structured notifications when things happen in Catalyst (table created, schema changed, job completed, policy updated)
2. **Human Persona Subscriptions** — Data Engineers, Data Shepherds, and Data Scientists receive relevant events through the UI, webhooks, or API polling
3. **AI Agent Event Consumption** — Agents subscribe to platform events to react autonomously (e.g., auto-profile new tables, trigger downstream pipelines)
4. **Agent-to-Agent Communication** — Agents coordinate work, delegate tasks, and share results through dedicated messaging channels

The Event Hub replaces the current pattern of write-only audit logs and file-based coordination with a real-time, persistent, replayable event infrastructure.

---

## 2. Why Valkey Streams

Valkey 7.2 is already running in the Catalyst stack (`valkey/valkey:7.2-alpine`). Streams provide:

| Capability | Benefit |
|------------|---------|
| **Persistent log** | Events survive restarts; consumers replay from any point |
| **Consumer groups** | Multiple agents share work on a stream without duplication |
| **Per-consumer tracking** | Each consumer tracks its own position independently |
| **Blocking reads** | Consumers wait efficiently for new events (no polling) |
| **Automatic ID generation** | Time-ordered IDs with millisecond precision |
| **Memory-efficient** | Radix tree storage; trim old events with `MAXLEN` or `MINID` |
| **Sub-millisecond latency** | Local Valkey instance, no network hops |

Valkey Streams are used for durable event storage and consumer group processing. Valkey Pub/Sub is used alongside Streams for low-latency real-time fanout to connected clients (SSE, WebSocket).

---

## 3. Event Architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│                         EVENT PRODUCERS                              │
│                                                                      │
│  Catalog Operations    Auth Events    Scheduler    Config Changes    │
│  Ingestion Pipeline    Query Engine   Reactors     AI Agents         │
└──────────────┬───────────────────────────────────────────────────────┘
               │
               ▼
┌──────────────────────────────────────────────────────────────────────┐
│                        VALKEY EVENT HUB                               │
│                                                                      │
│  ┌─────────────────────────────────────────────────────────────┐     │
│  │                    VALKEY STREAMS                            │     │
│  │                                                             │     │
│  │  events:catalog      events:auth        events:config       │     │
│  │  events:ingestion    events:query       events:scheduler    │     │
│  │  events:workloads    events:storage     events:system       │     │
│  │  agents:tasks        agents:status      agents:messages     │     │
│  └─────────────────────────────────────────────────────────────┘     │
│                                                                      │
│  ┌─────────────────────────────────────────────────────────────┐     │
│  │                    VALKEY PUB/SUB                            │     │
│  │           (real-time fanout for SSE/WebSocket)               │     │
│  └─────────────────────────────────────────────────────────────┘     │
│                                                                      │
│  ┌─────────────────────────────────────────────────────────────┐     │
│  │                  CONSUMER GROUPS                             │     │
│  │                                                             │     │
│  │  group:data-engineers    group:data-shepherds               │     │
│  │  group:data-scientists   group:ai-profiler                  │     │
│  │  group:ai-quality        group:ai-pipeline                  │     │
│  │  group:rust-flight       group:webhook-delivery             │     │
│  └─────────────────────────────────────────────────────────────┘     │
└──────────────────────────────────────────────────────────────────────┘
               │
               ▼
┌──────────────────────────────────────────────────────────────────────┐
│                        EVENT CONSUMERS                               │
│                                                                      │
│  UI (SSE)         Webhook Delivery     AI Agents (Consumer Groups)  │
│  Rust Flight      API Polling          Scheduler (Dependency Chains) │
└──────────────────────────────────────────────────────────────────────┘
```

---

## 4. Stream Topology

### 4.1 Platform Event Streams

| Stream Key | Events | Producers |
|------------|--------|-----------|
| `events:catalog` | namespace.created, namespace.dropped, namespace.updated, table.created, table.dropped, table.updated, domain.created, domain.dropped | CatalogAuditor |
| `events:schema` | column.added, column.dropped, column.renamed, column.updated, schema.evolved | CatalogAuditor |
| `events:ingestion` | ingestion.started, ingestion.completed, ingestion.failed, rows.deleted, rows.overwritten | Ingestion routes |
| `events:query` | query.executed, query.failed, query.slow | Query engine |
| `events:auth` | user.login, user.created, user.deleted, permission.denied, apikey.created, apikey.revoked | Auth middleware |
| `events:config` | flag.toggled, config.updated | Config repository |
| `events:scheduler` | job.scheduled, job.started, job.completed, job.failed, job.cancelled | Scheduler |
| `events:workloads` | workload.created, workload.dispatched, workload.completed, workload.failed, reactor.registered, reactor.unhealthy | Dispatcher, Reactors |
| `events:storage` | bucket.created, bucket.updated, compaction.completed | Storage manager |
| `events:system` | service.started, service.stopped, service.unhealthy, cache.invalidated | System monitors |

### 4.2 Agent Communication Streams

| Stream Key | Purpose |
|------------|---------|
| `agents:tasks` | Task assignments and claims (consumer group pattern) |
| `agents:results` | Task completion results and artifacts |
| `agents:messages` | Direct agent-to-agent messages (routed by `target_agent` field) |
| `agents:status` | Agent heartbeats, registration, capability announcements |

---

## 5. Event Envelope

Every event published to any stream follows this envelope structure:

```json
{
  "id": "auto-generated-by-valkey",
  "event_type": "table.created",
  "source": "catalog-service",
  "timestamp": "2026-02-15T14:30:00.000Z",
  "correlation_id": "req-abc-123",
  "actor": {
    "type": "user | service_account | agent",
    "id": "user-uuid-or-agent-id",
    "name": "jane.doe@company.com"
  },
  "subject": {
    "type": "table",
    "identifier": "baseball.mlb_raw.batting",
    "catalog": "baseball",
    "namespace": "mlb_raw"
  },
  "data": {
    "schema_fields": 12,
    "partition_spec": "year",
    "storage_tier": "bronze"
  },
  "metadata": {
    "module": "catalog",
    "access_level_required": "reader",
    "ttl_hours": 168
  }
}
```

### Field Definitions

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `event_type` | string | yes | Dot-notation event name |
| `source` | string | yes | Producing service/module |
| `timestamp` | ISO 8601 | yes | When the event occurred |
| `correlation_id` | string | yes | Request ID for tracing |
| `actor` | object | yes | Who/what caused the event |
| `subject` | object | yes | What the event is about |
| `data` | object | yes | Event-specific payload |
| `metadata.module` | string | yes | GBAC module for access control |
| `metadata.access_level_required` | string | yes | Minimum access level to receive this event |
| `metadata.ttl_hours` | integer | no | How long to retain (default: 168 = 7 days) |

---

## 6. Human Persona Use Cases

### 6.1 Data Engineer

**Role**: Builds and maintains data pipelines, manages table lifecycle, monitors ingestion.

**Subscriptions**:
- `events:catalog` — Know when tables are created/dropped across all catalogs
- `events:schema` — React to schema changes that may break pipelines
- `events:ingestion` — Monitor ingestion success/failure rates
- `events:scheduler` — Track scheduled job execution
- `events:workloads` — Monitor reactor health and workload distribution
- `events:storage` — Compaction events, bucket changes

**Delivery Channels**:
- **UI Activity Feed** — Real-time SSE stream in the Catalyst dashboard showing filtered events
- **Webhook** — POST to external systems (PagerDuty, Opsgenie) on `ingestion.failed` or `reactor.unhealthy`
- **Slack Integration** — Forward critical events to team channels

**Example Scenarios**:

| Scenario | Event | Reaction |
|----------|-------|----------|
| Schema drift detected | `column.dropped` on production table | Alert fires, engineer investigates before downstream breaks |
| Ingestion SLA breach | `ingestion.failed` after 3 retries | PagerDuty alert via webhook |
| New namespace created | `namespace.created` with tier=bronze | Engineer reviews naming convention, sets up pipeline |
| Compaction completed | `compaction.completed` | Engineer verifies file count reduction |

### 6.2 Data Shepherd

**Role**: Governs data quality, enforces naming conventions, manages access policies, monitors compliance.

**Subscriptions**:
- `events:catalog` — Approve/review new tables and namespaces
- `events:schema` — Enforce schema governance policies
- `events:auth` — Monitor permission changes, access patterns
- `events:config` — Track configuration and policy changes
- `events:ingestion` — Quality gate events

**Delivery Channels**:
- **UI Governance Dashboard** — Dedicated view showing events requiring review or approval
- **Daily Digest Email** — Summary of catalog changes, access events, policy violations
- **Approval Queue** — Events that trigger a review workflow (e.g., new table in Gold tier)

**Example Scenarios**:

| Scenario | Event | Reaction |
|----------|-------|----------|
| Unauthorized Gold table | `table.created` in Gold namespace | Shepherd reviews, may drop if no approval |
| Column rename in production | `column.renamed` on Gold table | Shepherd verifies downstream consumers notified |
| New user added to sensitive group | `user.created` + group assignment | Shepherd reviews access level appropriateness |
| Feature flag changed | `flag.toggled` (e.g., auth module) | Shepherd verifies change was authorized |
| Naming convention violation | `namespace.created` without tier suffix | AI agent flags; Shepherd decides action |

### 6.3 Data Scientist

**Role**: Explores data, runs queries, builds models, creates views and dashboards.

**Subscriptions**:
- `events:catalog` — Discover new datasets as they arrive
- `events:schema` — Know when tables they use change shape
- `events:query` — Track long-running query completion
- `events:ingestion` — Know when fresh data lands

**Delivery Channels**:
- **UI Notification Bell** — Non-intrusive alerts for subscribed topics
- **Notebook Integration** — Events available as a Python client library for reactive workflows
- **Watched Tables** — Subscribe to events on specific tables of interest

**Example Scenarios**:

| Scenario | Event | Reaction |
|----------|-------|----------|
| New dataset available | `table.created` in domain they follow | Scientist explores schema, starts analysis |
| Training data refreshed | `ingestion.completed` on watched table | Scientist re-runs model training pipeline |
| Query finished | `query.completed` (long-running) | Notification appears, scientist reviews results |
| Table schema expanded | `column.added` on table they query | Scientist considers new feature for model |

---

## 7. AI Agent Use Cases

### 7.1 Agent as Platform Event Consumer

AI agents subscribe to platform event streams via consumer groups, enabling autonomous reactions to system changes.

#### Auto-Profiler Agent

**Subscribes to**: `events:catalog` (consumer group: `ai-profiler`)
**Reacts to**: `table.created`, `ingestion.completed`
**Action**: Automatically profiles new or updated tables — row counts, column stats, null ratios, cardinality. Publishes results to `agents:results`.

```
Event: table.created (baseball.mlb_raw.batting)
  → Agent claims event from consumer group
  → Runs profiling query via Rust Flight
  → Publishes profile results to agents:results
  → Emits events:catalog table.profiled event
```

#### Schema Governance Agent

**Subscribes to**: `events:schema`, `events:catalog`
**Reacts to**: `column.added`, `column.dropped`, `namespace.created`, `table.created`
**Action**: Validates naming conventions, checks for PII column names, enforces tier rules.

```
Event: namespace.created (analytics.reports_raw)
  → Agent checks naming convention (raw → should be Bronze tier)
  → Verifies tier attribute matches suffix
  → If violation: publishes warning event to events:system
  → If critical: creates governance alert for Data Shepherd
```

#### Quality Monitor Agent

**Subscribes to**: `events:ingestion` (consumer group: `ai-quality`)
**Reacts to**: `ingestion.completed`
**Action**: Runs data quality checks — schema conformance, null thresholds, range validation, duplicate detection.

```
Event: ingestion.completed (sales.orders_raw.transactions, 50000 rows)
  → Agent runs quality suite
  → Publishes quality score to agents:results
  → If score < threshold: emits events:ingestion quality.failed
  → Data Engineer receives alert via webhook
```

#### Pipeline Trigger Agent

**Subscribes to**: `events:ingestion`, `events:scheduler`
**Reacts to**: `ingestion.completed`, `job.completed`
**Action**: Triggers downstream pipeline steps when upstream data lands. Enables event-driven ETL instead of time-based scheduling.

```
Event: ingestion.completed (baseball.mlb_raw.batting)
  → Agent checks dependency graph
  → Triggers: scheduler job "clean_batting" (raw → cleaned)
  → On job.completed: triggers "aggregate_batting" (cleaned → gold)
```

### 7.2 Agent-to-Agent Communication

Agents use dedicated streams for task delegation, coordination, and result sharing.

#### Task Assignment Pattern

A coordinating agent publishes a task to `agents:tasks`. Worker agents in a consumer group compete to claim it.

```
# Coordinator publishes task
XADD agents:tasks *
  task_id "task-uuid-001"
  task_type "profile_table"
  priority "normal"
  target "baseball.mlb_raw.batting"
  requesting_agent "pipeline-agent"
  deadline "2026-02-15T15:00:00Z"
  payload '{"include_histograms": true}'

# Worker agent claims via consumer group
XREADGROUP GROUP ai-profiler worker-1
  COUNT 1 BLOCK 5000
  STREAMS agents:tasks >

# Worker acknowledges after completion
XACK agents:tasks ai-profiler <message-id>
```

#### Result Publishing Pattern

After completing work, agents publish results that other agents or humans can consume.

```
XADD agents:results *
  task_id "task-uuid-001"
  agent_id "profiler-agent-1"
  status "completed"
  result_type "table_profile"
  subject "baseball.mlb_raw.batting"
  payload '{"row_count": 110000, "null_pct": {"player_id": 0.0, "salary": 12.3}}'
  duration_ms 2340
```

#### Agent Status and Discovery

Agents announce themselves and send heartbeats so the system knows what capabilities are available.

```
XADD agents:status *
  agent_id "profiler-agent-1"
  event "heartbeat"
  status "idle"
  capabilities '["profile_table", "column_stats", "histogram"]'
  last_task "task-uuid-001"
  uptime_seconds 3600
```

#### Direct Messaging Pattern

For targeted agent-to-agent communication, use the `agents:messages` stream with a `target_agent` field. Agents filter on their own ID.

```
XADD agents:messages *
  source_agent "governance-agent"
  target_agent "profiler-agent-1"
  message_type "request"
  correlation_id "conv-456"
  payload '{"action": "re-profile", "table": "baseball.mlb.batting", "reason": "schema change detected"}'
```

---

## 8. API Surface

### 8.1 REST Endpoints

```
POST   /events/v1/publish                    # Publish an event (internal + agent use)
GET    /events/v1/streams                     # List available streams
GET    /events/v1/streams/{stream}/events     # Read events (polling, with cursor)
POST   /events/v1/subscribe                   # Create a subscription (webhook or consumer group)
DELETE /events/v1/subscribe/{subscription_id} # Remove a subscription
GET    /events/v1/subscriptions               # List current user's subscriptions
GET    /events/v1/sse                         # SSE endpoint (real-time, filtered by query params)
```

### 8.2 SSE Endpoint

The UI and external clients connect via Server-Sent Events for real-time delivery.

```
GET /events/v1/sse?streams=events:catalog,events:schema&event_types=table.created,column.added

# Response (text/event-stream):
event: table.created
data: {"event_type":"table.created","subject":{"identifier":"baseball.mlb_raw.batting"},...}
id: 1708012200000-0

event: column.added
data: {"event_type":"column.added","subject":{"identifier":"baseball.mlb_raw.batting.ops"},...}
id: 1708012200100-0
```

### 8.3 Webhook Subscriptions

Users and agents register webhooks for offline delivery.

```json
POST /events/v1/subscribe
{
  "delivery": "webhook",
  "url": "https://hooks.example.com/catalyst",
  "streams": ["events:catalog", "events:ingestion"],
  "event_types": ["table.created", "ingestion.failed"],
  "secret": "whsec_...",
  "filters": {
    "subject.catalog": "baseball",
    "metadata.module": "catalog"
  }
}
```

Webhook delivery uses HMAC-SHA256 signatures (same pattern as the existing GoTrue webhook receiver):
```
POST https://hooks.example.com/catalyst
X-Webhook-Signature: sha256=<hmac>
X-Event-Type: table.created
X-Event-ID: 1708012200000-0
Content-Type: application/json

{ ...event envelope... }
```

### 8.4 Python Client (Internal SDK)

```python
from core.event_hub import EventHub, Event

hub = EventHub()  # connects to Valkey

# Publish
await hub.publish("events:catalog", Event(
    event_type="table.created",
    source="catalog-service",
    actor=Actor(type="user", id=user.id, name=user.email),
    subject=Subject(type="table", identifier="baseball.mlb_raw.batting"),
    data={"schema_fields": 12, "partition_spec": "year"},
))

# Subscribe (consumer group — for agents)
async for event in hub.subscribe(
    stream="events:catalog",
    group="ai-profiler",
    consumer="profiler-1",
):
    await handle_event(event)
    await hub.ack(event)

# Subscribe (simple read — for API endpoints)
events = await hub.read(
    stream="events:catalog",
    last_id="0",  # from beginning, or specific ID for cursor
    count=50,
)
```

### 8.5 Rust Client

The Rust Flight server subscribes to events via a Valkey client (`redis-rs` crate with `tokio` runtime):

```rust
// In rust-flight, subscribe to catalog and config events
let mut hub = EventHub::new(&valkey_url).await?;

// Consumer group for cache invalidation
hub.subscribe("events:catalog", "rust-flight", "instance-1", |event| {
    match event.event_type.as_str() {
        "table.created" | "table.dropped" | "schema.evolved" => {
            catalog_cache.invalidate(&event.subject.identifier);
        }
        _ => {}
    }
}).await?;

hub.subscribe("events:config", "rust-flight", "instance-1", |event| {
    if event.event_type == "flag.toggled" {
        config.reload().await;
    }
}).await?;
```

---

## 9. Access Control

Event subscriptions are gated by the existing GBAC permission model.

| Stream | Required Module | Required Access Level |
|--------|----------------|----------------------|
| `events:catalog` | `catalog` | `reader` |
| `events:schema` | `catalog` | `reader` |
| `events:ingestion` | `ingestion` | `reader` |
| `events:query` | `query` | `reader` |
| `events:auth` | `user_management` | `reader` |
| `events:config` | `configurations` | `reader` |
| `events:scheduler` | `scheduler` | `reader` |
| `events:workloads` | `scheduler` | `reader` |
| `events:storage` | `catalog` | `contributor` |
| `events:system` | `configurations` | `reader` |
| `agents:*` | — | Agent identity required (service account or AI agent token) |

When `auth_enabled` is false, all streams are accessible to all consumers.

Publishing to `events:*` streams is restricted to internal services and agents with `contributor` access to the relevant module. Publishing to `agents:*` streams requires a valid agent identity.

---

## 10. Stream Retention and Backpressure

### Retention Policy

| Stream Pattern | Max Length | Max Age | Rationale |
|----------------|-----------|---------|-----------|
| `events:catalog` | 10,000 | 30 days | Catalog changes are infrequent, high value |
| `events:schema` | 10,000 | 30 days | Schema history important for debugging |
| `events:auth` | 50,000 | 7 days | High volume, short-term relevance |
| `events:query` | 50,000 | 3 days | Very high volume, mostly monitoring |
| `events:ingestion` | 25,000 | 14 days | Pipeline debugging needs history |
| `events:config` | 5,000 | 90 days | Config changes are rare, audit-critical |
| `events:scheduler` | 25,000 | 14 days | Job execution history |
| `events:workloads` | 25,000 | 7 days | Workload tracking |
| `events:storage` | 5,000 | 30 days | Storage events are infrequent |
| `events:system` | 10,000 | 7 days | System health |
| `agents:tasks` | 10,000 | 3 days | Completed tasks age out quickly |
| `agents:results` | 25,000 | 7 days | Results referenced for a week |
| `agents:messages` | 10,000 | 1 day | Ephemeral coordination |
| `agents:status` | 5,000 | 1 day | Only latest heartbeats matter |

Trimming runs on a periodic background task (every 5 minutes) using `XTRIM <stream> MAXLEN ~ <limit>`. The `~` allows Valkey to optimize trimming by removing entries in bulk rather than one at a time.

### Backpressure

- Producers never block. `XADD` with `MAXLEN ~` ensures bounded memory.
- Consumer groups track pending entries. If a consumer has > 1,000 pending (unacknowledged) entries, the hub pauses delivery and emits a `events:system consumer.lagging` event.
- Dead consumers (no heartbeat for 5 minutes) have their pending entries reassigned via `XCLAIM`.

---

## 11. Observability

### Metrics (Prometheus)

| Metric | Type | Description |
|--------|------|-------------|
| `catalyst_events_published_total` | counter | Events published per stream and event_type |
| `catalyst_events_consumed_total` | counter | Events consumed per consumer group |
| `catalyst_events_pending_count` | gauge | Unacknowledged events per consumer group |
| `catalyst_events_lag_seconds` | gauge | Time between publish and consume |
| `catalyst_events_stream_length` | gauge | Current length of each stream |
| `catalyst_events_delivery_errors_total` | counter | Failed webhook deliveries |
| `catalyst_agents_active_count` | gauge | Agents with heartbeat in last 60s |

### Health Check

```
GET /events/v1/health

{
  "status": "healthy",
  "valkey_connected": true,
  "streams": {
    "events:catalog": {"length": 342, "groups": 3, "oldest": "2026-02-08T..."},
    "events:schema": {"length": 89, "groups": 2, "oldest": "2026-02-10T..."}
  },
  "consumers": {
    "ai-profiler": {"pending": 0, "consumers": 2, "last_delivery": "2026-02-15T..."},
    "webhook-delivery": {"pending": 3, "consumers": 1, "last_delivery": "2026-02-15T..."}
  }
}
```

---

## 12. Implementation Phases

### Phase 1: Core Infrastructure

- `EventHub` class wrapping Valkey Streams (publish, subscribe, ack, read)
- Event envelope model (Pydantic)
- Stream creation and retention management
- Instrument existing `CatalogAuditor` to publish to `events:catalog` and `events:schema`
- Health check endpoint
- Feature flag: `event_hub_enabled`

### Phase 2: API and UI Integration

- REST endpoints for event reading and subscription management
- SSE endpoint for real-time streaming to UI
- UI Activity Feed component showing filtered events
- UI Notification Bell for watched-table events
- Webhook subscription and delivery engine (with retry and HMAC signing)
- GBAC enforcement on stream access

### Phase 3: AI Agent Framework

- Agent registration and heartbeat protocol
- `agents:tasks` consumer group pattern
- `agents:results` publishing
- `agents:messages` routing
- Built-in agents: Auto-Profiler, Schema Governance, Quality Monitor
- Agent management UI (status, capabilities, task history)

### Phase 4: Advanced Patterns

- Event-driven pipeline triggers (replace time-based scheduling for dependent jobs)
- Rust Flight server Valkey subscription for cache invalidation
- Cross-agent workflow orchestration (multi-step pipelines with handoffs)
- Event replay and dead-letter handling
- Webhook delivery dashboard in UI

---

## 13. Database Schema

Subscriptions and webhook configurations are stored in the Supabase App DB (port 5433).

```sql
CREATE TABLE event_subscriptions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID REFERENCES users(id),
    delivery        VARCHAR(20) NOT NULL,  -- 'sse', 'webhook', 'consumer_group'
    streams         TEXT[] NOT NULL,
    event_types     TEXT[],                -- NULL = all events on subscribed streams
    filters         JSONB DEFAULT '{}',
    webhook_url     TEXT,
    webhook_secret  TEXT,                  -- encrypted
    consumer_group  VARCHAR(100),
    is_active       BOOLEAN DEFAULT true,
    created_at      TIMESTAMPTZ DEFAULT now(),
    updated_at      TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE webhook_deliveries (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    subscription_id UUID REFERENCES event_subscriptions(id),
    event_id        VARCHAR(50) NOT NULL,  -- Valkey stream ID
    event_type      VARCHAR(100) NOT NULL,
    status          VARCHAR(20) NOT NULL,  -- 'pending', 'delivered', 'failed', 'exhausted'
    attempts        INTEGER DEFAULT 0,
    last_attempt_at TIMESTAMPTZ,
    next_retry_at   TIMESTAMPTZ,
    response_code   INTEGER,
    error_message   TEXT,
    created_at      TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE agent_registrations (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_id        VARCHAR(100) UNIQUE NOT NULL,
    agent_name      VARCHAR(200) NOT NULL,
    agent_type      VARCHAR(50) NOT NULL,  -- 'profiler', 'governance', 'quality', 'pipeline', 'custom'
    capabilities    TEXT[] NOT NULL,
    status          VARCHAR(20) DEFAULT 'registered',  -- 'registered', 'active', 'idle', 'offline'
    last_heartbeat  TIMESTAMPTZ,
    config          JSONB DEFAULT '{}',
    created_at      TIMESTAMPTZ DEFAULT now(),
    updated_at      TIMESTAMPTZ DEFAULT now()
);
```

---

## 14. Configuration

```env
# .env additions
EVENT_HUB_ENABLED=true
EVENT_HUB_VALKEY_URL=valkey://valkey:6379/1      # Use DB 1 (DB 0 is cache/rate-limiting)
EVENT_HUB_STREAM_PREFIX=events                    # Namespace prefix
EVENT_HUB_AGENT_PREFIX=agents                     # Agent stream prefix
EVENT_HUB_DEFAULT_TTL_HOURS=168                   # 7 days default retention
EVENT_HUB_TRIM_INTERVAL_SECONDS=300               # Trim check frequency
EVENT_HUB_WEBHOOK_MAX_RETRIES=5                   # Webhook retry attempts
EVENT_HUB_WEBHOOK_RETRY_BACKOFF=exponential       # linear or exponential
EVENT_HUB_CONSUMER_TIMEOUT_SECONDS=300            # Dead consumer threshold
```

Feature flag in the config system:

```json
{
  "flag_name": "event_hub_enabled",
  "enabled": true,
  "description": "Enable the Catalyst Event Hub for real-time event streaming"
}
```
