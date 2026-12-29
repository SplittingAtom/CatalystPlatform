"""Data ingestion endpoints."""

import io
import json
import logging
import os
import secrets
from typing import Literal, Optional

import httpx
import polars as pl
import pyarrow as pa
import pyarrow.csv as pcsv
import pyarrow.json as pjson
import pyarrow.parquet as pq
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from api.middleware.permissions import require_access
from api.routes.scheduler import create_job_checked, require_scheduler_enabled
from config.settings import get_app_db_uri
from models.auth import AccessLevel, CurrentUser
from core.catalog import Catalog
from core.scheduler_repository import SchedulerRepository
from models.scheduler import (
    Job,
    JobListFilters,
    JobListResponse,
    JobStatus,
    JobType,
    ScheduledIngestionCreate,
)

# Optional auth import for when auth is enabled
try:
    from api.middleware.auth import get_optional_user, OptionalUser
except ImportError:
    # Auth middleware may not be available
    get_optional_user = None
    OptionalUser = None
from core.scheduler.executors import (
    JobExecutionError,
    validate_source_path,
    validate_source_url,
    _read_single_file,
    _normalize_dataframe_columns,
    ALLOWED_INGESTION_PATHS,
)
from core.ingestion import (
    SchemaDriftError,
    UpsertKeyError,
    arrow_to_iceberg_type,
    normalize_column_name,
    replace_dataframe,
    write_dataframe,
)
from core.ingestion_rejects import (
    RejectCapExceeded,
    RejectCollector,
    make_invalid_row_handler,
)
from core.ingestion_uploads import (
    NON_STREAMABLE_MAX_MB,
    UploadTooLargeError,
    check_content_length,
    read_spooled_table,
    spool_upload,
)
from config.settings import get_ingestion_config
from core.metrics import INGESTION_TOTAL, INGESTION_ROWS
from core import event_types
from core.query import sanitize_for_json
from models import Catalog as CatalogModel, Namespace, PartitionField, PartitionTransform, Quality, Table
from models.storage import BucketResolution, StorageTier

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ingest", tags=["Ingestion"])

# The auth middleware only establishes who is calling: every route names its guard.
READ = [Depends(require_access("ingestion", AccessLevel.READER, log_first=True))]
WRITE = [Depends(require_access("ingestion", AccessLevel.CONTRIBUTOR, log_first=True))]


def _read_arrow_ipc(content: bytes) -> pa.Table:
    """Read Arrow IPC data, supporting both file and stream formats."""
    buf = io.BytesIO(content)
    try:
        return pa.ipc.open_file(buf).read_all()
    except pa.ArrowInvalid:
        buf.seek(0)
        return pa.ipc.open_stream(buf).read_all()

_VALID_HTTP_MODES = ("append", "overwrite", "upsert")


def _validate_mode(mode: str) -> str:
    """Reject unknown write modes up front (they used to silently append)."""
    if mode not in _VALID_HTTP_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid mode {mode!r}; expected one of {list(_VALID_HTTP_MODES)}",
        )
    return mode


def _safe_table_name(filename: Optional[str]) -> str:
    """Derive a table name from an uploaded filename (bulk import convention)."""
    name = (filename or "unknown").rsplit(".", 1)[0].lower()
    name = name.replace(" ", "_").replace("-", "_")
    name = "".join(c if c.isalnum() or c == "_" else "_" for c in name)
    if not name:
        return "unknown"
    if name[0].isdigit():
        name = "t_" + name
    return name


def _make_collector(source_file: Optional[str]) -> Optional[RejectCollector]:
    """A reject collector when dead-letter capture is enabled (spec §2.3)."""
    cfg = get_ingestion_config()
    if not cfg.rejects_enabled:
        return None
    return RejectCollector(max_rows=cfg.rejects_max_rows, source_file=source_file)


def _reject_cap_response(e: RejectCapExceeded) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={
            "message": str(e),
            "rejected_rows": e.count,
            "reject_cap": e.cap,
            "reasons_sample": e.reasons_sample,
        },
    )


async def _decode_upload(
    file: UploadFile,
    fmt_hint: Optional[str] = None,
    *,
    delimiter: str = ",",
    sheet_name: Optional[str] = None,
    rejects: Optional[RejectCollector] = None,
) -> pa.Table:
    """Spool an upload (hard size stop) and decode via the shared
    detection + batched readers (magic-byte sniffing, gzip, Excel)."""
    from core.ingestion_formats import read_stream_auto

    cfg = get_ingestion_config()
    spool = await spool_upload(file, cfg.max_upload_mb * 1024 * 1024)
    try:
        return read_stream_auto(
            spool,
            file.filename or (f"upload.{fmt_hint}" if fmt_hint else None),
            delimiter=delimiter,
            sheet_name=sheet_name,
            invalid_row_handler=(
                make_invalid_row_handler(rejects) if rejects is not None else None
            ),
        )
    finally:
        spool.close()


def _parse_key_columns(key_columns: Optional[str]) -> Optional[list[str]]:
    """Comma-separated query param -> list (None when absent/empty)."""
    if not key_columns:
        return None
    cols = [c.strip() for c in key_columns.split(",") if c.strip()]
    return cols or None


def _write_response(result, table_identifier: str) -> dict:
    """Standard ingest response from a WriteResult."""
    response = {"rows_ingested": result.rows, "table": table_identifier}
    if result.warnings:
        response["warnings"] = result.warnings
    if result.rows_updated is not None:
        response["rows_updated"] = result.rows_updated
    if result.rows_inserted is not None:
        response["rows_inserted"] = result.rows_inserted
    if result.rejected_rows is not None:
        response["rejected_rows"] = result.rejected_rows
        response["rejects_table"] = f"{table_identifier}__rejects"
    if result.rejects_persist_failed:
        response["rejects_persist_failed"] = True
    return response


def _record_ingestion_failure(
    exc: Exception, table_identifier: str, source_type: str
) -> None:
    """Record metrics + a failed event for errors BEFORE the write stage.

    Write-stage failures are already recorded at the write_dataframe()
    choke point, which marks the exception to prevent double-publishing.
    """
    if getattr(exc, "_ingestion_event_published", False):
        return
    try:
        INGESTION_TOTAL.labels(source_type=source_type, status="error").inc()
    except Exception as metric_exc:
        logger.warning("Ingestion metric error: %s", metric_exc)
    try:
        from core.event_publishers import publish_ingestion_event

        publish_ingestion_event(
            event_types.INGESTION_FAILED,
            table_identifier,
            source_type=source_type,
            error=str(exc),
        )
    except Exception as event_exc:
        logger.warning("Failed to publish ingestion event: %s", event_exc)


_catalog: Optional[Catalog] = None


def get_catalog() -> Catalog:
    """Get or create the catalog instance."""
    global _catalog
    if _catalog is None:
        _catalog = Catalog()
    return _catalog


def set_catalog(catalog: Catalog) -> None:
    """Set the catalog instance."""
    global _catalog
    _catalog = catalog


