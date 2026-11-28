#!/usr/bin/env python3
"""Catalyst Remote Reactor Service.

A stateless HTTP service that receives workloads from the Catalyst API,
processes them using Polars/DuckDB, and reports results back.

Usage:
    # Start reactor with default settings
    python -m reactor.main

    # Start with custom settings
    CATALYST_API_URL=http://catalyst:8000 \
    REACTOR_ID=my-reactor \
    REACTOR_PORT=9100 \
    python -m reactor.main

Environment Variables:
    CATALYST_API_URL: Base URL of Catalyst API (default: http://localhost:8000)
    REACTOR_ID: Unique reactor identifier (default: auto-generated)
    REACTOR_NAME: Human-readable name (default: hostname)
    REACTOR_PORT: Port to listen on (default: 9100)
    MAX_CONCURRENT_JOBS: Maximum concurrent workloads (default: 4)
    MAX_MEMORY_MB: Maximum memory usage (default: 8192)
"""

import asyncio
import logging
import os
import signal
import socket
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
import polars as pl
from fastapi import BackgroundTasks, FastAPI
from pydantic import BaseModel

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


# ============================================================================
# Configuration
# ============================================================================

CATALYST_API_URL = os.getenv("CATALYST_API_URL", "http://localhost:8000")
REACTOR_ID = os.getenv("REACTOR_ID", f"reactor-{uuid.uuid4().hex[:8]}")
REACTOR_NAME = os.getenv("REACTOR_NAME", socket.gethostname())
REACTOR_PORT = int(os.getenv("REACTOR_PORT", "9100"))
MAX_CONCURRENT_JOBS = int(os.getenv("MAX_CONCURRENT_JOBS", "4"))
MAX_MEMORY_MB = int(os.getenv("MAX_MEMORY_MB", "8192"))
HEARTBEAT_INTERVAL = 30  # seconds
# Platform credential (super-admin API key) used to register; the per-reactor
# token returned by registration authenticates heartbeats and callbacks.
CATALYST_API_KEY = os.getenv("CATALYST_API_KEY", "")
REACTOR_TOKEN_HEADER = "X-Reactor-Token"


# ============================================================================
# Models
# ============================================================================


class Workload(BaseModel):
    """Incoming workload from Catalyst API."""

    workload_id: str
    execution_id: Optional[str] = None
    job_type: str
    priority: str = "normal"
    timeout_seconds: int = 3600
    input: dict[str, Any]
    operations: list[dict[str, Any]]
    output: dict[str, Any]
    callback_url: str
    api_token: str


class WorkloadAccepted(BaseModel):
    """Response when workload is accepted."""

    accepted: bool
    workload_id: str
    estimated_duration_seconds: Optional[int] = None


class WorkloadRejected(BaseModel):
    """Response when workload is rejected."""

    accepted: bool = False
    workload_id: str
    error: str


# ============================================================================
# Global State
# ============================================================================


