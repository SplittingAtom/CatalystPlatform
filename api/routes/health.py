"""Health and info endpoints."""

import asyncio
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Optional

import boto3
from botocore.config import Config as BotoConfig
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from api.middleware.permissions import require_access, require_auth
from config import get_settings
from models.auth import AccessLevel

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Health"])

WORKLOAD_LOG_FILE = "/tmp/workload.log"


# ---------------------------------------------------------------------------
# Storage breakdown: per-bucket listing budgets + scheduled refresh state
# ---------------------------------------------------------------------------

# Per-bucket listing budget. S3 ListObjectsV2 on MinIO paginates 1000
# keys/page; a few hundred pages against a multi-million-object bucket
# easily blows through the 30s request budget. Cap each bucket's walk
# here — partial counts are better than a 504 gateway timeout.
_BUCKET_LIST_BUDGET_SECONDS = 4.0
_BUCKET_CONNECT_TIMEOUT_SECONDS = 2.0
_BUCKET_READ_TIMEOUT_SECONDS = 4.0

# Cap the aggregate breakdown well under the 30s gateway timeout so
# even if every bucket's first-page listing is slow we still respond.
_BREAKDOWN_TOTAL_BUDGET_SECONDS = 18.0

# Scheduled-refresh interval. The API runs a background task that walks
# buckets every this-many seconds. GETs on /storage/breakdown are served
# from memory. Override via STORAGE_BREAKDOWN_INTERVAL_SECONDS.
_BREAKDOWN_REFRESH_INTERVAL_SECONDS = float(
    os.environ.get("STORAGE_BREAKDOWN_INTERVAL_SECONDS", "3600")
)

# Module-level state for the cached breakdown. Single mutex — we never
# compute in parallel (no point — they'd hit the same MinIO).
_breakdown_state: dict[str, Any] = {
    # Last fully-computed response body (what /storage/breakdown returns).
    "result": None,                   # dict | None
    "last_updated_at": None,          # float | None (monotonic)
    "last_updated_wallclock": None,   # str | None (ISO8601)
    # Per-bucket last-known-good entry, keyed by DB bucket_id. On the next
    # compute, any bucket that errors out will have its entry in the new
    # response replaced with this last-good value so the UI doesn't flash
    # to "0 B / error" for a transient MinIO hiccup.
    "last_good_by_bucket_id": {},     # dict[str, dict]
    "computing": False,
}
_breakdown_lock = threading.Lock()
_breakdown_bg_task: Optional[asyncio.Task] = None


class WorkloadLogEntry(BaseModel):
    """A workload log entry from the UI."""
    module: str  # catalog, ingestion, query
    action: str  # e.g., "table_selected", "file_uploaded", "query_executed"
    details: Optional[dict] = None


@router.get("/health")
def health_check():
    """Health check endpoint with connection pool, Valkey, and circuit breaker status."""
    from core.db_pool import get_pool_manager
    from core.valkey_client import get_valkey_client
    from core.circuit_breaker import get_all_circuit_statuses
    from config.settings import get_valkey_config

    try:
        # Database pool health
        pool_manager = get_pool_manager()
        pool_health = pool_manager.health_check()
        pool_stats = pool_manager.get_stats()

        app_db_healthy = pool_health.get("app_db", {}).get("healthy", False)
        catalog_db_healthy = pool_health.get("catalog_db", {}).get("healthy", False)

        # Valkey health
        valkey_config = get_valkey_config()
        valkey_health = {"enabled": valkey_config.enabled, "healthy": False}

        if valkey_config.enabled:
            valkey_client = get_valkey_client()
            valkey_status = valkey_client.health_check()
            valkey_health = {
                "enabled": True,
                "healthy": valkey_status.get("healthy", False),
                "host": valkey_status.get("host"),
                "port": valkey_status.get("port"),
                "version": valkey_status.get("version"),
                "memory_used": valkey_status.get("memory_used"),
                "error": valkey_status.get("error"),
                "features": {
                    "rate_limit": valkey_config.rate_limit_enabled,
                    "circuit_breaker": valkey_config.circuit_breaker_enabled,
                    "session": valkey_config.session_enabled,
                    "cache": valkey_config.cache_enabled,
                },
            }

        # Circuit breaker status
        circuit_statuses = get_all_circuit_statuses()

        # Determine overall health
        # Healthy if app_db works (Valkey is optional, gracefully degrades)
        overall_status = "healthy" if app_db_healthy else "degraded"

        # Check if any circuit is open (indicates problems)
        for circuit in circuit_statuses.values():
            if circuit.get("state") == "open":
                overall_status = "degraded"
                break

        return {
            "status": overall_status,
            "checks": {
                "app_db": {
                    "healthy": app_db_healthy,
                    "error": pool_health.get("app_db", {}).get("error"),
                },
                "catalog_db": {
                    "healthy": catalog_db_healthy,
                    "error": pool_health.get("catalog_db", {}).get("error"),
                },
                "valkey": valkey_health,
            },
            "pool": {
                "config": pool_stats.get("config", {}),
                "app_db": pool_stats.get("pools", {}).get("app_db", {}),
                "catalog_db": pool_stats.get("pools", {}).get("catalog_db", {}),
            },
            "circuits": circuit_statuses,
        }
    except Exception as e:
        return {
            "status": "unhealthy",
            "error": str(e),
            "checks": {},
            "pool": {},
            "circuits": {},
        }