def validate_bucket_configured(
    catalog: Catalog,
    tier: StorageTier,
    namespace: str,
) -> Optional[BucketResolution]:
    """Validate that an S3 bucket is configured for the given tier and namespace.

    This check ensures that data can be stored before proceeding with ingestion.
    The behavior depends on whether multi-bucket storage is enabled:

    - **Multi-bucket mode** (storage_buckets table exists): A bucket must be
      configured for the tier, or a default bucket must exist. Raises HTTPException
      if neither is configured.

    - **Single-bucket mode** (no storage repository): Returns None, allowing
      ingestion to proceed with the default S3 settings from environment variables.
      This provides backwards compatibility with single-bucket deployments.

    Args:
        catalog: The catalog instance
        tier: The storage tier (bronze, silver, gold, sandbox)
        namespace: The namespace (catalog.namespace format)

    Returns:
        BucketResolution if multi-bucket is enabled and a bucket is configured,
        None if single-bucket mode (use default S3 settings from environment)

    Raises:
        HTTPException: If multi-bucket mode is enabled but no bucket is configured
    """
    bucket = catalog.resolve_bucket_for_tier(tier, namespace)

    if bucket is None:
        # Check if storage repository is configured (multi-bucket mode)
        storage_repo = catalog._get_storage_repository()
        if storage_repo is not None:
            # Multi-bucket mode is enabled but no bucket is configured
            tier_coverage = storage_repo.get_tier_coverage()
            configured_tiers = [t for t, configured in tier_coverage.items() if configured]
            default_bucket = storage_repo.get_default_bucket()

            if default_bucket:
                # A default bucket exists, so we can proceed
                # Return a resolution pointing to the default bucket
                return BucketResolution(
                    bucket_id=default_bucket.id,
                    bucket_name=default_bucket.bucket_name,
                    endpoint=default_bucket.endpoint,
                    warehouse_prefix=default_bucket.warehouse_prefix,
                    warehouse_path=f"s3://{default_bucket.bucket_name}/{default_bucket.warehouse_prefix}",
                    region=default_bucket.region,
                    resolution_method="default",
                )

            # No bucket configured at all
            error_msg = (
                f"No S3 bucket configured for tier '{tier.value}'. "
                f"Please configure a storage bucket before ingesting data. "
            )
            if configured_tiers:
                error_msg += f"Currently configured tiers: {', '.join(configured_tiers)}. "
            else:
                error_msg += "No tiers are currently configured. "
            error_msg += (
                "Use the Storage management UI or POST /storage/buckets API "
                "to configure a bucket with this tier, or set a default bucket."
            )
            raise HTTPException(status_code=400, detail=error_msg)

        # Single-bucket mode: storage_repo is None, so return None to indicate
        # that ingestion should use default S3 settings from environment variables

    return bucket


class APIIngestPreviewRequest(BaseModel):
    """Request to preview data from an external API endpoint."""
    url: str
    headers: Optional[dict[str, str]] = None
    json_path: Optional[str] = None
    limit: int = 100


class APIIngestRequest(BaseModel):
    """Request to ingest data from an external API endpoint."""
    url: str
    headers: Optional[dict[str, str]] = None
    json_path: Optional[str] = None
    mode: Literal["append", "overwrite", "upsert"] = "append"
    key_columns: Optional[list[str]] = None
    evolve_schema: bool = False
    create_table: bool = False


class ServerSourcePreviewRequest(BaseModel):
    """Request to preview data from a server-side path."""
    source_type: Literal["file", "directory", "api", "application"] = "file"
    # File/directory source
    source_path: Optional[str] = None
    file_pattern: Optional[str] = Field(default="*", description="Glob pattern for directory scanning")
    recursive: bool = Field(default=False, description="Scan subdirectories")
    # API source
    source_url: Optional[str] = None
    headers: Optional[dict[str, str]] = None
    json_path: Optional[str] = None
    timeout: int = Field(default=30, ge=5, le=300)
    # Application source
    app_name: Optional[str] = None
    app_url: Optional[str] = None
    app_token: Optional[str] = None
    app_endpoint: Optional[str] = None
    entity_filter: Optional[str] = None
    # Preview options
    limit: int = Field(default=100, ge=1, le=1000)
    normalize_columns: bool = True


class ServerSourceIngestRequest(BaseModel):
    """Request to ingest data from a server-side source."""
    source_type: Literal["file", "directory", "api", "application"] = "file"
    # File/directory source
    source_path: Optional[str] = None
    file_pattern: Optional[str] = Field(default="*", description="Glob pattern for directory scanning")
    recursive: bool = Field(default=False, description="Scan subdirectories")
    # API source
    source_url: Optional[str] = None
    headers: Optional[dict[str, str]] = None
    json_path: Optional[str] = None
    timeout: int = Field(default=30, ge=5, le=300)
    # Target options
    mode: Literal["append", "overwrite", "upsert"] = "append"
    key_columns: Optional[list[str]] = Field(
        default=None,
        description="Upsert key columns; defaults to the table's identifier fields",
    )
    create_table: bool = False
    normalize_columns: bool = True
    # Directory sources: combine mismatched schemas via diagonal concat
    # instead of skip-and-report (Phase 1.2 extends this to table evolution)
    evolve_schema: bool = False
    quality: Literal["bronze", "silver", "gold", "sandbox"] = Field(
        default="bronze",
        description="Data quality tier for new tables (determines S3 bucket)"
    )


def _extract_json_path(data: dict | list, json_path: Optional[str]) -> list:
    """Extract data from a JSON response using a dot-notation path."""
    if json_path is None:
        if isinstance(data, list):
            return data
        for key in ["data", "results", "items", "records", "rows"]:
            if key in data and isinstance(data[key], list):
                return data[key]
        return [data] if isinstance(data, dict) else []

    current = data
    for key in json_path.split("."):
        if isinstance(current, dict) and key in current:
            current = current[key]
        else:
            raise ValueError(f"JSON path '{json_path}' not found in response")

    if isinstance(current, list):
        return current
    return [current] if isinstance(current, dict) else []


def _flatten_nested_values(records: list) -> list:
    """Flatten nested arrays and objects to JSON strings for table storage."""
    if not records:
        return records

    all_keys = []
    seen_keys: set = set()
    flattened = []

    for record in records:
        if not isinstance(record, dict):
            flattened.append(record)
            continue

        flat_record = {}
        for key, value in record.items():
            if isinstance(value, (list, dict)):
                flat_record[key] = json.dumps(value)
            else:
                flat_record[key] = value
            if key not in seen_keys:
                all_keys.append(key)
                seen_keys.add(key)
        flattened.append(flat_record)

    normalized = []
    for record in flattened:
        if not isinstance(record, dict):
            normalized.append(record)
            continue
        norm_record = {key: record.get(key) for key in all_keys}
        normalized.append(norm_record)

    return normalized


@router.post("/preview", dependencies=READ)
async def preview_file(
    request: Request,
    file: UploadFile = File(...),
    file_type: str = Query(..., description="csv, json, parquet, arrow, or excel"),
    delimiter: str = ",",
    limit: int = 100,
    sheet_name: Optional[str] = Query(None, description="Excel sheet (default: first)"),
):
    """Preview a file before ingesting."""
    cfg = get_ingestion_config()
    try:
        check_content_length(
            request.headers.get("content-length"), cfg.max_upload_mb * 1024 * 1024
        )
        if file_type not in (
            "csv", "json", "parquet", "arrow", "feather", "excel", "xlsx"
        ):
            raise HTTPException(
                status_code=400, detail=f"Unsupported file type: {file_type}"
            )
        df = await _decode_upload(
            file, file_type, delimiter=delimiter, sheet_name=sheet_name
        )
    except UploadTooLargeError as e:
        raise HTTPException(status_code=413, detail=str(e))

    if df.num_rows > limit:
        df = df.slice(0, limit)

    schema = [{"name": f.name, "type": str(f.type)} for f in df.schema]
    data = sanitize_for_json(df.to_pydict())

    return {
        "schema": schema,
        "data": data,
        "total_rows": df.num_rows,
        "preview_rows": min(df.num_rows, limit),
    }


