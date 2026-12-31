"""Start the nightly database backup by hand and report its runs (CAT-375).

The CronJob ``db-backup`` (k8s/data/db-backup, CAT-374) dumps every platform
database, encrypts the dumps and stores them in S3. This module reads the
CronJob and its Jobs and can create a Job from its template, as
``kubectl create job --from=cronjob/db-backup`` does.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from kubernetes_asyncio import client as k8s
from kubernetes_asyncio.client.exceptions import ApiException

from models.databases import BackupRun, BackupRunStatus, BackupStatusResponse

CRONJOB = "db-backup"
MANUAL = "cronjob.kubernetes.io/instantiate"
STARTED_BY = "catalyst.io/started-by"
MAX_RUNS = 10


class BackupUnavailable(Exception):
    """This installation has no backup job, or the API cannot reach it."""


class BackupRunning(Exception):
    """A backup is running already."""


async def _api() -> tuple[k8s.BatchV1Api, str]:
    from core.compute.k8s_client import get_k8s_client

    client = get_k8s_client()
    if client._settings.dry_run:  # noqa: SLF001
        raise BackupUnavailable("No Kubernetes cluster is configured")
    try:
        await client.load()
    except Exception as e:
        raise BackupUnavailable("The Kubernetes cluster cannot be reached") from e
    return client._batch(), client._settings.system_namespace  # noqa: SLF001


async def _read(api: k8s.BatchV1Api, namespace: str) -> tuple[Any, list[Any]]:
    """The CronJob and the Jobs made from it, newest first."""
    try:
        cron = await api.read_namespaced_cron_job(CRONJOB, namespace)
        jobs = (await api.list_namespaced_job(namespace)).items
    except ApiException as e:
        if e.status == 404:
            raise BackupUnavailable("The backup job is not installed") from e
        if e.status == 403:
            raise BackupUnavailable("The API may not read the backup job") from e
        raise
    own = [j for j in jobs
           if any(o.uid == cron.metadata.uid for o in j.metadata.owner_references or [])]
    return cron, sorted(own, key=lambda j: j.metadata.creation_timestamp, reverse=True)


def _run(job: Any) -> BackupRun:
    status = job.status
    done = {c.type: c for c in (getattr(status, "conditions", None) or []) if c.status == "True"}
    finished = getattr(status, "completion_time", None)
    if "Complete" in done:
        state = BackupRunStatus.SUCCEEDED
    elif "Failed" in done:
        state, finished = BackupRunStatus.FAILED, done["Failed"].last_transition_time
    else:
        state = BackupRunStatus.RUNNING
    return BackupRun(
        name=job.metadata.name, status=state,
        manual=(job.metadata.annotations or {}).get(MANUAL) == "manual",
        started_at=getattr(status, "start_time", None) or job.metadata.creation_timestamp,
        finished_at=finished,
    )


async def status() -> BackupStatusResponse:
    """Raises :class:`BackupUnavailable`."""
    cron, jobs = await _read(*await _api())
    runs = [_run(j) for j in jobs]
    # The CronJob records the success of its scheduled runs; a manual one counts too.
    successes = [r.finished_at for r in runs if r.status == BackupRunStatus.SUCCEEDED and r.finished_at]
    recorded: Optional[datetime] = getattr(cron.status, "last_successful_time", None)
    return BackupStatusResponse(
        available=True, schedule=cron.spec.schedule, time_zone=cron.spec.time_zone,
        suspended=bool(cron.spec.suspend),
        last_success_at=max([*successes, *([recorded] if recorded else [])], default=None),
        runs=runs[:MAX_RUNS],
    )


async def start(user_id: str) -> BackupRun:
    """Raises :class:`BackupUnavailable` and :class:`BackupRunning`."""
    api, namespace = await _api()
    cron, jobs = await _read(api, namespace)
    if any(_run(j).status == BackupRunStatus.RUNNING for j in jobs):
        raise BackupRunning("A backup is running already")
    template = cron.spec.job_template
    meta = template.metadata
    job = k8s.V1Job(
        api_version="batch/v1", kind="Job",
        metadata=k8s.V1ObjectMeta(
            # To the minute, so that two requests at once cannot start two.
            name=f"{CRONJOB}-manual-{datetime.now(timezone.utc):%Y%m%d%H%M}",
            labels=(meta.labels if meta else None),
            annotations={**((meta.annotations if meta else None) or {}),
                         MANUAL: "manual", STARTED_BY: user_id},
            # Owned by the CronJob, so its history limits remove it later.
            owner_references=[k8s.V1OwnerReference(
                api_version="batch/v1", kind="CronJob", name=cron.metadata.name,
                uid=cron.metadata.uid, controller=True)],
        ),
        spec=template.spec,
    )
    try:
        return _run(await api.create_namespaced_job(namespace, job))
    except ApiException as e:
        if e.status == 409:
            raise BackupRunning("A backup was started less than a minute ago") from e
        if e.status == 403:
            raise BackupUnavailable("The API may not start the backup job") from e
        raise
