# Event Hub

Real-time event publishing and consumption for the Catalyst AI Datalake using Valkey Streams.

**Status:** Phase 2 (Consumer Infrastructure) shipped
**Last Updated:** 2026-07-11

---

## 1. Overview

The Event Hub provides a centralized publish/subscribe system built on Valkey Streams. It enables real-time event publishing when things happen in Catalyst -- tables created, schemas changed, data ingested, jobs completed, and more.

Shipped functionality (Phases 1 and 2):
- Valkey Streams wrapper with fail-safe publishing
- Standardized event envelope format
- 10 streams with configurable retention
- Background stream trimmer daemon
- Prometheus metrics for observability
- Catalog event integration (automatic publishing on catalog operations)
- Health and stream info API endpoints
- GBAC stream access control (per-stream module/level requirements)
- REST publish endpoint (`POST /event-hub/publish`)
- Cursor-based event polling (`GET /event-hub/streams/{stream}/events`)
- Server-Sent Events endpoint fed by Valkey Pub/Sub fanout (`GET /event-hub/sse`)
- Subscriptions API (SSE, webhook, consumer_group deliveries)
- Webhook delivery worker with retry/backoff
- Additional producers: query, ingestion, config, and auth events

See [event-hub-agent-development.md](event-hub-agent-development.md) for the agent-facing development guide.

> **Events can now wake agents.** The Event Hub is wired to Foundry agents via the
> **Reaction** primitive — *when this event happens, run this agent with this
> prompt, under these guardrails*. A consumer-group dispatcher matches events and
> spawns a headless Agent Runtime whose prompt is the rendered event; the agent's
> result is published back to `agents:results` with the same `correlation_id`, so
> cascades emerge for free. Build and arm Reactions in the **Event Hub Console**
> (`/event-hub` in the portal). Full reference:
> [event-driven-agents.md](event-driven-agents.md).

### Design Principles

1. **Graceful Degradation** -- The Event Hub never impacts the caller. All public methods catch exceptions, log warnings, and return safe defaults. If Valkey is unavailable, catalog operations continue unaffected.
2. **Isolation** -- Event Hub uses a separate Valkey database (default: DB 1) from the cache and rate-limiting database (DB 0).
3. **Feature-Gated** -- Controlled by the `event_hub_enabled` feature flag. When disabled, `get_event_hub()` returns `None` and all endpoints return 404.

---

## 2. Feature Flag

The Event Hub is gated by the `event_hub_enabled` feature flag stored in the `feature_flags` table.

**Enable via API:**
```bash
curl -X POST http://192.168.1.18:8000/config/v2/flags \
  -H "Content-Type: application/json" \
  -d '{"flag_key": "event_hub_enabled", "enabled": true, "description": "Enable Event Hub real-time event publishing"}'
```

**Toggle:**
```bash
curl -X POST http://192.168.1.18:8000/config/v2/flags/event_hub_enabled/toggle
```

When disabled:
- `get_event_hub()` returns `None`
- Catalog operations skip event publishing silently
- `/event-hub/health` and `/event-hub/streams` return 404
- The trimmer daemon skips trim cycles

---

## 3. Event Envelope

Every event published to the Event Hub follows a standardized envelope structure regardless of stream.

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

### Envelope Fields

| Field | Type | Description |
|-------|------|-------------|
| `event_type` | string | Dot-notation event type (e.g., `table.created`, `column.added`) |
| `source` | string | Service that produced the event (e.g., `catalog-service`) |
| `timestamp` | string | ISO 8601 timestamp in UTC |
| `correlation_id` | string | UUID for tracing related events |
| `actor` | object | Who or what caused the event |
| `actor.type` | enum | `user`, `service_account`, `agent`, or `system` |
| `actor.id` | string | Actor identifier (user UUID, service account ID, etc.) |
| `actor.name` | string | Human-readable actor name |
| `subject` | object | What the event is about |
| `subject.type` | string | Resource type (`namespace`, `table`, `column`, etc.) |
| `subject.identifier` | string | Full resource identifier (e.g., `baseball.mlb.batting`) |
| `subject.catalog` | string | Catalog name extracted from identifier |
| `subject.namespace` | string | Namespace name extracted from identifier |
| `data` | object | Event-specific payload (free-form) |
| `metadata` | object | Access control and retention metadata |
| `metadata.module` | string | Catalyst module that produced the event |
| `metadata.access_level_required` | string | Minimum permission level to read this event |
| `metadata.ttl_hours` | int | Suggested time-to-live in hours (default: 168 = 7 days) |
| `metadata.workspace` | string | Foundry Workspace the event belongs to. Set only on `events:serving` and `events:compute` (section 4.1) |
| `metadata.visibility` | string | `workspace` (every member) or `private` (the owner only). Empty outside the Foundry streams |
| `metadata.owner_id` | string | User id of the owner of the deployment or Runtime the event is about |
| `metadata.test` | bool | `true` on a sample event somebody sent to their own subscription (section 6.2); otherwise `false` |

