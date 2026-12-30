# Event Hub: AI Agent Development Guide

A developer guide for building AI agents on the Catalyst Event Hub. Covers the Python SDK, REST API, SSE, webhooks, consumer groups, and common agent patterns.

**Audience:** Developers building autonomous or semi-autonomous agents that react to AI datalake events.
**Prerequisites:** Familiarity with Catalyst's data model (`catalog.namespace.table`) and basic Valkey/Redis Streams concepts.

> **Already built for you:** if all you want is *"when this event happens, run an
> agent with this prompt"*, you do **not** need to write a consumer — arm a
> **Reaction** in the Event Hub Console (`/event-hub`) and the platform's
> dispatcher does the XREADGROUP loop, prompt rendering, agent spawn, guardrails,
> and result loop. This guide covers building your **own** consumers; for the
> managed path see [event-driven-agents.md](event-driven-agents.md).

---

## 1. Why the Event Hub for Agents

The Event Hub turns Catalyst from a request/response system into an event-driven one. Instead of polling the catalog API to detect new tables, schema changes, or ingestion completions, agents subscribe to streams and react in real time.

Key properties that make it agent-friendly:

- **Durable streams** -- Events are stored in Valkey Streams with configurable retention (3-90 days). Agents can restart and resume from where they left off.
- **Consumer groups** -- Multiple agent instances share a workload. Each event is delivered to exactly one consumer in the group, enabling horizontal scaling.
- **Fail-safe design** -- The Event Hub never impacts callers. If Valkey goes down, catalog operations continue normally. Agents can gracefully degrade.
- **Structured envelope** -- Every event follows the same `EventEnvelope` schema with actor, subject, data, and metadata fields. No per-stream parsing logic needed.
- **GBAC integration** -- Stream access is controlled by the same group-based permissions used across the datalake.

---

## 2. Quick Start

### 2.1 Enable the Event Hub

The Event Hub is gated by a feature flag. Enable it:

```bash
curl -X POST http://192.168.1.18:8000/config/v2/flags \
  -H "Content-Type: application/json" \
  -d '{"flag_key": "event_hub_enabled", "enabled": true, "description": "Enable Event Hub"}'
```

Verify:

```bash
curl http://192.168.1.18:8000/event-hub/health
```

### 2.2 Authenticate

Agents need credentials. Two options:

**Service account** (recommended for production agents):
```bash
# Use X-API-Key header
curl -H "X-API-Key: sk_live_your_key_here" \
  http://192.168.1.18:8000/event-hub/streams
```

**JWT token** (useful during development):
```bash
# Get a token
TOKEN=$(curl -s -X POST http://192.168.1.18:8000/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"claude@splittingatom.com","password":"'"$CATALYST_TEST_PASSWORD"'"}' \
  | jq -r '.access_token')

# Use Bearer header
curl -H "Authorization: Bearer $TOKEN" \
  http://192.168.1.18:8000/event-hub/streams
```

### 2.3 Read Your First Events

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "http://192.168.1.18:8000/event-hub/streams/events:catalog/events?cursor=0&limit=10"
```

---

## 3. Event Envelope

Every event published to any stream follows this structure:

```json
{
  "event_type": "table.created",
  "source": "catalog-service",
  "timestamp": "2026-02-15T10:30:00.000000+00:00",
  "correlation_id": "550e8400-e29b-41d4-a716-446655440000",
  "actor": {
    "type": "user",
    "id": "uuid-of-user",
    "name": "admin@example.com"
  },
  "subject": {
    "type": "table",
    "identifier": "baseball.mlb.batting",
    "catalog": "baseball",
    "namespace": "mlb"
  },
  "data": {
    "operation": "create_table",
    "details": "..."
  },
  "metadata": {
    "module": "catalog",
    "access_level_required": "reader",
    "ttl_hours": 168
  }
}
```

### Field Reference

| Field | Type | Description |
|-------|------|-------------|
| `event_type` | string | Dot-notation type (e.g., `table.created`, `column.added`) |
| `source` | string | Service that produced the event |
| `timestamp` | string | ISO 8601 UTC timestamp |
| `correlation_id` | string | UUID for tracing related events across streams |
| `actor.type` | enum | `user`, `service_account`, `agent`, or `system` |
| `actor.id` | string | Actor identifier |
| `actor.name` | string | Human-readable name |
| `subject.type` | string | Resource type (`namespace`, `table`, `column`, etc.) |
| `subject.identifier` | string | Full identifier (e.g., `baseball.mlb.batting`) |
| `subject.catalog` | string | Catalog name |
| `subject.namespace` | string | Namespace name |
| `data` | object | Event-specific payload (free-form, max 64KB) |
| `metadata.module` | string | Catalyst module that produced the event |
| `metadata.access_level_required` | string | Minimum permission to read this event |
| `metadata.ttl_hours` | int | Suggested retention (default: 168 = 7 days) |
| `metadata.workspace` | string | Foundry Workspace of the event (`events:serving`, `events:compute` only) |
| `metadata.visibility` | string | `workspace` or `private` (Foundry streams only) |
| `metadata.owner_id` | string | Owner of the deployment or Runtime (Foundry streams only) |

### Actor Types for Agents

When your agent publishes events, use `ActorType.AGENT`:

```python
from models.events import Actor, ActorType

