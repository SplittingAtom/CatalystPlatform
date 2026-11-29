"""Fusion Tables API routes.

Fusion Tables buffer recent writes in a DuckDB hot tier and periodically
compact them into Iceberg/Parquet files on S3.
"""

import logging
from typing import Optional
from uuid import UUID

import pyarrow as pa
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response

from api.middleware.auth import get_current_user
from api.middleware.permissions import require_access
from config.settings import get_app_db_uri, get_catalog_db_uri, get_fusion_config
from core.fusion_repository import FusionRepository
from core.fusion_hot_tier import FusionHotTier
from models.auth import AccessLevel, CurrentUser
from models.fusion import (
    CompactionHistoryItem,
    CompactionResult,
    FusionTable,
    FusionTableCreate,
    FusionTableListResponse,
    FusionTableUpdate,
    IngestRequest,
    IngestResult,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/fusion", tags=["Fusion Tables"])

# Lazy-initialized module state
_repository: Optional[FusionRepository] = None
_catalog = None


def set_catalog(catalog) -> None:
    """Set the catalog instance (called from main.py)."""
    global _catalog
    _catalog = catalog


def get_repository() -> FusionRepository:
    """Get or create the Fusion repository instance."""
    global _repository
    if _repository is None:
        connection_string = get_catalog_db_uri()
        if not connection_string:
            raise HTTPException(status_code=500, detail="Catalog database not configured")
        _repository = FusionRepository(connection_string)
    return _repository


def get_catalog():
    """Get the catalog instance."""
    if _catalog is None:
        raise HTTPException(status_code=500, detail="Catalog not initialized")
    return _catalog


def require_fusion_enabled() -> None:
    """Dependency to check if fusion feature is enabled."""
    from core.config_repository import ConfigRepository

    connection_string = get_app_db_uri()
    if not connection_string:
        raise HTTPException(status_code=500, detail="Application database not configured")

    config_repo = ConfigRepository(connection_string)
    flag = config_repo.get_flag("fusion_enabled")
    if not flag or not flag.enabled:
        raise HTTPException(status_code=404, detail="Fusion Tables feature is not enabled")


# ============================================================================
# Health
# ============================================================================


@router.get("/health")
def fusion_health():
    """Check Fusion Tables module health."""
    repo = get_repository()
    db_ok = repo.health_check()

    from core.config_repository import ConfigRepository

    connection_string = get_app_db_uri()
    feature_enabled = False
    if connection_string:
        try:
            config_repo = ConfigRepository(connection_string)
            flag = config_repo.get_flag("fusion_enabled")
            feature_enabled = flag.enabled if flag else False
        except Exception:
            pass

    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
        "feature_enabled": feature_enabled,
    }


# ============================================================================
# CRUD
# ============================================================================


@router.post("/tables", response_model=FusionTable, status_code=201)
def create_fusion_table(
    req: FusionTableCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_fusion_enabled),
):
    """Create a Fusion Table backed by an existing Iceberg table."""
    repo = get_repository()
    catalog = get_catalog()

    # Check for duplicates
    existing = repo.get_by_identifier(req.catalog, req.namespace, req.table_name)
    if existing:
        raise HTTPException(
            status_code=409,
            detail=f"Fusion table already exists for {req.catalog}.{req.namespace}.{req.table_name}",
        )

    # Verify the Iceberg table exists
    table_identifier = f"{req.catalog}.{req.namespace}.{req.table_name}"
    try:
        iceberg_table = catalog.get_table(table_identifier)
    except Exception as e:
        raise HTTPException(
            status_code=404,
            detail=f"Iceberg table not found: {table_identifier}. Error: {e}",
        )

    # Extract schema from Iceberg table
    schema_fields = _extract_schema_fields(iceberg_table)

    # Compute hot tier path
    fusion_config = get_fusion_config()
    hot_tier_path = f"{fusion_config.hot_tier_base_path}/{req.catalog}/{req.namespace}/{req.table_name}"

    # Create DB record
    fusion_table = repo.create(req, hot_tier_path, created_by=user.id)

    # Create DuckDB hot tier
    try:
        hot_tier = FusionHotTier(hot_tier_path)
        hot_tier.create_table(schema_fields)
    except Exception as e:
        # Rollback DB record on failure
        repo.delete(fusion_table.id)
        raise HTTPException(status_code=500, detail=f"Failed to create hot tier: {e}")

    return fusion_table


@router.get("/tables", response_model=FusionTableListResponse)
def list_fusion_tables(
    catalog: Optional[str] = Query(None, description="Filter by catalog"),
    namespace: Optional[str] = Query(None, description="Filter by namespace"),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_fusion_enabled),
):
    """List Fusion Tables with optional filters."""
    repo = get_repository()
    return repo.list(catalog=catalog, namespace=namespace, page=page, limit=limit)


