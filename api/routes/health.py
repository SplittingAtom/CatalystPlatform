"""Health and info endpoints."""

import json
from datetime import datetime
from typing import Optional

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