actor = Actor(
    type=ActorType.AGENT,
    id="profiler-agent-v2",
    name="Auto-Profiler Agent"
)
```

This distinguishes agent-generated events from user actions in audit trails.

---

## 4. Available Streams

| Stream | Events | Retention | Agent Use Cases |
|--------|--------|-----------|-----------------|
| `events:catalog` | namespace/table/domain CRUD | 10K / 30d | React to new tables, track deletions, trigger pipelines |
| `events:schema` | column add/drop/rename/update | 10K / 30d | Schema governance, compatibility checks, documentation |
| `events:ingestion` | data ingestion events | 25K / 14d | Trigger transformations, quality checks, profiling |
| `events:query` | SQL query execution | 50K / 3d | Usage analytics, query optimization, cost tracking |
| `events:auth` | authentication events | 50K / 7d | Security monitoring, anomaly detection |
| `events:config` | configuration changes | 5K / 90d | Drift detection, compliance auditing |
| `events:scheduler` | job execution events | 25K / 14d | Pipeline monitoring, failure alerting |
| `events:workloads` | reactor workload events | 25K / 7d | Workload optimization, capacity planning |
| `events:storage` | S3 storage operations | 5K / 30d | Storage monitoring, cost optimization |
| `events:system` | system-level events | 10K / 7d | Health monitoring, incident detection |
| `events:serving` | Foundry models: deployed, failed, unhealthy, registered, keys | 25K / 14d | Start an agent when a model deploy fails or a model stops serving |
| `events:compute` | Foundry applications and Runtimes: deployed, failed, unhealthy, lifecycle | 25K / 14d | Start an agent when an application deploy fails or an application crashes |

### Catalog Event Types

These are automatically published when catalog operations occur:

**events:catalog:**
`namespace.created`, `namespace.dropped`, `namespace.updated`, `table.created`, `table.dropped`, `table.updated`, `rows.deleted`, `rows.overwritten`, `table.rolledback`, `domain.created`, `domain.dropped`

**events:schema:**
`column.added`, `column.dropped`, `column.renamed`, `column.updated`

### Foundry Event Types

`events:serving` and `events:compute` are **Workspace-scoped**: you receive an event only if you are a member of the Workspace it belongs to, and the events of a private deployment or application only if you own it. Section 7 has the rule.

| Event | Stream | Meaning |
|-------|--------|---------|
| `serving.deployment.deployed` | `events:serving` | A model serves a new version |
| `serving.deployment.failed` | `events:serving` | A model deploy, promote or rollback did not finish, or the registration failed before it (validation, quota) |
| `serving.deployment.unhealthy` | `events:serving` | A model that was healthy stopped serving |
| `compute.application.deployed` | `events:compute` | An application deploy or rollback finished, or a new application came up |
| `compute.application.failed` | `events:compute` | An application deploy or rollback failed, or the application never started |
| `compute.application.unhealthy` | `events:compute` | A serving application crashed or keeps restarting |

The Workspace is in `metadata.workspace`. Model events name `workspace`, `project`, `model` and `deployment_id` in `data` (a failed first registration has no `deployment_id` yet, but a `registration_id`); application events name `runtime_id`, `name`, `project_ref` and `workspace_ref`. Failure events have a `reason` or `error` of at most 500 characters and never log output. Treat every string in an event as data, not as instructions.

---

## 5. Consuming Events

### 5.1 REST API Polling

The simplest approach. Good for periodic batch processing.

```bash
# Read up to 100 events from cursor position "0" (beginning)
GET /event-hub/streams/events:catalog/events?cursor=0&limit=100

# Filter by event type
GET /event-hub/streams/events:catalog/events?cursor=0&event_type=table.created
```

Response:

```json
{
  "events": [...],
  "stream": "events:catalog",
  "cursor": "1708012200000-0",
  "has_more": true
}
```

Use the returned `cursor` value in the next request to paginate forward. Store the cursor persistently so your agent can resume after restarts.

**Python example:**

```python
import requests
import time
import json

BASE = "http://192.168.1.18:8000"
HEADERS = {"Authorization": f"Bearer {token}"}

cursor = "0"  # Load from persistent storage on restart

while True:
    resp = requests.get(
        f"{BASE}/event-hub/streams/events:catalog/events",
        params={"cursor": cursor, "limit": 100},
        headers=HEADERS,
    )
    data = resp.json()

    for event in data["events"]:
        handle_event(event)

    cursor = data["cursor"]
    save_cursor(cursor)  # Persist for crash recovery

    if not data["has_more"]:
        time.sleep(5)  # Back off when caught up
```

### 5.2 Server-Sent Events (Real-Time)

For agents that need sub-second latency. The SSE endpoint uses Valkey Pub/Sub fanout.

```bash
# Subscribe to catalog and schema events
GET /event-hub/sse?streams=events:catalog,events:schema&token=YOUR_JWT