class ReactorState:
    """Global reactor state."""

    def __init__(self):
        self.http_client: Optional[httpx.AsyncClient] = None
        self.executor = ThreadPoolExecutor(max_workers=MAX_CONCURRENT_JOBS)
        self.current_jobs = 0
        self.jobs_completed = 0
        self.jobs_failed = 0
        self.api_token: Optional[str] = None
        self.shutdown_event = asyncio.Event()
        self._heartbeat_task: Optional[asyncio.Task] = None

    async def startup(self):
        """Initialize on startup."""
        self.http_client = httpx.AsyncClient(
            timeout=300.0,
            headers={"X-API-Key": CATALYST_API_KEY} if CATALYST_API_KEY else {},
        )
        await self.register()
        self._heartbeat_task = asyncio.create_task(self.heartbeat_loop())

    async def shutdown(self):
        """Cleanup on shutdown."""
        self.shutdown_event.set()
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
        await self.deregister()
        if self.http_client:
            await self.http_client.aclose()
        self.executor.shutdown(wait=True)

    async def register(self):
        """Register with Catalyst API."""
        try:
            response = await self.http_client.post(
                f"{CATALYST_API_URL}/reactors/register",
                json={
                    "reactor_id": REACTOR_ID,
                    "name": REACTOR_NAME,
                    "endpoint": f"http://{get_local_ip()}:{REACTOR_PORT}",
                    "capabilities": {
                        "job_types": ["query", "pipeline", "ingestion", "script"],
                        "max_concurrent_jobs": MAX_CONCURRENT_JOBS,
                        "max_memory_mb": MAX_MEMORY_MB,
                        "has_gpu": False,
                        "tags": [],
                    },
                    "version": "1.0.0",
                },
                headers=self.reactor_headers(),
            )
            response.raise_for_status()
            data = response.json()
            self.api_token = data.get("api_token")
            logger.info(f"Registered reactor {REACTOR_ID} with Catalyst API")
        except Exception as e:
            logger.error(f"Failed to register with Catalyst API: {e}")

    def reactor_headers(self, token: Optional[str] = None) -> dict[str, str]:
        """Reactor-token header for registration, heartbeat and callbacks."""
        value = token or self.api_token
        return {REACTOR_TOKEN_HEADER: value} if value else {}

    async def deregister(self):
        """Deregister from Catalyst API."""
        try:
            await self.http_client.delete(
                f"{CATALYST_API_URL}/reactors/{REACTOR_ID}",
                headers=self.reactor_headers(),
            )
            logger.info(f"Deregistered reactor {REACTOR_ID}")
        except Exception as e:
            logger.warning(f"Failed to deregister: {e}")

    async def heartbeat_loop(self):
        """Send periodic heartbeats."""
        while not self.shutdown_event.is_set():
            try:
                await self.send_heartbeat()
            except Exception as e:
                logger.warning(f"Heartbeat failed: {e}")
            await asyncio.sleep(HEARTBEAT_INTERVAL)

    async def send_heartbeat(self):
        """Send a heartbeat to Catalyst API."""
        await self.http_client.post(
            f"{CATALYST_API_URL}/reactors/{REACTOR_ID}/heartbeat",
            json={
                "status": "busy" if self.current_jobs > 0 else "active",
                "current_jobs": self.current_jobs,
                "jobs_completed": self.jobs_completed,
                "jobs_failed": self.jobs_failed,
            },
            headers=self.reactor_headers(),
        )
        logger.debug(f"Heartbeat sent: jobs={self.current_jobs}")


state = ReactorState()