@router.get("/health/simple")
def health_check_simple():
    """Simple health check endpoint for load balancers."""
    return {"status": "healthy"}


# ---------------------------------------------------------------------------
# Build / deployment info (backs the header API-Status dialog)
# ---------------------------------------------------------------------------

# Process start = last deployment/restart of this pod.
_PROCESS_STARTED_AT = datetime.now(timezone.utc)

# Stamped by the Dockerfile at image build time (RUN date -u ... > .build-time).
_BUILD_TIME_FILE = "/app/.build-time"

# Dependencies whose versions describe the data plane this build ships.
_BUILD_INFO_PACKAGES = (
    "fastapi",
    "uvicorn",
    "pyiceberg",
    "duckdb",
    "polars",
    "pyarrow",
    "mcp",
)


def _read_build_time() -> Optional[str]:
    """Read the image build timestamp stamped into the container, if any."""
    try:
        with open(_BUILD_TIME_FILE) as f:
            value = f.read().strip()
        return value or None
    except OSError:
        return None


@router.get("/health/build")
def get_build_info():
    """Build and deployment info for this API server.

    Answers "what build is running and when was it deployed": version,
    git commit, image build time, process start (pod start = last rollout),
    pod name, and the runtime's key dependency versions.
    """
    import platform
    import socket
    from importlib.metadata import PackageNotFoundError, version as pkg_version

    dependencies: dict[str, str] = {}
    for pkg in _BUILD_INFO_PACKAGES:
        try:
            dependencies[pkg] = pkg_version(pkg)
        except PackageNotFoundError:
            continue

    now = datetime.now(timezone.utc)
    return {
        "service": "api",
        "version": "0.1.0",
        "git_sha": os.getenv("GIT_SHA", "unknown"),
        "image_built_at": _read_build_time(),
        "started_at": _PROCESS_STARTED_AT.isoformat(),
        "uptime_seconds": round((now - _PROCESS_STARTED_AT).total_seconds(), 1),
        "hostname": socket.gethostname(),
        "in_cluster": _in_cluster(),
        "python_version": platform.python_version(),
        "dependencies": dependencies,
        "catalog_backend": os.getenv("CATALOG_DB_BACKEND", "postgresql"),
    }


@router.get("/info")
def get_info():
    """Get platform configuration info."""
    settings = get_settings()
    return {
        "s3_endpoint": settings.s3.endpoint,
        "warehouse": settings.s3.warehouse_path,
        "bucket": settings.s3.bucket,
        "catalog_name": settings.catalog.name,
    }


# Map a logical log source to the Kubernetes deployment label it corresponds
# to. Used when the API runs in-cluster and proxies pod logs via the k8s API.
_K8S_LOG_SOURCES: dict[str, str] = {
    "api": "api",
    "ui": "ui",
    "rust": "flight-rust",
    "flight-rust": "flight-rust",
    "workload": "scheduler-worker",
    "scheduler": "scheduler-worker",
}


def _in_cluster() -> bool:
    """True when the process is running inside a Kubernetes pod."""
    return os.path.isfile("/var/run/secrets/kubernetes.io/serviceaccount/token")


