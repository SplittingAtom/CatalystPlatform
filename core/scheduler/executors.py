"""Job type-specific execution logic.

This module provides executors for different job types:
- Query: Execute SQL queries via DuckDB
- Ingestion: Ingest data from external sources
- Script: Execute Python or SQL scripts (sandboxed)
"""

import ipaddress
import logging
import os
import socket
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import pyarrow as pa

from models.scheduler import Job, JobType

logger = logging.getLogger(__name__)

# Security: Allowed base directories for file/directory ingestion.
# Configured via INGESTION_ALLOWED_PATHS (legacy CATALYST_ALLOWED_INGESTION_PATHS
# still honored as a fallback — see config.settings.IngestionConfig).
from config.settings import get_ingestion_config

DEFAULT_ALLOWED_PATHS = ["/data", "/var/catalyst/data", "/tmp"]
ALLOWED_INGESTION_PATHS = get_ingestion_config().allowed_paths

# Security: Blocked networks for SSRF protection
BLOCKED_NETWORKS = [
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),  # AWS metadata
]
BLOCKED_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "169.254.169.254"}


def validate_source_path(source_path: str) -> str:
    """Validate and sanitize source path to prevent path traversal.

    Args:
        source_path: User-provided file or directory path

    Returns:
        Resolved absolute path

    Raises:
        JobExecutionError: If path is not within allowed directories
    """
    resolved = Path(source_path).resolve()

    # CAT-282: the DuckDB spill root holds other users' policy-filtered
    # blocks; never ingestible, even when an allowed path contains it.
    spill_root = Path(
        os.getenv("DUCKDB_TEMP_DIR") or "/tmp/duckdb"
    ).resolve()
    if resolved == spill_root or spill_root in resolved.parents:
        raise JobExecutionError("Access denied: path is inside the query spill directory")

    for allowed_dir in ALLOWED_INGESTION_PATHS:
        allowed_resolved = Path(allowed_dir.strip()).resolve()
        try:
            resolved.relative_to(allowed_resolved)
            return str(resolved)
        except ValueError:
            continue

    raise JobExecutionError(
        f"Access denied: path must be within allowed directories "
        f"({', '.join(ALLOWED_INGESTION_PATHS)})"
    )