@router.post("/{namespace:path}/{table_name}/csv", dependencies=WRITE)
async def ingest_csv(
    request: Request,
    namespace: str,
    table_name: str,
    file: UploadFile = File(...),
    delimiter: str = ",",
    mode: str = "append",
    key_columns: Optional[str] = Query(None, description="Comma-separated upsert key columns (mode=upsert)"),
    evolve_schema: bool = Query(False, description="Add unknown incoming columns to the table schema"),
):
    """Ingest a CSV file into an Iceberg table."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    _validate_mode(mode)

    try:
        check_content_length(
            request.headers.get("content-length"),
            get_ingestion_config().max_upload_mb * 1024 * 1024,
        )
        collector = _make_collector(file.filename)
        df = await _decode_upload(file, "csv", delimiter=delimiter, rejects=collector)

        result = write_dataframe(
            catalog, table_identifier, df, mode, source_type="csv",
            key_columns=_parse_key_columns(key_columns),
            evolve_schema=evolve_schema,
            rejects=collector,
        )
        return _write_response(result, table_identifier)
    except RejectCapExceeded as e:
        _record_ingestion_failure(e, table_identifier, "csv")
        raise _reject_cap_response(e)
    except UploadTooLargeError as e:
        _record_ingestion_failure(e, table_identifier, "csv")
        raise HTTPException(status_code=413, detail=str(e))
    except SchemaDriftError as e:
        _record_ingestion_failure(e, table_identifier, "csv")
        raise HTTPException(status_code=422, detail=e.to_detail())
    except UpsertKeyError as e:
        _record_ingestion_failure(e, table_identifier, "csv")
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        _record_ingestion_failure(e, table_identifier, "csv")
        raise


@router.post("/{namespace:path}/{table_name}/json", dependencies=WRITE)
async def ingest_json(
    request: Request,
    namespace: str,
    table_name: str,
    file: UploadFile = File(...),
    mode: str = "append",
    key_columns: Optional[str] = Query(None, description="Comma-separated upsert key columns (mode=upsert)"),
    evolve_schema: bool = Query(False, description="Add unknown incoming columns to the table schema"),
):
    """Ingest a JSON file into an Iceberg table."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    _validate_mode(mode)

    try:
        check_content_length(
            request.headers.get("content-length"),
            get_ingestion_config().max_upload_mb * 1024 * 1024,
        )
        collector = _make_collector(file.filename)
        df = await _decode_upload(file, "json", rejects=collector)

        result = write_dataframe(
            catalog, table_identifier, df, mode, source_type="json",
            key_columns=_parse_key_columns(key_columns),
            evolve_schema=evolve_schema,
            rejects=collector,
        )
        return _write_response(result, table_identifier)
    except RejectCapExceeded as e:
        _record_ingestion_failure(e, table_identifier, "json")
        raise _reject_cap_response(e)
    except UploadTooLargeError as e:
        _record_ingestion_failure(e, table_identifier, "json")
        raise HTTPException(status_code=413, detail=str(e))
    except SchemaDriftError as e:
        _record_ingestion_failure(e, table_identifier, "json")
        raise HTTPException(status_code=422, detail=e.to_detail())
    except UpsertKeyError as e:
        _record_ingestion_failure(e, table_identifier, "json")
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        _record_ingestion_failure(e, table_identifier, "json")
        raise