def _current_namespace() -> str:
    """Namespace the pod is running in, with a ``catalyst`` fallback."""
    try:
        with open("/var/run/secrets/kubernetes.io/serviceaccount/namespace") as f:
            return f.read().strip() or "catalyst"
    except Exception:
        return "catalyst"


async def _fetch_k8s_logs(source: str, lines: int) -> dict:
    """Fetch the last N lines of logs from the pod(s) that match ``source``.

    Uses the in-cluster Kubernetes API via ``kubernetes-asyncio``. The API
    pod's ServiceAccount already has ``pods/log`` get/list permissions
    (see k8s/system/compute-controller-rbac.yaml), so no extra grant is
    needed.
    """
    from kubernetes_asyncio import client, config as k8s_config

    label_value = _K8S_LOG_SOURCES.get(source, source)
    namespace = _current_namespace()
    tail = max(1, min(int(lines), 5000))

    k8s_config.load_incluster_config()
    async with client.ApiClient() as api_client:
        v1 = client.CoreV1Api(api_client)
        pods = await v1.list_namespaced_pod(
            namespace=namespace,
            label_selector=f"app.kubernetes.io/name={label_value}",
        )
        running_pods = [
            p for p in (pods.items or []) if p.status and p.status.phase == "Running"
        ] or list(pods.items or [])

        if not running_pods:
            return {
                "lines": [
                    f"No pods found for '{label_value}' in namespace '{namespace}'."
                ],
                "count": 1,
                "source": source,
            }

        pod = running_pods[0]
        log = await v1.read_namespaced_pod_log(
            name=pod.metadata.name,
            namespace=namespace,
            tail_lines=tail,
        )

    log_lines = log.splitlines() if log else []
    return {
        "lines": log_lines,
        "count": len(log_lines),
        "source": source,
        "pod": pod.metadata.name,
    }


@router.get("/logs", dependencies=[Depends(require_access("logs", AccessLevel.READER))])
async def get_logs(
    lines: int = 100,
    source: str = "api",
):
    """Get recent application logs (requires the ``logs`` module, reader).

    ``source`` must be one of the known log sources; arbitrary pod labels
    and file names are rejected (CAT-280).

    In a Kubernetes deployment this reads from the live pod logs via the
    Kubernetes API. Outside the cluster (dev / docker-compose) it falls
    back to tailing ``/tmp/{source}.log``.
    """
    if source not in _K8S_LOG_SOURCES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown log source. Allowed: {', '.join(sorted(_K8S_LOG_SOURCES))}",
        )

    if _in_cluster():
        try:
            return await _fetch_k8s_logs(source, lines)
        except Exception as e:
            logger.warning(
                f"Kubernetes log fetch failed for source={source}: {e}; "
                "falling back to file tail."
            )

    import subprocess

    if source == "api":
        log_file = "/tmp/api.log"
    elif source == "ui":
        log_file = "/tmp/ui.log"
    elif source == "workload":
        log_file = WORKLOAD_LOG_FILE
    else:
        log_file = f"/tmp/{source}.log"

    try:
        result = subprocess.run(
            ["tail", "-n", str(min(lines, 1000)), log_file],
            capture_output=True,
            text=True,
            timeout=5,
        )
        log_lines = result.stdout.strip().split("\n") if result.stdout.strip() else []
        return {"lines": log_lines, "count": len(log_lines), "source": source}
    except Exception as e:
        return {"lines": [f"Error reading logs: {str(e)}"], "count": 1, "source": source}


# Every signed-in page reports what its user does.
@router.post("/logs/workload", dependencies=[Depends(require_auth)])
def log_workload(entry: WorkloadLogEntry):
    """Log a workload action from the UI."""
    timestamp = datetime.now().isoformat()
    log_entry = {
        "timestamp": timestamp,
        "module": entry.module,
        "action": entry.action,
        "details": entry.details,
    }

    log_line = f"[{timestamp}] [{entry.module.upper()}] {entry.action}"
    if entry.details:
        log_line += f" | {json.dumps(entry.details)}"

    try:
        with open(WORKLOAD_LOG_FILE, "a") as f:
            f.write(log_line + "\n")
        return {"success": True, "logged": log_entry}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _format_bytes(size_bytes: int) -> dict:
    """Format bytes into human-readable format with appropriate unit."""
    if size_bytes < 1024:
        return {"value": size_bytes, "unit": "B", "formatted": f"{size_bytes} B"}
    elif size_bytes < 1024 ** 2:
        value = size_bytes / 1024
        return {"value": round(value, 2), "unit": "KB", "formatted": f"{value:.2f} KB"}
    elif size_bytes < 1024 ** 3:
        value = size_bytes / (1024 ** 2)
        return {"value": round(value, 2), "unit": "MB", "formatted": f"{value:.2f} MB"}
    elif size_bytes < 1024 ** 4:
        value = size_bytes / (1024 ** 3)
        return {"value": round(value, 2), "unit": "GB", "formatted": f"{value:.2f} GB"}
    else:
        value = size_bytes / (1024 ** 4)
        return {"value": round(value, 2), "unit": "TB", "formatted": f"{value:.2f} TB"}


