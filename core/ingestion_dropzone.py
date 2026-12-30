"""S3 drop-zone: a file in the landing bucket becomes rows in a table (spec Phase 5).

Objects under ``landing/{catalog}/{namespace}/{table}/{file}`` in the one shared
bucket (D12) map to a table by prefix. Two halves:

- ``plan_notification`` runs in the API when MinIO posts a bucket event. It maps,
  checks and ENQUEUES; it never reads the object.
- ``run_dropzone_job`` runs in the scheduler worker: one standing ``file_ledger``
  job per table lists its prefix and commits what the ledger has not seen.

The ledger is keyed on the object key and etag, so MinIO's at-least-once delivery
is absorbed. The job lists the prefix rather than trusting the event, so an event
is only a hint to look now and a lost one costs latency, not data.
"""

from __future__ import annotations

import logging
import re
import tempfile
import time
from dataclasses import dataclass
from typing import Any, Iterator, Optional
from urllib.parse import unquote_plus

import pyarrow as pa

from core.base_repository import BaseRepository

logger = logging.getLogger(__name__)

FEATURE_FLAG = "dropzone_enabled"
SOURCE_TYPE = "dropzone"
LANDING = "landing"
# The standing job also runs on its own, which picks up missed notifications.
JOB_CRON = "0 * * * *"
# Stop starting new files well before the job's timeout: a timed-out run's thread
# cannot be killed, and it would race the next run.
MAX_RUN_SECONDS = 1800
JOB_TIMEOUT_SECONDS = 7200
# Ledger entries kept for objects that are no longer in landing/.
MAX_ABSENT_ENTRIES = 5000
ACTOR = {"user_id": "system", "user_email": "dropzone"}

_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


class UnknownPrefixError(ValueError):
    """The object key does not name a table this drop-zone may write."""


class ObjectRejectedError(ValueError):
    """The object can never be ingested as it is; retrying would not help."""


class ObjectGoneError(Exception):
    """The object was moved, deleted or replaced after it was listed."""


# --------------------------------------------------------------------------
# Prefix mapping
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    catalog: str
    namespace: str
    table: str

    @property
    def identifier(self) -> str:
        return f"{self.catalog}.{self.namespace}.{self.table}"

    @property
    def prefix(self) -> str:
        return f"{LANDING}/{self.catalog}/{self.namespace}/{self.table}/"

    @classmethod
    def parse(cls, identifier: str) -> "Target":
        parts = str(identifier).split(".")
        if len(parts) != 3 or not all(_NAME.match(p) for p in parts):
            raise UnknownPrefixError(f"'{identifier}' is not catalog.namespace.table")
        return cls(*parts)


def target_for_key(key: str) -> Target:
    """landing/{catalog}/{namespace}/{table}/{file} -> Target."""
    parts = key.split("/")
    if len(parts) != 5 or parts[0] != LANDING or not parts[4]:
        raise UnknownPrefixError(
            f"'{key}' is not {LANDING}/<catalog>/<namespace>/<table>/<file>"
        )
    return Target.parse(".".join(parts[1:4]))


def check_target_exists(target: Target, catalog: Any) -> None:
    """Refuse a catalog or namespace that is not in the live catalog (D12).

    The table itself may be new: the first file creates it.
    """
    from config.settings import EventLogConfig
    from pyiceberg.exceptions import NoSuchNamespaceError

    namespace = f"{target.catalog}.{target.namespace}"
    if namespace == EventLogConfig().namespace:
        raise UnknownPrefixError(f"'{namespace}' is reserved for the platform")
    # Not Catalog.list_namespaces(): that is cached per replica, and a namespace
    # created a moment ago must not be refused.
    if (target.catalog,) not in catalog.catalog.list_namespaces():
        raise UnknownPrefixError(f"Unknown catalog '{target.catalog}'")
    try:
        known = catalog.catalog.list_namespaces((target.catalog,))
    except NoSuchNamespaceError:
        known = []
    if (target.catalog, target.namespace) not in known:
        raise UnknownPrefixError(f"Unknown namespace '{namespace}'")


# --------------------------------------------------------------------------
# Rules and the standing job
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    """How one table's files are written. Upsert keys are never a rule: they
    come from the table's identifier fields (D1)."""

    mode: str = "append"
    evolve_schema: bool = False
    file_format: Optional[str] = None
    delimiter: str = ","
    sheet_name: Optional[str] = None