def get_local_ip() -> str:
    """Get local IP address."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


# ============================================================================
# Workload Processing
# ============================================================================


async def process_workload(workload: Workload):
    """Process a workload and report results."""
    started_at = datetime.now(timezone.utc)
    state.current_jobs += 1

    try:
        # Report progress: starting
        await report_progress(workload, 0, 0, "starting")

        # Fetch input data
        df = await fetch_input_data(workload)
        await report_progress(workload, 10, len(df), "data_loaded")

        # Apply operations
        df = await apply_operations(df, workload.operations, workload)

        # Handle output
        result = await handle_output(df, workload)

        # Report completion
        completed_at = datetime.now(timezone.utc)
        duration_ms = int((completed_at - started_at).total_seconds() * 1000)

        await report_completion(
            workload,
            status="success",
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            result=result,
        )

        state.jobs_completed += 1
        logger.info(f"Workload {workload.workload_id} completed in {duration_ms}ms")

    except Exception as e:
        completed_at = datetime.now(timezone.utc)
        duration_ms = int((completed_at - started_at).total_seconds() * 1000)

        await report_completion(
            workload,
            status="failed",
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            error={"code": "EXECUTION_ERROR", "message": str(e)},
        )

        state.jobs_failed += 1
        logger.error(f"Workload {workload.workload_id} failed: {e}")

    finally:
        state.current_jobs -= 1


async def fetch_input_data(workload: Workload) -> pl.DataFrame:
    """Fetch input data from Catalyst API or inline."""
    input_spec = workload.input

    if input_spec.get("type") == "data" and input_spec.get("data"):
        # Inline data
        return pl.DataFrame(input_spec["data"])

    elif input_spec.get("type") == "table" and input_spec.get("source"):
        # Fetch from table via API
        source = input_spec["source"]
        columns = input_spec.get("columns")
        filters = input_spec.get("filters")
        limit = input_spec.get("limit")

        # Build SQL query
        cols = ", ".join(columns) if columns else "*"
        sql = f"SELECT {cols} FROM {source}"

        # Add filters if provided
        if filters:
            conditions = []
            for col, cond in filters.items():
                if isinstance(cond, dict):
                    for op, val in cond.items():
                        if op == "eq":
                            conditions.append(f"{col} = {repr(val)}")
                        elif op == "ne":
                            conditions.append(f"{col} != {repr(val)}")
                        elif op == "gt":
                            conditions.append(f"{col} > {val}")
                        elif op == "gte":
                            conditions.append(f"{col} >= {val}")
                        elif op == "lt":
                            conditions.append(f"{col} < {val}")
                        elif op == "lte":
                            conditions.append(f"{col} <= {val}")
                else:
                    conditions.append(f"{col} = {repr(cond)}")
            if conditions:
                sql += " WHERE " + " AND ".join(conditions)

        if limit:
            sql += f" LIMIT {limit}"

        # Execute via Catalyst API
        headers = {"Authorization": f"Bearer {workload.api_token}"}
        response = await state.http_client.post(
            f"{CATALYST_API_URL}/query/sql",
            headers=headers,
            json={"sql": sql},
        )
        response.raise_for_status()
        data = response.json()

        return pl.DataFrame(data.get("data", {}))

    elif input_spec.get("type") == "query" and input_spec.get("source"):
        # Execute SQL query via API
        sql = input_spec["source"]

        headers = {"Authorization": f"Bearer {workload.api_token}"}
        response = await state.http_client.post(
            f"{CATALYST_API_URL}/query/sql",
            headers=headers,
            json={"sql": sql},
        )
        response.raise_for_status()
        data = response.json()

        return pl.DataFrame(data.get("data", {}))

    else:
        raise ValueError(f"Unknown input type: {input_spec.get('type')}")


async def apply_operations(
    df: pl.DataFrame,
    operations: list[dict[str, Any]],
    workload: Workload,
) -> pl.DataFrame:
    """Apply transformation operations to DataFrame."""
    total_ops = len(operations)

    for i, op in enumerate(operations):
        op_name = op.get("op")
        progress = 10 + int(80 * (i + 1) / max(total_ops, 1))

        await report_progress(workload, progress, len(df), op_name)

        df = apply_operation(df, op)

    return df


def apply_operation(df: pl.DataFrame, op: dict[str, Any]) -> pl.DataFrame:
    """Apply a single operation to DataFrame."""
    op_name = op.get("op")

    if op_name == "filter":
        column = op["column"]
        condition = op.get("condition", "eq")
        value = op["value"]

        if condition == "eq":
            return df.filter(pl.col(column) == value)
        elif condition == "ne":
            return df.filter(pl.col(column) != value)
        elif condition == "gt":
            return df.filter(pl.col(column) > value)
        elif condition == "gte":
            return df.filter(pl.col(column) >= value)
        elif condition == "lt":
            return df.filter(pl.col(column) < value)
        elif condition == "lte":
            return df.filter(pl.col(column) <= value)
        elif condition == "in":
            return df.filter(pl.col(column).is_in(value))
        elif condition == "contains":
            return df.filter(pl.col(column).str.contains(value))
        elif condition == "is_null":
            return df.filter(pl.col(column).is_null())
        elif condition == "is_not_null":
            return df.filter(pl.col(column).is_not_null())
        else:
            raise ValueError(f"Unknown filter condition: {condition}")

    elif op_name == "select":
        columns = op["columns"]
        return df.select(columns)

    elif op_name == "drop":
        columns = op["columns"]
        return df.drop(columns)

    elif op_name == "rename":
        mapping = op["mapping"]
        return df.rename(mapping)

    elif op_name == "sort":
        column = op["column"]
        descending = op.get("descending", False)
        return df.sort(column, descending=descending)

    elif op_name == "limit":
        count = op["count"]
        return df.head(count)

    elif op_name == "derive":
        name = op["name"]
        expr_str = op["expression"]

        # Simple expression parsing (e.g., "col1 / col2")
        # For safety, only allow basic arithmetic on columns
        expr = parse_expression(expr_str)
        return df.with_columns(expr.alias(name))

    elif op_name == "group_by":
        columns = op["columns"]
        aggregations = op.get("aggregations", [])

        agg_exprs = []
        for agg in aggregations:
            col = agg["column"]
            func = agg["function"]
            alias = agg.get("alias", f"{col}_{func}")

            if func == "sum":
                agg_exprs.append(pl.col(col).sum().alias(alias))
            elif func == "mean":
                agg_exprs.append(pl.col(col).mean().alias(alias))
            elif func == "min":
                agg_exprs.append(pl.col(col).min().alias(alias))
            elif func == "max":
                agg_exprs.append(pl.col(col).max().alias(alias))
            elif func == "count":
                agg_exprs.append(pl.col(col).count().alias(alias))
            elif func == "first":
                agg_exprs.append(pl.col(col).first().alias(alias))
            elif func == "last":
                agg_exprs.append(pl.col(col).last().alias(alias))

        if agg_exprs:
            return df.group_by(columns).agg(agg_exprs)
        else:
            return df.group_by(columns).count()

    elif op_name == "cast":
        column = op["column"]
        dtype = op["dtype"]

        dtype_map = {
            "string": pl.Utf8,
            "int": pl.Int64,
            "float": pl.Float64,
            "bool": pl.Boolean,
            "date": pl.Date,
            "datetime": pl.Datetime,
        }
        pl_dtype = dtype_map.get(dtype)
        if pl_dtype:
            return df.with_columns(pl.col(column).cast(pl_dtype))
        return df

    elif op_name == "fill_null":
        column = op["column"]
        value = op["value"]
        return df.with_columns(pl.col(column).fill_null(value))

    elif op_name == "unique":
        columns = op.get("columns")
        if columns:
            return df.unique(subset=columns)
        return df.unique()

    else:
        logger.warning(f"Unknown operation: {op_name}")
        return df


def parse_expression(expr_str: str) -> pl.Expr:
    """Parse a simple expression string into Polars expression.

    Supports: col1, col1 + col2, col1 - col2, col1 * col2, col1 / col2
    """
    expr_str = expr_str.strip()

    # Check for binary operators
    for op in [" / ", " * ", " + ", " - "]:
        if op in expr_str:
            left, right = expr_str.split(op, 1)
            left_expr = parse_expression(left)
            right_expr = parse_expression(right)

            if op == " / ":
                return left_expr / right_expr
            elif op == " * ":
                return left_expr * right_expr
            elif op == " + ":
                return left_expr + right_expr
            elif op == " - ":
                return left_expr - right_expr

    # Must be a column reference
    return pl.col(expr_str.strip())


async def handle_output(df: pl.DataFrame, workload: Workload) -> dict[str, Any]:
    """Handle workload output based on specification."""
    output_spec = workload.output
    output_type = output_spec.get("type", "return")

    result = {
        "rows_processed": len(df),
        "rows_output": len(df),
        "output_written": False,
        "target_table": None,
        "data": None,
    }

    # Write to table if specified
    if output_type in ("table", "both") and output_spec.get("target"):
        target = output_spec["target"]
        mode = output_spec.get("mode", "overwrite")

        headers = {"Authorization": f"Bearer {workload.api_token}"}

        # Convert to dict for JSON
        data = df.to_dict(as_series=False)

        response = await state.http_client.post(
            f"{CATALYST_API_URL}/tables/{target}/write",
            headers=headers,
            json={"data": data, "mode": mode},
        )
        response.raise_for_status()

        result["output_written"] = True
        result["target_table"] = target
        logger.info(f"Wrote {len(df)} rows to {target}")

    # Return data if specified
    if output_type in ("return", "both"):
        result["data"] = {
            "schema": [
                {"name": col, "type": str(dtype)}
                for col, dtype in zip(df.columns, df.dtypes)
            ],
            "rows": df.to_dicts(),
        }

    return result


async def report_progress(
    workload: Workload,
    progress_percent: int,
    rows_processed: int,
    current_operation: str,
):
    """Report progress to Catalyst API."""
    try:
        await state.http_client.post(
            f"{workload.callback_url}/progress",
            json={
                "workload_id": workload.workload_id,
                "execution_id": workload.execution_id,
                "reactor_id": REACTOR_ID,
                "status": "running",
                "progress_percent": progress_percent,
                "rows_processed": rows_processed,
                "current_operation": current_operation,
            },
            headers=state.reactor_headers(workload.api_token),
        )
    except Exception as e:
        logger.warning(f"Failed to report progress: {e}")


async def report_completion(
    workload: Workload,
    status: str,
    started_at: datetime,
    completed_at: datetime,
    duration_ms: int,
    result: Optional[dict] = None,
    error: Optional[dict] = None,
):
    """Report completion to Catalyst API."""
    try:
        await state.http_client.post(
            f"{workload.callback_url}/complete",
            json={
                "workload_id": workload.workload_id,
                "execution_id": workload.execution_id,
                "reactor_id": REACTOR_ID,
                "status": status,
                "started_at": started_at.isoformat(),
                "completed_at": completed_at.isoformat(),
                "duration_ms": duration_ms,
                "result": result,
                "error": error,
            },
            headers=state.reactor_headers(workload.api_token),
        )
    except Exception as e:
        logger.error(f"Failed to report completion: {e}")


# ============================================================================
# FastAPI Application
# ============================================================================


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan management."""
    await state.startup()
    yield
    await state.shutdown()