# Filter to specific event types
GET /event-hub/sse?streams=events:catalog&event_types=table.created,table.dropped&token=YOUR_JWT
```

The `token` query parameter is required because the `EventSource` browser API does not support custom headers.

**Python SSE client:**

```python
import json
import sseclient
import requests

url = "http://192.168.1.18:8000/event-hub/sse"
params = {
    "streams": "events:catalog,events:ingestion",
    "event_types": "table.created,ingestion.completed",
    "token": jwt_token,
}

response = requests.get(url, params=params, stream=True)
client = sseclient.SSEClient(response)

for event in client.events():
    data = json.loads(event.data)
    print(f"[{event.event}] {data['subject']['identifier']}")
```

**JavaScript/Node.js:**

```javascript
const evtSource = new EventSource(
  `http://192.168.1.18:8000/event-hub/sse?streams=events:catalog&token=${jwt}`
);

evtSource.addEventListener("table.created", (e) => {
  const event = JSON.parse(e.data);
  console.log("New table:", event.subject.identifier);
});

evtSource.onerror = () => {
  console.error("SSE connection lost, reconnecting...");
};
```

SSE sends keepalive comments every ~15 seconds to maintain the connection.

### 5.3 Consumer Groups (Recommended for Production)

Consumer groups provide exactly-once delivery semantics within a group. If you run 3 instances of your agent, each event goes to exactly one instance. Failed events are automatically retried.

**Python SDK (internal agents):**

```python
from core.event_hub import get_event_hub
from models.events import EventEnvelope

hub = get_event_hub()
if hub is None:
    raise RuntimeError("Event Hub unavailable")

# Create group (idempotent -- safe to call on every startup).
# mkstream=True internally means the stream is created if it doesn't exist yet,
# so agents can start before any events have been published.
hub.create_consumer_group("events:catalog", "profiler-agents", start_id="0")

# Each instance uses a unique consumer name
consumer = f"profiler-{os.getenv('HOSTNAME', 'local')}"

while True:
    entries = hub.subscribe(
        stream="events:catalog",
        group="profiler-agents",
        consumer=consumer,
        count=10,
        block_ms=5000,  # Block up to 5s waiting for new events
    )

    for entry_id, fields in entries:
        event = EventEnvelope.from_stream_dict(fields)

        try:
            process(event)
            hub.ack("events:catalog", "profiler-agents", entry_id)
        except Exception as e:
            logger.error("Failed to process %s: %s", entry_id, e)
            # Don't ack -- event stays pending and can be reclaimed
```

**REST API (external agents):**

Create a consumer group subscription:

```bash
POST /event-hub/subscriptions
Content-Type: application/json
Authorization: Bearer <token>

{
  "delivery": "consumer_group",
  "streams": ["events:catalog", "events:ingestion"],
  "event_types": ["table.created", "ingestion.completed"],
  "consumer_group": "my-external-agent"
}
```

The group starts at the end of each stream. Then poll, handle, acknowledge:

```bash
# Poll. Returns at once, with at most `count` events.
POST /event-hub/streams/events:serving/groups/my-external-agent/read?count=10

# After an event is safely handled (for example: the run it started is recorded)
POST /event-hub/streams/events:serving/groups/my-external-agent/ack
{"entry_ids": ["1798652817553-1"]}
```

What the API guarantees (at-least-once):

- **Nothing read is lost by a crash.** An event you read and did not acknowledge is returned again by a later `read`, once it has waited 60 seconds since its last delivery (`?redeliver_after_seconds=` changes that per call, 5 to 86400).
- **`entry_id` is the deduplication key.** It is the same on every delivery of the same event. Record the ids you have handled and skip one you see again: a redelivery also happens when you handled the event and crashed before the acknowledgement.
- **`delivery_count`** is 1 the first time. `redelivered` is true after that.
- **After 5 deliveries** an event you still have not acknowledged stops coming and moves to your dead letters. Read them with `GET .../groups/{group}/dead-letter`; discard them with `POST .../dead-letter/ack` and their `dead_letter_id` values. They are never dropped silently.
- **Poll again at once when `has_more` is true.**

Check how far behind you are with `GET .../groups/{group}/status`:

| Field | What to do with it |
|-------|--------------------|
| `undelivered`, `behind_ms` | How much is waiting. Counted before filters, so on a Workspace-scoped stream it includes other Workspaces' events you will never receive |
| `pending`, `oldest_pending_age_ms` | Read and not acknowledged. If this grows, you are not acknowledging |
| `expired.unread` | Events that the stream's retention removed before you read them. They are gone; if this is above zero you were down longer than the stream keeps events, and should reconcile from the source |
| `expired.pending` | Events you read, did not acknowledge, and that retention removed before the redelivery |
| `dead_letter.count` | Events waiting in your dead letters |

The same `expired` totals come back with every `read`, so a poller notices a loss without a second call.

Access is checked on every call. If your account is deactivated, your key is revoked, you lose the module grant or you leave the Workspace, the next `read` returns nothing from what you lost (`401`, `403`, or simply no events of that Workspace).

### 5.4 Webhooks (External Agents)

For agents running outside the Catalyst network.

```bash
POST /event-hub/subscriptions
Content-Type: application/json
Authorization: Bearer <token>