### Serialization

Valkey Streams require all field values to be strings. The `EventEnvelope.to_stream_dict()` method serializes complex fields (actor, subject, data, metadata) as JSON strings. Use `EventEnvelope.from_stream_dict()` to deserialize entries read from a stream.

---

## 4. Stream Topology

The Event Hub defines 10 streams, each with its own retention policy.

| Stream Key | Max Length | Max Age (Days) | Purpose |
|------------|-----------|----------------|---------|
| `events:catalog` | 10,000 | 30 | Namespace, table, and domain lifecycle events |
| `events:schema` | 10,000 | 30 | Column add, drop, rename, update events |
| `events:auth` | 50,000 | 7 | Authentication and authorization events |
| `events:query` | 50,000 | 3 | SQL query execution events |
| `events:ingestion` | 25,000 | 14 | Data ingestion events |
| `events:config` | 5,000 | 90 | Configuration and feature flag changes |
| `events:scheduler` | 25,000 | 14 | Scheduled job execution events |
| `events:workloads` | 25,000 | 7 | Reactor workload events |
| `events:storage` | 5,000 | 30 | S3 storage operations |
| `events:system` | 10,000 | 7 | System-level events (startup, shutdown, health) |
| `events:serving` | 25,000 | 14 | Foundry Model Serving: models, versions, deployments, keys. Workspace-scoped (section 4.1) |
| `events:compute` | 25,000 | 14 | Foundry Runtimes and applications. Workspace-scoped (section 4.1) |

The table lists the streams this page describes. `STREAM_RETENTION` in `core/event_hub.py` is the full list.

Retention is enforced in three ways:
1. **On publish** -- `XADD` with approximate `MAXLEN` trims the stream when adding new entries.
2. **Background trimmer, length** -- A daemon thread runs `XTRIM MAXLEN` on all streams at a configurable interval (default: every 5 minutes).
3. **Background trimmer, age** -- The same thread runs `XTRIM MINID`:
   - On `events:serving` and `events:compute` always, and to the entry: nothing older than 14 days is left after a pass.
   - On every other stream only when the feature flag `event_hub_age_trim_enabled` is on **and** the lake drain has finished its first pass (the key `event_log:backfill_complete`). Until then their Max Age is not enforced. The gate keeps history the drain has yet to save. The two Foundry streams are never written to the lake, so it protects nothing there. This trim is approximate: it drops whole nodes of about 100 entries.

The copies of Foundry events in `events:all` are trimmed with `events:all`, not after 14 days.

---

### 4.1 Foundry streams: one Workspace's events for its members only

`events:serving` and `events:compute` carry the events of every Foundry Workspace. Reading them takes two checks (CAT-396):

1. **The stream.** Reader access to the `workspaces` module, like any other stream's module rule.
2. **Each event.** An event is delivered only to a member of the Workspace it belongs to. An event of a **private** deployment or application is delivered only to its owner, and only while the owner is still a member. Super admins receive everything.

An event whose Workspace cannot be determined is delivered to super admins only. That covers an event published without a scope, one whose metadata does not parse, and every entry written to these streams before this change.

**Where the rule runs.** `core/event_scope.py::entry_visible` is the one decision, and every path that hands out events calls it:

| Path | What a reader who may not see an entry gets |
|------|---------------------------------------------|
| `GET /event-hub/streams/{stream}/events` | The entry is skipped; the cursor still moves past it |
| `POST .../groups/{group}/read` | The entry is acknowledged for the group, so it is never delivered and never pending |
| `GET /event-hub/sse` | The message is not sent |
| `events:all` (the firehose), by any of the three | The same, decided by the stream the entry came from |
| Webhooks | Not available on these streams, except to super admins: a webhook fires with nobody present, so membership cannot be checked |
| `catalyst.system.events` (the lake log, which the console's Cascade view reads) | These two streams are never written to the lake: the table has no per-row access rule |
| Reaction dry run and the Reaction dispatcher | Only entries the Reaction's owner may see are scanned or dispatched |
| MCP tools `poll_events`, `read_group`, `ack_group`, `subscribe_webhook` | They call the REST endpoints above as the signed-in person. `query_event_log` reads the lake log, which no longer receives these streams |

**Who is a member.** The API asks the compute service (`GET /foundry/workspaces`) with the caller's own credential, and reuses the answer for 30 seconds per person. So a person removed from a Workspace stops receiving its events within 30 seconds. If the lookup fails, the request is answered `503` and nothing is read: a failed lookup is never treated as "no Workspaces", because a consumer group would then acknowledge, and so lose, the reader's own events. Service accounts have no Workspace identity and receive nothing from these streams.

**Consumer groups.** A group belongs to the person who created its subscription and delivers what that person may see. Only the owner can read or acknowledge a group on these streams or on `events:all`; a super admin can still delete it. The cost of filtering inside a group: every group reads every entry of the stream and discards the ones of other Workspaces, so a reader in a small Workspace pays for the traffic of all of them.

**Publishing.** Nobody but the platform and super admins can publish to these streams (they are absent from `STREAM_PUBLISH_ACCESS`), because the Workspace an event claims is what the rule trusts.

**The container of a model.** `compute.runtime.*` events of a model's container always reach its owner and super admins only, also when the deployment is shared: the container's own access tier says nothing about the model, and the compute service does not know the deployment's access. The same holds for a Runtime of an unknown type or tier. Members follow a shared model by its `serving.deployment.*` events.

**The stamp is taken when the event is published.** Making a deployment private later does not hide the events it published while it was shared, and opening it does not reveal the ones it published while private.

#### Model and application events

| Event | Stream | When |
|-------|--------|------|
| `serving.deployment.deployed` | `events:serving` | A model deploy or promote finished and serves |
| `serving.deployment.rolled_back` | `events:serving` | A rollback finished |
| `serving.deployment.failed` | `events:serving` | A deploy, promote or rollback did not finish, or a registration that was to deploy failed before the deploy started: the validation, a missing file, the quota (`data.error`, at most 500 characters) |
| `serving.deployment.unhealthy` | `events:serving` | A model that was healthy no longer is: its container stopped, failed or is gone (`data.status`, `data.message`). New in CAT-396 |
| `serving.deployment.status_changed` | `events:serving` | Every status change, the recovery included |
| `compute.application.deployed` | `events:compute` | A deploy or rollback of an application finished (`data.kind` is `deploy` or `rollback`, with `ref`, `commit_sha`, `deploy_id`), or a new application became ready for the first time (`kind` is `provision`; a later start is `compute.runtime.ready` only). New in CAT-396 |
| `compute.application.failed` | `events:compute` | A deploy or rollback failed (`data.step`, `data.reason`), or an application never became ready. New in CAT-396 |
| `compute.application.unhealthy` | `events:compute` | An application that was serving crashed, or restarted three times in 15 minutes (`data.reason`). New in CAT-396 |

A registration that fails before its deploy carries `registration_id`, and `deployment_id` only when the model already has a deployment. It is visible like that deployment, or like the one the request would have made. It reaches only the requester when the deployment is somebody else's, or when the requested access is not known because the service restarted during the validation. A registration with `deploy: false` publishes no failure.

`data` on the model events has `workspace`, `project`, `model` and `deployment_id`; on the application events `runtime_id`, `name`, `project_ref` and `workspace_ref`. Reasons are capped at 500 characters. No event carries log output, environment values, key material or tokens; a key event carries the key's prefix and name only.

Not published: a failed application deploy whose compute pod was killed without warning. Its row is marked failed later, when somebody next looks at it, and that path publishes nothing.

The other events on these streams (`serving.model.*`, `serving.version.*`, `serving.key.*`, `compute.runtime.*`) follow the same Workspace rule. `agent.*` and `compute.envvar.*` events carry no Workspace scope and reach super admins only.

---

## 5. Catalog Event Mapping

Catalog operations are automatically published to the Event Hub when `event_hub_enabled` is active. The mapping from `CatalogOperationType` to stream and event type is defined in `core/event_type_mapping.py`.

### Namespace and Table Operations (events:catalog)

| Operation | Event Type |
|-----------|-----------|
| CREATE_NAMESPACE | `namespace.created` |
| DROP_NAMESPACE | `namespace.dropped` |
| UPDATE_NAMESPACE | `namespace.updated` |
| CREATE_TABLE | `table.created` |
| DROP_TABLE | `table.dropped` |
| UPDATE_TABLE | `table.updated` |
| DELETE_ROWS | `rows.deleted` |
| OVERWRITE_FILTERED | `rows.overwritten` |
| ROLLBACK_TABLE | `table.rolledback` |
| CREATE_DOMAIN | `domain.created` |
| DROP_DOMAIN | `domain.dropped` |

### Schema Operations (events:schema)

| Operation | Event Type |
|-----------|-----------|
| ADD_COLUMN | `column.added` |
| DROP_COLUMN | `column.dropped` |
| RENAME_COLUMN | `column.renamed` |
| UPDATE_COLUMN | `column.updated` |

### Identity Events (events:auth)

`core/auth_events.py` (CAT-198) is the single producer of identity events. Every
`auth_audit_log` write in `core/auth_repository.py` and
`core/user_api_keys_repository.py` calls `record_audit_event()`. The matching
event is staged and published **after the transaction commits**, so a
rolled-back change is never announced. Publishing is fire-and-forget: a failure
is logged and counted in `catalyst_auth_events_publish_failures_total` and
never fails the request. Routes never publish auth events themselves.

| Event type | From audit type | Subject | Notable `data` |
|------------|-----------------|---------|----------------|
| `user.created` | `user_created` | user | `target_user_id`, `target_email` |
| `user.deactivated` | `user_deleted` (soft) or `user_updated` (`is_active` true→false) | user | `target_user_id` |
| `user.reactivated` | `user_updated` (`is_active` false→true) | user | `target_user_id` |
| `user.deleted` | `user_deleted` (hard) | user | `target_user_id` |
| `user.login` | `login_success` | user (email) | actor = Catalyst user id (IdP subject if not yet synced), actor name = email |
| `user.password_reset` | `password_change` (admin reset) | user | `target_user_id`, `target_email` |
| `permission.changed` | `user_updated` (role / super admin / groups), `role_updated` (permissions), `group_updated` / `group_role_*` (permissions or members), `role_deleted`, `group_deleted`, `permission_changed` | user, role or group | `reason` (`role_id`, `is_super_admin`, `group_ids`, `permissions`, `members`, `deleted`) |
| `group.role_assigned` / `group.role_removed` | `group_role_assigned` / `group_role_removed` | group | `group_id`, `old_role_id`, `new_role_id` |
| `apikey.revoked` / `apikey.rotated` | `api_key_revoked` / `api_key_rotated` | service_account | `service_account_id`, `account_name` |
| `personal_key.revoked` / `personal_key.rotated` | `personal_key_revoked`, `personal_keys_revoked_password_change` / `personal_key_rotated` | personal_key (or user, for bulk revocation) | `owner_user_id`, `key_name`, `reason`, `keys_revoked` |
| `user.groups_synced` / `group.synced` | `user_group_sync` / `group_sync_from_idp` | user / group | `source: idp` |

Payloads carry only chosen fields. IP addresses and user agents from the audit
row are never copied. Login failures and permission denials are not published,
because of their volume and their use in brute-force probing.

**Writing them.** Only `core/auth_events.py` should produce identity events.
`POST /event-hub/publish` to `events:auth` requires `user_management:admin`
(only super admins hold it today), so contributors cannot forge them.

**Reading them.** `events:auth` needs `user_management:contributor` to subscribe
(`core/event_stream_access.py`). Webhook subscriptions to it are re-authorized
against the owner's *current* permissions on every dispatch (a demoted or
deactivated owner stops receiving events). Identity events **never reach the durable
Iceberg log** (owner decision, CAT-208). The query engine has no per-table
ACL, so anything in `catalyst.system.events` would be visible to every
query-module user. `events:auth` is hard-coded in `NEVER_PERSISTED_STREAMS`
(`config/settings.py`) and the drain checks that list directly.
`EVENT_LOG_EXCLUDED_STREAMS` can add more streams but cannot remove it.
Identity events therefore live only in the hot tier (7 days, 50k entries).
`auth_audit_log` in the app DB remains the durable record.