app = FastAPI(
    title="Catalyst Reactor",
    description="Remote workload processor for Catalyst AI Datalake",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/health")
def health():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "reactor_id": REACTOR_ID,
        "name": REACTOR_NAME,
        "current_jobs": state.current_jobs,
        "max_concurrent_jobs": MAX_CONCURRENT_JOBS,
        "jobs_completed": state.jobs_completed,
        "jobs_failed": state.jobs_failed,
    }


@app.post("/workloads")
async def receive_workload(workload: Workload, background_tasks: BackgroundTasks):
    """Receive a workload for processing."""
    # Check capacity
    if state.current_jobs >= MAX_CONCURRENT_JOBS:
        return WorkloadRejected(
            workload_id=workload.workload_id,
            error="Reactor at capacity",
        )

    logger.info(
        f"Received workload {workload.workload_id} "
        f"(type={workload.job_type}, priority={workload.priority})"
    )

    # Process in background
    background_tasks.add_task(process_workload, workload)

    return WorkloadAccepted(
        accepted=True,
        workload_id=workload.workload_id,
    )


# ============================================================================
# Main Entry Point
# ============================================================================


def main():
    """Main entry point."""
    import uvicorn

    logger.info(f"Starting Catalyst Reactor: {REACTOR_NAME} ({REACTOR_ID})")
    logger.info(f"Catalyst API: {CATALYST_API_URL}")
    logger.info(f"Listening on port: {REACTOR_PORT}")
    logger.info(f"Max concurrent jobs: {MAX_CONCURRENT_JOBS}")

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=REACTOR_PORT,
        log_level="info",
    )


if __name__ == "__main__":
    main()