@router.get("/tables/{fusion_id}", response_model=FusionTable)
def get_fusion_table(
    fusion_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_fusion_enabled),
):
    """Get a Fusion Table by ID."""
    repo = get_repository()
    table = repo.get(fusion_id)
    if not table:
        raise HTTPException(status_code=404, detail=f"Fusion table not found: {fusion_id}")
    return table


@router.patch("/tables/{fusion_id}", response_model=FusionTable)
def update_fusion_table(
    fusion_id: UUID,
    update: FusionTableUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_fusion_enabled),
):
    """Update compaction settings for a Fusion Table."""
    repo = get_repository()
    table = repo.update(fusion_id, update)
    if not table:
        raise HTTPException(status_code=404, detail=f"Fusion table not found: {fusion_id}")
    return table


@router.delete("/tables/{fusion_id}")
def delete_fusion_table(
    fusion_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_fusion_enabled),
):
    """Delete a Fusion Table (removes DB record and DuckDB hot tier)."""
    repo = get_repository()
    table = repo.get(fusion_id)
    if not table:
        raise HTTPException(status_code=404, detail=f"Fusion table not found: {fusion_id}")

    # Destroy hot tier files
    hot_tier = FusionHotTier(table.hot_tier_path)
    hot_tier.destroy()

    # Delete DB record (cascades to compaction history)
    repo.delete(fusion_id)

    return {"success": True, "message": f"Fusion table {fusion_id} deleted"}


# ============================================================================
# Ingest
# ============================================================================


def _publish_fusion_ingest_event(
    table_identifier: str,
    rows: Optional[int] = None,
    error: Optional[str] = None,
) -> None:
    """Fail-safe ingestion event for hot-tier ingests (source_type=fusion).

    Hot-tier writes go to the DuckDB WAL, not through the write_dataframe()
    choke point, so this path publishes its own events.
    """
    try:
        from core import event_types
        from core.event_publishers import publish_ingestion_event
        from core.metrics import INGESTION_TOTAL

        status = "error" if error else "success"
        INGESTION_TOTAL.labels(source_type="fusion", status=status).inc()
        publish_ingestion_event(
            event_types.INGESTION_FAILED if error else event_types.INGESTION_COMPLETED,
            table_identifier,
            source_type="fusion",
            rows=rows,
            error=error,
        )
    except Exception as exc:
        logger.warning("Failed to publish fusion ingestion event: %s", exc)


@router.post("/tables/{fusion_id}/ingest", response_model=IngestResult)
def ingest_rows(
    fusion_id: UUID,
    req: IngestRequest,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_fusion_enabled),
):
    """Insert rows into the hot tier."""
    repo = get_repository()
    table = repo.get(fusion_id)
    if not table:
        raise HTTPException(status_code=404, detail=f"Fusion table not found: {fusion_id}")

    table_identifier = f"{table.catalog_name}.{table.namespace}.{table.table_name}"

    # Convert rows to Arrow table
    try:
        arrow_table = pa.Table.from_pylist(req.rows)
    except Exception as e:
        _publish_fusion_ingest_event(table_identifier, error=str(e))
        raise HTTPException(status_code=400, detail=f"Invalid row data: {e}")

    # Insert into hot tier
    hot_tier = FusionHotTier(table.hot_tier_path)
    try:
        rows_inserted = hot_tier.insert_rows(arrow_table)
    except Exception as e:
        _publish_fusion_ingest_event(table_identifier, error=str(e))
        raise HTTPException(status_code=500, detail=f"Failed to insert rows: {e}")

    _publish_fusion_ingest_event(table_identifier, rows=rows_inserted)

    # Update metrics
    size_delta = hot_tier.get_size_bytes() - table.hot_size_bytes
    repo.increment_hot_metrics(fusion_id, rows_inserted, max(0, size_delta))

    # Re-read for current counts
    updated = repo.get(fusion_id)

    return IngestResult(
        rows_ingested=rows_inserted,
        hot_row_count=updated.hot_row_count if updated else rows_inserted,
        hot_size_bytes=updated.hot_size_bytes if updated else 0,
    )


# ============================================================================
# Compaction
# ============================================================================


@router.post("/tables/{fusion_id}/compact", response_model=CompactionResult)
def compact_table(
    fusion_id: UUID,
    force: bool = Query(False, description="Force compaction regardless of thresholds"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_fusion_enabled),
):
    """Trigger manual compaction of the hot tier into Iceberg."""
    repo = get_repository()
    table = repo.get(fusion_id)
    if not table:
        raise HTTPException(status_code=404, detail=f"Fusion table not found: {fusion_id}")

    catalog = get_catalog()

    from core.fusion_compaction import compact_fusion_table

    result = compact_fusion_table(table, catalog, repo, force=force)
    return result


@router.get("/tables/{fusion_id}/compactions", response_model=list[CompactionHistoryItem])
def get_compaction_history(
    fusion_id: UUID,
    limit: int = Query(20, ge=1, le=100),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_fusion_enabled),
):
    """Get compaction history for a Fusion Table."""
    repo = get_repository()
    table = repo.get(fusion_id)
    if not table:
        raise HTTPException(status_code=404, detail=f"Fusion table not found: {fusion_id}")

    return repo.get_compaction_history(fusion_id, limit)