### How It Works

The `CatalogManager._publish_event()` method is called after each catalog audit entry is recorded. It:

1. Checks if the Event Hub is available (feature flag enabled and Valkey connected)
2. Looks up the operation in `CATALOG_EVENT_MAP` to find the target stream and event type
3. Builds an `EventEnvelope` with actor information from the audit context
4. Publishes to the appropriate stream via `hub.publish(stream_key, event)`
5. Never raises exceptions -- failures are logged and silently ignored

---

## 6. API Endpoints

All endpoints are gated by the `event_hub_enabled` feature flag and return 404 when the flag is disabled. Stream-level access is enforced via GBAC (`core/event_stream_access.py`): reading a stream requires reader access to its module, publishing requires contributor access. The Foundry streams add a per-event Workspace rule (section 4.1).

| Endpoint | Description |
|----------|-------------|
| `GET /event-hub/health` | Valkey connectivity and per-stream status |
| `GET /event-hub/streams` | Stream list with retention and current length |
| `POST /event-hub/publish` | Publish an event to a stream |
| `GET /event-hub/streams/{stream}/events` | Cursor-paginated polling with optional `event_type` and `subject_*` glob filters |
| `POST /event-hub/streams/{stream}/groups/{group}/read` | Consumer-group poll: unacknowledged entries again after a set time, then new ones (poll-only; `block_ms` rejected). Section 6.1 |
| `POST /event-hub/streams/{stream}/groups/{group}/ack` | Acknowledge consumer-group entries |
| `GET /event-hub/streams/{stream}/groups/{group}/status` | Lag of a consumer group: undelivered, pending, expired, dead letters |
| `GET /event-hub/streams/{stream}/groups/{group}/dead-letter` | Entries delivered the maximum number of times and never acknowledged |
| `POST /event-hub/streams/{stream}/groups/{group}/dead-letter/ack` | Discard dead letters |
| `POST /event-hub/subscriptions` | Create an SSE, webhook, or consumer_group subscription (provisions the group) |
| `GET /event-hub/subscriptions` | List the caller's subscriptions |
| `DELETE /event-hub/subscriptions/{id}` | Delete a subscription (tears down the group) |
| `POST /event-hub/subscriptions/{id}/test` | Send a sample event to one of your own subscriptions. Section 6.2 |
| `GET /event-hub/catalog` | Every event type, with description, schema and sample. Section 6.2 |
| `POST /event-hub/filter-trial` | Which recent events a filter would have matched. Section 6.2 |
| `GET /event-hub/sse` | Server-Sent Events live stream (auth via `token` query param; `?streams=events:all` serves the firehose) |