@dataclass(frozen=True)
class StandingJob:
    id: str
    status: str
    ledger: dict[str, dict]


class DropzoneRepository(BaseRepository):
    def get_rule(self, target: Target) -> Rule:
        with self._get_cursor() as cur:
            cur.execute(
                """
                SELECT mode, evolve_schema, file_format, delimiter, sheet_name
                FROM public.dropzone_rules WHERE target_table = %s
                """,
                (target.identifier,),
            )
            row = cur.fetchone()
        return Rule(**row) if row else Rule()

    def find_job(self, target: Target) -> Optional[StandingJob]:
        with self._get_cursor() as cur:
            cur.execute(
                """
                SELECT id, status, state FROM scheduled_jobs
                WHERE job_type = 'ingestion'
                  AND config->>'source_type' = 'dropzone'
                  AND config->>'target_table' = %s
                """,
                (target.identifier,),
            )
            row = cur.fetchone()
        if not row:
            return None
        return StandingJob(
            str(row["id"]), row["status"], (row["state"] or {}).get("processed", {})
        )

    def ensure_job(self, target: Target) -> StandingJob:
        """The table's one standing job. A unique index decides between API
        replicas that see the first file at the same moment."""
        from psycopg2.errors import UniqueViolation

        from core.scheduler_repository import SchedulerRepository
        from models.scheduler import JobCreate, JobType

        job = self.find_job(target)
        if job:
            return job
        try:
            SchedulerRepository(self._connection_string).create_job(
                JobCreate(
                    name=f"Drop-zone {target.identifier}"[:255],
                    description=f"Ingests files dropped under {target.prefix}",
                    job_type=JobType.INGESTION,
                    cron_expression=JOB_CRON,
                    config={
                        "source_type": SOURCE_TYPE,
                        "target_table": target.identifier,
                        "incremental": {"strategy": "file_ledger"},
                    },
                    timeout_seconds=JOB_TIMEOUT_SECONDS,
                    max_runtime_seconds=JOB_TIMEOUT_SECONDS,
                    tags=["dropzone"],
                )
            )
        except UniqueViolation:
            pass
        job = self.find_job(target)
        if not job:
            raise RuntimeError(f"No drop-zone job for {target.identifier}")
        return job

    def run_is_waiting(self, job_id: str) -> bool:
        """A run that has not started yet will list the prefix when it does, so
        it covers an object that is already in the bucket."""
        with self._get_cursor() as cur:
            cur.execute(
                """
                SELECT EXISTS(
                    SELECT 1 FROM dramatiq_queue
                    WHERE queue_name = 'scheduler' AND status = 'pending'
                      AND scheduled_at <= NOW()
                      AND message_data->>'job_id' = %s
                ) AS waiting
                """,
                (job_id,),
            )
            return bool(cur.fetchone()["waiting"])


def get_dropzone_repository() -> DropzoneRepository:
    from config.settings import get_app_db_uri

    return DropzoneRepository(get_app_db_uri())


def _publish_failure(
    identifier: str, key: str, reason: str, *, mode: str = "append",
    job_id: Optional[str] = None,
) -> None:
    from core.ingestion import _emit_failure

    _emit_failure(
        identifier, SOURCE_TYPE, RuntimeError(f"{key}: {reason}"),
        **ACTOR, mode=mode, job_id=job_id, duration_ms=0,
    )


# --------------------------------------------------------------------------
# Notification -> enqueue (API side)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class CreatedObject:
    key: str
    etag: str


def parse_notification(payload: Any, bucket: str) -> list[CreatedObject]:
    """Objects created in ``bucket`` according to an S3 event notification.

    Raises ValueError when the payload is not one. Other buckets, other event
    types and folder markers are dropped.
    """
    records = payload.get("Records") if isinstance(payload, dict) else None
    if not isinstance(records, list):
        raise ValueError("Expected an S3 event notification with 'Records'")
    created = []
    for record in records:
        try:
            event = record["eventName"]
            bucket_name = record["s3"]["bucket"]["name"]
            key = record["s3"]["object"]["key"]
            etag = record["s3"]["object"].get("eTag") or ""
        except (KeyError, TypeError, AttributeError):
            raise ValueError("Malformed record in the S3 event notification") from None
        if not all(isinstance(v, str) for v in (event, bucket_name, key, etag)):
            raise ValueError("Malformed record in the S3 event notification")
        key = unquote_plus(key)  # S3 form-encodes keys in notifications
        if (
            event.removeprefix("s3:").startswith("ObjectCreated:")
            and bucket_name == bucket
            and not key.endswith("/")
        ):
            created.append(CreatedObject(key, etag.strip('"')))
    return created


