"""Query endpoints with async execution for improved scalability.

All query operations run in a thread pool to prevent blocking the async event loop.
This allows the server to handle more concurrent requests efficiently.
"""

import asyncio
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from core.catalog import Catalog
from core.metrics import QUERY_EXECUTION_TOTAL
from core.query import (
    count_rows,
    query_sql,
    query_table,
    sanitize_for_json,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/query", tags=["Query"])

_catalog: Optional[Catalog] = None

# Thread pool for CPU-bound query operations
# DuckDB and Polars release the GIL internally, so threads work well
_query_executor: Optional[ThreadPoolExecutor] = None


def _get_executor() -> ThreadPoolExecutor:
    """Get or create the query thread pool executor."""
    global _query_executor
    if _query_executor is None:
        max_workers = int(os.getenv("QUERY_THREAD_POOL_SIZE", "4"))
        _query_executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="query_"
        )
    return _query_executor


def shutdown_executor() -> None:
    """Shutdown the query thread pool executor."""
    global _query_executor
    if _query_executor is not None:
        _query_executor.shutdown(wait=True)
        _query_executor = None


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


class SQLQueryRequest(BaseModel):
    """Request for SQL query execution."""
    sql: str


class QueryRequest(BaseModel):
    """Request for table query with filters."""
    table_identifier: str
    columns: Optional[list[str]] = None
    row_filter: Optional[str] = None
    limit: Optional[int] = None


def _execute_sql_sync(catalog: Catalog, sql: str) -> dict:
    """Execute SQL query synchronously (runs in thread pool)."""
    logger.info(f"Executing SQL query: {sql[:100]}{'...' if len(sql) > 100 else ''}")
    start_time = time.perf_counter()

    try:
        result = query_sql(catalog, sql)
        execution_time_ms = (time.perf_counter() - start_time) * 1000

        schema = [{"name": f.name, "type": str(f.type)} for f in result.schema]
        data = sanitize_for_json(result.to_pydict())

        logger.info(f"Query completed: {result.num_rows} rows in {execution_time_ms:.1f}ms")
        QUERY_EXECUTION_TOTAL.labels(status="success").inc()
        return {
            "schema": schema,
            "data": data,
            "row_count": result.num_rows,
            "execution_time_ms": round(execution_time_ms, 2),
        }
    except Exception as e:
        execution_time_ms = (time.perf_counter() - start_time) * 1000
        logger.error(f"Query failed after {execution_time_ms:.1f}ms: {e}")
        QUERY_EXECUTION_TOTAL.labels(status="error").inc()
        raise


def _execute_table_query_sync(
    catalog: Catalog,
    table_identifier: str,
    columns: Optional[list[str]] = None,
    row_filter: Optional[str] = None,
    limit: Optional[int] = None,
) -> dict:
    """Execute table query synchronously (runs in thread pool)."""
    start_time = time.perf_counter()
    result = query_table(
        catalog,
        table_identifier,
        columns=columns,
        row_filter=row_filter,
        limit=limit,
    )
    execution_time_ms = (time.perf_counter() - start_time) * 1000

    schema = [{"name": f.name, "type": str(f.type)} for f in result.schema]
    data = sanitize_for_json(result.to_pydict())

    return {
        "schema": schema,
        "data": data,
        "row_count": result.num_rows,
        "execution_time_ms": round(execution_time_ms, 2),
    }


@router.post("/sql")
async def execute_sql_query(request: SQLQueryRequest):
    """Execute a SQL query against the data platform tables.

    The query runs in a thread pool to avoid blocking other requests.
    """
    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            _execute_sql_sync,
            catalog,
            request.sql
        )
        return result
    except RuntimeError as e:
        # Table loading errors
        logger.error(f"Table loading error: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Query error: {e}")
        raise HTTPException(status_code=400, detail=str(e))


@router.post("")
async def execute_query(request: QueryRequest):
    """Execute a query with optional filters.

    The query runs in a thread pool to avoid blocking other requests.
    """
    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            _execute_table_query_sync,
            catalog,
            request.table_identifier,
            request.columns,
            request.row_filter,
            request.limit,
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Query failed: {str(e)}")


@router.get("/{namespace:path}/{table_name}")
async def query_table_get(
    namespace: str,
    table_name: str,
    columns: Optional[str] = Query(None, description="Comma-separated column names"),
    limit: int = Query(1000, ge=1, le=10000),
):
    """Query table data.

    The query runs in a thread pool to avoid blocking other requests.
    """
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    try:
        cols = columns.split(",") if columns else None
        result = await loop.run_in_executor(
            _get_executor(),
            _execute_table_query_sync,
            catalog,
            table_identifier,
            cols,
            None,  # row_filter
            limit,
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


@router.get("/{namespace:path}/{table_name}/count")
async def get_row_count(namespace: str, table_name: str):
    """Get row count for a table.

    The count runs in a thread pool to avoid blocking other requests.
    """
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    try:
        count = await loop.run_in_executor(
            _get_executor(),
            count_rows,
            catalog,
            table_identifier
        )
        return {"count": count, "table": table_identifier}
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")
