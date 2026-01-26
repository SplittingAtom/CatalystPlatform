"""Query endpoints."""

import time
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from core.catalog import Catalog
from core.query import (
    count_rows,
    query_sql,
    query_table,
    sanitize_for_json,
)

router = APIRouter(prefix="/query", tags=["Query"])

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


class SQLQueryRequest(BaseModel):
    """Request for SQL query execution."""
    sql: str


class QueryRequest(BaseModel):
    """Request for table query with filters."""
    table_identifier: str
    columns: Optional[list[str]] = None
    row_filter: Optional[str] = None
    limit: Optional[int] = None


@router.post("/sql")
def execute_sql_query(request: SQLQueryRequest):
    """Execute a SQL query against the data platform tables."""
    catalog = get_catalog()

    try:
        start_time = time.perf_counter()
        result = query_sql(catalog, request.sql)
        execution_time_ms = (time.perf_counter() - start_time) * 1000

        schema = [{"name": f.name, "type": str(f.type)} for f in result.schema]
        data = sanitize_for_json(result.to_pydict())

        return {
            "schema": schema,
            "data": data,
            "row_count": result.num_rows,
            "execution_time_ms": round(execution_time_ms, 2),
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("")
def execute_query(request: QueryRequest):
    """Execute a query with optional filters."""
    catalog = get_catalog()

    try:
        start_time = time.perf_counter()
        result = query_table(
            catalog,
            request.table_identifier,
            columns=request.columns,
            row_filter=request.row_filter,
            limit=request.limit,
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
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Query failed: {str(e)}")


@router.get("/{namespace:path}/{table_name}")
def query_table_get(
    namespace: str,
    table_name: str,
    columns: Optional[str] = Query(None, description="Comma-separated column names"),
    limit: int = Query(1000, ge=1, le=10000),
):
    """Query table data."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"

    try:
        start_time = time.perf_counter()
        cols = columns.split(",") if columns else None
        result = query_table(catalog, table_identifier, columns=cols, limit=limit)
        execution_time_ms = (time.perf_counter() - start_time) * 1000

        schema = [{"name": f.name, "type": str(f.type)} for f in result.schema]
        data = sanitize_for_json(result.to_pydict())

        return {
            "schema": schema,
            "data": data,
            "row_count": result.num_rows,
            "execution_time_ms": round(execution_time_ms, 2),
        }
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


@router.get("/{namespace:path}/{table_name}/count")
def get_row_count(namespace: str, table_name: str):
    """Get row count for a table."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"

    try:
        count = count_rows(catalog, table_identifier)
        return {"count": count, "table": table_identifier}
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")
