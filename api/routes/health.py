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


@router.get("/storage")
def get_storage_size():
    """Get S3 bucket storage size and object count."""
    settings = get_settings()

    try:
        s3_client = boto3.client(
            "s3",
            endpoint_url=settings.s3.endpoint,
            aws_access_key_id=settings.s3.access_key,
            aws_secret_access_key=settings.s3.secret_key,
            region_name=settings.s3.region,
            config=BotoConfig(signature_version="s3v4"),
        )

        # List all objects in the bucket to calculate total size
        total_size = 0
        object_count = 0
        paginator = s3_client.get_paginator("list_objects_v2")

        for page in paginator.paginate(Bucket=settings.s3.bucket):
            if "Contents" in page:
                for obj in page["Contents"]:
                    total_size += obj.get("Size", 0)
                    object_count += 1

        size_info = _format_bytes(total_size)

        return {
            "bucket": settings.s3.bucket,
            "total_bytes": total_size,
            "object_count": object_count,
            "size": size_info,
        }
    except Exception as e:
        return {
            "bucket": settings.s3.bucket,
            "error": str(e),
            "total_bytes": 0,
            "object_count": 0,
            "size": {"value": 0, "unit": "B", "formatted": "0 B"},
        }