def _is_blocked_address(ip: "ipaddress._BaseAddress") -> bool:
    """Return True if an IP address is in a range we must never connect to.

    Covers loopback (127/8, ::1), private (10/8, 172.16/12, 192.168/16,
    fc00::/7), link-local (169.254/16 incl. the 169.254.169.254 cloud-metadata
    IP, fe80::/10), unspecified (0.0.0.0/::), multicast, and reserved ranges.
    ``is_private`` also folds in the private and link-local nets, but the
    explicit checks document intent and guard against stdlib classification
    quirks across versions.
    """
    return (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_source_url(url: str) -> str:
    """Validate URL to prevent SSRF attacks.

    Beyond rejecting literal private/loopback/link-local IPs, the hostname is
    resolved via ``socket.getaddrinfo`` and rejected if ANY resolved address is
    in a blocked range. This closes the DNS-rebind gap where a public hostname
    (e.g. ``http://evil.com/``) resolves to ``127.0.0.1`` / ``169.254.169.254``
    / an RFC-1918 address and httpx would otherwise connect to an internal
    service or the cloud-metadata endpoint.

    NOTE (residual TOCTOU): the host is validated here, but httpx re-resolves
    it when it connects, so a hostile DNS server could return a public IP now
    and a private IP a moment later. Fully closing this requires pinning the
    validated IP into the HTTP transport (out of scope for this pass);
    resolve-and-validate substantially raises the bar in the meantime.

    Args:
        url: User-provided URL

    Returns:
        Validated URL

    Raises:
        JobExecutionError: If URL points to internal/blocked network
    """
    parsed = urlparse(url)

    if not parsed.scheme or parsed.scheme not in ("http", "https"):
        raise JobExecutionError(f"Invalid URL scheme: {parsed.scheme}")

    hostname = parsed.hostname
    if not hostname:
        raise JobExecutionError("Invalid URL: missing hostname")

    if hostname.lower() in BLOCKED_HOSTS:
        raise JobExecutionError(f"URL host not allowed: {hostname}")

    # Defense in depth: reject literal blocked IPs up front (preserves existing
    # error messages/behavior). Non-IP hostnames fall through to DNS resolution.
    try:
        ip = ipaddress.ip_address(hostname)
        for network in BLOCKED_NETWORKS:
            if ip in network:
                raise JobExecutionError(
                    f"URL points to internal network: {hostname}"
                )
    except ValueError:
        # Not an IP literal — will be resolved and validated below.
        pass

    # Resolve the hostname and reject if ANY resolved address is internal.
    try:
        addrinfos = socket.getaddrinfo(hostname, parsed.port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise JobExecutionError(f"Could not resolve URL host: {hostname}") from e

    for _family, _type, _proto, _canonname, sockaddr in addrinfos:
        resolved_ip_str = sockaddr[0]
        try:
            resolved_ip = ipaddress.ip_address(resolved_ip_str)
        except ValueError:
            # Should not happen for getaddrinfo output; skip defensively.
            continue
        if _is_blocked_address(resolved_ip):
            raise JobExecutionError(
                f"URL host resolves to internal address: "
                f"{hostname} -> {resolved_ip_str}"
            )

    return url


class JobExecutionError(Exception):
    """Error during job execution."""



class JobExecutionResult:
    """Result of a job execution."""

    def __init__(
        self,
        success: bool,
        output: dict[str, Any],
        error: str | None = None,
        duration_ms: int | None = None,
    ):
        self.success = success
        self.output = output
        self.error = error
        self.duration_ms = duration_ms

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "output": self.output,
            "error": self.error,
            "duration_ms": self.duration_ms,
        }


def execute_job_by_type(job: Job) -> JobExecutionResult:
    """Route job to appropriate executor based on job type.

    Args:
        job: The job to execute

    Returns:
        JobExecutionResult with execution outcome

    Raises:
        JobExecutionError: If execution fails
    """
    start_time = time.time()

    try:
        if job.job_type == JobType.QUERY:
            result = execute_query_job(job)
        elif job.job_type == JobType.INGESTION:
            result = execute_ingestion_job(job)
        elif job.job_type == JobType.SCRIPT:
            result = execute_script_job(job)
        elif job.job_type == JobType.FUSION_COMPACTION:
            result = execute_fusion_compaction_job(job)
        elif job.job_type == JobType.FEATURE_DATASET_BUILD:
            result = execute_feature_dataset_build_job(job)
        else:
            raise JobExecutionError(f"Unknown job type: {job.job_type}")

        duration_ms = int((time.time() - start_time) * 1000)
        result.duration_ms = duration_ms
        return result

    except Exception as e:
        duration_ms = int((time.time() - start_time) * 1000)
        logger.error(f"Job {job.id} ({job.name}) failed: {e}")
        return JobExecutionResult(
            success=False,
            output={},
            error=str(e),
            duration_ms=duration_ms,
        )


def execute_query_job(job: Job) -> JobExecutionResult:
    """Execute a SQL query job.

    Config fields:
        - sql: SQL query to execute (required)
        - target_table: Optional table to write results to

    Returns:
        JobExecutionResult with row count and optional target table

    Lake tables are read with the Shield policies of the job OWNER (the
    job row's owner_id, resolved now — M5): denials, row filters, masks.
    The owner must also pass the CAT-253 lake-read rule at run time (M1).
    """
    from config.settings import get_duckdb_config
    from core.catalog import Catalog
    from core.data_policies import principal
    from core.query import query_sql

    config = job.config
    sql = config.get("sql")
    target_table = config.get("target_table")

    if not sql:
        raise JobExecutionError("Query job requires 'sql' in config")

    logger.info(f"Executing query job {job.id}: {job.name}")
    logger.debug(f"SQL: {sql[:200]}...")

    catalog = Catalog()
    result_table = query_sql(
        catalog, sql,
        policy_resolver=principal.resolver_for_owner(job.owner_id, lake_gate=True),
        # CAT-319: a result that will be stored is complete or the job fails.
        write_row_limit=get_duckdb_config().ctas_max_rows if target_table else None,
    )
    row_count = result_table.num_rows

    output: dict[str, Any] = {
        "rows_affected": row_count,
        "columns": result_table.column_names,
    }

    # Optional: Write results to target table
    if target_table:
        write_result = _write_results_to_table(
            catalog, result_table, target_table, config, job_id=str(job.id)
        )
        output["target_table"] = target_table
        if write_result.warnings:
            output["warnings"] = write_result.warnings

    logger.info(f"Query job {job.id} completed: {row_count} rows")
    return JobExecutionResult(success=True, output=output)


def _load_job_state(job: Job) -> tuple[dict, int]:
    """Fresh (state, state_version) from the DB — state may have advanced
    between the poll and this run."""
    from config.settings import get_app_db_uri
    from core.scheduler.incremental import read_job_state

    return read_job_state(get_app_db_uri(), job.id)


def _store_job_state(job: Job, new_state: dict, read_version: int) -> bool:
    """CAS state write; False = a conflicting writer won (do not advance)."""
    from config.settings import get_app_db_uri
    from core.scheduler.incremental import cas_update_job_state

    return cas_update_job_state(get_app_db_uri(), job.id, new_state, read_version)


def _record_scheduled_ingestion_failure(
    exc: Exception, target_table: str, job_id: str
) -> None:
    """Fail-safe INGESTION_FAILED event for pre-write scheduled-job failures.

    The write_dataframe() choke point publishes write-stage failures itself
    and marks the exception to prevent double-publishing.
    """
    if getattr(exc, "_ingestion_event_published", False):
        return
    try:
        from core import event_types
        from core.event_publishers import publish_ingestion_event

        publish_ingestion_event(
            event_types.INGESTION_FAILED,
            target_table,
            source_type="scheduled",
            error=str(exc),
            job_id=job_id,
        )
    except Exception as event_exc:
        logger.warning("Failed to publish ingestion event: %s", event_exc)


def execute_ingestion_job(job: Job) -> JobExecutionResult:
    """Execute an ingestion job.

    Config fields:
        - source_type: 'api', 'file', or 'directory' (required)
        - source_url: URL for API ingestion
        - source_path: File/directory path for file/directory ingestion
        - headers: Optional HTTP headers for API
        - json_path: JSON path for extracting data from API response
        - file_pattern: Glob pattern for directory ingestion (e.g., '*.csv')
        - recursive: Whether to scan subdirectories (default: False)
        - target_table: Table to write results to (required)
        - normalize_columns: Whether to normalize column names to snake_case (default: True)

    Returns:
        JobExecutionResult with row count and target table
    """

    from core.catalog import Catalog

    config = job.config
    source_type = config.get("source_type", "api")
    target_table = config.get("target_table")
    normalize_columns = config.get("normalize_columns", True)

    if source_type == "dropzone":
        # Commits file by file and keeps its own etag ledger (spec Phase 5).
        from core.ingestion_dropzone import run_dropzone_job

        return JobExecutionResult(success=True, output=run_dropzone_job(job))

    if not target_table:
        raise JobExecutionError("Ingestion job requires 'target_table' in config")

    logger.info(f"Executing ingestion job {job.id}: {job.name}")

    skipped_files: list[dict[str, str]] = []
    processed_files: list[str] = []

    # Incremental state (spec §3.1): plan BEFORE the fetch, advance ONLY
    # after a successful commit.
    incremental = config.get("incremental") or {}
    strategy = incremental.get("strategy")
    state: dict = {}
    state_version = 0
    if strategy:
        state, state_version = _load_job_state(job)
        if strategy == "time_window":
            from core.scheduler.incremental import build_time_window

            window_start, window_end = build_time_window(
                state,
                window_seconds=int(incremental.get("window_seconds", 3600)),
                overlap_seconds=int(incremental.get("overlap_seconds", 0)),
            )
            config = {
                **config,
                "_window_start": window_start.isoformat(),
                "_window_end": window_end.isoformat(),
            }

    try:
        if source_type == "api":
            result_df = _ingest_from_api(config)
        elif source_type == "file":
            result_df = _ingest_from_file(config)
        elif source_type == "directory":
            ledger = state.get("processed", {}) if strategy == "file_ledger" else None
            result_df, skipped_files, processed_files = _ingest_from_directory(
                config, ledger=ledger
            )
        elif source_type == "application":
            result_df = _ingest_from_application(config)
        else:
            raise JobExecutionError(f"Unknown source_type: {source_type}")

        if result_df is None:
            # file_ledger: every matched file already processed — success, no write
            output = {
                "rows_ingested": 0,
                "target_table": target_table,
                "source_type": source_type,
                "skipped_files": skipped_files,
                "incremental": {"strategy": strategy, "all_files_current": True},
            }
            logger.info(f"Ingestion job {job.id}: ledger current, nothing to do")
            return JobExecutionResult(success=True, output=output)

        if strategy == "watermark":
            from core.scheduler.incremental import apply_watermark_filter

            watermark_column = incremental.get("column")
            if not watermark_column:
                raise JobExecutionError(
                    "incremental.strategy=watermark requires incremental.column"
                )
            result_df = apply_watermark_filter(
                result_df,
                watermark_column,
                state.get("high_watermark", incremental.get("initial")),
            )

        # Normalize column names if requested
        if normalize_columns:
            result_df = _normalize_dataframe_columns(result_df)

        catalog = Catalog()
        result_arrow = result_df.to_arrow()
        write_result = _write_results_to_table(
            catalog, result_arrow, target_table, config, job_id=str(job.id)
        )
    except ValueError as e:
        _record_scheduled_ingestion_failure(e, target_table, str(job.id))
        raise JobExecutionError(str(e)) from e
    except Exception as e:
        # Write-stage failures already published at the choke point; this
        # covers source fetch/parse failures before the write.
        _record_scheduled_ingestion_failure(e, target_table, str(job.id))
        raise

    output = {
        "rows_ingested": len(result_df),
        "columns": result_df.columns,
        "target_table": target_table,
        "source_type": source_type,
        "skipped_files": skipped_files,
    }

    # Commit succeeded — NOW the state may advance (CAS-guarded).
    if strategy:
        from core.scheduler.incremental import advance_watermark, ledger_entries_for

        new_state = dict(state)
        if strategy == "watermark":
            previous = state.get("high_watermark", incremental.get("initial"))
            new_state["high_watermark"] = advance_watermark(
                result_df, incremental.get("column"), previous
            )
        elif strategy == "time_window":
            new_state["window_end"] = config["_window_end"]
        elif strategy == "file_ledger":
            ledger = dict(state.get("processed", {}))
            ledger.update(ledger_entries_for(processed_files))
            new_state["processed"] = ledger
        advanced = _store_job_state(job, new_state, state_version)
        output["incremental"] = {
            "strategy": strategy,
            "state_advanced": advanced,
            "state": {
                k: v for k, v in new_state.items() if k != "processed"
            } | (
                {"processed_files": len(new_state.get("processed", {}))}
                if strategy == "file_ledger"
                else {}
            ),
        }
    if write_result.warnings:
        output["warnings"] = write_result.warnings
    if write_result.rows_updated is not None:
        output["rows_updated"] = write_result.rows_updated
        output["rows_inserted"] = write_result.rows_inserted
    if write_result.rejected_rows is not None:
        output["rejected_rows"] = write_result.rejected_rows
        output["rejects_persist_failed"] = write_result.rejects_persist_failed

    logger.info(f"Ingestion job {job.id} completed: {len(result_df)} rows")
    return JobExecutionResult(success=True, output=output)


def _owner_is_super_admin(owner_id: Any) -> bool:
    """True only when the job owner currently is an active super admin.

    Any lookup failure refuses (fail closed)."""
    from core.data_policies import principal

    try:
        owner = principal._load_user(str(owner_id))
    except Exception as exc:  # noqa: BLE001 - fail closed, logged
        logger.error("Owner lookup failed for python script job owner %s: %s", owner_id, exc)
        return False
    if not principal.owner_is_active(owner) or getattr(owner, "is_service_account", False):
        return False  # service accounts are never super admins
    return bool(getattr(owner, "is_super_admin", False))


def execute_script_job(job: Job) -> JobExecutionResult:
    """Execute a script job (SQL or Python).

    Config fields:
        - language: 'sql' or 'python' (default: 'sql')
        - code: Script code to execute (required)
        - parameters: Optional parameters for script

    Returns:
        JobExecutionResult with execution output

    Note:
        Python scripts are NOT sandboxed (exec with full builtins): they run
        with the worker's environment, so only super-admin-owned jobs run
        (CAT-279).
    """
    config = job.config
    language = config.get("language", "sql")
    code = config.get("code")

    if not code:
        raise JobExecutionError("Script job requires 'code' in config")

    logger.info(f"Executing script job {job.id}: {job.name} (language: {language})")

    if language == "sql":
        return _execute_sql_script(code, config, owner_id=job.owner_id)
    elif language == "python":
        # CAT-279: arbitrary code on the worker -> super-admin owners only.
        if job.owner_id is None or not _owner_is_super_admin(job.owner_id):
            raise JobExecutionError(
                "Python script jobs can only be run when owned by a super admin"
            )
        return _execute_python_script(code, config)
    else:
        raise JobExecutionError(f"Unsupported script language: {language}")


def execute_fusion_compaction_job(job: Job) -> JobExecutionResult:
    """Execute a fusion auto-compaction job.

    Scans all fusion tables and compacts any that meet their configured
    compaction thresholds. Feature-flag gated via 'fusion_enabled'.

    Returns:
        JobExecutionResult with scan/compaction summary.
    """
    from config.settings import get_app_db_uri, get_catalog_db_uri
    from core.config_repository import ConfigRepository

    # Check feature flag
    app_db_uri = get_app_db_uri()
    if app_db_uri:
        config_repo = ConfigRepository(app_db_uri)
        flag = config_repo.get_flag("fusion_enabled")
        if not flag or not flag.enabled:
            logger.info(f"Fusion compaction job {job.id} skipped: fusion_enabled flag is off")
            return JobExecutionResult(
                success=True,
                output={"skipped": True, "reason": "fusion_enabled flag is off"},
            )

    from core.catalog import Catalog
    from core.fusion_compaction import compact_all_due
    from core.fusion_repository import FusionRepository

    catalog_db_uri = get_catalog_db_uri()
    if not catalog_db_uri:
        raise JobExecutionError("Catalog database not configured")

    catalog = Catalog()
    repository = FusionRepository(catalog_db_uri)

    logger.info(f"Executing fusion compaction job {job.id}: {job.name}")
    results = compact_all_due(catalog, repository)

    logger.info(
        f"Fusion compaction job {job.id} completed: "
        f"{results['tables_compacted']}/{results['tables_scanned']} tables compacted, "
        f"{results['total_rows_compacted']} rows total"
    )

    return JobExecutionResult(
        success=len(results["errors"]) == 0,
        output=results,
        error=f"{len(results['errors'])} table(s) failed" if results["errors"] else None,
    )


def execute_feature_dataset_build_job(job: Job) -> JobExecutionResult:
    """Execute a Feature Store training-dataset build (CAT-140).

    Config fields:
        - dataset_id: training_datasets row to build (required)
        - regenerate: re-run the stored SQL against the stored snapshot pins
        - build_timeout_seconds: inner DuckDB deadline (CAT-137); defaults
          to FEATURE_BUILD_TIMEOUT_SECONDS

    The builder owns status transitions, events, and error persistence on
    the dataset row; the JobExecutionResult mirrors its summary for the
    scheduler execution history.

    The build runs with the Shield policies of the job's owner (the dataset
    owner), resolved now — never an id from the editable config (H3).
    """
    from config.settings import get_app_db_uri
    from core.catalog import Catalog
    from core.data_policies import principal
    from core.feature_dataset_builder import execute_build
    from core.features_repository import FeaturesRepository

    dataset_id = job.config.get("dataset_id")
    if not dataset_id:
        raise JobExecutionError("feature_dataset_build job requires 'dataset_id' in config")

    catalog = Catalog()
    repository = FeaturesRepository(get_app_db_uri())
    summary = execute_build(
        dataset_id=str(dataset_id),
        catalog=catalog,
        repo=repository,
        timeout_seconds=job.config.get("build_timeout_seconds"),
        regenerate=bool(job.config.get("regenerate")),
        policy_resolver=principal.resolver_for_owner(job.owner_id, lake_gate=True),
    )
    return JobExecutionResult(
        success=bool(summary.get("success")),
        output=summary,
        error=None if summary.get("success") else str(summary.get("error")),
    )


# =============================================================================
# Helper Functions
# =============================================================================


def _write_results_to_table(
    catalog: Any,
    arrow_table: pa.Table,
    target_table: str,
    config: dict[str, Any],
    job_id: Optional[str] = None,
) -> Any:
    """Write results to an Iceberg table via the write_dataframe() choke point.

    The choke point owns cache invalidation (previously skipped here — the
    stale-snapshot bug), metrics, and ingestion events.

    Args:
        catalog: Iceberg catalog
        arrow_table: Results to write
        target_table: Target table identifier
        config: Job config with optional write mode
        job_id: Scheduled-job id, attributed on ingestion events
    """
    from core.ingestion import SchemaDriftError, UpsertKeyError, write_dataframe
    from core.ingestion_rejects import RejectCapExceeded, RejectCollector

    # D4: implicit modes are dead. Pre-existing jobs were stamped by
    # scripts/stamp_scheduled_job_write_mode.py; create/update requires an
    # explicit mode. A config without one must fail loudly, never overwrite.
    write_mode = config.get("write_mode")
    if write_mode not in ("append", "overwrite", "upsert"):
        raise JobExecutionError(
            "Job config has no explicit 'write_mode' (append|overwrite|upsert). "
            "Implicit defaults were removed (spec D4) — update the job config."
        )

    from config.settings import get_ingestion_config

    cfg = get_ingestion_config()
    collector = (
        RejectCollector(
            max_rows=cfg.rejects_max_rows,
            source_file=config.get("source_path") or config.get("source_url"),
        )
        if cfg.rejects_enabled
        else None
    )

    try:
        # D1: upsert keys come from the table's identifier fields — never
        # from job config, so they cannot drift.
        result = write_dataframe(
            catalog,
            target_table,
            arrow_table,
            write_mode,
            source_type="scheduled",
            job_id=job_id,
            create_if_missing=True,
            evolve_schema=bool(config.get("evolve_schema", False)),
            rejects=collector,
        )
    except (UpsertKeyError, SchemaDriftError, RejectCapExceeded) as e:
        raise JobExecutionError(str(e)) from e
    logger.info(f"Wrote {result.rows} rows to {target_table}")
    return result


def _ingest_from_api(config: dict[str, Any]):
    """Ingest data from an HTTP API.

    Args:
        config: Job config with source_url, headers, json_path

    Returns:
        Polars DataFrame with ingested data
    """
    import httpx
    import polars as pl

    source_url = config.get("source_url")
    if not source_url:
        raise JobExecutionError("API ingestion requires 'source_url' in config")

    # Security: Validate URL to prevent SSRF
    source_url = validate_source_url(source_url)

    from core.ingestion_secrets import resolve_headers

    headers = resolve_headers(config)
    json_path = config.get("json_path")
    timeout = config.get("timeout", 30)

    logger.info(f"Fetching data from API: {source_url}")

    with httpx.Client(timeout=timeout) as client:
        response = client.get(source_url, headers=headers)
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

    if not isinstance(data, list):
        data = [data]

    return pl.DataFrame(data)


def _ingest_from_file(config: dict[str, Any]):
    """Ingest data from a file.

    Args:
        config: Job config with source_path

    Returns:
        Polars DataFrame with ingested data
    """

    source_path = config.get("source_path")
    if not source_path:
        raise JobExecutionError("File ingestion requires 'source_path' in config")

    # Security: Validate path to prevent path traversal
    source_path = validate_source_path(source_path)

    logger.info(f"Reading data from file: {source_path}")

    return _read_single_file(source_path)


def _read_single_file(file_path: str):
    """Read a single file into a Polars DataFrame.

    Args:
        file_path: Path to the file

    Returns:
        Polars DataFrame with file data
    """
    import polars as pl

    from config.settings import get_ingestion_config
    from core.ingestion_formats import read_stream_auto

    max_bytes = get_ingestion_config().max_upload_mb * 1024 * 1024
    try:
        size = os.path.getsize(file_path)
    except OSError:
        size = 0
    if size > max_bytes:
        raise JobExecutionError(
            f"File {file_path} is {size // (1024 * 1024)} MB — exceeds the "
            f"{max_bytes // (1024 * 1024)} MB ingestion limit (D5)"
        )

    # Shared detection + batched readers (magic-byte sniffing, gzip, Excel)
    # — the same dispatch path as the HTTP endpoints (spec §2.2). Arrow's
    # CSV reader types ISO timestamps natively (CAT-177 stays fixed).
    try:
        with open(file_path, "rb") as stream:
            arrow_table = read_stream_auto(stream, file_path)
    except ValueError as e:
        raise JobExecutionError(str(e)) from e
    return pl.from_arrow(arrow_table)


def _schema_mismatch_reason(reference: Any, actual: Any, reference_file: str) -> str:
    """Human-readable diff between two polars schemas."""
    ref_cols = dict(reference)
    act_cols = dict(actual)
    missing = [c for c in ref_cols if c not in act_cols]
    extra = [c for c in act_cols if c not in ref_cols]
    retyped = [
        f"{c} ({ref_cols[c]} -> {act_cols[c]})"
        for c in ref_cols
        if c in act_cols and ref_cols[c] != act_cols[c]
    ]
    parts = []
    if missing:
        parts.append(f"missing columns: {missing}")
    if extra:
        parts.append(f"unexpected columns: {extra}")
    if retyped:
        parts.append(f"retyped columns: {retyped}")
    detail = "; ".join(parts) or "column order differs"
    return f"schema mismatch vs {reference_file}: {detail}"


def read_files_to_polars(
    files: list[Any],
    *,
    evolve_schema: bool = False,
) -> tuple[Any, list[dict[str, str]]]:
    """Read a list of files into one Polars DataFrame, reporting every skip.

    Unreadable files are logged and returned in the skip list — never
    silently dropped (spec §0.3). By default the first readable file's
    schema is the reference and mismatched files are skipped-and-reported;
    with evolve_schema=True files are combined with a diagonal (null-filling)
    concat instead.

    Returns:
        (DataFrame, skipped) where skipped is [{path, reason}, ...]

    Raises:
        JobExecutionError: when no file could be read
    """
    import polars as pl

    dataframes: list[Any] = []
    sources: list[str] = []
    skipped: list[dict[str, str]] = []

    for file_path in files:
        path_str = str(file_path)
        try:
            df = _read_single_file(path_str)
            dataframes.append(df)
            sources.append(path_str)
            logger.debug(f"Read {len(df)} rows from {path_str}")
        except Exception as e:
            logger.warning(f"Skipping unreadable file {path_str}: {e}")
            skipped.append({"path": path_str, "reason": str(e)})

    if not dataframes:
        detail = "; ".join(f"{s['path']}: {s['reason']}" for s in skipped[:10])
        raise JobExecutionError(f"No files could be read successfully ({detail})")

    if evolve_schema:
        result = pl.concat(dataframes, how="diagonal")
        logger.info(
            f"Concatenated {len(dataframes)} files into {len(result)} rows "
            "(diagonal, evolve_schema=true)"
        )
        return result, skipped

    # Reference = the MAJORITY schema among readable files (ties -> earliest
    # file), so a single odd file sorting first can't shadow the directory
    # (CAT-173).
    schema_counts: dict[tuple, int] = {}
    schema_first_idx: dict[tuple, int] = {}
    for idx, df in enumerate(dataframes):
        key = tuple(sorted((name, str(dtype)) for name, dtype in df.schema.items()))
        schema_counts[key] = schema_counts.get(key, 0) + 1
        schema_first_idx.setdefault(key, idx)
    best_key = max(
        schema_counts, key=lambda k: (schema_counts[k], -schema_first_idx[k])
    )
    reference_idx = schema_first_idx[best_key]
    reference_schema = dataframes[reference_idx].schema
    reference_file = sources[reference_idx]

    kept = []
    for df, source in zip(dataframes, sources):
        if df.schema == reference_schema:
            kept.append(df)
        else:
            reason = _schema_mismatch_reason(
                reference_schema, df.schema, reference_file
            )
            logger.warning(f"Skipping schema-mismatched file {source}: {reason}")
            skipped.append({"path": source, "reason": reason})

    result = pl.concat(kept, how="vertical")
    logger.info(
        f"Concatenated {len(kept)} files into {len(result)} rows "
        f"({len(skipped)} skipped)"
    )
    return result, skipped


def _ingest_from_directory(
    config: dict[str, Any], ledger: Optional[dict] = None
) -> tuple[Any, list[dict[str, str]], list[str]]:
    """Ingest all matching files from a directory.

    Args:
        config: Job config with source_path, file_pattern, recursive,
            optional evolve_schema (diagonal concat when true)
        ledger: file_ledger state ({path: {mtime, size}}) — files with an
            unchanged entry are skipped; None disables ledger filtering

    Returns:
        (DataFrame | None, skipped_files, processed_paths) — None means the
        ledger found nothing new; skips are reported, never silent
    """
    raw_path = config.get("source_path", "")
    if not raw_path:
        raise JobExecutionError("Directory ingestion requires 'source_path' in config")

    # Security: Validate path to prevent path traversal
    validated_path = validate_source_path(raw_path)
    source_path = Path(validated_path)

    file_pattern = config.get("file_pattern", "*")
    recursive = config.get("recursive", False)

    if not source_path.exists():
        raise JobExecutionError(f"Directory not found: {source_path}")

    if not source_path.is_dir():
        raise JobExecutionError(f"Not a directory: {source_path}")

    # Build glob pattern
    pattern = f"**/{file_pattern}" if recursive else file_pattern
    files = sorted(f for f in source_path.glob(pattern) if f.is_file())

    if not files:
        raise JobExecutionError(
            f"No files matching '{file_pattern}' found in {source_path}"
        )

    logger.info(f"Found {len(files)} files matching '{file_pattern}' in {source_path}")

    ledger_skipped: list[dict[str, str]] = []
    if ledger is not None:
        from core.scheduler.incremental import filter_file_ledger

        files, already_done = filter_file_ledger(files, ledger)
        ledger_skipped = [
            {"path": str(f), "reason": "unchanged since last successful run (ledger)"}
            for f in already_done
        ]
        if not files:
            return None, ledger_skipped, []

    df, skipped = read_files_to_polars(
        files, evolve_schema=bool(config.get("evolve_schema", False))
    )
    skipped_paths = {entry["path"] for entry in skipped}
    processed = [str(f) for f in files if str(f) not in skipped_paths]
    return df, ledger_skipped + skipped, processed


def _ingest_from_application(config: dict[str, Any]):
    """Ingest data from a configured application.

    Currently supports:
        - Home Assistant (states and history endpoints)

    Args:
        config: Job config with app_name, app_url, app_token, app_endpoint, entity_filter

    Returns:
        Polars DataFrame with ingested data
    """
    import httpx
    import polars as pl

    app_name = config.get("app_name", "home_assistant")
    app_url = config.get("app_url")
    from core.ingestion_secrets import resolve_app_token

    app_token = resolve_app_token(config)
    app_endpoint = config.get("app_endpoint", "states")
    entity_filter = config.get("entity_filter")

    if not app_url:
        raise JobExecutionError("Application ingestion requires 'app_url' in config")
    if not app_token:
        raise JobExecutionError("Application ingestion requires 'app_token' in config")

    # Application sources use user-configured trusted URLs (typically local network),
    # so we intentionally skip SSRF validation here unlike generic API ingestion.
    base_url = app_url.rstrip("/")
    headers = {"Authorization": f"Bearer {app_token}"}
    timeout = config.get("timeout", 30)

    logger.info(
        f"Starting {app_name} ingestion from {base_url} "
        f"(endpoint={app_endpoint})"
    )

    if app_name == "home_assistant":
        return _ingest_home_assistant(
            base_url, headers, timeout, app_endpoint, entity_filter,
            window_start=config.get("_window_start"),
            window_end=config.get("_window_end"),
        )
    else:
        raise JobExecutionError(f"Unsupported application: {app_name}")


def _ha_request(
    url: str,
    headers: dict[str, str],
    timeout: int,
    params: Optional[dict[str, str]] = None,
):
    """Make an HTTP request to Home Assistant with proper error handling."""
    import httpx

    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.get(url, headers=headers, params=params)
    except httpx.TimeoutException as e:
        raise JobExecutionError(
            f"Connection timeout to Home Assistant (timeout={timeout}s). "
            "Check that HA is running and accessible."
        ) from e
    except httpx.RequestError as e:
        raise JobExecutionError(
            f"Network error connecting to Home Assistant: {e}"
        ) from e

    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 401:
            raise JobExecutionError(
                "Home Assistant authentication failed. "
                "Check that the access token is valid and not expired."
            ) from e
        raise JobExecutionError(
            f"Home Assistant API error: {e.response.status_code} {e.response.reason_phrase}"
        ) from e

    return response


def _with_ha_timestamps(df: Any) -> Any:
    """Type HA's ISO-8601 last_changed/last_updated as datetimes (CAT-178).

    Raw strings clash with any typed target table and make time-window
    queries painful; HA guarantees ISO 8601 in these fields.
    """
    import polars as pl

    for column in ("last_changed", "last_updated"):
        if column in df.columns:
            df = df.with_columns(
                pl.col(column)
                .str.to_datetime(time_unit="us", time_zone="UTC")
                .dt.replace_time_zone(None)
            )
    return df


def _ingest_home_assistant(
    base_url: str,
    headers: dict[str, str],
    timeout: int,
    endpoint: str,
    entity_filter: str | None,
    window_start: Optional[str] = None,
    window_end: Optional[str] = None,
):
    """Fetch and flatten data from Home Assistant REST API.

    Args:
        base_url: HA base URL (e.g., http://192.168.1.x:8123)
        headers: Auth headers
        timeout: Request timeout
        endpoint: 'states' or 'history'
        entity_filter: Comma-separated entity ID prefixes

    Returns:
        Polars DataFrame
    """
    import httpx
    import polars as pl

    filter_prefixes = (
        [p.strip() for p in entity_filter.split(",") if p.strip()]
        if entity_filter
        else []
    )

    if endpoint == "states":
        url = f"{base_url}/api/states"
        logger.info(f"Fetching Home Assistant states from {url}")

        response = _ha_request(url, headers, timeout)

        states = response.json()
        if not isinstance(states, list):
            raise JobExecutionError("Unexpected response format from Home Assistant states API")

        # Apply entity filter
        if filter_prefixes:
            states = [
                s for s in states
                if any(s.get("entity_id", "").startswith(p) for p in filter_prefixes)
            ]

        if not states:
            raise JobExecutionError("No entities found matching the configured filter")

        # Flatten state objects into tabular rows
        rows = []
        for s in states:
            attrs = s.get("attributes", {})
            row = {
                "entity_id": s.get("entity_id"),
                "state": s.get("state"),
                "last_changed": s.get("last_changed"),
                "last_updated": s.get("last_updated"),
                "friendly_name": attrs.get("friendly_name"),
                "unit_of_measurement": attrs.get("unit_of_measurement"),
                "device_class": attrs.get("device_class"),
            }
            rows.append(row)

        return _with_ha_timestamps(pl.DataFrame(rows))

    elif endpoint == "history":
        # Explicit window (spec §3.1): without it HA silently applies its
        # server-side 24h default — the plan's headline duplication bug.
        if window_start:
            url = f"{base_url}/api/history/period/{window_start}"
        else:
            url = f"{base_url}/api/history/period"
        params = {"end_time": window_end} if window_end else None
        logger.info(
            f"Fetching Home Assistant history from {url}"
            + (f" (end_time={window_end})" if window_end else "")
        )

        response = _ha_request(url, headers, timeout, params=params)

        history = response.json()
        if not isinstance(history, list):
            raise JobExecutionError("Unexpected response format from Home Assistant history API")

        # History returns list of lists: [[entity1_states...], [entity2_states...]]
        rows = []
        for entity_history in history:
            if not isinstance(entity_history, list):
                continue
            for state_change in entity_history:
                entity_id = state_change.get("entity_id", "")
                if filter_prefixes and not any(entity_id.startswith(p) for p in filter_prefixes):
                    continue
                rows.append({
                    "entity_id": entity_id,
                    "state": state_change.get("state"),
                    "last_changed": state_change.get("last_changed"),
                    "last_updated": state_change.get("last_updated"),
                })

        if not rows:
            raise JobExecutionError("No history records found matching the configured filter")

        return _with_ha_timestamps(pl.DataFrame(rows))

    else:
        raise JobExecutionError(f"Unsupported Home Assistant endpoint: {endpoint}")


def _normalize_dataframe_columns(df):
    """Normalize column names to lowercase snake_case.

    Args:
        df: Polars DataFrame

    Returns:
        DataFrame with normalized column names
    """
    from core.ingestion import normalize_column_name

    # Build rename mapping
    rename_map = {}
    for col in df.columns:
        normalized = normalize_column_name(col)
        if normalized != col:
            rename_map[col] = normalized

    if rename_map:
        logger.debug(f"Normalizing columns: {rename_map}")
        return df.rename(rename_map)

    return df


def _execute_sql_script(
    code: str, config: dict[str, Any], owner_id: Optional[Any] = None,
) -> JobExecutionResult:
    """Execute a SQL script.

    Args:
        code: SQL code to execute
        config: Job config with optional parameters
        owner_id: The job owner; every statement reads the lake with the
            owner's Shield policies (M5). No owner fails closed while
            data_policies is on.

    Returns:
        JobExecutionResult with execution output
    """
    from core.catalog import Catalog
    from core.data_policies import principal
    from core.query import query_sql

    catalog = Catalog()
    resolver = principal.resolver_for_owner(owner_id, lake_gate=True)

    # Execute each statement
    statements = [s.strip() for s in code.split(";") if s.strip()]
    results = []
    total_rows = 0

    for stmt in statements:
        try:
            result = query_sql(catalog, stmt, policy_resolver=resolver)
            total_rows += result.num_rows
            results.append({"sql": stmt[:100], "rows": result.num_rows})
        except Exception as e:
            results.append({"sql": stmt[:100], "error": str(e)})

    output = {
        "statements_executed": len(statements),
        "total_rows_affected": total_rows,
        "results": results,
    }

    return JobExecutionResult(success=True, output=output)


def _execute_python_script(code: str, config: dict[str, Any]) -> JobExecutionResult:
    """Execute a Python script in a sandboxed environment.

    Args:
        code: Python code to execute
        config: Job config with optional parameters

    Returns:
        JobExecutionResult with execution output

    Note:
        The sandbox provides limited access to:
        - polars (pl)
        - math
        - datetime
        - json
        - Parameters passed in config
    """
    import datetime
    import json
    import math

    import polars as pl

    from core.catalog import Catalog

    parameters = config.get("parameters", {})

    # Create sandboxed globals
    sandbox_globals = {
        "pl": pl,
        "polars": pl,
        "math": math,
        "datetime": datetime,
        "json": json,
        "parameters": parameters,
        "print": print,  # Allow print for debugging
    }

    # Capture output
    output_capture: dict[str, Any] = {}

    # Add a function to set output
    def set_output(key: str, value: Any):
        output_capture[key] = value

    sandbox_globals["set_output"] = set_output

    # Add catalog access (read-only)
    catalog = Catalog()

    def load_table(table_id: str) -> pl.DataFrame:
        table = catalog.get_table(table_id)
        arrow_table = table.scan().to_arrow()
        return pl.from_arrow(arrow_table)

    sandbox_globals["load_table"] = load_table

    logger.info("Executing Python script in sandbox")

    try:
        exec(code, sandbox_globals)
    except Exception as e:
        raise JobExecutionError(f"Script execution failed: {e}")

    output = {
        "script_output": output_capture,
        "execution_completed": True,
    }

    return JobExecutionResult(success=True, output=output)
