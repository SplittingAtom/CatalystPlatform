"""Query endpoints with async execution for improved scalability.

All query operations run in a thread pool to prevent blocking the async event loop.
This allows the server to handle more concurrent requests efficiently.
"""

import asyncio
import functools
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from core.catalog import Catalog
from core.ingestion import ingest_dataframe
from core.metrics import QUERY_EXECUTION_TOTAL
from core.query import (
    count_rows,
    query_sql,
    query_table,
    sanitize_for_json,
)
from models import Database, Domain, PartitionField, PartitionTransform, Quality, Table
from models.storage import StorageTier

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


class PartitionFieldDefinition(BaseModel):
    """Definition for a partition field in CTAS request."""
    source_column: str = Field(..., description="Column name to partition by")
    transform: str = Field(
        default="identity",
        description="Transform type: identity, year, month, day, hour, bucket, truncate",
    )
    transform_arg: Optional[int] = Field(
        default=None,
        description="Argument for bucket(N) or truncate(W) transforms",
    )


class CTASRequest(BaseModel):
    """Create Table As Select request."""
    sql: str = Field(..., description="SQL query to execute")
    target_table: str = Field(
        ...,
        description="Target table identifier (catalog.namespace.table)",
        pattern=r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$",
    )
    mode: Literal["create", "replace", "append"] = Field(
        default="create",
        description="create: new table, replace: overwrite existing, append: add to existing",
    )
    description: Optional[str] = Field(default=None, description="Table description")
    partition_by: list[PartitionFieldDefinition] = Field(
        default_factory=list,
        description="Optional partition specification for new tables",
    )


class CTASResponse(BaseModel):
    """Create Table As Select response."""
    success: bool
    table: str
    rows_written: int
    schema_: list[dict[str, str]] = Field(alias="schema", serialization_alias="schema")
    error: Optional[str] = None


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


def _execute_ctas_sync(
    catalog: Catalog,
    sql: str,
    target_table: str,
    mode: str,
    description: Optional[str],
    partition_by: Optional[list[PartitionFieldDefinition]] = None,
) -> dict:
    """Execute CTAS operation synchronously (runs in thread pool)."""
    logger.info(f"CTAS: Executing SQL for target {target_table} with mode={mode}")
    start_time = time.perf_counter()

    # Parse target table identifier
    parts = target_table.split(".")
    if len(parts) != 3:
        raise ValueError(
            f"Invalid target table format: {target_table}. Expected 'catalog.namespace.table'"
        )
    catalog_name, namespace_name, table_name = parts

    # Convert partition_by definitions to PartitionField objects
    partition_fields: list[PartitionField] = []
    if partition_by:
        for pf_def in partition_by:
            try:
                transform = PartitionTransform(pf_def.transform)
            except ValueError:
                raise ValueError(f"Invalid partition transform: {pf_def.transform}")
            # Validate transform_arg for bucket/truncate transforms
            if transform in (PartitionTransform.BUCKET, PartitionTransform.TRUNCATE):
                if not pf_def.transform_arg or pf_def.transform_arg < 1:
                    raise ValueError(
                        f"Transform '{transform.value}' requires a positive transform_arg"
                    )
            partition_fields.append(
                PartitionField(
                    source_column=pf_def.source_column,
                    transform=transform,
                    transform_arg=pf_def.transform_arg,
                )
            )

    # Execute the SQL query to get result data
    try:
        result_table = query_sql(catalog, sql)
    except Exception as e:
        raise ValueError(f"Query execution failed: {str(e)}")

    if result_table.num_rows == 0:
        raise ValueError("Query returned no rows. Cannot create empty table.")

    namespace = f"{catalog_name}.{namespace_name}"

    # Use direct list_tables check to avoid caching issues with table_exists()
    try:
        existing_tables = catalog.list_tables(namespace)
    except Exception:
        existing_tables = []

    table_exists_in_namespace = table_name in existing_tables

    # Handle based on mode
    if mode == "create":
        if table_exists_in_namespace:
            raise ValueError(
                f"Table {target_table} already exists. Use 'replace' mode to overwrite "
                "or 'append' mode to add rows."
            )
        # Create new table from Arrow schema
        catalog.create_table_from_arrow(
            namespace=namespace,
            table_name=table_name,
            arrow_schema=result_table.schema,
            properties={
                "description": description or "",
                "domain": catalog_name,
                "database": namespace_name,
                "created_by": "ctas",
            },
            partition_by=partition_fields if partition_fields else None,
        )
        # Ingest the data
        rows = ingest_dataframe(catalog, target_table, result_table, "append")

    elif mode == "replace":
        # Always try to drop in replace mode (handles stale cache)
        try:
            catalog.drop_table(target_table)
            logger.info(f"CTAS: Dropped existing table {target_table}")
        except Exception as e:
            # Table might not exist, which is fine for replace mode
            logger.debug(f"CTAS: Table {target_table} not found for drop: {e}")

        # Create new table with force=True to skip stale cache check
        catalog.create_table_from_arrow(
            namespace=namespace,
            table_name=table_name,
            arrow_schema=result_table.schema,
            properties={
                "description": description or "",
                "domain": catalog_name,
                "database": namespace_name,
                "created_by": "ctas",
            },
            force=True,
            partition_by=partition_fields if partition_fields else None,
        )
        # Ingest the data
        rows = ingest_dataframe(catalog, target_table, result_table, "append")

    elif mode == "append":
        if not table_exists_in_namespace:
            raise ValueError(
                f"Table {target_table} not found. Use 'create' mode to create a new table."
            )
        # Append to existing table (partition_by is ignored for append mode)
        rows = ingest_dataframe(catalog, target_table, result_table, "append")

    else:
        raise ValueError(f"Invalid mode: {mode}. Must be 'create', 'replace', or 'append'.")

    execution_time_ms = (time.perf_counter() - start_time) * 1000
    logger.info(f"CTAS completed: {rows} rows written to {target_table} in {execution_time_ms:.1f}ms")

    # Build response
    schema = [{"name": f.name, "type": str(f.type)} for f in result_table.schema]

    return {
        "success": True,
        "table": target_table,
        "rows_written": rows,
        "schema": schema,
        "error": None,
    }


@router.post("/ctas", response_model=CTASResponse)
async def create_table_from_query(request: CTASRequest):
    """Execute a SQL query and save results to a new or existing Iceberg table.

    This endpoint implements Create Table As Select (CTAS) functionality,
    allowing users to materialize query results into Iceberg tables.

    **Modes:**
    - `create`: Creates a new table (fails if table exists)
    - `replace`: Drops existing table and creates new one with query results
    - `append`: Adds query results to an existing table (fails if table doesn't exist)

    **Target Table Format:**
    Must be a valid three-part identifier: `catalog.namespace.table`
    - All parts must be lowercase
    - Must start with a letter
    - Can only contain letters, numbers, and underscores

    **Example:**
    ```json
    {
        "sql": "SELECT player_id, year, SUM(runs) as total_runs FROM baseball.bronze.batting GROUP BY player_id, year",
        "target_table": "baseball.silver.player_yearly_runs",
        "mode": "create",
        "description": "Aggregated player runs by year"
    }
    ```
    """
    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        # Use functools.partial to pass keyword argument partition_by
        ctas_func = functools.partial(
            _execute_ctas_sync,
            catalog,
            request.sql,
            request.target_table,
            request.mode,
            request.description,
            request.partition_by if request.partition_by else None,
        )
        result = await loop.run_in_executor(_get_executor(), ctas_func)
        return result
    except ValueError as e:
        # Validation or business logic errors
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"CTAS failed: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to create table: {str(e)}")
