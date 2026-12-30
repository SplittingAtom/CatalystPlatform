"""Events of the data lake and of the platform itself."""

from __future__ import annotations

from typing import Any

from core import event_types as et
from core.event_catalog.model import EMAIL, PERSON_ID, TABLE, EventType, Field as F, sample_id
from models.events import ActorType

_USER, _SYSTEM = ActorType.USER, ActorType.SYSTEM
_ERROR = "What went wrong, at most 500 characters"

# -- events:catalog and events:schema ---------------------------------------

_PREVIOUS = F("previous_snapshot_id", "Snapshot before the change", 1000000000000000001, nullable=True)
_NEW = F("new_snapshot_id", "Snapshot after the change", 1000000000000000002, nullable=True)
_FILTER = F("filter", "The row filter that was applied", "region = 'EU'")


def _table(event_type: str, description: str, *fields: F, **kw: Any) -> EventType:
    values: dict[str, Any] = dict(
        stream="events:catalog", source="catalog-service", module="catalog", actor=_USER,
        subject_type="table", subject=TABLE, subject_description="catalog.namespace.table",
        subject_catalog="demo", subject_namespace="sales")
    return EventType(event_type, description=description, fields=fields, **{**values, **kw})


def _column(event_type: str, description: str, *fields: F) -> EventType:
    return _table(event_type, description, *fields, stream="events:schema", subject_type="column",
                  subject=f"{TABLE}.region", subject_description="catalog.namespace.table.column")


_CATALOG = (
    _table(et.NAMESPACE_CREATED, "A namespace was created.",
           F("tier", "Storage tier of the namespace", "gold"),
           subject_type="namespace", subject="demo.sales", subject_description="catalog.namespace"),
    _table(et.TABLE_CREATED, "A table was created.",
           F("field_count", "Number of columns", 6),
           F("tier", "Storage tier of the namespace", "gold"),
           F("partitioned", "Whether the table is partitioned", False)),
    _table(et.TABLE_REGISTERED, "An existing Iceberg table was adopted into the catalog.",
           F("metadata_location", "Where the table's metadata file is",
             "s3://example-bucket/warehouse/demo.sales/orders/metadata/v1.metadata.json")),
    _table(et.TABLE_UPDATED, "A table's definition or whole content was replaced. Which keys are "
           "present depends on the change.",
           F("action", "\"replace\" when the content was replaced", "replace", optional=True),
           F("rows", "Rows after a replace", 1200, optional=True),
           F("identifier_fields", "The new identifier columns", ["order_id"], optional=True)),
    _table(et.TABLE_DROPPED, "A table was removed from the catalog. Its files stay in storage."),
    _table(et.TABLE_PURGED, "A table was removed and its files were deleted."),
    _table(et.TABLE_ROLLEDBACK, "A table was rolled back to an earlier snapshot.",
           _PREVIOUS, F("target_snapshot_id", "The snapshot asked for", 1000000000000000000), _NEW),
    _table(et.ROWS_DELETED, "Rows matching a filter were deleted.", _FILTER, _PREVIOUS, _NEW),
    _table(et.ROWS_OVERWRITTEN, "Rows matching a filter were replaced.", _FILTER,
           F("rows_written", "Rows written in their place", 250), _PREVIOUS, _NEW),
    _column(et.COLUMN_ADDED, "A column was added.",
            F("data_type", "Type of the column", "string"),
            F("nullable", "Whether it may be null", True)),
    _column(et.COLUMN_DROPPED, "A column was dropped."),
    _column(et.COLUMN_RENAMED, "A column was renamed.",
            F("old_name", "Name before", "area"), F("new_name", "Name after", "region")),
    _column(et.COLUMN_UPDATED, "A column's type, description or nullability changed.",
            F("new_type", "New type; null when the type did not change", "long", nullable=True),
            F("doc_updated", "Whether the description changed", False),
            F("made_optional", "Whether the column was made nullable", False)),
    _table(et.SCHEMA_EVOLVED, "An ingestion added new columns to a table on its own.",
           F("table_identifier", "The table", TABLE),
           F("added_columns", "Names of the new columns", ["discount"]),
           stream="events:schema", source="ingestion-service", module="ingestion"),
)

# -- events:ingestion -------------------------------------------------------

