"""Training-dataset API (Feature Store P2, CAT-140).

POST builds are async: the endpoint records the dataset row, then dispatches
a ``feature_dataset_build`` job through the existing scheduler under the
requesting user's identity (job owner + created_by). Preview runs the same
generated SQL synchronously with a hard row cap (leakage-safe, ac-4).
Output is always an Iceberg table (D5); the download endpoint is a
convenience read of the landed table, never a separate build mode.

Cancellation sets status='cancelling'; the build's watchdog thread (in
whichever process runs it) polls the row and interrupts DuckDB (CAT-137).

Data policies (H3): preview applies the REQUESTING user's Shield denials,
row filters and masks. A build runs as the dataset OWNER (the creator; a
regenerate keeps the original owner) with the owner's policies resolved at
run time, and lands a NEW Iceberg table. Readers of that output table see
owner-scoped data, subject to whatever policies govern the output table
itself — not the source tables' policies for the reader.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.lake_read_gate import require_lake_read
from api.middleware.permissions import require_access
from api.routes.features import (
    _check_table_read_access,
    get_catalog,
    get_repository,
)
from core.feature_dataset_builder import (
    DEFAULT_BUILD_TIMEOUT_SECONDS,
    DatasetBuildError,
    build_view_specs,
    execute_build,
    preview_dataset,
    referenced_tables,
)
from core.feature_pit_sql import generate_pit_sql
from models.auth import AccessLevel, CurrentUser
from models.features import (
    PinHealth,
    TrainingDataset,
    TrainingDatasetCreate,
    TrainingDatasetDetail,
    TrainingDatasetListResponse,
    TrainingDatasetPreviewRequest,
    TrainingDatasetPreviewResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/features/training-datasets", tags=["Features"])

DOWNLOAD_MAX_ROWS = 10_000
# Placeholder cron for build jobs — they are disabled and only ever run via
# an explicitly queued execution, never on schedule.
_BUILD_JOB_CRON = "0 0 1 1 *"


def _row_to_dataset(row: dict[str, Any]) -> TrainingDataset:
    return TrainingDataset(**{k: row.get(k) for k in TrainingDataset.model_fields})


def _prepare_definition(body: Any, request: Request) -> list[str]:
    """Shared create/preview validation: views resolve, SQL generates, and
    the caller can read every referenced table. Returns referenced tables."""
    repo = get_repository()
    catalog = get_catalog()
    try:
        specs, _ = build_view_specs(repo, [v.model_dump() for v in body.feature_views])
        gen = generate_pit_sql(body.spine.model_dump(), specs)
        tables = referenced_tables(catalog, body.spine.model_dump(), gen)
    except (DatasetBuildError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    for identifier in tables:
        _check_table_read_access(identifier, request)
    return tables


def _dispatch_build(
    dataset_row: dict[str, Any],
    user: CurrentUser,
    regenerate: bool,
    timeout_seconds: Optional[int],
) -> Optional[UUID]:
    """Create + queue a scheduler job for the build; returns the job id.

    Falls back to an in-process thread when the queue is unavailable or
    FEATURE_BUILD_INLINE=1 (local development without a worker)."""
    from api.middleware.auth import is_auth_enabled

    dataset_id = str(dataset_row["id"])
    build_timeout = timeout_seconds or DEFAULT_BUILD_TIMEOUT_SECONDS
    owner_id = _dataset_owner_id(dataset_row, user)
    config = {
        "dataset_id": dataset_id,
        "regenerate": regenerate,
        "build_timeout_seconds": build_timeout,
        "created_by": user.email,
    }

    inline = os.getenv("FEATURE_BUILD_INLINE", "").lower() in ("1", "true")
    if not inline:
        try:
            return _queue_scheduler_job(dataset_row, user, owner_id, config, build_timeout)
        except Exception as e:
            logger.warning(
                "Scheduler dispatch failed for dataset %s (%s) — running inline",
                dataset_id, e,
            )

    thread = threading.Thread(
        target=_run_inline,
        args=(dataset_id, build_timeout, regenerate, owner_id),
        daemon=True,
        name=f"feature-build-{dataset_id[:8]}",
    )
    thread.start()
    return None


def _dataset_owner_id(dataset_row: dict[str, Any], user: CurrentUser) -> Optional[UUID]:
    """Who a build runs as (H3): the owner of the dataset's previous build
    job (a regenerate keeps the original owner), else the requesting user.

    The owner is taken from the scheduler job row the server wrote — never
    from editable job config.
    """
    job_id = dataset_row.get("build_job_id")
    if job_id:
        try:
            from api.routes.scheduler import get_repository as get_scheduler_repository

            job = get_scheduler_repository().get_job(UUID(str(job_id)))
            if job is not None and job.owner_id is not None:
                return job.owner_id
        except Exception as e:
            logger.warning("Could not resolve owner of build job %s: %s", job_id, e)
    return user.id


def _queue_scheduler_job(
    dataset_row: dict[str, Any],
    user: CurrentUser,
    owner_id: Optional[UUID],
    config: dict[str, Any],
    build_timeout: int,
) -> UUID:
    from api.middleware.auth import is_auth_enabled
    from api.routes.scheduler import get_repository as get_scheduler_repository
    from core.scheduler.tasks import queue_job
    from models.scheduler import JobCreate, JobType, TriggerType

    scheduler_repo = get_scheduler_repository()
    job = scheduler_repo.create_job(
        JobCreate(
            name=f"feature-dataset:{dataset_row['name']}",
            description=f"Feature Store training-dataset build {dataset_row['id']}",
            job_type=JobType.FEATURE_DATASET_BUILD,
            cron_expression=_BUILD_JOB_CRON,
            config=config,
            # outer scheduler timeout stays above the inner DuckDB deadline
            # so the real interrupt (CAT-137) always fires first
            timeout_seconds=min(build_timeout + 300, 86_400),
            tags=["feature-store"],
        ),
        # the build runs with this owner's Shield policies (H3)
        owner_id=owner_id if is_auth_enabled() else None,
    )
    scheduler_repo.disable_job(job.id)
    triggered_by = user.id if is_auth_enabled() else None
    execution = scheduler_repo.create_execution(job.id, TriggerType.API, triggered_by)
    queue_job(job_id=str(job.id), execution_id=str(execution.id), trigger_type="api")
    return job.id


def _run_inline(
    dataset_id: str, timeout_seconds: int, regenerate: bool, owner_id: Optional[UUID],
) -> None:
    from api.middleware.auth import is_auth_enabled
    from core.data_policies.principal import resolver_for_owner

    try:
        execute_build(
            dataset_id=dataset_id,
            catalog=get_catalog(),
            repo=get_repository(),
            timeout_seconds=timeout_seconds,
            regenerate=regenerate,
            policy_resolver=resolver_for_owner(
                owner_id if is_auth_enabled() else None, lake_gate=True,
            ),
        )
    except Exception:
        logger.exception("Inline dataset build %s crashed", dataset_id)


def _pin_health(row: dict[str, Any]) -> list[PinHealth]:
    """Check each recorded pin against the table's live snapshot log."""
    catalog = get_catalog()
    health: list[PinHealth] = []
    for identifier, pin in (row.get("snapshot_pins") or {}).items():
        if pin is None:
            health.append(PinHealth(table=identifier, snapshot_id=None, live=True))
            continue
        try:
            table = catalog.get_table(identifier, use_cache=True)
            live = any(s.snapshot_id == int(pin) for s in table.snapshots())
        except Exception as e:
            logger.warning("Pin-health check failed for %s: %s", identifier, e)
            live = False
        health.append(PinHealth(table=identifier, snapshot_id=int(pin), live=live))
    return health