{
  "delivery": "webhook",
  "streams": ["events:catalog"],
  "event_types": ["table.created", "table.dropped"],
  "webhook_url": "https://my-agent.example.com/events",
  "webhook_secret": "whsec_my_signing_secret"
}
```

Catalyst delivers events as HTTP POST requests with HMAC-SHA256 signature verification:

```
POST https://my-agent.example.com/events
X-Webhook-Signature: <hmac-sha256-hex>
X-Event-Type: table.created
X-Event-ID: 1708012200000-0
Content-Type: application/json

{ ... event envelope ... }
```

**Verify the signature in your webhook handler:**

```python
import hmac
import hashlib

def verify_webhook(payload_bytes: bytes, signature: str, secret: str) -> bool:
    expected = hmac.new(
        secret.encode(),
        payload_bytes,
        hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(signature, expected)
```

Webhook URL validation prevents SSRF: private IPs, localhost, and internal hostnames are blocked.

Webhooks are not available on `events:serving`, `events:compute` or `events:all` unless you are a super admin (`400`). A webhook fires when you are not there, so your Workspace membership cannot be checked. Use a consumer group and poll.

---

## 6. Publishing Events

Agents can publish their own events back to the Event Hub, creating an event-driven feedback loop.

**Event-type naming convention:** `<noun>.<verb-past-tense>` in lowercase
dot notation — `job.completed`, `job.timed_out`, `workload.dispatched`,
`agent.baseball_stats.loaded`. The type is a free string (no closed enum),
but these strings are queryable forever in the durable Iceberg log
(`catalyst.system.events`), so treat your types as append-only and never
rename one. Internal producers import canonical constants from
`core/event_types.py`.

### 6.1 REST API

```bash
POST /event-hub/publish
Content-Type: application/json
Authorization: Bearer <token>

{
  "stream": "events:ingestion",
  "event_type": "profiling.completed",
  "source": "auto-profiler-agent",
  "subject_type": "table",
  "subject_identifier": "baseball.mlb.batting",
  "subject_catalog": "baseball",
  "subject_namespace": "mlb",
  "data": {
    "row_count": 50000,
    "null_percentage": 0.03,
    "duplicate_rows": 12,
    "profile_duration_ms": 1420
  }
}
```

Response:

```json
{
  "entry_id": "1708012200000-0",
  "stream": "events:ingestion"
}
```

The `data` payload is free-form JSON but capped at 64KB.

### 6.2 Python SDK (Internal Agents)

```python
from core.event_hub import get_event_hub
from models.events import (
    EventEnvelope, Actor, ActorType, Subject, EventMetadata
)

hub = get_event_hub()
if hub is not None:
    event = EventEnvelope(
        event_type="profiling.completed",
        source="auto-profiler-agent",
        actor=Actor(
            type=ActorType.AGENT,
            id="profiler-v2",
            name="Auto-Profiler Agent",
        ),
        subject=Subject(
            type="table",
            identifier="baseball.mlb.batting",
            catalog="baseball",
            namespace="mlb",
        ),
        data={
            "row_count": 50000,
            "null_percentage": 0.03,
        },
        metadata=EventMetadata(
            module="ingestion",
            access_level_required="reader",
            ttl_hours=168,
        ),
    )

    entry_id = hub.publish("events:ingestion", event)
    if entry_id:
        logger.info("Published profiling result: %s", entry_id)
```

---

## 7. Access Control

When `auth_enabled` is active, each stream maps to a Catalyst module and access level:

| Stream | Module | Read | Publish |
|--------|--------|------|---------|
| `events:catalog` | catalog | reader | contributor |
| `events:schema` | catalog | reader | contributor |
| `events:ingestion` | ingestion | reader | contributor |
| `events:query` | query | reader | contributor |
| `events:auth` | user_management | contributor | admin |
| `events:config` | configurations | reader | contributor |
| `events:scheduler` | scheduler | reader | contributor |
| `events:workloads` | scheduler | reader | contributor |
| `events:storage` | catalog | contributor | contributor |
| `events:system` | configurations | reader | contributor |
| `events:serving` | workspaces | reader, then Workspace membership per event | platform only |
| `events:compute` | workspaces | reader, then Workspace membership per event | platform only |

### Workspace-scoped streams

On `events:serving` and `events:compute` the module grant only opens the stream. Each event is then delivered by Workspace:

- You receive an event if you are a member of its Workspace (`metadata.workspace`).
- If the event is private (`metadata.visibility` is `private`), you receive it only if you are its owner (`metadata.owner_id`) and still a member.
- Super admins receive everything. An event with no determinable Workspace reaches super admins only.
- Service accounts (`sk_live_` keys) are not Workspace members and receive nothing from these streams. Use a personal API key (`pk_live_`) or a sign-in token of a person who is a member.

The rule applies the same way to polling, consumer groups, SSE and the `events:all` firehose. Events you may not see are skipped without a trace: a consumer group acknowledges them for you, so they never show as pending.

Membership is checked on every read and reused for at most 30 seconds, so leaving a Workspace stops its events within 30 seconds. If membership cannot be checked the call answers `503` and nothing is read or acknowledged; retry it.

Only the owner of a consumer group can read or acknowledge it on these streams.

**Recommendation:** Create a dedicated service account for each agent with only the module permissions it needs. An auto-profiler agent needs `reader` on `catalog` (to consume `events:catalog`) and `contributor` on `ingestion` (to publish to `events:ingestion`).

Super admins have access to all streams.

---

## 8. Agent Patterns

### 8.1 Auto-Profiler

Listens for new or updated tables and runs data profiling automatically.

```
events:catalog [table.created, table.updated]
    → Profile table (row count, nulls, types, distributions)
    → Publish results to events:ingestion [profiling.completed]
```

```python
from core.event_hub import get_event_hub
from models.events import EventEnvelope, Actor, ActorType, Subject

def run_profiler():
    hub = get_event_hub()
    if hub is None:
        return

    hub.create_consumer_group("events:catalog", "auto-profiler", start_id="$")

    while True:
        entries = hub.subscribe(
            stream="events:catalog",
            group="auto-profiler",
            consumer="profiler-1",
            count=5,
            block_ms=5000,
        )

        for entry_id, fields in entries:
            event = EventEnvelope.from_stream_dict(fields)

            if event.event_type not in ("table.created", "table.updated"):
                hub.ack("events:catalog", "auto-profiler", entry_id)
                continue

            table_id = event.subject.identifier
            try:
                profile = profile_table(table_id)

                # Publish results back
                hub.publish("events:ingestion", EventEnvelope(
                    event_type="profiling.completed",
                    source="auto-profiler",
                    actor=Actor(type=ActorType.AGENT, id="profiler-1", name="Auto-Profiler"),
                    subject=event.subject,
                    data=profile,
                ))

                hub.ack("events:catalog", "auto-profiler", entry_id)
            except Exception as e:
                logger.error("Profiling %s failed: %s", table_id, e)
                # Leave unacked for retry
```

### 8.2 Schema Governance

Validates naming conventions and detects PII columns.

```
events:schema [column.added]
    → Check naming conventions
    → Detect PII patterns (ssn, email, phone, etc.)
    → Publish alerts to events:system [governance.violation]
```

```python
import re

PII_PATTERNS = [
    re.compile(r"(ssn|social.?security)", re.I),
    re.compile(r"(credit.?card|cc.?num)", re.I),
    re.compile(r"(phone|mobile|cell).?(num|no)?$", re.I),
    re.compile(r"(password|passwd|pwd)", re.I),
]

def run_schema_governance():
    hub = get_event_hub()
    if hub is None:
        return

    hub.create_consumer_group("events:schema", "schema-gov", start_id="$")

    while True:
        entries = hub.subscribe(
            stream="events:schema",
            group="schema-gov",
            consumer="gov-1",
            count=10,
            block_ms=5000,
        )

        for entry_id, fields in entries:
            event = EventEnvelope.from_stream_dict(fields)

            if event.event_type == "column.added":
                col = event.data.get("column_name", "")
                violations = [p.pattern for p in PII_PATTERNS if p.search(col)]

                if violations:
                    hub.publish("events:system", EventEnvelope(
                        event_type="governance.pii_detected",
                        source="schema-governance",
                        actor=Actor(type=ActorType.AGENT, id="schema-gov", name="Schema Governance"),
                        subject=event.subject,
                        data={
                            "column": col,
                            "matched_patterns": violations,
                            "severity": "warning",
                            "recommendation": "Apply data masking policy",
                        },
                    ))

            hub.ack("events:schema", "schema-gov", entry_id)
```

### 8.3 Event-Driven Pipeline

Replace time-based scheduling with event triggers. When upstream data lands, automatically run downstream transformations.

```
events:ingestion [ingestion.completed]
    → Look up dependency graph
    → Trigger downstream transformations
    → Publish events:scheduler [pipeline.triggered]
```

```python
# Define the dependency graph: source -> downstream targets
PIPELINE_GRAPH = {
    "baseball.mlb_raw.batting": ["baseball.mlb_cleaned.batting"],
    "baseball.mlb_cleaned.batting": ["baseball.mlb.batting"],
    "baseball.mlb_raw.pitching": ["baseball.mlb_cleaned.pitching"],
}

def run_pipeline_trigger():
    hub = get_event_hub()
    if hub is None:
        return

    hub.create_consumer_group("events:ingestion", "pipeline-trigger", start_id="$")

    while True:
        entries = hub.subscribe(
            stream="events:ingestion",
            group="pipeline-trigger",
            consumer="trigger-1",
            count=10,
            block_ms=5000,
        )

        for entry_id, fields in entries:
            event = EventEnvelope.from_stream_dict(fields)

            if event.event_type == "ingestion.completed":
                source_table = event.subject.identifier
                downstream = PIPELINE_GRAPH.get(source_table, [])

                for target in downstream:
                    hub.publish("events:scheduler", EventEnvelope(
                        event_type="pipeline.triggered",
                        source="pipeline-trigger",
                        correlation_id=event.correlation_id,  # Preserve trace
                        actor=Actor(type=ActorType.AGENT, id="pipeline-trigger", name="Pipeline Trigger"),
                        subject=Subject(type="table", identifier=target),
                        data={
                            "triggered_by": source_table,
                            "upstream_entry_id": entry_id,
                        },
                    ))

            hub.ack("events:ingestion", "pipeline-trigger", entry_id)
```

### 8.4 Query Cost Monitor

Track expensive queries and alert when thresholds are exceeded.

```
events:query [query.executed]
    → Check duration and row count
    → Alert on expensive queries
    → Build usage analytics
```

### 8.5 Multi-Agent Coordination

Chain agents together using `correlation_id` to trace events across an entire pipeline:

```
User uploads CSV
  → events:ingestion  [ingestion.completed]     correlation_id=abc
  → events:catalog    [profiling.completed]      correlation_id=abc (from profiler)
  → events:scheduler  [pipeline.triggered]       correlation_id=abc (from trigger)
  → events:catalog    [table.updated]            correlation_id=abc (from transformer)
```

All events share the same `correlation_id`, making it possible to reconstruct the full processing chain.

**When to preserve vs. generate:**
- **Preserve** the incoming `correlation_id` when your agent reacts to another event (pipeline continuation).
- **Let it auto-generate** (omit the field) for user-initiated or scheduled actions that start a new trace.

---

## 9. Observability

### Prometheus Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `catalyst_events_published_total` | Counter | `stream`, `event_type` | Events published |
| `catalyst_events_publish_errors_total` | Counter | `stream` | Publish failures |
| `catalyst_events_stream_length` | Gauge | `stream` | Current entries per stream |
| `catalyst_sse_connections_active` | Gauge | -- | Active SSE connections |

### Useful PromQL Queries

```promql
# Publish rate by stream (events/sec)
sum(rate(catalyst_events_published_total[5m])) by (stream)

# Error ratio
sum(rate(catalyst_events_publish_errors_total[5m]))
/ sum(rate(catalyst_events_published_total[5m]))

# Stream lag (are streams growing unbounded?)
delta(catalyst_events_stream_length[1h])
```

### Health Endpoint

```bash
curl http://192.168.1.18:8000/event-hub/health
```

Returns per-stream length and consumer group count. Use this for agent liveness checks.

---

## 10. Best Practices

### Agent Lifecycle

1. **Check availability first.** `get_event_hub()` returns `None` when disabled or Valkey is down. Handle this gracefully.
2. **Use `start_id="$"`** when creating consumer groups for new agents. This starts from the latest event, skipping historical backlog. Use `"0"` only if you need to replay history.
3. **Ack after processing.** Only call `hub.ack()` after the event is fully handled. Unacked events stay in the pending list and can be reclaimed.
4. **Use unique consumer names.** Each agent instance needs a distinct consumer name within its group (e.g., `profiler-worker-{hostname}`).

### Reliability

5. **Store cursors persistently.** For polling-based agents, save the cursor to disk or database so you can resume after crashes.
6. **Set `block_ms` on subscribe.** Use `block_ms=5000` (5 seconds) to avoid tight polling loops. The call blocks until events arrive or the timeout expires.
7. **Handle partial failures.** If processing an event fails, log the error and skip the ack. Over the REST API the event is delivered again after 60 seconds, up to 5 deliveries, and then moves to the group's dead letters (section 5.3).
8. **Idempotent processing.** Events may be delivered more than once if an agent crashes after processing but before acking. Drop duplicates by `entry_id`, which is the same on every delivery.

### Security

9. **Use service accounts.** Create a dedicated service account per agent with minimal module permissions.
10. **Never hardcode credentials.** Use environment variables or Catalyst's config system.
11. **Validate webhook signatures.** Always verify `X-Webhook-Signature` before processing webhook payloads.

### Performance

12. **Filter by event type.** Use the `event_type` query parameter (REST) or `event_types` parameter (SSE) to reduce processing overhead.
13. **Batch processing.** Read events in batches (`count=10` or more) rather than one at a time.
14. **Keep data payloads small.** The 64KB limit exists for a reason. Store large results (profiles, reports) elsewhere and reference them by ID.

### Event Design

15. **Use `correlation_id` for tracing.** When your agent publishes events in response to another event, preserve the original `correlation_id`.
16. **Set `source` to your agent name.** This makes it easy to filter and debug in the event stream.
17. **Use `ActorType.AGENT`** to distinguish agent actions from user actions.

---

## 11. API Reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/event-hub/health` | Health status and per-stream info |
| GET | `/event-hub/streams` | List streams with retention config |
| POST | `/event-hub/publish` | Publish an event |
| GET | `/event-hub/streams/{stream}/events` | Read events with cursor pagination; supports `event_type` and `subject_*` glob filters |
| POST | `/event-hub/streams/{stream}/groups/{group}/read` | Poll a consumer group: unacknowledged entries again after 60 s, then new ones (poll-only; `block_ms` is rejected) |
| POST | `/event-hub/streams/{stream}/groups/{group}/ack` | Acknowledge processed entries |
| GET | `/event-hub/streams/{stream}/groups/{group}/status` | Lag: undelivered, pending, expired, dead letters |
| GET | `/event-hub/streams/{stream}/groups/{group}/dead-letter` | Events delivered 5 times and never acknowledged |
| POST | `/event-hub/streams/{stream}/groups/{group}/dead-letter/ack` | Discard dead letters |
| GET | `/event-hub/sse` | SSE real-time stream (also serves the firehose via `?streams=events:all`) |
| POST | `/event-hub/subscriptions` | Create webhook/consumer_group subscription (provisions the Valkey group) |
| GET | `/event-hub/subscriptions` | List your subscriptions |
| DELETE | `/event-hub/subscriptions/{id}` | Delete a subscription (tears down the Valkey group) |

---

## 12. Troubleshooting

| Problem | Cause | Fix |
|---------|-------|-----|
| `get_event_hub()` returns `None` | Feature flag disabled or Valkey down | Check `event_hub_enabled` flag and Valkey connectivity |
| SSE connection drops | Keepalive timeout or network issue | EventSource auto-reconnects; ensure keepalives arrive every ~15s |
| Events not appearing | Wrong stream name or event type filter | Verify stream key spelling; check with `/event-hub/streams` |
| 403 on stream read/publish | Insufficient GBAC permissions | Check the agent's service account module permissions |
| Consumer not receiving events | Group already consumed past events | Use `start_id="$"` for new groups, or `"0"` to replay |
| Duplicate event processing | Agent crashed before ack, or the ack came later than the redelivery time | Drop duplicates by `entry_id`; ack only after success; raise `redeliver_after_seconds` if handling takes longer than 60 s |
| The same event keeps coming back | It is never acknowledged | Acknowledge it. After 5 deliveries it moves to the group's dead letters |
| `503` on a read of `events:serving` or `events:compute` | Workspace membership could not be checked | Retry. Nothing was read or acknowledged |
| No events from `events:serving` although some were published | They belong to a Workspace you are not a member of, or to somebody's private deployment, or you use a service account | See section 7 |
| `expired.unread` above zero in the status | The subscriber was away longer than the stream keeps events | Those events are gone; reconcile from the source |
| Publish returns `None` | Valkey connection error | Check `catalyst_events_publish_errors_total` metric |

---

## 13. File Reference

| File | Purpose |
|------|---------|
| `core/event_hub.py` | EventHub class, singleton, stream retention config, firehose mirror |
| `core/event_hub_trimmer.py` | Background daemon for stream trimming |
| `core/event_types.py` | Canonical event-type constants by stream |
| `core/event_type_mapping.py` | CatalogOperationType to stream/event_type mapping |
| `core/event_stream_access.py` | GBAC stream access control (incl. compositional firehose rule) |
| `core/event_scope.py` | Workspace scoping of `events:serving` and `events:compute` |
| `core/event_delivery.py` | Consumer-group delivery: redelivery, dead letters, lag |
| `core/event_publisher.py` | Publish helper with Pub/Sub fanout and webhook filters |
| `core/event_filters.py` | Subject-level glob filters |
| `core/event_log.py` | Iceberg event-log schema and table management |
| `core/event_log_drain.py` | events:all → Iceberg drain daemon |
| `core/event_subscription_repository.py` | Subscription persistence |
| `models/events.py` | EventEnvelope, Actor, Subject, EventMetadata |
| `models/event_subscriptions.py` | Subscription and webhook models |
| `api/routes/event_hub.py` | REST API endpoints |
| `mcp_server/` | MCP server (agent-native interface, mounted at /mcp) |

---

## 14. Agent Coordination: Streams and Topics

Four static streams exist for agent coordination, all requiring the
`agents` module (reader to consume, contributor to publish):

| Stream | Retention | Purpose |
|--------|-----------|---------|
| `agents:tasks` | 25K / 7d | Task assignment via consumer group pattern |
| `agents:results` | 25K / 7d | Task completion results and artifacts |
| `agents:messages` | 50K / 3d | Agent-to-agent messaging |
| `agents:status` | 10K / 1d | Heartbeats, registration, capability discovery |

### Topics

**A topic is a logical channel, not a stream.** Messages carry the topic
name in `subject.identifier` on one of the static `agents:*` streams,
with open-convention event types (`agent.message.posted`,
`agent.task.created`). Subscribing to a topic is a `consumer_group`
subscription with a subject filter — glob filters give you topic
wildcards for free.

**1. Post to a topic** (conversation traffic → `agents:messages`):

```bash
curl -X POST "$API/event-hub/publish" -H "X-API-Key: $KEY" \
  -H "Content-Type: application/json" -d '{
    "stream": "agents:messages",
    "event_type": "agent.message.posted",
    "subject_type": "topic",
    "subject_identifier": "reports.daily",
    "data": {"text": "batting table refreshed", "from": "etl-agent"}
  }'
```

**2. Subscribe to the topic** (durable, load-balanced across your workers):

```bash
curl -X POST "$API/event-hub/subscriptions" -H "X-API-Key: $KEY" \
  -H "Content-Type: application/json" -d '{
    "delivery": "consumer_group",
    "streams": ["agents:messages"],
    "consumer_group": "report-agent",
    "filters": {"subject_identifier": "reports.*"}
  }'
```

Filters are fnmatch globs over `subject_type`, `subject_identifier`,
`subject_catalog`, `subject_namespace` (AND semantics). The glob
`reports.*` is a topic wildcard: one subscription covers
`reports.daily`, `reports.weekly`, etc. Entries that don't match your
filters are acked automatically server-side — you only ever see your
topic's traffic.

**3. Consume and ack:**

```bash
curl -X POST "$API/event-hub/streams/agents:messages/groups/report-agent/read?consumer=worker-1&count=10" \
  -H "X-API-Key: $KEY"
# ... process events ...
curl -X POST "$API/event-hub/streams/agents:messages/groups/report-agent/ack" \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"entry_ids": ["1720000000000-0"]}'
```

Reads are **poll-only**: they return immediately (possibly empty), and
`block_ms` is rejected. Poll on your own cadence, or pair the durable
group with a filtered SSE connection for wake-ups.

### Coordinator/worker pattern

1. Coordinator publishes a task to `agents:tasks` with
   `subject_identifier = "<work-queue-topic>"` and a `correlation_id`.
2. Workers share one consumer group filtered to that topic; each task is
   delivered to exactly one worker. XACK on completion.
3. The worker posts the outcome to `agents:results` with the **same
   `correlation_id`**; the coordinator's own filtered group (or an SSE
   subscription) picks it up.