_JOB_ID = F("job_id", "The ingestion or scheduled job", sample_id(20), optional=True)
_MODE = F("mode", "Write mode: append, overwrite or upsert", "append", optional=True)
_DURATION = F("duration_ms", "How long it took, in milliseconds", 1520.4, optional=True)
_SOURCE_TYPE = F("source_type", "What was ingested: csv, json, parquet, api, scheduled, flight and others", "csv",
                 optional=True)
_TABLE_ID = F("table_identifier", "The target table", TABLE)


def _ingestion(event_type: str, description: str, *fields: F) -> EventType:
    return _table(event_type, description, _TABLE_ID, _SOURCE_TYPE, *fields,
                  stream="events:ingestion", source="ingestion-service", module="ingestion")


_INGESTION = (
    _ingestion(et.INGESTION_COMPLETED, "New data was written to a table. The event to start "
               "from when something must happen after data arrives.",
               F("rows", "Rows written", 1200, optional=True), _MODE, _DURATION, _JOB_ID,
               F("files", "Files read", 1, optional=True),
               F("rows_updated", "Rows updated by an upsert", 200, optional=True),
               F("rows_inserted", "Rows inserted by an upsert", 1000, optional=True)),
    _ingestion(et.INGESTION_FAILED, "An ingestion failed; nothing was written.",
               F("error", _ERROR, "Column 'amount' cannot be read as double"), _MODE, _DURATION, _JOB_ID),
    _ingestion(et.INGESTION_REJECTED, "Some rows were refused and set aside in the table's "
               "__rejects table. The others were written.",
               F("rejected_rows", "How many rows were refused", 12), _JOB_ID,
               F("rejects_persist_failed", "True when the refused rows could not be saved", False)),
)

# -- events:query and events:config -----------------------------------------


def _query(event_type: str, description: str, *fields: F) -> EventType:
    return EventType(
        event_type, "events:query", description, source="query-service", module="query",
        subject_type="query", subject="SELECT region, count(*) FROM demo.sales.orders GROUP BY region",
        subject_description="The first 100 characters of the SQL", actor=_USER,
        fields=(F("sql_preview", "The first 200 characters of the SQL",
                  "SELECT region, count(*) FROM demo.sales.orders GROUP BY region"), *fields))


_QUERY = (
    _query(et.QUERY_EXECUTED, "A SQL query ran.",
           F("duration_ms", "How long it took, in milliseconds", 84.2, optional=True),
           F("row_count", "Rows returned", 4, optional=True)),
    _query(et.QUERY_FAILED, "A SQL query failed.", F("error", _ERROR, "Table not found")),
    EventType(et.FLAG_TOGGLED, "events:config", "A feature flag was switched on or off.",
              source="config-service", module="configurations", subject_type="config",
              subject="example_feature_enabled", subject_description="Key of the flag", actor=_USER,
              fields=(F("config_key", "Key of the flag", "example_feature_enabled"),
                      F("new_value", "\"True\" or \"False\"", "True"))),
)

# -- events:auth ------------------------------------------------------------

_TARGET = F("target_user_id", "The account the event is about", sample_id(2))
_TARGET_EMAIL = F("target_email", "Its email address", "colleague@example.com", optional=True)


def _identity(event_type: str, description: str, *fields: F, subject_type: str = "user",
              subject: str = sample_id(2), about: str = "Id of the account", **kw: Any) -> EventType:
    return EventType(event_type, "events:auth", description, source="auth-service",
                     module="user_management", subject_type=subject_type, subject=subject,
                     subject_description=about, fields=fields, **{"actor": _USER, **kw})


def _group_role(event_type: str, description: str, old: F, new: F) -> EventType:
    return _identity(event_type, description, F("group_id", "The group", sample_id(3)), old, new,
                     subject_type="group", subject=sample_id(3), about="Id of the group")


_OLD_ROLE = F("old_role_id", "Role before", sample_id(4), optional=True)
_NEW_ROLE = F("new_role_id", "Role after", sample_id(5), optional=True)


def _service_key(event_type: str, description: str) -> EventType:
    return _identity(event_type, description,
                     F("service_account_id", "The service account", sample_id(6)),
                     F("account_name", "Its name", "example-service", optional=True),
                     subject_type="service_account", subject=sample_id(6),
                     about="Id of the service account")