# ---------------------------------------------------------------------------
# Endpoints (static paths before /{dataset_id})
# ---------------------------------------------------------------------------


@router.post("/preview", response_model=TrainingDatasetPreviewResponse)
def preview(
    body: TrainingDatasetPreviewRequest,
    request: Request,
    user: CurrentUser = Depends(require_access("features", AccessLevel.READER)),
) -> TrainingDatasetPreviewResponse:
    """Leakage-safe preview — the same generated SQL, capped rows (ac-4).

    Runs with the caller's Shield denials, row filters and masks (H3).
    """
    require_lake_read(request)
    from api.query_errors import query_http_error
    from core.data_policies.principal import resolver_for_user

    _prepare_definition(body, request)
    try:
        result = preview_dataset(
            catalog=get_catalog(),
            repo=get_repository(),
            spine=body.spine.model_dump(),
            refs=[v.model_dump() for v in body.feature_views],
            limit=body.limit,
            policy_resolver=resolver_for_user(user),
        )
    except DatasetBuildError as e:
        raise HTTPException(status_code=400, detail={"errors": str(e).split("; ")})
    except Exception as e:
        raise query_http_error(e, "training-dataset preview") from e
    return TrainingDatasetPreviewResponse(
        schema_=result["schema"],
        data=result["data"],
        row_count=result["row_count"],
        warnings=result["warnings"],
        generated_sql=result["generated_sql"],
    )