def plan_notification(
    objects: list[CreatedObject],
    *,
    repo: Optional[DropzoneRepository] = None,
    catalog: Any = None,
) -> dict[str, Any]:
    """Map each object and enqueue one run per table that has something new."""
    from core.scheduler.tasks import queue_job

    result: dict[str, Any] = {
        "queued": [], "waiting": [], "paused": [], "duplicates": 0, "rejected": []
    }
    fresh: dict[Target, StandingJob] = {}
    checked: dict[Target, Optional[str]] = {}
    for obj in objects:
        try:
            target = target_for_key(obj.key)
            if target not in checked:
                if catalog is None:
                    from core.catalog import Catalog

                    catalog = Catalog()
                try:
                    check_target_exists(target, catalog)
                    checked[target] = None
                except UnknownPrefixError as exc:
                    checked[target] = str(exc)
            if checked[target]:
                raise UnknownPrefixError(checked[target])
        except UnknownPrefixError as exc:
            reason = str(exc)
            logger.warning("Drop-zone object %r left in place: %s", obj.key, reason)
            _publish_failure(
                ".".join(obj.key.split("/")[1:4])[:255] or "unknown", obj.key, reason
            )
            result["rejected"].append({"key": obj.key, "reason": reason})
            continue

        repo = repo or get_dropzone_repository()
        job = fresh.get(target) or repo.ensure_job(target)
        entry = job.ledger.get(obj.key)
        if entry and entry["status"] == "processed" and entry["etag"] == obj.etag:
            result["duplicates"] += 1
        else:
            fresh[target] = job

    for target, job in fresh.items():
        if job.status != "enabled":
            result["paused"].append(target.identifier)
        elif repo.run_is_waiting(job.id):
            result["waiting"].append(target.identifier)
        else:
            queue_job(job.id, trigger_type="api")
            result["queued"].append(target.identifier)
    return result


# --------------------------------------------------------------------------
# S3
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class LandingObject:
    key: str
    etag: str
    size: int
    last_modified: str


class DropzoneStore:
    """The landing bucket."""

    def __init__(self, client: Any, bucket: str):
        self.client = client
        self.bucket = bucket

    @classmethod
    def from_settings(cls) -> "DropzoneStore":
        """Credentials from the bucket's storage_buckets row, else the S3_* env."""
        import boto3
        from botocore.config import Config as BotoConfig

        from config.settings import S3Config, get_app_db_uri, get_ingestion_config
        from core.storage_repository import StorageRepository

        bucket = get_ingestion_config().dropzone_bucket
        env = S3Config()
        endpoint, region = env.endpoint, env.region
        access_key, secret_key = env.access_key, env.secret_key
        storage = StorageRepository(get_app_db_uri())
        for row in storage.list_buckets():
            if row.bucket_name == bucket:
                registered = storage.get_bucket_with_credentials(row.id)
                if registered and registered.access_key_id and registered.secret_access_key:
                    endpoint, region = registered.endpoint, registered.region
                    access_key = registered.access_key_id
                    secret_key = registered.secret_access_key
                break
        client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            region_name=region,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=BotoConfig(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=10,
                read_timeout=60,
            ),
        )
        return cls(client, bucket)

    def list(self, target: Target) -> Iterator[LandingObject]:
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=target.prefix, Delimiter="/"
        )
        for page in pages:
            for item in page.get("Contents", []):
                if item["Key"].endswith("/"):
                    continue
                yield LandingObject(
                    item["Key"],
                    item["ETag"].strip('"'),
                    item["Size"],
                    item["LastModified"].isoformat(),
                )

    def download(self, obj: LandingObject, max_bytes: int) -> Any:
        """Spool the listed version of the object, with the upload size stop."""
        from botocore.exceptions import ClientError

        from core.ingestion_uploads import (
            READ_CHUNK_BYTES,
            SPOOL_THRESHOLD_BYTES,
            UploadTooLargeError,
        )

        if obj.size > max_bytes:
            raise UploadTooLargeError(max_bytes, f"object is {obj.size} bytes")
        try:
            body = self.client.get_object(
                Bucket=self.bucket, Key=obj.key, IfMatch=obj.etag
            )["Body"]
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] in (404, 412):
                raise ObjectGoneError(obj.key) from exc
            raise
        spool = tempfile.SpooledTemporaryFile(max_size=SPOOL_THRESHOLD_BYTES)
        try:
            total = 0
            for chunk in body.iter_chunks(READ_CHUNK_BYTES):
                total += len(chunk)
                if total > max_bytes:
                    raise UploadTooLargeError(max_bytes, "streaming hard-stop")
                spool.write(chunk)
            spool.seek(0)
            return spool
        except Exception:
            spool.close()
            raise
        finally:
            body.close()