def _get_bucket_size(
    bucket_name: str,
    endpoint: str,
    access_key: str,
    secret_key: str,
    region: str,
    *,
    max_duration_seconds: float = _BUCKET_LIST_BUDGET_SECONDS,
) -> dict:
    """Return size + object count for a bucket.

    Walks pages of ``list_objects_v2`` but stops after ``max_duration_seconds``
    wall-clock time to avoid blowing the request budget on large buckets.
    When the walk is truncated the partial counts are returned with
    ``truncated=True`` so the UI can render "123+ objects, 1.2 GB+".
    """
    if max_duration_seconds <= 0:
        return {
            "bucket": bucket_name,
            "error": "Skipped (breakdown time budget exceeded)",
            "total_bytes": 0,
            "object_count": 0,
            "size": {"value": 0, "unit": "B", "formatted": "0 B"},
            "truncated": True,
            "reachable": None,
        }

    # Keep per-call socket timeouts bounded by our remaining budget so a
    # single slow bucket can't monopolize the request.
    read_timeout = min(_BUCKET_READ_TIMEOUT_SECONDS, max_duration_seconds)

    s3_client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name=region,
        config=BotoConfig(
            signature_version="s3v4",
            connect_timeout=_BUCKET_CONNECT_TIMEOUT_SECONDS,
            read_timeout=read_timeout,
            retries={"max_attempts": 1, "mode": "standard"},
        ),
    )

    try:
        total_size = 0
        object_count = 0
        paginator = s3_client.get_paginator("list_objects_v2")
        truncated = False

        deadline = time.monotonic() + max_duration_seconds
        for page in paginator.paginate(Bucket=bucket_name):
            if "Contents" in page:
                for obj in page["Contents"]:
                    total_size += obj.get("Size", 0)
                    object_count += 1
            if time.monotonic() > deadline:
                truncated = True
                break

        return {
            "bucket": bucket_name,
            "total_bytes": total_size,
            "object_count": object_count,
            "size": _format_bytes(total_size),
            "truncated": truncated,
            "reachable": True,
            "error": None,
        }
    except Exception as list_error:
        # List is slow/failed. Fall back to head_bucket so we can at least
        # confirm the bucket exists and is credentialed correctly.
        reachable: Optional[bool] = None
        try:
            s3_client.head_bucket(Bucket=bucket_name)
            reachable = True
        except Exception:
            reachable = False
        return {
            "bucket": bucket_name,
            "error": str(list_error),
            "total_bytes": 0,
            "object_count": 0,
            "size": {"value": 0, "unit": "B", "formatted": "0 B"},
            "truncated": False,
            "reachable": reachable,
        }


@router.get("/storage", dependencies=[Depends(require_auth)])
def get_storage_size():
    """Get S3 bucket storage size and object count."""
    settings = get_settings()

    result = _get_bucket_size(
        bucket_name=settings.s3.bucket,
        endpoint=settings.s3.endpoint,
        access_key=settings.s3.access_key,
        secret_key=settings.s3.secret_key,
        region=settings.s3.region,
    )
    return result