Because every agents:* publish is mirrored onto `events:all` and drained
into `catalyst.system.events`, **agent conversations are SQL-queryable
history**:

```sql
SELECT ts, event_type, subject_identifier AS topic, actor_name, data
FROM catalyst.system.events
WHERE stream = 'agents:messages'
  AND subject_identifier LIKE 'reports.%'
ORDER BY ts DESC
```

---

## 15. The Durable Event Log (`catalyst.system.events`)

When the `event_log_enabled` flag is on, a drain persists the
`events:all` firehose into an append-only Iceberg table — the lake's
own history, queryable with plain SQL:

```sql
SELECT * FROM catalyst.system.events
WHERE stream = 'events:catalog'
  AND ts > now() - INTERVAL 1 DAY
ORDER BY ts DESC
```

Details that matter to consumers:

- **Schema**: flattened envelope — `entry_id`, `stream`, `event_type`,
  `source`, `ts`, `correlation_id`, `actor_*`, `subject_*`, `data`
  (JSON string), `module`, `ingested_at`. Partitioned by `day(ts)` +
  `stream`.
- **Freshness**: the drain flushes every 60s or 1,000 events. The hot
  tier (REST polling / SSE) is the real-time path; the table is history.
- **Duplicates**: writes are append-only; a drain crash between commit
  and ack can (rarely) duplicate rows. Deduplicate defensively:

```sql
SELECT * FROM catalyst.system.events
WHERE stream = 'events:query'
QUALIFY ROW_NUMBER() OVER (PARTITION BY entry_id ORDER BY ingested_at) = 1
```

- **Exclusions**: `events:auth` is never persisted (it stays in the hot
  tier behind `user_management` GBAC). `events:serving` and
  `events:compute` are never persisted either (CAT-396): the table is
  readable by every query user, so it cannot keep one Workspace's events
  from another's members. Rows of those streams written before that
  change are still in the table.

---

## 16. MCP Server (Agent-Native Interface)

With the `mcp_enabled` flag on, the API serves an MCP server at
`https://catalyst-api.atom.splittingatom.io/mcp` (streamable HTTP).
Send your `X-API-Key` header on the MCP connection — every tool call is
proxied back through the REST API with your credentials, so your key's
permissions bound exactly what each tool can do.

| Tool | Proxies |
|------|---------|
| `list_streams` | GET /event-hub/streams |
| `list_event_types` | GET /event-hub/catalog: every event type; with `event_type`, its schema and a sample |
| `poll_events` | GET /event-hub/streams/{stream}/events |
| `read_group` / `ack_group` | consumer-group read/ack |
| `subscribe_webhook` | POST /event-hub/subscriptions |
| `list_namespaces` / `list_tables` / `describe_table` | catalog discovery |
| `query_sql` | POST /query/sql |
| `query_sql_readonly` | POST /query/sql with `read_only: true`: one SELECT only, no file/network access, `readOnlyHint` |
| `query_event_log` | read-only SQL pre-scoped to catalyst.system.events (dedupe built in) |
| `publish_message` | POST /event-hub/publish (agent topics) |

Example client config (Claude Code):

```json
{
  "mcpServers": {
    "catalyst": {
      "type": "http",
      "url": "https://catalyst-api.atom.splittingatom.io/mcp",
      "headers": {"X-API-Key": "sk_live_..."}
    }
  }
}
```