# --------------------------------------------------------------------------
# The standing job (worker side)
# --------------------------------------------------------------------------


def is_settled(entry: Optional[dict], obj: LandingObject) -> bool:
    """Whether the ledger already has this object's outcome.

    Loaded content is never loaded again. A refused object is tried again once
    it is put back, even with the same content: that is how an operator retries.
    """
    if not entry or entry.get("etag") != obj.etag:
        return False
    return (
        entry.get("status") == "processed"
        or entry.get("last_modified") == obj.last_modified
    )


def _decode(spool: Any, filename: str, rule: Rule, collector: Any) -> pa.Table:
    from core.ingestion import normalize_column_name
    from core.ingestion_formats import read_stream_auto
    from core.ingestion_rejects import make_invalid_row_handler

    if rule.file_format:
        # read_stream_auto takes its hint from the extension
        suffix = ".gz" if filename.lower().endswith(".gz") else ""
        filename = f"object.{rule.file_format}{suffix}"
    try:
        table = read_stream_auto(
            spool,
            filename,
            delimiter=rule.delimiter,
            sheet_name=rule.sheet_name,
            invalid_row_handler=(
                make_invalid_row_handler(collector) if collector is not None else None
            ),
        )
    except MemoryError:
        raise
    except Exception as exc:
        raise ObjectRejectedError(f"Cannot read the file: {exc}") from exc
    names = [normalize_column_name(c) for c in table.column_names]
    if len(set(names)) != len(names):
        raise ObjectRejectedError("Column names are not unique once normalized")
    return table.rename_columns(names)


def _ingest_object(
    store: DropzoneStore, catalog: Any, target: Target, obj: LandingObject,
    rule: Rule, job_id: str,
) -> Any:
    from config.settings import get_ingestion_config
    from core.ingestion import SchemaDriftError, UpsertKeyError, write_dataframe
    from core.ingestion_rejects import RejectCapExceeded, RejectCollector
    from core.ingestion_uploads import UploadTooLargeError

    cfg = get_ingestion_config()
    collector = (
        RejectCollector(max_rows=cfg.rejects_max_rows, source_file=obj.key)
        if cfg.rejects_enabled
        else None
    )
    try:
        spool = store.download(obj, cfg.max_upload_mb * 1024 * 1024)
        try:
            table = _decode(spool, obj.key.rsplit("/", 1)[-1], rule, collector)
        finally:
            spool.close()
        return write_dataframe(
            catalog,
            target.identifier,
            table,
            rule.mode,
            evolve_schema=rule.evolve_schema,
            source_type=SOURCE_TYPE,
            actor=ACTOR,
            job_id=job_id,
            create_if_missing=True,
            rejects=collector,
        )
    except (
        UploadTooLargeError, UpsertKeyError, SchemaDriftError, RejectCapExceeded,
        pa.ArrowInvalid, pa.ArrowTypeError, pa.ArrowNotImplementedError,
    ) as exc:
        rejected = ObjectRejectedError(str(exc))
        rejected._ingestion_event_published = getattr(  # type: ignore[attr-defined]
            exc, "_ingestion_event_published", False
        )
        raise rejected from exc