def _compute_storage_breakdown() -> dict:
    """Walk every configured bucket and return the breakdown payload.

    On per-bucket errors, falls back to the last-known-good value for that
    bucket (held in :data:`_breakdown_state`). On top-level errors returns
    the last full cached result if available, otherwise a minimal error
    payload.

    This function is synchronous and uses in-process state; the HTTP route
    and the background task both call into it under :data:`_breakdown_lock`.
    """
    from config.settings import get_app_db_uri

    try:
        from core.storage_repository import StorageRepository

        connection_string = get_app_db_uri()
        if not connection_string:
            raise Exception("Application database not configured")

        repo = StorageRepository(connection_string)
        buckets = repo.list_buckets(include_disabled=False)

        last_good = _breakdown_state["last_good_by_bucket_id"]
        bucket_breakdowns: list[dict] = []
        total_bytes = 0
        total_objects = 0
        new_last_good: dict[str, dict] = {}
        overall_deadline = time.monotonic() + _BREAKDOWN_TOTAL_BUDGET_SECONDS

        for bucket in buckets:
            bucket_id = str(bucket.id)

            # Missing credentials → persist the error state but preserve any
            # prior successful count for the UI (avoids flashing to 0).
            bucket_with_creds = repo.get_bucket_with_credentials(bucket.id)
            if (
                not bucket_with_creds
                or not bucket_with_creds.access_key_id
                or not bucket_with_creds.secret_access_key
            ):
                stale = last_good.get(bucket_id)
                entry = {
                    "bucket_id": bucket_id,
                    "name": bucket.name,
                    "bucket": bucket.bucket_name,
                    "tiers": bucket.tiers,
                    "is_default": bucket.is_default,
                    "status": bucket.status,
                    "error": "Bucket credentials not configured",
                    "total_bytes": (stale or {}).get("total_bytes", 0),
                    "object_count": (stale or {}).get("object_count", 0),
                    "size": (stale or {}).get(
                        "size", {"value": 0, "unit": "B", "formatted": "0 B"}
                    ),
                    "truncated": False,
                    "reachable": False,
                    "stale": stale is not None,
                    "last_good_at": (stale or {}).get("last_good_at"),
                }
                bucket_breakdowns.append(entry)
                # Don't update last-good — creds are missing
                continue

            remaining = overall_deadline - time.monotonic()
            bucket_info = _get_bucket_size(
                bucket_name=bucket.bucket_name,
                endpoint=bucket.endpoint,
                access_key=bucket_with_creds.access_key_id,
                secret_key=bucket_with_creds.secret_access_key,
                region=bucket.region,
                max_duration_seconds=max(
                    0.0, min(remaining, _BUCKET_LIST_BUDGET_SECONDS)
                ),
            )

            bucket_info["bucket_id"] = bucket_id
            bucket_info["name"] = bucket.name
            bucket_info["tiers"] = bucket.tiers
            bucket_info["is_default"] = bucket.is_default
            bucket_info["status"] = bucket.status

            if bucket_info.get("error"):
                # Compute failed. If we have a last-good value for this
                # bucket, overlay its numbers and mark as stale so the UI
                # shows the previous number + an info indicator instead of
                # flashing to 0 / error.
                stale = last_good.get(bucket_id)
                if stale is not None:
                    bucket_info["total_bytes"] = stale["total_bytes"]
                    bucket_info["object_count"] = stale["object_count"]
                    bucket_info["size"] = stale["size"]
                    bucket_info["truncated"] = stale.get("truncated", False)
                    bucket_info["stale"] = True
                    bucket_info["last_good_at"] = stale.get("last_good_at")
                else:
                    bucket_info["stale"] = False
                # Keep the previous last-good entry intact.
                if stale is not None:
                    new_last_good[bucket_id] = stale
            else:
                # Successful compute — update the last-good pointer.
                now_iso = datetime.now(timezone.utc).isoformat()
                bucket_info["stale"] = False
                bucket_info["last_good_at"] = now_iso
                new_last_good[bucket_id] = {
                    "total_bytes": bucket_info["total_bytes"],
                    "object_count": bucket_info["object_count"],
                    "size": bucket_info["size"],
                    "truncated": bucket_info.get("truncated", False),
                    "last_good_at": now_iso,
                }

            bucket_breakdowns.append(bucket_info)
            total_bytes += bucket_info["total_bytes"]
            total_objects += bucket_info["object_count"]

        any_truncated = any(b.get("truncated") for b in bucket_breakdowns)
        any_stale = any(b.get("stale") for b in bucket_breakdowns)
        now_iso = datetime.now(timezone.utc).isoformat()
        result = {
            "multi_bucket_enabled": True,
            "total_bytes": total_bytes,
            "total_objects": total_objects,
            "total_size": _format_bytes(total_bytes),
            "buckets": bucket_breakdowns,
            "truncated": any_truncated,
            "stale": any_stale,
            "last_updated_at": now_iso,
            "refresh_interval_seconds": _BREAKDOWN_REFRESH_INTERVAL_SECONDS,
        }

        _breakdown_state["result"] = result
        _breakdown_state["last_updated_at"] = time.monotonic()
        _breakdown_state["last_updated_wallclock"] = now_iso
        _breakdown_state["last_good_by_bucket_id"] = new_last_good
        return result
    except Exception as e:
        logger.exception("storage breakdown compute failed")
        # Top-level error: prefer returning a stale cached result if we
        # have one, rather than empty data.
        cached = _breakdown_state.get("result")
        if cached:
            return {
                **cached,
                "stale": True,
                "compute_error": str(e),
            }
        return {
            "multi_bucket_enabled": True,
            "error": str(e),
            "total_bytes": 0,
            "total_objects": 0,
            "total_size": {"value": 0, "unit": "B", "formatted": "0 B"},
            "buckets": [],
            "truncated": False,
            "stale": False,
        }