@router.post("", response_model=TrainingDataset, status_code=202)
def create_training_dataset(
    body: TrainingDatasetCreate,
    request: Request,
    user: CurrentUser = Depends(require_access("features", AccessLevel.CONTRIBUTOR)),
) -> TrainingDataset:
    """Record the dataset and dispatch its build (async — poll GET for
    status). The creator (= build owner) must pass the lake-read gate now;
    the build re-checks the owner at run time."""
    require_lake_read(request)
    repo = get_repository()
    catalog = get_catalog()
    _prepare_definition(body, request)

    output_identifier = body.output.identifier
    try:
        if catalog.table_exists(output_identifier):
            raise HTTPException(
                status_code=409,
                detail=f"output table '{output_identifier}' already exists",
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("Output existence pre-check failed for %s: %s", output_identifier, e)

    _, normalized_refs = build_view_specs(
        repo, [v.model_dump() for v in body.feature_views]
    )
    row = repo.create_dataset(
        name=body.name,
        spine=body.spine.model_dump(),
        feature_view_refs=normalized_refs,
        output=body.output.model_dump(),
        created_by=user.email,
    )
    job_id = _dispatch_build(row, user, regenerate=False, timeout_seconds=body.timeout_seconds)
    if job_id is not None:
        row = repo.update_dataset(str(row["id"]), {"build_job_id": str(job_id)}) or row
    return _row_to_dataset(row)


@router.get("", response_model=TrainingDatasetListResponse)
def list_training_datasets(
    status: Optional[str] = Query(default=None),
    output_table: Optional[str] = Query(
        default=None,
        description="Full catalog.namespace.table of an output table — "
        "returns the datasets that landed there (lineage panel)",
    ),
    user: CurrentUser = Depends(require_access("features", AccessLevel.READER)),
) -> TrainingDatasetListResponse:
    repo = get_repository()
    if output_table:
        namespace, _, table = output_table.rpartition(".")
        if not namespace:
            raise HTTPException(
                status_code=400,
                detail="output_table must be catalog.namespace.table",
            )
        rows = repo.list_datasets_for_output_table(namespace, table)
        if status:
            rows = [r for r in rows if r["status"] == status]
    else:
        rows = repo.list_datasets(status=status)
    return TrainingDatasetListResponse(
        datasets=[_row_to_dataset(r) for r in rows], total=len(rows)
    )


@router.get("/{dataset_id}", response_model=TrainingDatasetDetail)
def get_training_dataset(
    dataset_id: UUID,
    user: CurrentUser = Depends(require_access("features", AccessLevel.READER)),
) -> TrainingDatasetDetail:
    row = get_repository().get_dataset(str(dataset_id))
    if row is None:
        raise HTTPException(status_code=404, detail="training dataset not found")
    health = _pin_health(row)
    live = sum(1 for h in health if h.live)
    report = row.get("build_report") or {}
    return TrainingDatasetDetail(
        **{k: row.get(k) for k in TrainingDataset.model_fields},
        build_report=report,
        pin_health=health,
        pins_live=live,
        pins_total=len(health),
        regenerable=(
            row["status"] in ("ready", "failed", "cancelled")
            and bool(report.get("sql"))
            and live == len(health)
        ),
    )


@router.post("/{dataset_id}/regenerate", response_model=TrainingDataset, status_code=202)
def regenerate_training_dataset(
    dataset_id: UUID,
    request: Request,
    user: CurrentUser = Depends(require_access("features", AccessLevel.CONTRIBUTOR)),
) -> TrainingDataset:
    """Re-run the stored SQL against the stored pins — byte-identical output
    (CAT-139). Refused honestly when pins have expired (CAT-141)."""
    require_lake_read(request)
    repo = get_repository()
    row = repo.get_dataset(str(dataset_id))
    if row is None:
        raise HTTPException(status_code=404, detail="training dataset not found")
    if row["status"] not in ("ready", "failed", "cancelled"):
        raise HTTPException(
            status_code=409,
            detail=f"dataset is {row['status']} — wait for the current build to finish",
        )
    if not (row.get("build_report") or {}).get("sql"):
        raise HTTPException(
            status_code=409,
            detail="dataset has no stored build SQL — it never built successfully; "
            "create a new dataset instead",
        )
    health = _pin_health(row)
    expired = [h.table for h in health if not h.live]
    if expired:
        raise HTTPException(
            status_code=409,
            detail=(
                "pinned snapshots no longer exist for: " + ", ".join(expired)
                + ". The dataset cannot be regenerated byte-identically."
            ),
        )
    job_id = _dispatch_build(row, user, regenerate=True, timeout_seconds=None)
    fields: dict[str, Any] = {}
    if job_id is not None:
        fields["build_job_id"] = str(job_id)
    row = repo.update_dataset(str(dataset_id), fields) or row
    return _row_to_dataset(row)


@router.post("/{dataset_id}/cancel", response_model=TrainingDataset)
def cancel_training_dataset(
    dataset_id: UUID,
    user: CurrentUser = Depends(require_access("features", AccessLevel.CONTRIBUTOR)),
) -> TrainingDataset:
    """Request cancellation of a running build (CAT-137 ac-3)."""
    repo = get_repository()
    if not repo.transition_dataset_status(
        str(dataset_id), ["pending", "building"], "cancelling"
    ):
        row = repo.get_dataset(str(dataset_id))
        if row is None:
            raise HTTPException(status_code=404, detail="training dataset not found")
        raise HTTPException(
            status_code=409, detail=f"dataset is {row['status']} — nothing to cancel"
        )
    # Fast path when the build runs in this process; the cross-process path
    # is the builder's watchdog polling status='cancelling'.
    from core.feature_build_runner import get_build_run_registry

    get_build_run_registry().cancel(str(dataset_id))
    row = repo.get_dataset(str(dataset_id))
    assert row is not None
    return _row_to_dataset(row)


_OUTPUT_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")


def _output_identifier(output: dict[str, Any]) -> str:
    """The stored output table as a validated catalog.namespace.table."""
    identifier = f"{output.get('namespace')}.{output.get('table')}"
    if not _OUTPUT_IDENTIFIER_RE.match(identifier):
        raise HTTPException(status_code=409, detail="dataset output table identifier is invalid")
    return identifier


@router.get("/{dataset_id}/download")
def download_training_dataset(
    dataset_id: UUID,
    request: Request,
    limit: int = Query(default=1000, ge=1, le=DOWNLOAD_MAX_ROWS),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(require_access("features", AccessLevel.READER)),
) -> dict[str, Any]:
    """Convenience read of the landed Iceberg output table (D5 — never a
    separate build artifact).

    Access (M2): any features reader who passes the lake-read gate and Shield
    on the OUTPUT table — the same rule as reading that table with
    /query/sql, which they could do anyway, so an owner-only restriction
    would add no protection. Rows come back through query_sql as the caller:
    Shield deny, masks and row filters on the output table apply.
    """
    require_lake_read(request)
    repo = get_repository()
    row = repo.get_dataset(str(dataset_id))
    if row is None:
        raise HTTPException(status_code=404, detail="training dataset not found")
    if row["status"] != "ready":
        raise HTTPException(
            status_code=409, detail=f"dataset is {row['status']} — no output to read"
        )
    identifier = _output_identifier(row["output"])

    from api.query_errors import query_http_error
    from core.data_policies.principal import resolver_for_user
    from core.feature_dataset_builder import _sanitized_columns
    from core.query import query_sql

    sql = f"SELECT * FROM {identifier} LIMIT {int(limit)} OFFSET {int(offset)}"
    try:
        arrow_result = query_sql(get_catalog(), sql, policy_resolver=resolver_for_user(user))
    except Exception as e:  # deny -> 403, policy/Shield faults fail closed
        raise query_http_error(e, "training-dataset download") from e
    return {
        "schema": [{"name": f.name, "type": str(f.type)} for f in arrow_result.schema],
        "data": _sanitized_columns(arrow_result),
        "row_count": arrow_result.num_rows,
        "table": identifier,
    }