def _record_outcome(
    conn_string: str, job_id: str, obj: LandingObject, outcome: dict, present: set[str]
) -> None:
    """Write one object's outcome to the ledger, straight after its commit."""
    from core.scheduler.incremental import cas_update_job_state, read_job_state

    entry = {
        "etag": obj.etag,
        "size": obj.size,
        "last_modified": obj.last_modified,
        "at": time.time(),
        **outcome,
    }
    for _ in range(5):
        state, version = read_job_state(conn_string, job_id)
        ledger = {**state.get("processed", {}), obj.key: entry}
        absent = sorted(
            (k for k in ledger if k not in present),
            key=lambda k: ledger[k].get("at", 0),
            reverse=True,
        )
        for key in absent[MAX_ABSENT_ENTRIES:]:
            del ledger[key]
        if cas_update_job_state(
            conn_string, job_id, {**state, "processed": ledger}, version
        ):
            return
    raise RuntimeError(f"Could not record the outcome of {obj.key} in the ledger")


def run_dropzone_job(
    job: Any,
    *,
    store: Optional[DropzoneStore] = None,
    catalog: Any = None,
    repo: Optional[DropzoneRepository] = None,
) -> dict[str, Any]:
    """Commit every unseen object under the job's prefix, oldest first.

    One bad file does not stop the others. A file that can never load is recorded
    as failed; any other error leaves the file for the retry and fails the run.
    """
    from config.settings import get_app_db_uri, is_feature_enabled
    from core.scheduler.incremental import read_job_state
    from core.scheduler.tasks import queue_job

    target = Target.parse(job.config.get("target_table", ""))
    if not is_feature_enabled(FEATURE_FLAG):
        return {"skipped": True, "reason": f"{FEATURE_FLAG} is off"}

    conn_string = get_app_db_uri()
    job_id = str(job.id)
    if catalog is None:
        from core.catalog import Catalog

        catalog = Catalog()
    check_target_exists(target, catalog)
    store = store or DropzoneStore.from_settings()
    rule = (repo or get_dropzone_repository()).get_rule(target)

    output: dict[str, Any] = {
        "source_type": SOURCE_TYPE,
        "target_table": target.identifier,
        "rows_ingested": 0,
        "files": [],
        "failed_files": [],
    }
    errors: list[str] = []
    attempted: set[LandingObject] = set()
    deadline = time.monotonic() + MAX_RUN_SECONDS

    # List again until nothing is new: a notification that arrives during a run
    # is skipped by the single-runner lock, so this run has to cover its object.
    while True:
        listed = list(store.list(target))
        ledger = read_job_state(conn_string, job_id)[0].get("processed", {})
        todo = [
            o for o in listed
            if o not in attempted and not is_settled(ledger.get(o.key), o)
        ]
        if not todo:
            break
        present = {o.key for o in listed}
        for obj in sorted(todo, key=lambda o: (o.last_modified, o.key)):
            if time.monotonic() > deadline:
                queue_job(job_id, trigger_type="api")
                output["continues"] = True
                break
            attempted.add(obj)
            try:
                written = _ingest_object(store, catalog, target, obj, rule, job_id)
            except ObjectGoneError:
                continue
            except Exception as exc:
                reason = str(exc)[:500]
                if not getattr(exc, "_ingestion_event_published", False):
                    _publish_failure(
                        target.identifier, obj.key, reason, mode=rule.mode, job_id=job_id
                    )
                if not isinstance(exc, ObjectRejectedError):
                    logger.exception("Drop-zone object %r: will retry", obj.key)
                    errors.append(f"{obj.key}: {reason}")
                    continue
                logger.warning("Drop-zone object %r refused: %s", obj.key, reason)
                output["failed_files"].append({"path": obj.key, "reason": reason})
                outcome = {"status": "failed", "reason": reason}
            else:
                output["files"].append({"path": obj.key, "rows": written.rows})
                output["rows_ingested"] += written.rows
                outcome = {"status": "processed", "rows": written.rows}
            _record_outcome(conn_string, job_id, obj, outcome, present)
        if output.get("continues"):
            break

    if errors:
        from core.scheduler.executors import JobExecutionError

        raise JobExecutionError(
            f"{len(errors)} file(s) not loaded, will retry: " + "; ".join(errors[:5])
        )
    return output