@router.get("/storage/breakdown", dependencies=[Depends(require_auth)])
def get_storage_breakdown(refresh: bool = False):
    """Return storage usage per configured bucket.

    Served from the in-process cache populated by a background task that
    runs every :data:`_BREAKDOWN_REFRESH_INTERVAL_SECONDS` (default 3600).
    Individual bucket errors leave the previous last-known-good value in
    place; the response flags the bucket as ``stale: true`` so the UI
    indicates the value is from a prior successful compute.

    Pass ``?refresh=true`` to force a synchronous recompute. Useful for
    the Refresh button on the Storage Breakdown dialog.
    """
    if refresh:
        with _breakdown_lock:
            _breakdown_state["computing"] = True
            try:
                return _compute_storage_breakdown()
            finally:
                _breakdown_state["computing"] = False

    cached = _breakdown_state.get("result")
    if cached is not None:
        return cached

    # First call of the process: compute synchronously so we have data
    # for the UI to display. Subsequent calls will hit the cache.
    with _breakdown_lock:
        if _breakdown_state.get("result") is not None:
            return _breakdown_state["result"]
        _breakdown_state["computing"] = True
        try:
            return _compute_storage_breakdown()
        finally:
            _breakdown_state["computing"] = False


# ---------------------------------------------------------------------------
# Background refresh task
# ---------------------------------------------------------------------------


async def _breakdown_refresh_loop() -> None:
    """Recompute the storage breakdown every _BREAKDOWN_REFRESH_INTERVAL_SECONDS.

    Run as an asyncio background task started from ``startup_event``. The
    walk itself is synchronous (boto3) so we dispatch it into a thread to
    avoid blocking the event loop.
    """
    loop = asyncio.get_running_loop()
    # Kick off one compute immediately so the first UI load has data.
    while True:
        try:
            def _tick() -> None:
                with _breakdown_lock:
                    if _breakdown_state.get("computing"):
                        return
                    _breakdown_state["computing"] = True
                    try:
                        _compute_storage_breakdown()
                    finally:
                        _breakdown_state["computing"] = False

            await loop.run_in_executor(None, _tick)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # never let a tick kill the loop
            logger.warning("storage breakdown background tick failed: %s", e)
        await asyncio.sleep(_BREAKDOWN_REFRESH_INTERVAL_SECONDS)


def start_breakdown_refresh_task() -> None:
    """Start the background refresh task. Idempotent."""
    global _breakdown_bg_task
    if _breakdown_bg_task is not None and not _breakdown_bg_task.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.warning("storage breakdown task: no running loop at startup")
        return
    _breakdown_bg_task = loop.create_task(_breakdown_refresh_loop())
    logger.info(
        "storage breakdown background refresh started (interval=%ds)",
        int(_BREAKDOWN_REFRESH_INTERVAL_SECONDS),
    )


async def stop_breakdown_refresh_task() -> None:
    """Cancel the background refresh task on shutdown."""
    global _breakdown_bg_task
    if _breakdown_bg_task is None:
        return
    _breakdown_bg_task.cancel()
    try:
        await _breakdown_bg_task
    except (asyncio.CancelledError, Exception):
        pass
    _breakdown_bg_task = None
