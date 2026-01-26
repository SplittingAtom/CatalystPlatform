"""Health and info endpoints."""

import json
from datetime import datetime
from typing import Optional

import boto3
from botocore.config import Config as BotoConfig
from fastapi import APIRouter
from pydantic import BaseModel

from config import get_settings

router = APIRouter(tags=["Health"])

WORKLOAD_LOG_FILE = "/tmp/workload.log"


class WorkloadLogEntry(BaseModel):
    """A workload log entry from the UI."""
    module: str  # catalog, ingestion, wrangling, query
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


@router.get("/logs")
def get_logs(
    lines: int = 100,
    source: str = "api",
):
    """Get recent application logs."""
    import subprocess

    if source == "api":
        log_file = "/tmp/api.log"
    elif source == "ui":
        log_file = "/tmp/ui.log"
    elif source == "workload":
        log_file = WORKLOAD_LOG_FILE
    else:
        log_file = "/tmp/api.log"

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


@router.post("/logs/workload")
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


def _get_bucket_size(bucket_name: str, endpoint: str, access_key: str, secret_key: str, region: str) -> dict:
    """Helper function to get size and object count for a specific bucket."""
    try:
        s3_client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
            config=BotoConfig(signature_version="s3v4"),
        )

        total_size = 0
        object_count = 0
        paginator = s3_client.get_paginator("list_objects_v2")

        for page in paginator.paginate(Bucket=bucket_name):
            if "Contents" in page:
                for obj in page["Contents"]:
                    total_size += obj.get("Size", 0)
                    object_count += 1

        size_info = _format_bytes(total_size)

        return {
            "bucket": bucket_name,
            "total_bytes": total_size,
            "object_count": object_count,
            "size": size_info,
            "error": None,
        }
    except Exception as e:
        return {
            "bucket": bucket_name,
            "error": str(e),
            "total_bytes": 0,
            "object_count": 0,
            "size": {"value": 0, "unit": "B", "formatted": "0 B"},
        }


@router.get("/storage")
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


@router.get("/storage/breakdown")
def get_storage_breakdown():
    """Get storage breakdown by bucket.

    Returns storage size for each configured bucket.
    """
    settings = get_settings()

    # Import here to avoid circular dependency
    from config.settings import get_app_db_uri

    try:
        from core.storage_repository import StorageRepository
        import os

        connection_string = get_app_db_uri()
        if not connection_string:
            raise Exception("Application database not configured")

        repo = StorageRepository(connection_string)
        buckets = repo.list_buckets(include_disabled=False)

        bucket_breakdowns = []
        total_bytes = 0
        total_objects = 0

        for bucket in buckets:
            # Get bucket with credentials
            bucket_with_creds = repo.get_bucket_with_credentials(bucket.id)

            # Require bucket-specific credentials - no env fallback
            if not bucket_with_creds or not bucket_with_creds.access_key_id or not bucket_with_creds.secret_access_key:
                bucket_breakdowns.append({
                    "bucket_id": str(bucket.id),
                    "name": bucket.name,
                    "tiers": bucket.tiers,
                    "is_default": bucket.is_default,
                    "status": bucket.status,
                    "error": "Bucket credentials not configured",
                    "total_bytes": 0,
                    "object_count": 0,
                })
                continue

            access_key = bucket_with_creds.access_key_id
            secret_key = bucket_with_creds.secret_access_key

            bucket_info = _get_bucket_size(
                bucket_name=bucket.bucket_name,
                endpoint=bucket.endpoint,
                access_key=access_key,
                secret_key=secret_key,
                region=bucket.region,
            )

            # Add bucket metadata
            bucket_info["bucket_id"] = str(bucket.id)
            bucket_info["name"] = bucket.name
            bucket_info["tiers"] = bucket.tiers
            bucket_info["is_default"] = bucket.is_default
            bucket_info["status"] = bucket.status

            bucket_breakdowns.append(bucket_info)

            if not bucket_info.get("error"):
                total_bytes += bucket_info["total_bytes"]
                total_objects += bucket_info["object_count"]

        return {
            "multi_bucket_enabled": True,  # Always enabled (kept for backward compatibility)
            "total_bytes": total_bytes,
            "total_objects": total_objects,
            "total_size": _format_bytes(total_bytes),
            "buckets": bucket_breakdowns,
        }
    except Exception as e:
        return {
            "multi_bucket_enabled": True,  # Always enabled (kept for backward compatibility)
            "error": str(e),
            "total_bytes": 0,
            "total_objects": 0,
            "total_size": {"value": 0, "unit": "B", "formatted": "0 B"},
            "buckets": [],
        }