@router.post("/{namespace:path}/{table_name}/parquet", dependencies=WRITE)
async def ingest_parquet(
    request: Request,
    namespace: str,
    table_name: str,
    file: UploadFile = File(...),
    mode: str = "append",
    key_columns: Optional[str] = Query(None, description="Comma-separated upsert key columns (mode=upsert)"),
    evolve_schema: bool = Query(False, description="Add unknown incoming columns to the table schema"),
):
    """Ingest a Parquet file into an Iceberg table."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    _validate_mode(mode)

    try:
        check_content_length(
            request.headers.get("content-length"),
            get_ingestion_config().max_upload_mb * 1024 * 1024,
        )
        collector = _make_collector(file.filename)
        df = await _decode_upload(file, "parquet", rejects=collector)

        result = write_dataframe(
            catalog, table_identifier, df, mode, source_type="parquet",
            key_columns=_parse_key_columns(key_columns),
            evolve_schema=evolve_schema,
            rejects=collector,
        )
        return _write_response(result, table_identifier)
    except RejectCapExceeded as e:
        _record_ingestion_failure(e, table_identifier, "parquet")
        raise _reject_cap_response(e)
    except UploadTooLargeError as e:
        _record_ingestion_failure(e, table_identifier, "parquet")
        raise HTTPException(status_code=413, detail=str(e))
    except SchemaDriftError as e:
        _record_ingestion_failure(e, table_identifier, "parquet")
        raise HTTPException(status_code=422, detail=e.to_detail())
    except UpsertKeyError as e:
        _record_ingestion_failure(e, table_identifier, "parquet")
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        _record_ingestion_failure(e, table_identifier, "parquet")
        raise


@router.post("/{namespace:path}/{table_name}/excel", dependencies=WRITE)
async def ingest_excel(
    request: Request,
    namespace: str,
    table_name: str,
    file: UploadFile = File(...),
    mode: str = "append",
    key_columns: Optional[str] = Query(None, description="Comma-separated upsert key columns (mode=upsert)"),
    evolve_schema: bool = Query(False, description="Add unknown incoming columns to the table schema"),
    sheet_name: Optional[str] = Query(None, description="Sheet to ingest (default: first)"),
):
    """Ingest an Excel (.xlsx/.xls) file into an Iceberg table.

    Whole-file decode is inherent to the format, so the 64 MB
    non-streamable cap applies (D5) instead of the streaming limit.
    """
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    _validate_mode(mode)

    try:
        check_content_length(
            request.headers.get("content-length"),
            NON_STREAMABLE_MAX_MB * 1024 * 1024,
        )
        collector = _make_collector(file.filename)
        df = await _decode_upload(file, "xlsx", sheet_name=sheet_name, rejects=collector)

        result = write_dataframe(
            catalog, table_identifier, df, mode, source_type="excel",
            key_columns=_parse_key_columns(key_columns),
            evolve_schema=evolve_schema,
            rejects=collector,
        )
        return _write_response(result, table_identifier)
    except RejectCapExceeded as e:
        _record_ingestion_failure(e, table_identifier, "excel")
        raise _reject_cap_response(e)
    except UploadTooLargeError as e:
        _record_ingestion_failure(e, table_identifier, "excel")
        raise HTTPException(status_code=413, detail=str(e))
    except SchemaDriftError as e:
        _record_ingestion_failure(e, table_identifier, "excel")
        raise HTTPException(status_code=422, detail=e.to_detail())
    except UpsertKeyError as e:
        _record_ingestion_failure(e, table_identifier, "excel")
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        _record_ingestion_failure(e, table_identifier, "excel")
        raise


@router.post("/bulk", dependencies=WRITE)
async def bulk_import(
    files: list[UploadFile] = File(...),
    domain: str = Query(..., description="Domain name"),
    database: str = Query(..., description="Database name"),
    quality: str = Query("bronze", description="Quality tier"),
    mode: str = Query("overwrite", description="Write mode: append, overwrite, or upsert"),
    key_columns: Optional[str] = Query(None, description="Comma-separated upsert key columns (mode=upsert)"),
    evolve_schema: bool = Query(False, description="Add unknown incoming columns to existing tables"),
):
    """Bulk import multiple files as tables in a database.

    When multi-bucket storage is enabled, data is automatically routed
    to the appropriate S3 bucket based on the quality tier. This endpoint
    validates that a bucket is configured for the specified tier before
    proceeding with ingestion.
    """
    catalog = get_catalog()
    _validate_mode(mode)
    parsed_keys = _parse_key_columns(key_columns)
    _cfg = get_ingestion_config()
    _aggregate_bytes = 0
    results = []
    errors = []

    catalog_obj = CatalogModel(name=domain)
    quality_enum = Quality(quality)
    namespace_obj = Namespace(name=database, quality=quality_enum)

    # Validate bucket is configured before processing files
    tier = StorageTier(quality)
    namespace = f"{domain}.{database}"
    bucket = validate_bucket_configured(catalog, tier, namespace)

    bucket_info = None
    if bucket:
        bucket_info = {
            "bucket_name": bucket.bucket_name,
            "warehouse_path": bucket.warehouse_path,
            "resolution_method": bucket.resolution_method,
        }

    for file in files:
        try:
            filename = file.filename or "unknown"
            ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            table_name = _safe_table_name(filename)

            spool = await spool_upload(file, _cfg.max_upload_mb * 1024 * 1024)
            try:
                spool.seek(0, 2)
                _aggregate_bytes += spool.tell()
                if _aggregate_bytes > _cfg.max_request_mb * 1024 * 1024:
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            f"Combined upload size exceeds the "
                            f"{_cfg.max_request_mb} MB request limit"
                        ),
                    )
                from core.ingestion_formats import read_stream_auto

                spool.seek(0)
                df = read_stream_auto(spool, filename)
            finally:
                spool.close()

            # Create table definition from schema
            table = Table(name=table_name)
            column_mapping = {}
            for field in df.schema:
                original_name = field.name
                normalized = normalize_column_name(original_name)
                column_mapping[original_name] = normalized
                iceberg_type = arrow_to_iceberg_type(str(field.type))
                table.add_field(name=normalized, data_type=iceberg_type, nullable=True)

            if column_mapping:
                df = df.rename_columns([column_mapping.get(c, c) for c in df.column_names])

            table_id = f"{namespace}.{table_name}"
            if mode == "upsert" and catalog.table_exists(table_id):
                # merge into the existing table; keys from request or the
                # table's identifier fields (D1)
                pass
            else:
                table_id = catalog.create_table(catalog_obj, namespace_obj, table)
            result = write_dataframe(
                catalog, table_id, df, mode, source_type="bulk",
                key_columns=parsed_keys,
                evolve_schema=evolve_schema,
            )

            entry = {
                "file": filename,
                "table": table_id,
                "rows": result.rows,
                "columns": len(df.schema),
            }
            if result.warnings:
                entry["warnings"] = result.warnings
            if result.rows_updated is not None:
                entry["rows_updated"] = result.rows_updated
                entry["rows_inserted"] = result.rows_inserted
            results.append(entry)

        except HTTPException:
            # aggregate 413 aborts the whole request, not just this file
            raise
        except Exception as e:
            errors.append({"file": file.filename, "error": str(e)})
            _record_ingestion_failure(
                e, f"{namespace}.{_safe_table_name(file.filename)}", "bulk"
            )

    response = {
        "domain": domain,
        "database": database,
        "quality": quality,
        "imported": results,
        "errors": errors,
        "total_tables": len(results),
        "total_errors": len(errors),
    }

    if bucket_info:
        response["storage"] = bucket_info

    return response


@router.post("/bulk/merge", dependencies=WRITE)
async def bulk_merge_import(
    files: list[UploadFile] = File(...),
    domain: str = Query(..., description="Domain name"),
    database: str = Query(..., description="Database name"),
    table_name: str = Query(..., description="Target table name"),
    quality: str = Query("bronze", description="Quality tier"),
    mode: str = Query("overwrite", description="Write mode: append, overwrite, or upsert"),
    key_columns: Optional[str] = Query(None, description="Comma-separated upsert key columns (mode=upsert)"),
    evolve_schema: bool = Query(False, description="Add unknown incoming columns to the table schema"),
    partition_by: Optional[str] = Query(
        None,
        description="JSON array of partition field definitions",
    ),
):
    """Merge multiple files into a single table.

    All files must have compatible schemas (same column names).
    Data from all files is concatenated and written to the target table.
    This endpoint validates that a bucket is configured for the specified
    tier before proceeding with ingestion.

    Optional partitioning can be specified via the partition_by parameter as a JSON array:
    [{"source_column": "year", "transform": "identity"}, {"source_column": "user_id", "transform": "bucket", "transform_arg": 16}]
    """
    catalog = get_catalog()
    _validate_mode(mode)

    # Parse partition_by JSON if provided
    partition_fields: list[PartitionField] = []
    if partition_by:
        try:
            partition_defs = json.loads(partition_by)
            if not isinstance(partition_defs, list):
                raise ValueError("partition_by must be a JSON array")
            for pf_def in partition_defs:
                try:
                    transform = PartitionTransform(pf_def.get("transform", "identity"))
                except ValueError:
                    raise ValueError(f"Invalid partition transform: {pf_def.get('transform')}")
                # Validate transform_arg for bucket/truncate transforms
                transform_arg = pf_def.get("transform_arg")
                if transform in (PartitionTransform.BUCKET, PartitionTransform.TRUNCATE):
                    if not transform_arg or transform_arg < 1:
                        raise ValueError(
                            f"Transform '{transform.value}' requires a positive transform_arg"
                        )
                partition_fields.append(
                    PartitionField(
                        source_column=pf_def["source_column"],
                        transform=transform,
                        transform_arg=transform_arg,
                    )
                )
        except json.JSONDecodeError as e:
            raise HTTPException(status_code=400, detail=f"Invalid partition_by JSON: {str(e)}")

    catalog_obj = CatalogModel(name=domain)
    quality_enum = Quality(quality)
    namespace_obj = Namespace(name=database, quality=quality_enum)

    # Validate bucket is configured before processing files
    tier = StorageTier(quality)
    namespace = f"{domain}.{database}"
    bucket = validate_bucket_configured(catalog, tier, namespace)

    bucket_info = None
    if bucket:
        bucket_info = {
            "bucket_name": bucket.bucket_name,
            "warehouse_path": bucket.warehouse_path,
            "resolution_method": bucket.resolution_method,
        }

    # Read and concatenate all files
    tables = []
    file_info = []
    errors = []

    _cfg = get_ingestion_config()
    _aggregate_bytes = 0

    for file in files:
        try:
            filename = file.filename or "unknown"
            ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            spool = await spool_upload(file, _cfg.max_upload_mb * 1024 * 1024)
            try:
                spool.seek(0, 2)
                _aggregate_bytes += spool.tell()
                if _aggregate_bytes > _cfg.max_request_mb * 1024 * 1024:
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            f"Combined upload size exceeds the "
                            f"{_cfg.max_request_mb} MB request limit"
                        ),
                    )
                from core.ingestion_formats import read_stream_auto

                spool.seek(0)
                df = read_stream_auto(spool, filename)
            finally:
                spool.close()

            tables.append(df)
            file_info.append({"file": filename, "rows": df.num_rows})

        except HTTPException:
            # aggregate 413 aborts the whole request
            raise
        except Exception as e:
            errors.append({"file": file.filename, "error": str(e)})

    merge_target = f"{domain}.{database}.{table_name}"

    if not tables:
        _record_ingestion_failure(
            ValueError("No valid files to import"), merge_target, "bulk_merge"
        )
        raise HTTPException(status_code=400, detail="No valid files to import")

    # Concatenate all tables
    try:
        combined = pa.concat_tables(tables, promote_options="default")
    except Exception as e:
        _record_ingestion_failure(e, merge_target, "bulk_merge")
        raise HTTPException(
            status_code=400,
            detail=f"Failed to merge files - schemas may be incompatible: {str(e)}"
        )

    # Normalize column names
    table_def = Table(name=table_name)
    column_mapping = {}
    for field in combined.schema:
        original_name = field.name
        normalized = normalize_column_name(original_name)
        column_mapping[original_name] = normalized
        iceberg_type = arrow_to_iceberg_type(str(field.type))
        table_def.add_field(name=normalized, data_type=iceberg_type, nullable=True)

    if column_mapping:
        combined = combined.rename_columns([column_mapping.get(c, c) for c in combined.column_names])

    # Create or get the table
    table_identifier = f"{domain}.{database}.{table_name}"
    table_exists = catalog.table_exists(table_identifier)

    table_properties = {
        "description": "",
        "domain": domain,
        "database": database,
        "quality": quality,
    }
    replacing = mode == "overwrite" and table_exists
    if not table_exists:
        table_identifier = catalog.create_table_from_arrow(
            namespace=namespace,
            table_name=table_name,
            arrow_schema=combined.schema,
            properties=table_properties,
            partition_by=partition_fields if partition_fields else None,
        )

    try:
        if replacing:
            # Allows schema changes; on failure the existing table is kept.
            result = replace_dataframe(
                catalog,
                namespace,
                table_name,
                combined,
                properties=table_properties,
                partition_by=partition_fields if partition_fields else None,
                source_type="bulk_merge",
                files=len(file_info),
            )
        else:
            # An overwrite of a table created just above is an append.
            result = write_dataframe(
                catalog,
                table_identifier,
                combined,
                "append" if mode == "overwrite" else mode,
                source_type="bulk_merge",
                key_columns=_parse_key_columns(key_columns),
                evolve_schema=evolve_schema,
                files=len(file_info),
            )
    except SchemaDriftError as e:
        _record_ingestion_failure(e, table_identifier, "bulk_merge")
        raise HTTPException(status_code=422, detail=e.to_detail())
    except UpsertKeyError as e:
        _record_ingestion_failure(e, table_identifier, "bulk_merge")
        raise HTTPException(status_code=422, detail=str(e))

    response = {
        "domain": domain,
        "database": database,
        "table": table_identifier,
        "quality": quality,
        "total_rows": result.rows,
        "total_columns": len(combined.schema),
        "files_merged": len(file_info),
        "file_details": file_info,
        "errors": errors,
    }
    if result.warnings:
        response["warnings"] = result.warnings
    if result.rows_updated is not None:
        response["rows_updated"] = result.rows_updated
        response["rows_inserted"] = result.rows_inserted

    if bucket_info:
        response["storage"] = bucket_info

    return response


@router.post("/bulk/preview", dependencies=READ)
async def bulk_preview(files: list[UploadFile] = File(...)):
    """Preview multiple files before bulk import."""
    previews = []

    for file in files:
        try:
            filename = file.filename or "unknown"
            ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            table_name = filename.rsplit(".", 1)[0].lower().replace(" ", "_").replace("-", "_")
            table_name = "".join(c if c.isalnum() or c == "_" else "_" for c in table_name)
            if table_name[0].isdigit():
                table_name = "t_" + table_name

            spool = await spool_upload(
                file, get_ingestion_config().max_upload_mb * 1024 * 1024
            )
            try:
                from core.ingestion_formats import read_stream_auto

                df = read_stream_auto(spool, filename)
            finally:
                spool.close()
            schema = [{"name": f.name, "type": str(f.type)} for f in df.schema]
            previews.append({
                "file": filename,
                "table_name": table_name,
                "schema": schema,
                "rows": df.num_rows,
                "columns": len(schema),
            })

        except Exception as e:
            previews.append({"file": file.filename, "error": str(e)})

    return {"previews": previews}


@router.post("/api/preview", dependencies=READ)
async def preview_api_endpoint(request: APIIngestPreviewRequest):
    """Preview data from an external API endpoint before ingesting."""
    try:
        validate_source_url(request.url)
    except JobExecutionError as e:
        raise HTTPException(status_code=400, detail=str(e))

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(request.url, headers=request.headers or {})
            response.raise_for_status()
            if len(response.content) > NON_STREAMABLE_MAX_MB * 1024 * 1024:
                raise HTTPException(
                    status_code=413,
                    detail=(
                        f"API response exceeds the {NON_STREAMABLE_MAX_MB} MB "
                        "limit for single-document JSON (D5)"
                    ),
                )
            data = response.json()
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code,
            detail=f"API returned error: {e.response.status_code}",
        )
    except httpx.RequestError as e:
        raise HTTPException(status_code=502, detail=f"Failed to connect to API: {str(e)}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="API response is not valid JSON")

    try:
        records = _extract_json_path(data, request.json_path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not records:
        raise HTTPException(status_code=400, detail="No records found in API response")

    records = _flatten_nested_values(records)

    try:
        df = pa.Table.from_pylist(records)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to convert JSON to table: {str(e)}")

    total_rows = df.num_rows
    if df.num_rows > request.limit:
        df = df.slice(0, request.limit)

    schema = [{"name": f.name, "type": str(f.type)} for f in df.schema]
    data_dict = sanitize_for_json(df.to_pydict())

    return {
        "schema": schema,
        "data": data_dict,
        "total_rows": total_rows,
        "preview_rows": min(total_rows, request.limit),
    }


@router.post("/{namespace:path}/{table_name}/api", dependencies=WRITE)
async def ingest_from_api(
    namespace: str,
    table_name: str,
    request: APIIngestRequest,
):
    """Ingest data from an external API endpoint into an Iceberg table."""
    table_identifier = f"{namespace}.{table_name}"
    try:
        return await _ingest_from_api_impl(
            namespace, table_name, request, table_identifier
        )
    except Exception as e:
        _record_ingestion_failure(e, table_identifier, "api")
        raise


async def _ingest_from_api_impl(
    namespace: str,
    table_name: str,
    request: APIIngestRequest,
    table_identifier: str,
):
    try:
        validate_source_url(request.url)
    except JobExecutionError as e:
        raise HTTPException(status_code=400, detail=str(e))

    catalog = get_catalog()

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.get(request.url, headers=request.headers or {})
            response.raise_for_status()
            if len(response.content) > NON_STREAMABLE_MAX_MB * 1024 * 1024:
                raise HTTPException(
                    status_code=413,
                    detail=(
                        f"API response exceeds the {NON_STREAMABLE_MAX_MB} MB "
                        "limit for single-document JSON (D5)"
                    ),
                )
            data = response.json()
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code,
            detail=f"API returned error: {e.response.status_code}",
        )
    except httpx.RequestError as e:
        raise HTTPException(status_code=502, detail=f"Failed to connect to API: {str(e)}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="API response is not valid JSON")

    try:
        records = _extract_json_path(data, request.json_path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not records:
        raise HTTPException(status_code=400, detail="No records found in API response")

    records = _flatten_nested_values(records)

    try:
        df = pa.Table.from_pylist(records)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to convert JSON to table: {str(e)}")

    # Create table if requested
    if request.create_table and not catalog.table_exists(table_identifier):
        ns_parts = namespace.split(".")
        if len(ns_parts) != 2:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid namespace format: {namespace}. Expected 'catalog.namespace'",
            )
        catalog_name, namespace_name = ns_parts

        # Validate bucket is configured before creating table
        tier = StorageTier.BRONZE
        validate_bucket_configured(catalog, tier, namespace)

        catalog_obj = CatalogModel(name=catalog_name)
        namespace_obj = Namespace(name=namespace_name, quality=Quality.BRONZE)
        table = Table(name=table_name)

        for field in df.schema:
            table.add_field(
                name=normalize_column_name(field.name),
                data_type=arrow_to_iceberg_type(str(field.type)),
                nullable=True,
            )

        catalog.create_table(catalog_obj, namespace_obj, table)

        new_names = [normalize_column_name(f.name) for f in df.schema]
        df = df.rename_columns(new_names)

    try:
        result = write_dataframe(
            catalog, table_identifier, df, request.mode, source_type="api",
            key_columns=request.key_columns,
            evolve_schema=request.evolve_schema,
        )
    except SchemaDriftError as e:
        raise HTTPException(status_code=422, detail=e.to_detail())
    except UpsertKeyError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return _write_response(result, table_identifier)


# =============================================================================
# Server-Side Ingestion (file paths, directories, APIs)
# =============================================================================


@router.get("/server/allowed-paths", dependencies=READ)
async def get_allowed_paths():
    """Get list of allowed paths for server-side file ingestion.

    Returns the configured paths that can be used for file/directory ingestion.
    Configure via CATALYST_ALLOWED_INGESTION_PATHS environment variable.
    """
    return {
        "allowed_paths": [p.strip() for p in ALLOWED_INGESTION_PATHS],
        "note": "Files and directories must be within these paths for security",
    }


@router.post("/server/preview", dependencies=WRITE)
async def preview_server_source(request: ServerSourcePreviewRequest):
    """Preview data from a server-side source (file, directory, or API).

    This endpoint reads data from server-side sources for preview before ingestion.
    For security, file paths are validated against allowed directories.

    **Source Types:**
    - `file`: Single file on the server filesystem
    - `directory`: Directory with glob pattern matching
    - `api`: External HTTP API endpoint

    **Security:**
    - File/directory paths must be within CATALYST_ALLOWED_INGESTION_PATHS
    - API URLs are validated to prevent SSRF attacks (internal networks blocked)
    """
    try:
        if request.source_type == "api":
            df = _fetch_from_api_to_polars(
                source_url=request.source_url,
                headers=request.headers,
                json_path=request.json_path,
                timeout=request.timeout,
            )
            source_info = {"url": request.source_url}
        elif request.source_type == "file":
            if not request.source_path:
                raise HTTPException(status_code=400, detail="source_path required for file source")
            validated_path = validate_source_path(request.source_path)
            df = pl.from_arrow(_read_single_file_to_arrow(validated_path))
            source_info = {"path": validated_path}
        elif request.source_type == "directory":
            if not request.source_path:
                raise HTTPException(status_code=400, detail="source_path required for directory source")
            df, files_found, skipped_files = _read_directory_to_polars(
                source_path=request.source_path,
                file_pattern=request.file_pattern or "*",
                recursive=request.recursive,
            )
            source_info = {
                "path": request.source_path,
                "file_pattern": request.file_pattern,
                "files_found": files_found,
                "skipped_files": skipped_files,
            }
        elif request.source_type == "application":
            if not request.app_url or not request.app_token:
                raise HTTPException(status_code=400, detail="app_url and app_token required for application source")
            from core.scheduler.executors import _ingest_from_application
            df = _ingest_from_application({
                "app_name": request.app_name or "home_assistant",
                "app_url": request.app_url,
                "app_token": request.app_token,
                "app_endpoint": request.app_endpoint or "states",
                "entity_filter": request.entity_filter,
                "timeout": request.timeout,
            })
            source_info = {"app_name": request.app_name or "home_assistant", "app_url": request.app_url}
        else:
            raise HTTPException(status_code=400, detail=f"Unknown source_type: {request.source_type}")

        # Normalize columns if requested
        if request.normalize_columns:
            df = _normalize_dataframe_columns(df)

        total_rows = len(df)
        if len(df) > request.limit:
            df = df.head(request.limit)

        # Convert to response format
        schema = [{"name": col, "type": str(df[col].dtype)} for col in df.columns]
        data = sanitize_for_json(df.to_dict(as_series=False))

        return {
            "schema": schema,
            "data": data,
            "total_rows": total_rows,
            "preview_rows": len(df),
            "source_type": request.source_type,
            **source_info,
        }

    except JobExecutionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Preview failed: {str(e)}")


@router.post("/server/{namespace:path}/{table_name}", dependencies=WRITE)
async def ingest_from_server(
    namespace: str,
    table_name: str,
    request: ServerSourceIngestRequest,
):
    """Ingest data from a server-side source into an Iceberg table.

    **Source Types:**
    - `file`: Single file on the server filesystem (CSV, JSON, Parquet, NDJSON)
    - `directory`: Directory with glob pattern matching (combines all matching files)
    - `api`: External HTTP API endpoint

    **Write Modes:**
    - `append`: Add rows to existing table
    - `overwrite`: Replace all table data

    **Security:**
    - File/directory paths must be within CATALYST_ALLOWED_INGESTION_PATHS
    - API URLs are validated to prevent SSRF attacks
    """
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    skipped_files: list[dict[str, str]] = []

    try:
        if request.source_type == "api":
            df = _fetch_from_api_to_polars(
                source_url=request.source_url,
                headers=request.headers,
                json_path=request.json_path,
                timeout=request.timeout,
            )
        elif request.source_type == "file":
            if not request.source_path:
                raise HTTPException(status_code=400, detail="source_path required for file source")
            validated_path = validate_source_path(request.source_path)
            df = pl.from_arrow(_read_single_file_to_arrow(validated_path))
        elif request.source_type == "directory":
            if not request.source_path:
                raise HTTPException(status_code=400, detail="source_path required for directory source")
            df, _, skipped_files = _read_directory_to_polars(
                source_path=request.source_path,
                file_pattern=request.file_pattern or "*",
                recursive=request.recursive,
                evolve_schema=request.evolve_schema,
            )
        else:
            raise HTTPException(status_code=400, detail=f"Unknown source_type: {request.source_type}")

        # Normalize columns if requested
        if request.normalize_columns:
            df = _normalize_dataframe_columns(df)

        # Convert to PyArrow for ingestion
        arrow_table = df.to_arrow()

        # Create table if requested and doesn't exist
        if request.create_table and not catalog.table_exists(table_identifier):
            ns_parts = namespace.split(".")
            if len(ns_parts) != 2:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid namespace format: {namespace}. Expected 'catalog.namespace'",
                )
            catalog_name, namespace_name = ns_parts

            # Map quality string to enums
            quality_map = {
                "bronze": (StorageTier.BRONZE, Quality.BRONZE),
                "silver": (StorageTier.SILVER, Quality.SILVER),
                "gold": (StorageTier.GOLD, Quality.GOLD),
                "sandbox": (StorageTier.SANDBOX, Quality.SANDBOX),
            }
            tier, quality_enum = quality_map.get(request.quality, (StorageTier.BRONZE, Quality.BRONZE))

            # Validate bucket is configured before creating table
            validate_bucket_configured(catalog, tier, namespace)

            catalog_obj = CatalogModel(name=catalog_name)
            namespace_obj = Namespace(name=namespace_name, quality=quality_enum)
            table = Table(name=table_name)

            for field in arrow_table.schema:
                table.add_field(
                    name=normalize_column_name(field.name),
                    data_type=arrow_to_iceberg_type(str(field.type)),
                    nullable=True,
                )

            catalog.create_table(catalog_obj, namespace_obj, table)

        collector = _make_collector(request.source_path or request.source_url)
        result = write_dataframe(
            catalog,
            table_identifier,
            arrow_table,
            request.mode,
            source_type=f"server_{request.source_type}",
            key_columns=request.key_columns,
            evolve_schema=request.evolve_schema,
            rejects=collector,
        )

        response = _write_response(result, table_identifier)
        response["source_type"] = request.source_type
        response["skipped_files"] = skipped_files
        return response

    except RejectCapExceeded as e:
        _record_ingestion_failure(e, table_identifier, f"server_{request.source_type}")
        raise _reject_cap_response(e)
    except SchemaDriftError as e:
        _record_ingestion_failure(e, table_identifier, f"server_{request.source_type}")
        raise HTTPException(status_code=422, detail=e.to_detail())
    except UpsertKeyError as e:
        _record_ingestion_failure(e, table_identifier, f"server_{request.source_type}")
        raise HTTPException(status_code=422, detail=str(e))
    except JobExecutionError as e:
        _record_ingestion_failure(e, table_identifier, f"server_{request.source_type}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        _record_ingestion_failure(e, table_identifier, f"server_{request.source_type}")
        raise HTTPException(status_code=500, detail=f"Ingestion failed: {str(e)}")


# =============================================================================
# Helper Functions for Server-Side Ingestion
# =============================================================================


def _read_single_file_to_arrow(file_path: str) -> pa.Table:
    """Read a single file to PyArrow Table.

    Supports: CSV, JSON, Parquet, NDJSON/JSONL
    """
    if file_path.endswith(".csv"):
        return pcsv.read_csv(file_path)
    elif file_path.endswith(".parquet"):
        return pq.read_table(file_path)
    elif file_path.endswith(".json"):
        return pjson.read_json(file_path)
    elif file_path.endswith(".ndjson") or file_path.endswith(".jsonl"):
        # Use Polars for NDJSON then convert
        return pl.read_ndjson(file_path).to_arrow()
    else:
        raise JobExecutionError(f"Unsupported file format: {file_path}")


def _read_directory_to_polars(
    source_path: str,
    file_pattern: str,
    recursive: bool,
    evolve_schema: bool = False,
) -> tuple[pl.DataFrame, list[str], list[dict[str, str]]]:
    """Read all matching files from a directory into a Polars DataFrame.

    Unreadable and (by default) schema-mismatched files are skipped and
    reported — never silently dropped (spec §0.3). Diagonal (null-filling)
    concat only applies when evolve_schema=True.

    Returns:
        Tuple of (DataFrame, matched file paths, skipped [{path, reason}])
    """
    from pathlib import Path

    from core.scheduler.executors import read_files_to_polars

    # Validate path
    validated_path = validate_source_path(source_path)
    path = Path(validated_path)

    if not path.exists():
        raise JobExecutionError(f"Directory not found: {source_path}")

    if not path.is_dir():
        raise JobExecutionError(f"Not a directory: {source_path}")

    # Build glob pattern
    pattern = f"**/{file_pattern}" if recursive else file_pattern
    files = sorted(str(f) for f in path.glob(pattern) if f.is_file())

    if not files:
        raise JobExecutionError(
            f"No files matching '{file_pattern}' found in {source_path}"
        )

    result, skipped = read_files_to_polars(files, evolve_schema=evolve_schema)
    return result, files, skipped


def _fetch_from_api_to_polars(
    source_url: Optional[str],
    headers: Optional[dict[str, str]],
    json_path: Optional[str],
    timeout: int,
) -> pl.DataFrame:
    """Fetch data from an API endpoint and return as Polars DataFrame."""
    if not source_url:
        raise JobExecutionError("source_url required for API source")

    # Validate URL for SSRF protection
    validated_url = validate_source_url(source_url)

    with httpx.Client(timeout=timeout) as client:
        response = client.get(validated_url, headers=headers or {})
        response.raise_for_status()

    data = response.json()

    # Extract data using json_path if provided
    if json_path:
        for key in json_path.split("."):
            if isinstance(data, dict):
                data = data.get(key)
            elif isinstance(data, list) and key.isdigit():
                data = data[int(key)]
            else:
                break

    # Auto-detect common array keys
    if not isinstance(data, list):
        if isinstance(data, dict):
            for key in ["data", "results", "items", "records", "rows"]:
                if key in data and isinstance(data[key], list):
                    data = data[key]
                    break
            else:
                data = [data]
        else:
            data = [data]

    # Flatten nested values for table storage
    flattened = _flatten_nested_values(data)

    return pl.DataFrame(flattened)


# =============================================================================
# Scheduled Ingestion Endpoints
# =============================================================================


_scheduler_repo: Optional[SchedulerRepository] = None


def get_scheduler_repository() -> SchedulerRepository:
    """Get or create the Scheduler repository instance."""
    global _scheduler_repo
    if _scheduler_repo is None:
        connection_string = get_app_db_uri()
        if not connection_string:
            raise HTTPException(
                status_code=503,
                detail="Scheduler database not configured",
            )
        try:
            _scheduler_repo = SchedulerRepository(connection_string)
            # Validate connection works
            _scheduler_repo.health_check()
        except Exception as e:
            _scheduler_repo = None
            raise HTTPException(
                status_code=503,
                detail=f"Failed to connect to scheduler database: {str(e)}",
            )
    return _scheduler_repo


def set_scheduler_repository(repo: Optional[SchedulerRepository]) -> None:
    """Set the scheduler repository instance (for testing)."""
    global _scheduler_repo
    _scheduler_repo = repo


@router.post("/schedule", response_model=Job)
async def create_scheduled_ingestion(
    request: ScheduledIngestionCreate,
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.CONTRIBUTOR)),
    _ingest: CurrentUser = Depends(require_access("ingestion", AccessLevel.CONTRIBUTOR)),
    _enabled: None = Depends(require_scheduler_enabled),
):
    """Create a scheduled ingestion job.

    This is a convenience endpoint that creates a scheduler Job with job_type=INGESTION.
    The job will execute on the configured schedule, ingesting data from the specified
    source into the target Iceberg table.

    **Source Types:**
    - `api`: External HTTP API endpoint
    - `file`: Single file on server filesystem
    - `directory`: Directory with glob pattern matching

    **Security:**
    - File/directory paths are validated against CATALYST_ALLOWED_INGESTION_PATHS
    - API URLs are validated to prevent SSRF attacks

    The created job appears in both the Ingestion Module and the Scheduler tab.
    """
    repo = get_scheduler_repository()

    # Validate cron expression
    valid, error = repo.validate_cron(request.cron_expression)
    if not valid:
        raise HTTPException(status_code=400, detail=f"Invalid cron expression: {error}")

    # Validate source (file paths, URLs) before creating job
    if request.source_type in ("file", "directory") and request.source_path:
        try:
            validate_source_path(request.source_path)
        except JobExecutionError as e:
            raise HTTPException(status_code=400, detail=str(e))

    if request.source_type == "api" and request.source_url:
        try:
            validate_source_url(request.source_url)
        except JobExecutionError as e:
            raise HTTPException(status_code=400, detail=str(e))

    # Convert to JobCreate and create the job
    return create_job_checked(repo, request.to_job_create(), user)


@router.get("/schedules", response_model=JobListResponse)
async def list_scheduled_ingestions(
    source_type: Optional[Literal["api", "file", "directory", "application"]] = Query(
        None, description="Filter by source type (requires fetching full job details)"
    ),
    target_table: Optional[str] = Query(
        None, description="Filter by target table - partial match (requires fetching full job details)"
    ),
    status: Optional[str] = Query(None, description="Filter by status: enabled, paused, disabled"),
    search: Optional[str] = Query(None, description="Search in name/description"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(20, ge=1, le=100, description="Results per page"),
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.READER)),
    _ingest: CurrentUser = Depends(require_access("ingestion", AccessLevel.READER)),
    _enabled: None = Depends(require_scheduler_enabled),
):
    """List scheduled ingestion jobs.

    Returns jobs filtered by job_type=INGESTION with optional additional filters.
    Use this endpoint to see all ingestion schedules from the Ingestion Module.
    For the full scheduler view, use GET /scheduler/jobs instead.

    Note: Filtering by source_type or target_table requires fetching full job details
    for each job, which may be slower for large job lists.
    """
    from uuid import UUID

    repo = get_scheduler_repository()

    # Build filters for ingestion jobs only
    filters = JobListFilters(
        job_type=JobType.INGESTION,
        search=search,
        page=page,
        # Fetch more than needed if filtering by config fields
        limit=limit * 2 if (source_type or target_table) else limit,
    )

    if status:
        try:
            filters.status = JobStatus(status)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid status: {status}")

    # Get all ingestion jobs
    result = repo.list_jobs(filters)

    # Apply additional filters (source_type, target_table) at application level
    # since these are stored in the config JSON field
    if source_type or target_table:
        filtered_jobs = []
        for job_summary in result.jobs:
            # Fetch full job to access config
            full_job = repo.get_job(UUID(job_summary.id))
            if not full_job or not full_job.config:
                continue

            config_source_type = full_job.config.get("source_type")
            config_target_table = full_job.config.get("target_table", "")

            # Filter by source_type
            if source_type and config_source_type != source_type:
                continue

            # Filter by target_table (partial match)
            if target_table and target_table.lower() not in config_target_table.lower():
                continue

            filtered_jobs.append(job_summary)

            # Stop if we have enough
            if len(filtered_jobs) >= limit:
                break

        result.jobs = filtered_jobs
        result.total = len(filtered_jobs)
        result.has_more = len(filtered_jobs) >= limit

    return result


class QuickScheduleRequest(BaseModel):
    """Request to quickly schedule an ingestion from existing config."""

    name: str = Field(..., min_length=1, max_length=255, description="Job name")
    description: Optional[str] = Field(default=None, description="Job description")
    cron_expression: str = Field(..., min_length=9, description="Cron expression")
    timezone: str = Field(default="UTC", description="Timezone")
    tags: list[str] = Field(default_factory=list, description="Tags")
    # The ServerSourceIngestRequest fields
    source_type: Literal["file", "directory", "api", "application"] = "file"
    source_path: Optional[str] = None
    file_pattern: Optional[str] = Field(default="*", description="Glob pattern")
    recursive: bool = False
    source_url: Optional[str] = None
    headers: Optional[dict[str, str]] = None
    json_path: Optional[str] = None
    timeout: int = Field(default=30, ge=5, le=300)
    # Application source fields
    app_name: Optional[str] = None
    app_url: Optional[str] = None
    app_token: Optional[str] = None
    app_endpoint: Optional[str] = None
    entity_filter: Optional[str] = None
    # Target
    target_table: str = Field(..., description="Target table (catalog.namespace.table)")
    write_mode: Literal["append", "overwrite", "upsert"]
    create_table: bool = False
    normalize_columns: bool = True


@router.post("/schedule/from-config", response_model=Job)
async def schedule_from_config(
    request: QuickScheduleRequest,
    user: CurrentUser = Depends(require_access("scheduler", AccessLevel.CONTRIBUTOR)),
    _ingest: CurrentUser = Depends(require_access("ingestion", AccessLevel.CONTRIBUTOR)),
    _enabled: None = Depends(require_scheduler_enabled),
):
    """Create a scheduled ingestion from a server source configuration.

    This is a convenience endpoint for the "Schedule" button in the Server Source
    ingestion UI. It takes a configuration that was previously used for preview/ingest
    and creates a scheduled job from it.

    The same validation rules apply as for /schedule endpoint.
    """
    # Convert QuickScheduleRequest to ScheduledIngestionCreate
    scheduled_request = ScheduledIngestionCreate(
        name=request.name,
        description=request.description,
        cron_expression=request.cron_expression,
        timezone=request.timezone,
        source_type=request.source_type,
        source_url=request.source_url,
        headers=request.headers,
        json_path=request.json_path,
        timeout=request.timeout,
        source_path=request.source_path,
        file_pattern=request.file_pattern,
        recursive=request.recursive,
        app_name=request.app_name,
        app_url=request.app_url,
        app_token=request.app_token,
        app_endpoint=request.app_endpoint,
        entity_filter=request.entity_filter,
        target_table=request.target_table,
        write_mode=request.write_mode,
        create_table=request.create_table,
        normalize_columns=request.normalize_columns,
        tags=request.tags,
    )

    repo = get_scheduler_repository()

    # Validate cron expression
    valid, error = repo.validate_cron(request.cron_expression)
    if not valid:
        raise HTTPException(status_code=400, detail=f"Invalid cron expression: {error}")

    # Validate source
    if request.source_type in ("file", "directory") and request.source_path:
        try:
            validate_source_path(request.source_path)
        except JobExecutionError as e:
            raise HTTPException(status_code=400, detail=str(e))

    if request.source_type == "api" and request.source_url:
        try:
            validate_source_url(request.source_url)
        except JobExecutionError as e:
            raise HTTPException(status_code=400, detail=str(e))

    # Create the job
    return create_job_checked(repo, scheduled_request.to_job_create(), user)


# ============================================================================
# S3 drop-zone (spec Phase 5)
# ============================================================================

_MAX_NOTIFICATION_BYTES = 1024 * 1024


def _dropzone_secret_ok(request: Request) -> bool:
    """MinIO can only send its webhook token as ``Authorization``; other senders
    may use ``X-Dropzone-Secret``. An unset secret refuses everything."""
    expected = get_ingestion_config().dropzone_secret
    if not expected:
        logger.warning("Drop-zone notification refused: INGESTION_DROPZONE_SECRET is not set")
        return False
    given = request.headers.get("x-dropzone-secret")
    if given is None:
        given = request.headers.get("authorization", "").removeprefix("Bearer ")
    return secrets.compare_digest(given.encode("latin-1"), expected.encode())


@router.post("/events/s3")
async def s3_event_notification(request: Request):
    """MinIO bucket notification: queue the ingest of newly landed files.

    Never ingests inline. Anything understood gets a 200, including duplicates
    and refused keys, because MinIO redelivers on every other status.
    """
    from config.settings import is_feature_enabled
    from core import ingestion_dropzone as dropzone

    if not _dropzone_secret_ok(request):
        raise HTTPException(status_code=401, detail="Invalid drop-zone secret")

    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > _MAX_NOTIFICATION_BYTES:
            raise HTTPException(status_code=413, detail="Notification is too large")

    if not await run_in_threadpool(is_feature_enabled, dropzone.FEATURE_FLAG):
        return {"status": "disabled"}
    try:
        objects = dropzone.parse_notification(
            json.loads(bytes(body)), get_ingestion_config().dropzone_bucket
        )
    except (ValueError, RecursionError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid notification: {exc}")
    try:
        result = await run_in_threadpool(dropzone.plan_notification, objects)
    except Exception:
        # MinIO keeps the event and delivers it again
        logger.exception("Drop-zone notification could not be queued")
        raise HTTPException(status_code=503, detail="Could not queue the ingest")
    return {"status": "ok", **result}