def _personal_key(event_type: str, description: str, reason: str, *fields: F) -> EventType:
    return _identity(event_type, description,
                     F("key_id", "The key; absent when several were revoked at once", sample_id(7),
                       optional=True),
                     F("owner_user_id", "Whose key it is", PERSON_ID),
                     F("key_name", "Its name", "example-key", optional=True),
                     F("reason", "Why", reason), *fields,
                     subject_type="personal_key", subject=sample_id(7),
                     about="Id of the key, or of its owner when several were revoked at once")


_AUTH = (
    _identity(et.USER_CREATED, "An account was created.",
              F("target_user_id", "The new account", sample_id(2), optional=True), _TARGET_EMAIL),
    _identity(et.USER_DEACTIVATED, "An account was deactivated.", _TARGET),
    _identity(et.USER_REACTIVATED, "A deactivated account was activated again.", _TARGET),
    _identity(et.USER_DELETED, "An account was deleted for good.", _TARGET),
    _identity(et.USER_LOGIN, "Somebody signed in.", subject=EMAIL, about="Email address"),
    _identity(et.USER_PASSWORD_RESET, "An administrator reset somebody's password.",
              _TARGET, _TARGET_EMAIL),
    _identity(et.USER_GROUPS_SYNCED, "Somebody's groups were updated from the identity provider.",
              _TARGET),
    _identity(et.PERMISSION_CHANGED, "What a user, a role or a group may do changed. The id key "
              "matches the subject: target_user_id, role_id or group_id.",
              F("target_user_id", "The user, when the subject is a user", sample_id(2), optional=True),
              F("role_id", "The role, when the subject is a role", sample_id(4), optional=True),
              F("group_id", "The group, when the subject is a group", sample_id(3), optional=True),
              F("reason", "What changed: role_id, is_super_admin, group_ids, permissions, members "
                "or deleted", "role_id"), about="Id of the user, role or group"),
    _group_role(et.GROUP_ROLE_ASSIGNED, "A role was given to a group.", _OLD_ROLE, _NEW_ROLE),
    _group_role(et.GROUP_ROLE_REMOVED, "A group's role was taken away.", _OLD_ROLE, _NEW_ROLE),
    _identity(et.GROUP_SYNCED, "A group was updated from the identity provider.",
              F("group_id", "The group", sample_id(3)), F("source", "Always \"idp\"", "idp"),
              subject_type="group", subject=sample_id(3), about="Id of the group"),
    _service_key(et.APIKEY_REVOKED, "A service account's API key was revoked."),
    _service_key(et.APIKEY_ROTATED, "A service account's API key was replaced."),
    _personal_key(et.PERSONAL_KEY_REVOKED, "A personal API key was revoked.", "revoked",
                  F("keys_revoked", "How many, when several were revoked at once", 1, optional=True)),
    _personal_key(et.PERSONAL_KEY_ROTATED, "A personal API key was replaced.", "rotated"),
)

# -- events:scheduler and events:workloads ----------------------------------


def _job(event_type: str, description: str, *fields: F) -> EventType:
    return EventType(
        event_type, "events:scheduler", description, source="scheduler-service", module="scheduler",
        subject_type="job", subject="nightly-orders-load", subject_description="Name of the job",
        fields=(F("job_id", "The scheduled job", sample_id(20)),
                F("job_name", "Its name", "nightly-orders-load"),
                F("execution_id", "This run of it", sample_id(21)), *fields))


def _workload(event_type: str, description: str, *fields: F) -> EventType:
    return EventType(
        event_type, "events:workloads", description, source="dispatcher-service", module="scheduler",
        subject_type="workload", subject=sample_id(22), subject_description="Id of the workload",
        fields=(F("workload_id", "The workload", sample_id(22)),
                F("job_type", "Kind of work: query, pipeline, ingestion or script", "query", optional=True),
                F("reactor_id", "The reactor that has it", sample_id(23), optional=True), *fields))


_REACTOR_NAME = F("reactor_name", "Name of the reactor", "example-reactor", optional=True)