### 6.1 Consumer groups: at-least-once delivery

A consumer group is the delivery method for a subscriber that must not lose events and has no inbound address: it polls, handles each event, and acknowledges it. Create one with `POST /event-hub/subscriptions` (`delivery: consumer_group`); it starts at the end of the stream. (CAT-397)

**Redelivery.** An entry that was read and not acknowledged is returned again by a later `read` once it has waited 60 seconds since its last delivery. Whichever consumer name asks gets it. Set the time for the deployment with `EVENT_HUB_REDELIVER_AFTER_SECONDS`, or per call with `?redeliver_after_seconds=` (5 to 86400). Choose it longer than the subscriber needs to handle and acknowledge an event; shorter only produces duplicates.

**Stable id.** Every event has `entry_id`, the Valkey stream id of the entry. It is the same on every delivery of that entry, so it is the key to drop duplicates by. It is unique within a stream; an entry read from `events:all` has the firehose's own id, not the id it has on the stream it came from, so a subscriber reading both should key on stream and id together.

**Delivery counter.** `delivery_count` is 1 on the first delivery and one higher each time; `redelivered` is true from the second.

**Dead letters.** After 5 deliveries (`EVENT_HUB_MAX_DELIVERIES`) an entry that is still not acknowledged is not delivered a sixth time. It moves to the group's dead-letter list and stops being pending. Nothing is dropped: `GET .../dead-letter` returns the full events with their `delivery_count`, and they stay until the subscriber discards them with `POST .../dead-letter/ack` (`entry_ids` are the `dead_letter_id` values). The list holds 10,000 entries; beyond that the oldest go, and `status` reports how many as `dead_letter.dropped`.

**Response of `read`.**

```json
{
  "events": [{"entry_id": "1798652817553-1", "delivery_count": 2, "redelivered": true,
              "event_type": "serving.deployment.failed", "...": "..."}],
  "stream": "events:serving", "group": "kaiju", "consumer": "default",
  "filtered": 12, "redelivered": 1, "dead_lettered": 0,
  "expired": {"unread": 0, "pending": 0, "last_at": null},
  "has_more": false,
  "redeliver_after_seconds": 60, "max_deliveries": 5
}
```

`filtered` counts entries acknowledged on the subscriber's behalf because the subscription's filters or the Workspace rule (section 4.1) exclude them. One call never returns more than `count` events; it looks at up to 1,000 entries to find them, and `has_more` says whether to poll again at once. `expired` holds the group's running totals (see below).

**Access is checked on every call**, never remembered from when the subscription was made. The caller's credential, account and permissions are resolved by the request itself (the API reuses a resolved credential for at most 30 seconds, `AUTH_RESOLVED_CACHE_TTL`). A deactivated account or a revoked key is refused `401`, a person who lost the module grant `403`, and Workspace membership is looked up again (reused for at most 30 seconds). When a super admin operates somebody else's group, the owner's account and stream access are checked instead, and the call is refused if the owner is gone. An open SSE connection is checked the same way every 30 seconds and closed with an `error` event when access has ended.

**Lag: `GET .../status`.**

