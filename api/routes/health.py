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
    """Health check endpoint."""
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

    Returns storage size for each configured bucket in multi-bucket mode,
    or just the single bucket in single-bucket mode.
    """
    settings = get_settings()

    # Import here to avoid circular dependency
    from config.settings import is_feature_enabled, get_app_db_uri

    try:
        multi_bucket_enabled = is_feature_enabled("multi_bucket_storage")

        if multi_bucket_enabled:
            # Multi-bucket mode: get storage for each bucket
            try:
                from core.storage_repository import StorageRepository

                connection_string = get_app_db_uri()
                if not connection_string:
                    # Fall back to single bucket if app DB not configured
                    raise Exception("Application database not configured")

                repo = StorageRepository(connection_string)
                buckets = repo.list_buckets(include_disabled=False)

                bucket_breakdowns = []
                total_bytes = 0
                total_objects = 0

                for bucket in buckets:
                    # Get bucket with credentials
                    bucket_with_creds = repo.get_bucket_with_credentials(bucket.id)

                    # Use bucket-specific credentials or fall back to env
                    import os
                    access_key = bucket_with_creds.access_key_id if bucket_with_creds and bucket_with_creds.access_key_id else os.getenv("S3_ACCESS_KEY", "")
                    secret_key = bucket_with_creds.secret_access_key if bucket_with_creds and bucket_with_creds.secret_access_key else os.getenv("S3_SECRET_KEY", "")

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
                    "multi_bucket_enabled": True,
                    "total_bytes": total_bytes,
                    "total_objects": total_objects,
                    "total_size": _format_bytes(total_bytes),
                    "buckets": bucket_breakdowns,
                }
            except Exception as e:
                # Fall back to single bucket mode if something goes wrong
                single_bucket = _get_bucket_size(
                    bucket_name=settings.s3.bucket,
                    endpoint=settings.s3.endpoint,
                    access_key=settings.s3.access_key,
                    secret_key=settings.s3.secret_key,
                    region=settings.s3.region,
                )
                return {
                    "multi_bucket_enabled": False,
                    "total_bytes": single_bucket["total_bytes"],
                    "total_objects": single_bucket["object_count"],
                    "total_size": single_bucket["size"],
                    "buckets": [single_bucket],
                    "fallback_error": str(e),
                }
        else:
            # Single-bucket mode
            single_bucket = _get_bucket_size(
                bucket_name=settings.s3.bucket,
                endpoint=settings.s3.endpoint,
                access_key=settings.s3.access_key,
                secret_key=settings.s3.secret_key,
                region=settings.s3.region,
            )
            return {
                "multi_bucket_enabled": False,
                "total_bytes": single_bucket["total_bytes"],
                "total_objects": single_bucket["object_count"],
                "total_size": single_bucket["size"],
                "buckets": [single_bucket],
            }
    except Exception as e:
        return {
            "multi_bucket_enabled": False,
            "error": str(e),
            "total_bytes": 0,
            "total_objects": 0,
            "total_size": {"value": 0, "unit": "B", "formatted": "0 B"},
            "buckets": [],
        }