# ============================================================================
# Auto-Compaction Setup
# ============================================================================


@router.post("/compaction/setup")
def setup_auto_compaction(
    cron_expression: str = Query("*/5 * * * *", description="Cron schedule for auto-compaction"),
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.CONTRIBUTOR)),
    _: None = Depends(require_fusion_enabled),
):
    """Create (or return existing) the global auto-compaction scheduled job.

    Idempotent — if a FUSION_COMPACTION job with the 'fusion_auto_compaction'
    tag already exists, returns it instead of creating a duplicate.
    """
    from core.scheduler_repository import SchedulerRepository
    from models.scheduler import (
        JobCreate,
        JobListFilters,
        JobType,
    )

    connection_string = get_app_db_uri()
    if not connection_string:
        raise HTTPException(status_code=500, detail="Application database not configured")

    scheduler_repo = SchedulerRepository(connection_string)

    # Check for existing auto-compaction job
    existing = scheduler_repo.list_jobs(
        JobListFilters(
            job_type=JobType.FUSION_COMPACTION,
            tags=["fusion_auto_compaction"],
            limit=1,
        )
    )
    if existing.jobs:
        return {
            "created": False,
            "job": existing.jobs[0].model_dump(mode="json"),
            "message": "Auto-compaction job already exists",
        }

    # Create the global scan job
    job_create = JobCreate(
        name="Fusion Auto-Compaction",
        description="Periodically scans all fusion tables and compacts those meeting thresholds.",
        job_type=JobType.FUSION_COMPACTION,
        cron_expression=cron_expression,
        tags=["fusion_auto_compaction"],
        max_runtime_seconds=1800,
        retry_count=1,
        retry_delay_seconds=120,
    )

    job = scheduler_repo.create_job(job_create, owner_id=user.id)

    return {
        "created": True,
        "job": job.model_dump(mode="json"),
        "message": "Auto-compaction job created",
    }


# ============================================================================
# Hot-Data (Arrow IPC)
# ============================================================================


@router.get("/tables/{catalog}/{namespace}/{table}/hot-data")
def get_hot_data(
    catalog: str,
    namespace: str,
    table: str,
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_fusion_enabled),
):
    """Return hot tier data as Arrow IPC stream bytes.

    Used by external consumers (e.g. Rust Flight server) to read hot tier
    data for a fusion table without needing direct DuckDB file access.

    Security: the caller must pass the CAT-253 lake-read gate, and the
    caller's Shield policies (deny / masks / row filters) are applied to the
    hot rows exactly as the query engine applies them at registration.

    Returns:
        200 with application/vnd.apache.arrow.stream body + X-Arrow-Row-Count header
        204 if hot tier is empty
        404 if not a fusion table
    """
    from api.lake_read_gate import require_lake_read

    require_lake_read(request)
    repo = get_repository()
    fusion_table = repo.get_by_identifier(catalog, namespace, table)
    if not fusion_table:
        raise HTTPException(
            status_code=404,
            detail=f"No fusion table found for {catalog}.{namespace}.{table}",
        )

    hot_tier = FusionHotTier(fusion_table.hot_tier_path)
    try:
        arrow_table = hot_tier.read_all_as_arrow()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to read hot tier: {e}")

    arrow_table = _apply_caller_policies(f"{catalog}.{namespace}.{table}", arrow_table, user)

    if arrow_table.num_rows == 0:
        return Response(status_code=204)

    # Serialize to Arrow IPC stream format
    sink = pa.BufferOutputStream()
    writer = pa.ipc.new_stream(sink, arrow_table.schema)
    writer.write_table(arrow_table)
    writer.close()

    return Response(
        content=bytes(sink.getvalue()),
        media_type="application/vnd.apache.arrow.stream",
        headers={"X-Arrow-Row-Count": str(arrow_table.num_rows)},
    )


# ============================================================================
# Helpers
# ============================================================================


def _apply_caller_policies(table_id: str, arrow_table: pa.Table, user: CurrentUser) -> pa.Table:
    """The caller's Shield deny/masks/row filters on hot-tier rows (fail closed)."""
    from api.query_errors import query_http_error
    from core.data_policies import principal

    try:
        return principal.apply_caller_policy(table_id, arrow_table, principal.resolver_for_user(user))
    except Exception as e:  # deny -> 403, Shield down -> 503, broken policy -> 400
        raise query_http_error(e, "fusion hot-data") from e


def _extract_schema_fields(iceberg_table) -> list[dict]:
    """Extract field names and types from an Iceberg table schema."""
    fields = []
    for field in iceberg_table.schema().fields:
        iceberg_type = str(field.field_type)
        fields.append({"name": field.name, "type": iceberg_type})
    return fields