| Field | Meaning |
|-------|---------|
| `undelivered` | Entries in the stream not yet handed to the group. `undelivered_exact` is false when it is a lower bound (counted up to 1,000) |
| `pending` | Entries handed out and not acknowledged. `oldest_pending_age_ms` is the longest wait since a delivery |
| `behind_ms` | Time between the last entry delivered and the newest entry in the stream; 0 when caught up |
| `expired.unread` | Entries that retention removed **before the group read them**. These events are lost to this subscriber |
| `expired.pending` | Entries that were delivered, not acknowledged, and removed by retention before they could be delivered again |
| `expired.any`, `expired.last_at` | Whether either counter is above zero, and when it last rose |
| `expired.tracked` | False for a group created before CAT-397 that has not read to the end of its stream since: it cannot tell yet |
| `dead_letter.count`, `.total`, `.dropped` | Dead letters now, ever, and pushed out by the list's limit |
| `last_delivered_id`, `first_entry_id`, `last_entry_id`, `stream_length`, `consumers` | Positions and sizes |

The counts are of the stream before any filter. On a Workspace-scoped stream `undelivered` includes other Workspaces' entries, which the group will read and discard.

How `expired.unread` is found: the server keeps, per group, how many entries the group has been given the chance to read (`entries-read`) and, per stream, how many were ever added (`entries-added`). When the group's position has fallen behind the first entry still in the stream, the difference, less what is still there, is what was trimmed unread. The server forgets this at the group's next read, so the Event Hub records it before each read and each status call. It remembers what it counted from the group's position, so a loss that grows while the group is away is counted in full and only once. Valkey's own `lag` field is used for `undelivered` when it is present. Both fields exist since Redis 7.0; the behaviour was checked on Valkey 7.2 (the version in the cluster) and 8.1. A group is created with `ENTRIESREAD` so that these numbers are valid from its first entry.

**Keys.** Besides the streams, the Event Hub database holds `eventhub:dlq:{stream}:{group}` (a stream: the dead letters) and `eventhub:groupstats:{stream}:{group}` (a hash: the counters). Both are removed with the subscription.

### 6.2 The event catalog, and trying a trigger

(CAT-398) All three are also in the Foundry console under **Event Hub > Catalog**. Agents read the catalog with the MCP tool `list_event_types`.

**Catalog.** `GET /event-hub/catalog` lists every event type the platform publishes: stream, description, who receives it (`audience`: `stream_readers`, `workspace_members` or `super_admins`), whether it is deprecated and what replaces it, and whether the caller may read the stream (`can_read`). `?stream=` narrows it. `?event_type=` returns one type with the JSON schema of its `data` and a sample event; `?detail=true` does so for the whole list (about 200 KB). It is documentation, the same for every signed-in person; samples are made up.

