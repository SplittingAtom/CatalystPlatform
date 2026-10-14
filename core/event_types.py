"""Canonical Event Hub event-type constants.

Convention: ``<noun>.<verb-past-tense>`` — e.g. ``job.completed``,
``job.timed_out``, ``workload.dispatched``, ``system.started``. These
strings are queryable forever in the durable Iceberg event log
(``catalyst.system.events``), so treat additions as append-only and
never rename an existing constant's value.

Internal producers MUST import event types from this module. The
envelope's ``event_type`` field stays a free string — external agents
publish their own types (e.g. ``agent.baseball_stats.loaded``) via
``POST /event-hub/publish``; there is no closed enum.

``EVENT_TYPES_BY_STREAM`` maps each stream to the known types published
on it; a unit test asserts every stream key is a declared stream.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# events:catalog
# ---------------------------------------------------------------------------
NAMESPACE_CREATED = "namespace.created"
NAMESPACE_DROPPED = "namespace.dropped"
NAMESPACE_UPDATED = "namespace.updated"
TABLE_CREATED = "table.created"
TABLE_REGISTERED = "table.registered"
TABLE_DROPPED = "table.dropped"
TABLE_PURGED = "table.purged"
TABLE_UPDATED = "table.updated"
TABLE_ROLLEDBACK = "table.rolledback"
ROWS_DELETED = "rows.deleted"
ROWS_OVERWRITTEN = "rows.overwritten"
DOMAIN_CREATED = "domain.created"
DOMAIN_DROPPED = "domain.dropped"
# Reserved for snapshot-diff CDC (designed but deferred; see the Event
# Hub Evolution plan, decision D-17).
TABLE_DATA_CHANGED = "table.data_changed"

# ---------------------------------------------------------------------------
# events:schema
# ---------------------------------------------------------------------------
COLUMN_ADDED = "column.added"
COLUMN_DROPPED = "column.dropped"
COLUMN_RENAMED = "column.renamed"
COLUMN_UPDATED = "column.updated"
# Opt-in ingest-time evolution (union_by_name) — spec ca722af2 §1.2
SCHEMA_EVOLVED = "schema.evolved"

# ---------------------------------------------------------------------------
# events:query
# ---------------------------------------------------------------------------
QUERY_EXECUTED = "query.executed"
QUERY_FAILED = "query.failed"

# ---------------------------------------------------------------------------
# events:ingestion
# ---------------------------------------------------------------------------
INGESTION_COMPLETED = "ingestion.completed"
INGESTION_FAILED = "ingestion.failed"
# Request produced dead-letter rows in {table}__rejects (spec ca722af2 §2.3)
INGESTION_REJECTED = "ingestion.rejected"

# ---------------------------------------------------------------------------
# events:config
# ---------------------------------------------------------------------------
FLAG_TOGGLED = "flag.toggled"

# ---------------------------------------------------------------------------
# events:auth  (pre-existing types; grandfathered spellings)
# ---------------------------------------------------------------------------
USER_CREATED = "user.created"
USER_DELETED = "user.deleted"
USER_LOGIN = "user.login"
USER_PASSWORD_RESET = "user.password_reset"
# Identity events (CAT-198, published by core/auth_events.py)
USER_DEACTIVATED = "user.deactivated"
USER_REACTIVATED = "user.reactivated"
USER_GROUPS_SYNCED = "user.groups_synced"
PERMISSION_CHANGED = "permission.changed"
GROUP_ROLE_ASSIGNED = "group.role_assigned"
GROUP_ROLE_REMOVED = "group.role_removed"
GROUP_SYNCED = "group.synced"
APIKEY_REVOKED = "apikey.revoked"
APIKEY_ROTATED = "apikey.rotated"
PERSONAL_KEY_REVOKED = "personal_key.revoked"
PERSONAL_KEY_ROTATED = "personal_key.rotated"

# ---------------------------------------------------------------------------
# events:scheduler
# ---------------------------------------------------------------------------
JOB_STARTED = "job.started"
# Run skipped because a live execution holds the single-runner advisory
# lock (spec ca722af2 §3.1, D8)
JOB_SKIPPED_CONCURRENT = "job.skipped_concurrent"
JOB_COMPLETED = "job.completed"
JOB_FAILED = "job.failed"
JOB_TIMED_OUT = "job.timed_out"

# ---------------------------------------------------------------------------
# events:workloads
# ---------------------------------------------------------------------------
WORKLOAD_DISPATCHED = "workload.dispatched"
WORKLOAD_DISPATCH_FAILED = "workload.dispatch_failed"
WORKLOAD_COMPLETED = "workload.completed"
WORKLOAD_FAILED = "workload.failed"
WORKLOAD_TIMED_OUT = "workload.timed_out"

# ---------------------------------------------------------------------------
# events:system
# ---------------------------------------------------------------------------
SYSTEM_STARTED = "system.started"
SYSTEM_STOPPED = "system.stopped"

# ---------------------------------------------------------------------------
# events:features  (Feature Store registry + training-dataset builds,
# spec 3f95f4fa)
# ---------------------------------------------------------------------------
FEATURE_ENTITY_CREATED = "feature.entity.created"
FEATURE_VIEW_CREATED = "feature.view.created"
FEATURE_VIEW_UPDATED = "feature.view.updated"
FEATURE_VIEW_DELETED = "feature.view.deleted"
FEATURE_DATASET_BUILD_STARTED = "feature.dataset.build_started"
FEATURE_DATASET_BUILD_READY = "feature.dataset.ready"
FEATURE_DATASET_BUILD_FAILED = "feature.dataset.build_failed"

# ---------------------------------------------------------------------------
# agents:*  (documented conventions for agent coordination; the set is
# open — agents may publish additional types)
# ---------------------------------------------------------------------------
AGENT_TASK_CREATED = "agent.task.created"
AGENT_TASK_COMPLETED = "agent.task.completed"
AGENT_RESULT_POSTED = "agent.result.posted"
AGENT_MESSAGE_POSTED = "agent.message.posted"
AGENT_STATUS_UPDATED = "agent.status.updated"


EVENT_TYPES_BY_STREAM: dict[str, frozenset[str]] = {
    "events:catalog": frozenset({
        NAMESPACE_CREATED, NAMESPACE_DROPPED, NAMESPACE_UPDATED,
        TABLE_CREATED, TABLE_REGISTERED, TABLE_DROPPED, TABLE_PURGED,
        TABLE_UPDATED, TABLE_ROLLEDBACK, ROWS_DELETED, ROWS_OVERWRITTEN,
        DOMAIN_CREATED, DOMAIN_DROPPED, TABLE_DATA_CHANGED,
    }),
    "events:schema": frozenset({
        COLUMN_ADDED, COLUMN_DROPPED, COLUMN_RENAMED, COLUMN_UPDATED,
        SCHEMA_EVOLVED,
    }),
    "events:query": frozenset({QUERY_EXECUTED, QUERY_FAILED}),
    "events:ingestion": frozenset({
        INGESTION_COMPLETED, INGESTION_FAILED, INGESTION_REJECTED,
    }),
    "events:config": frozenset({FLAG_TOGGLED}),
    "events:auth": frozenset({
        USER_CREATED, USER_DELETED, USER_LOGIN, USER_PASSWORD_RESET,
        USER_DEACTIVATED, USER_REACTIVATED, USER_GROUPS_SYNCED,
        PERMISSION_CHANGED, GROUP_ROLE_ASSIGNED, GROUP_ROLE_REMOVED, GROUP_SYNCED,
        APIKEY_REVOKED, APIKEY_ROTATED, PERSONAL_KEY_REVOKED, PERSONAL_KEY_ROTATED,
    }),
    "events:scheduler": frozenset({
        JOB_STARTED, JOB_COMPLETED, JOB_FAILED, JOB_TIMED_OUT,
        JOB_SKIPPED_CONCURRENT,
    }),
    "events:workloads": frozenset({
        WORKLOAD_DISPATCHED, WORKLOAD_DISPATCH_FAILED,
        WORKLOAD_COMPLETED, WORKLOAD_FAILED, WORKLOAD_TIMED_OUT,
    }),
    "events:system": frozenset({SYSTEM_STARTED, SYSTEM_STOPPED}),
    "events:features": frozenset({
        FEATURE_ENTITY_CREATED, FEATURE_VIEW_CREATED,
        FEATURE_VIEW_UPDATED, FEATURE_VIEW_DELETED,
        FEATURE_DATASET_BUILD_STARTED, FEATURE_DATASET_BUILD_READY,
        FEATURE_DATASET_BUILD_FAILED,
    }),
    "agents:tasks": frozenset({AGENT_TASK_CREATED, AGENT_TASK_COMPLETED}),
    "agents:results": frozenset({AGENT_RESULT_POSTED}),
    "agents:messages": frozenset({AGENT_MESSAGE_POSTED}),
    "agents:status": frozenset({AGENT_STATUS_UPDATED}),
}