_JOBS = (
    _job(et.JOB_STARTED, "A scheduled job started."),
    _job(et.JOB_COMPLETED, "A scheduled job finished.", _DURATION),
    _job(et.JOB_FAILED, "A scheduled job failed.", _DURATION,
         F("error", _ERROR, "Table not found", optional=True)),
    _job(et.JOB_TIMED_OUT, "A scheduled job ran longer than allowed and was stopped.",
         F("error", _ERROR, "Job timed out after 3600 seconds")),
    _job(et.JOB_SKIPPED_CONCURRENT, "A run was skipped because the previous one is still going."),
    _workload(et.WORKLOAD_DISPATCHED, "A workload was handed to a reactor.", _REACTOR_NAME),
    _workload(et.WORKLOAD_DISPATCH_FAILED, "No reactor accepted the workload.", _REACTOR_NAME,
              F("error", _ERROR, "No healthy reactor available")),
    _workload(et.WORKLOAD_COMPLETED, "A reactor finished a workload.", _DURATION,
              F("rows_processed", "Rows processed", 1200, optional=True)),
    _workload(et.WORKLOAD_FAILED, "A reactor failed a workload.", _DURATION,
              F("error", _ERROR, "Out of memory")),
    _workload(et.WORKLOAD_TIMED_OUT, "A workload ran longer than allowed.", _DURATION),
)

# -- events:system and events:features --------------------------------------


def _system(event_type: str, description: str) -> EventType:
    return EventType(event_type, "events:system", description, source="catalyst-api",
                     module="configurations", subject_type="system", subject="api",
                     subject_description="The component")


def _feature(event_type: str, description: str, *fields: F, subject_type: str, subject: str,
             about: str, **kw: Any) -> EventType:
    return EventType(event_type, "events:features", description, source="feature-registry",
                     module="features", subject_type=subject_type, subject=subject,
                     subject_description=about, fields=fields, **{"actor": _USER, **kw})


_VIEW: dict[str, Any] = dict(subject_type="feature_view", subject="order_signals",
                             about="Name of the feature view", subject_namespace="demo.sales")
_DATASET: dict[str, Any] = dict(subject_type="training_dataset", subject="orders_training",
                                about="Name of the dataset", subject_namespace="demo.sales",
                                actor=_SYSTEM)
_WARNINGS = F("warnings", "Codes of the warnings given", ["projection_conflict"])
_DATASET_ID = F("dataset_id", "The dataset", sample_id(24))

_PLATFORM = (
    _system(et.SYSTEM_STARTED, "The API started."),
    _system(et.SYSTEM_STOPPED, "The API is shutting down."),
    _feature(et.FEATURE_ENTITY_CREATED, "A feature-store entity was registered.",
             F("key_columns", "Its key columns", ["customer_id"]),
             subject_type="feature_entity", subject="customer", about="Name of the entity"),
    _feature(et.FEATURE_VIEW_CREATED, "A feature view was registered.",
             F("entity", "The entity it describes", "customer"),
             F("table", "The table behind it", "demo.sales.order_signals"),
             F("event_time_column", "Its event-time column", "event_ts", nullable=True),
             F("feature_columns", "Its features", ["orders_30d"]),
             F("ttl_seconds", "How long a value stays valid; null for ever", 86400, nullable=True),
             _WARNINGS, **_VIEW),
    _feature(et.FEATURE_VIEW_UPDATED, "A feature view was changed.",
             F("updated_fields", "What changed", ["description"]), _WARNINGS, **_VIEW),
    _feature(et.FEATURE_VIEW_DELETED, "A feature view was removed from the registry.",
             F("table", "The table behind it, which stays", "demo.sales.order_signals"), **_VIEW),
    _feature(et.FEATURE_DATASET_BUILD_STARTED, "The build of a training dataset started.",
             _DATASET_ID, F("regenerate", "Whether an earlier build is repeated", False),
             F("timeout_seconds", "How long it may take", 3600), **_DATASET),
    _feature(et.FEATURE_DATASET_BUILD_READY, "A training dataset is ready.",
             _DATASET_ID, F("row_count", "Rows in it", 5000),
             F("output", "The table it was written to", "demo.sales.orders_training"),
             F("pins", "The snapshot each source table was read at",
               {"demo.sales.order_signals": "1000000000000000001"}),
             F("regenerate", "Whether an earlier build was repeated", False), **_DATASET),
    _feature(et.FEATURE_DATASET_BUILD_FAILED, "The build of a training dataset failed or was "
             "cancelled.", _DATASET_ID, F("error", "What went wrong", "cancelled"),
             F("status", "failed or cancelled", "cancelled"), **_DATASET),
)

EVENTS: tuple[EventType, ...] = (
    *_CATALOG, *_INGESTION, *_QUERY, *_AUTH, *_JOBS, *_PLATFORM)