The entries live in `core/event_catalog/`, by area: `lake.py`, `foundry.py` and `agents.py` (Foundry's own agents and Reactions, apart so they can be deleted together). `tests/unit/test_event_catalog.py` reads the publish calls out of the source and fails when

- a published type has no entry, or an entry is left for a type nobody publishes;
- a publish call names its type in a way the test cannot follow;
- something writes to a stream without an `EventEnvelope`.

So a new event type needs an `EventType` in the same change. The schema comes from the same field list as the sample. Publishers may add keys: a subscriber must ignore what it does not know.

**Filter trial.** `POST /event-hub/filter-trial` takes what a subscription would have and answers which events of the last `hours` (default 24, at most 168) it would have received:

```json
{"streams": ["events:serving"], "event_types": ["serving.deployment.failed"],
 "filters": {"subject_identifier": "*"}, "hours": 24, "limit": 20}
```

```json
{"hours": 24, "considered": 41, "matched": 2,
 "streams": [{"stream": "events:serving", "considered": 41, "matched": 2, "complete": true}],
 "events": [{"entry_id": "...", "event_type": "serving.deployment.failed", "...": "..."}]}
```

It consumes nothing. The caller needs read access to each stream, and the Workspace rule (section 4.1) applies before anything is counted: `considered` and `matched` cover only events the caller may read, and nothing in the answer depends on how many others there are. `complete` is false when the 2,000 newest readable events did not reach back to the start of the period. If Workspace membership or the Event Hub cannot be reached the answer is `503`, never "no matches". Events past their retention are gone, so a long period can reach further back than the stream does. 30 trials per person and minute.

**Test event.** `POST /event-hub/subscriptions/{id}/test` with `{"event_type": "serving.deployment.failed"}` sends the catalog's sample to that subscription.

- Only the subscription's owner may; anybody else, super admins included, gets `404`. The owner must be able to read the stream now, and the subscription must be active and take the type (`400` otherwise).
- It is marked: `metadata.test` is `true`, `entry_id` starts with `test:`, and a webhook call has the header `X-Event-Test: true`. The actor is the person who sent it.
- It never enters a stream. It does not reach the firehose, SSE, `catalyst.system.events`, metrics, a Reaction or another subscription.
- A **consumer group** gets it with its next read, ahead of real events. It comes again until acknowledged on the usual `ack` endpoint. After the maximum number of deliveries it is discarded, not dead-lettered. It waits at most 24 hours, and is not counted in the group's `status`.
- A **webhook** gets it like any event, signature and retries included. On `events:serving` and `events:compute` only a super admin's webhook does, as with real events.
- An **SSE** subscription cannot be tested (`400`): an open connection is not tied to a subscription.
- The subscription's filters are not applied, since the sample's names are made up. `passes_filters` in the answer says whether the sample would have passed them.
- 20 per person and minute.

A subscriber decides itself what a test does. One that must not act on made-up data has to look at `metadata.test`.

### GET /event-hub/health

Returns Event Hub health status including Valkey connectivity and per-stream information.

**Response (healthy):**
```json
{
  "status": "healthy",
  "valkey_connected": true,
  "streams": {
    "events:catalog": {
      "length": 42,
      "groups": 0
    },
    "events:schema": {
      "length": 15,
      "groups": 0
    }
  }
}
```

**Response (unavailable):**
```json
{
  "status": "unavailable",
  "valkey_connected": false,
  "streams": {}
}
```

### GET /event-hub/streams

Lists all streams with current length and retention policy configuration.

**Response:**
```json
{
  "streams": {
    "events:catalog": {
      "max_length": 10000,
      "max_age_days": 30,
      "current_length": 42
    },
    "events:schema": {
      "max_length": 10000,
      "max_age_days": 30,
      "current_length": 15
    },
    "events:auth": {
      "max_length": 50000,
      "max_age_days": 7,
      "current_length": 0
    }
  }
}
```

---

## 7. Configuration

The Event Hub uses the shared Valkey connection settings plus its own configuration variables.

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `VALKEY_HOST` | `localhost` | Valkey server host (shared with cache/rate-limiting) |
| `VALKEY_PORT` | `6379` | Valkey server port (shared) |
| `VALKEY_PASSWORD` | *(none)* | Valkey password if authentication is enabled (shared) |
| `EVENT_HUB_VALKEY_DB` | `1` | Valkey database number for Event Hub streams. Must differ from `VALKEY_DB` (default: 0) used by cache and rate-limiting. |
| `EVENT_HUB_MAX_CONNECTIONS` | `10` | Maximum connections in the Event Hub connection pool |
| `EVENT_HUB_TRIM_INTERVAL_SECONDS` | `300` | Seconds between background stream trim operations (default: 5 minutes) |
| `EVENT_HUB_REDELIVER_AFTER_SECONDS` | `60` | Seconds an entry read from a consumer group and not acknowledged waits before it is delivered again (5 to 86400) |
| `EVENT_HUB_MAX_DELIVERIES` | `5` | Deliveries after which an unacknowledged entry becomes a dead letter |
| `COMPUTE_SERVICE_URL` | `http://compute:8000` | Where the API asks for a caller's Workspaces (section 4.1) |

### Feature Flag

| Flag | Default | Description |
|------|---------|-------------|
| `event_hub_enabled` | `false` | Master switch for Event Hub. When disabled, no events are published and API endpoints return 404. |

---

## 8. Prometheus Metrics

These metrics are exposed at `/metrics` for monitoring Event Hub activity.

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `catalyst_events_published_total` | Counter | `stream`, `event_type` | Total events successfully published |
| `catalyst_events_publish_errors_total` | Counter | `stream` | Total publish failures (Valkey errors, serialization errors) |
| `catalyst_events_stream_length` | Gauge | `stream` | Current number of entries in each stream (updated on health check) |
| `catalyst_auth_events_publish_failures_total` | Counter | `event_type` | Identity events (`core/auth_events.py`) that failed to publish and were dropped; the auth write itself still succeeded |

### Example PromQL Queries

**Event publish rate by stream:**
```promql
sum(rate(catalyst_events_published_total[5m])) by (stream)
```

**Error rate:**
```promql
sum(rate(catalyst_events_publish_errors_total[5m])) by (stream)
```

**Stream sizes:**
```promql
catalyst_events_stream_length
```

---

## 9. Graceful Degradation

The Event Hub is designed to never impact core datalake operations.

| Scenario | Behavior |
|----------|----------|
| Feature flag disabled | `get_event_hub()` returns `None`. Catalog operations skip publishing. API endpoints return 404. |
| Valkey unavailable | `get_event_hub()` returns `None` during initialization. Existing hub instance returns safe defaults (empty lists, zero counts, `None`). |
| Publish failure | Exception caught, warning logged, `EVENTS_PUBLISH_ERRORS_TOTAL` incremented. Caller receives `None` instead of entry ID. |
| Trim failure | Exception caught, warning logged. Trimmer continues to next stream. |
| Metrics failure | Exception caught silently. Event publishing is not blocked by metric recording failures. |

---

## 10. Background Trimmer

The trimmer is a daemon thread that runs `XTRIM` on all configured streams at a regular interval.

- **Started** during API startup (`startup_event` in `api/main.py`) when `event_hub_enabled` is active
- **Stopped** during API shutdown (`shutdown_event`)
- **Interval** controlled by `EVENT_HUB_TRIM_INTERVAL_SECONDS` (default: 300 seconds)
- **Behavior** runs approximate `XTRIM` with each stream's configured `max_length`
- **Logging** logs trimmed stream counts at INFO level when entries are trimmed

---

## 11. Usage Examples

### Publishing Events (Python)

```python
from core.event_hub import get_event_hub
from models.events import EventEnvelope, Actor, ActorType, Subject, EventMetadata

hub = get_event_hub()
if hub is not None:
    event = EventEnvelope(
        event_type="ingestion.completed",
        source="ingestion-service",
        actor=Actor(type=ActorType.USER, id="user-uuid", name="admin@example.com"),
        subject=Subject(
            type="table",
            identifier="baseball.mlb.batting",
            catalog="baseball",
            namespace="mlb",
        ),
        data={"rows_ingested": 5000, "file": "batting_2024.csv"},
        metadata=EventMetadata(module="ingestion"),
    )
    entry_id = hub.publish("events:ingestion", event)
```

### Reading Events (Polling)

```python
hub = get_event_hub()
if hub is not None:
    entries = hub.read("events:catalog", last_id="0", count=50)
    for entry_id, fields in entries:
        event = EventEnvelope.from_stream_dict(fields)
        print(f"{event.event_type}: {event.subject.identifier}")
```

### Consumer Groups

```python
hub = get_event_hub()
if hub is not None:
    # Create a consumer group (idempotent)
    hub.create_consumer_group("events:catalog", "my-processor", start_id="0")

    # Read as a consumer in the group
    entries = hub.subscribe(
        stream="events:catalog",
        group="my-processor",
        consumer="worker-1",
        count=10,
    )

    for entry_id, fields in entries:
        event = EventEnvelope.from_stream_dict(fields)
        # Process event...
        hub.ack("events:catalog", "my-processor", entry_id)
```

---

## 12. File Reference

| File | Purpose |
|------|---------|
| `core/event_hub.py` | EventHub class, singleton management, stream retention config |
| `core/event_hub_trimmer.py` | Background daemon thread for stream trimming |
| `core/event_type_mapping.py` | CatalogOperationType to stream/event_type mapping |
| `models/events.py` | EventEnvelope, Actor, Subject, EventMetadata Pydantic models |
| `core/event_scope.py` | Workspace scoping of the Foundry streams: the stamp, the membership lookup, the per-entry rule |
| `core/event_delivery.py` | Consumer-group delivery: redelivery, delivery counter, dead letters, lag |
| `core/event_catalog/` | Every published event type: description, schema, sample |
| `core/event_test_delivery.py` | Filter trial and test events |
| `core/event_stream_access.py` | Stream to module access map |
| `api/routes/event_hub.py` | Health and streams API endpoints |
| `core/metrics.py` | Prometheus metric definitions (3 Event Hub metrics) |
| `core/catalog.py` | CatalogManager._publish_event() integration |

---

## 13. Phase Roadmap

### Phase 1 -- Foundation (Shipped)
- Valkey Streams wrapper with fail-safe publishing
- Standardized event envelope format
- 10 streams with retention policies
- Background stream trimmer
- Prometheus metrics
- Catalog event integration
- Health and stream info endpoints

### Phase 2 -- Consumer Infrastructure (Shipped)
- SSE real-time delivery fed by Valkey Pub/Sub fanout
- REST publish and cursor-based polling endpoints
- Subscriptions API with GBAC stream access control
- Webhook delivery worker with retry/backoff
- Additional event producers (auth, query, ingestion, config)

### Phase 3 -- AI Agent Integration (Shipped)
- Agent task streams (`agents:tasks`, `agents:results`, `agents:messages`, `agents:status`)
- Agent-to-agent communication via logical topics (subject filters + consumer groups)
- `events:all` unified firehose stream (compositional GBAC)
- Durable event log in Iceberg (`catalyst.system.events`, `event_log_enabled` flag)
- Consumer-group REST endpoints (poll-only read + ack, subscription-row ownership)
- MCP server for agent-native access (`/mcp`, `mcp_enabled` flag)
- Subject-level subscription filters (fnmatch globs)

See [event-hub-agent-development.md](event-hub-agent-development.md) §14-16 for the agent-facing walkthroughs.
