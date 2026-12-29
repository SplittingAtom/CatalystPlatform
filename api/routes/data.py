"""Data exploration endpoints with filtering, sorting, and pagination."""

from datetime import datetime
from typing import Any, Optional, Union

import pyarrow as pa
import pyarrow.compute as pc
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from core.catalog import Catalog
from core.data_policies.masking import apply_masking
from core.query import get_column_statistics, sanitize_for_json
# Reuse the exact Shield policy-evaluation helper the /query path uses so the
# masking / row-filter / access-deny semantics stay identical across paths.
# Imported into this module's namespace so tests can patch it here.
from api.routes.query import _check_table_policies_with_masking
from api.lake_read_gate import require_lake_read
from api.middleware.permissions import require_access
from models.auth import AccessLevel

router = APIRouter(prefix="/data", tags=["Data Exploration"])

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


class DataFilterParam(BaseModel):
    """A single filter condition."""
    column: str
    operator: str
    value: Optional[Union[str, int, float, bool, list]] = None


class DataExploreRequest(BaseModel):
    """Request body for POST /data endpoint with complex filters."""
    filters: Optional[list[DataFilterParam]] = None
    columns: Optional[list[str]] = None
    sort_by: Optional[list[str]] = None
    sort_desc: Optional[list[bool]] = None
    limit: int = 1000
    offset: int = 0
    # Time travel options - snapshot_id as string to preserve 64-bit precision from JS
    snapshot_id: Optional[str] = None
    as_of: Optional[str] = None  # ISO timestamp


def _parse_filter_value(value_str: str) -> Any:
    """Parse a filter value string into the appropriate Python type."""
    if value_str.lower() in ("null", "none"):
        return None
    if value_str.lower() == "true":
        return True
    if value_str.lower() == "false":
        return False

    try:
        if "." in value_str:
            return float(value_str)
        return int(value_str)
    except ValueError:
        pass

    return value_str


def _apply_filters_to_arrow(table: pa.Table, filters: list[DataFilterParam]) -> pa.Table:
    """Apply filters to a PyArrow table using compute functions."""
    mask = None

    for f in filters:
        col_name = f.column
        op = f.operator.lower()
        val = f.value

        if col_name not in table.column_names:
            raise ValueError(f"Column '{col_name}' not found in table")

        col = table.column(col_name)

        if op in ("eq", "==", "="):
            condition = pc.equal(col, val)
        elif op in ("ne", "!=", "<>"):
            condition = pc.not_equal(col, val)
        elif op in ("gt", ">"):
            condition = pc.greater(col, val)
        elif op in ("gte", ">="):
            condition = pc.greater_equal(col, val)
        elif op in ("lt", "<"):
            condition = pc.less(col, val)
        elif op in ("lte", "<="):
            condition = pc.less_equal(col, val)
        elif op in ("contains", "like"):
            condition = pc.match_substring(col, val)
        elif op == "startswith":
            condition = pc.starts_with(col, val)
        elif op == "endswith":
            condition = pc.ends_with(col, val)
        elif op == "in":
            if isinstance(val, str):
                val = [v.strip() for v in val.split(",")]
            condition = pc.is_in(col, value_set=pa.array(val))
        elif op == "notin":
            if isinstance(val, str):
                val = [v.strip() for v in val.split(",")]
            condition = pc.invert(pc.is_in(col, value_set=pa.array(val)))
        elif op in ("isnull", "is_null"):
            condition = pc.is_null(col)
        elif op in ("notnull", "is_not_null", "not_null"):
            condition = pc.is_valid(col)
        elif op == "between":
            if isinstance(val, str):
                parts = val.split(",")
                low, high = _parse_filter_value(parts[0]), _parse_filter_value(parts[1])
            else:
                low, high = val[0], val[1]
            condition = pc.and_(pc.greater_equal(col, low), pc.less_equal(col, high))
        else:
            raise ValueError(f"Unknown operator: {op}")

        if mask is None:
            mask = condition
        else:
            mask = pc.and_(mask, condition)

    if mask is not None:
        table = table.filter(mask)

    return table


def _shield_row_filter_expression(
    row_filter_directives: list, table_identifier: str
) -> Optional[str]:
    """Combine Shield row-filter directives for a table into one expression.

    Mirrors the /query path: directives scoped to this table are AND-ed
    together into a single PyIceberg-compatible filter expression string.
    Returns None when no row filter applies.
    """
    if not row_filter_directives:
        return None
    exprs = [
        d.expression
        for d in row_filter_directives
        if getattr(d, "table", None) == table_identifier
    ]
    if not exprs:
        return None
    return " AND ".join(f"({e})" for e in exprs)


@router.get("/{catalog_name}/{namespace_name}/{table_name}")
def explore_data_get(
    request: Request,
    catalog_name: str,
    namespace_name: str,
    table_name: str,
    columns: Optional[str] = Query(None, description="Comma-separated column names to select"),
    filter: Optional[list[str]] = Query(None, description="Filters in format column:operator:value"),
    sort: Optional[str] = Query(None, description="Comma-separated columns (prefix with - for desc)"),
    limit: int = Query(1000, ge=1, le=10000),
    offset: int = Query(0, ge=0),
    snapshot_id: Optional[str] = Query(None, description="Query at specific snapshot ID (time travel) - passed as string to preserve 64-bit precision"),
    as_of: Optional[str] = Query(None, description="Query as of ISO timestamp, e.g. 2024-01-15T12:00:00Z (time travel)"),
):
    """
    Explore table data with filtering, sorting, pagination, and time travel.

    Time Travel:
    - snapshot_id: Query at a specific snapshot ID
    - as_of: Query as of a timestamp (e.g., "2024-01-15T12:00:00Z")

    Filter syntax: column:operator:value

    Operators: eq, ne, gt, gte, lt, lte, contains, startswith, endswith, in, isnull, notnull, between

    Time travel: Use snapshot_id OR as_of (not both) to query historical data.
    """
    # CAT-253: lake data needs query access (schema-only metadata does not).
    require_lake_read(request)
    if snapshot_id and as_of:
        raise HTTPException(
            status_code=400,
            detail="Cannot specify both snapshot_id and as_of"
        )

    catalog = get_catalog()
    namespace = f"{catalog_name}.{namespace_name}"
    table_identifier = f"{namespace}.{table_name}"

    # Enforce Shield data policies (masking + row filters + access) — the same
    # gate the /query path applies. Without this, /data would return raw,
    # unmasked, unfiltered rows and bypass every policy.
    try:
        masking_directives, row_filter_directives = _check_table_policies_with_masking(
            table_identifier, request
        )
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    row_filter_expr = _shield_row_filter_expression(row_filter_directives, table_identifier)

    # Validate time travel params
    if snapshot_id is not None and as_of is not None:
        raise HTTPException(
            status_code=400,
            detail="Cannot specify both snapshot_id and as_of. Use one or the other."
        )

    # Convert string snapshot_id to int (passed as string to preserve 64-bit precision from JS)
    resolved_snapshot_id: Optional[int] = None
    if snapshot_id is not None:
        try:
            resolved_snapshot_id = int(snapshot_id)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid snapshot_id: {snapshot_id}. Must be a valid integer."
            )

    # Parse as_of timestamp to snapshot_id
    as_of_timestamp = None
    if as_of:
        try:
            as_of_timestamp = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
            resolved_snapshot_id = catalog.get_snapshot_at_timestamp(table_identifier, as_of_timestamp)
            if resolved_snapshot_id is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"No snapshot found for timestamp {as_of}. Table may not have existed at that time."
                )
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid timestamp format: {as_of}. Use ISO format (e.g., 2024-01-15T12:00:00Z)."
            )

    # Push the page bound into the Iceberg scan when the full table is not
    # needed in memory: with no server-side filter and no sort, the first
    # offset+limit rows ARE the requested page, so we cap materialization at
    # offset+limit rows instead of loading the whole table (C0-F1 OOM class on
    # the exploration path). total_count then comes from manifest stats.
    # A Shield row filter is an extra WHERE constraint applied inside the scan.
    # Because it reduces rows, the offset+limit page bound can no longer be
    # pushed down (limit-before-filter would drop visible rows), so filtered
    # requests fall back to full materialization with the filter in the scan.
    pushdown = not filter and not sort and row_filter_expr is None
    scan_kwargs: dict = {}
    if resolved_snapshot_id is not None:
        scan_kwargs["snapshot_id"] = resolved_snapshot_id
    if row_filter_expr is not None:
        scan_kwargs["row_filter"] = row_filter_expr

    try:
        iceberg_table = catalog.get_table(table_identifier, use_cache=True)
        if pushdown:
            pushdown_total = iceberg_table.scan(**scan_kwargs).count()
            arrow_table = iceberg_table.scan(**scan_kwargs, limit=offset + limit).to_arrow()
        else:
            pushdown_total = None
            arrow_table = iceberg_table.scan(**scan_kwargs).to_arrow()
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")

    # Parse and apply filters
    if filter:
        filter_params = []
        for f in filter:
            parts = f.split(":", 2)
            if len(parts) < 2:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid filter format: {f}. Expected column:operator:value",
                )

            col = parts[0]
            op = parts[1]
            val = parts[2] if len(parts) > 2 else None

            if val is not None and op not in ("isnull", "notnull", "is_null", "is_not_null"):
                val = _parse_filter_value(val)

            filter_params.append(DataFilterParam(column=col, operator=op, value=val))

        try:
            arrow_table = _apply_filters_to_arrow(arrow_table, filter_params)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    # Select columns
    if columns:
        col_list = [c.strip() for c in columns.split(",")]
        missing = [c for c in col_list if c not in arrow_table.column_names]
        if missing:
            raise HTTPException(status_code=400, detail=f"Columns not found: {missing}")
        arrow_table = arrow_table.select(col_list)

    # Sort
    if sort:
        sort_keys = []
        for s in sort.split(","):
            s = s.strip()
            if s.startswith("-"):
                sort_keys.append((s[1:], "descending"))
            else:
                sort_keys.append((s, "ascending"))

        for col, _ in sort_keys:
            if col not in arrow_table.column_names:
                raise HTTPException(status_code=400, detail=f"Sort column not found: {col}")

        indices = pc.sort_indices(arrow_table, sort_keys=sort_keys)
        arrow_table = arrow_table.take(indices)

    total_count = pushdown_total if pushdown_total is not None else arrow_table.num_rows

    # Apply pagination
    if offset > 0:
        arrow_table = arrow_table.slice(offset)
    if arrow_table.num_rows > limit:
        arrow_table = arrow_table.slice(0, limit)

    schema = [{"name": f.name, "type": str(f.type)} for f in arrow_table.schema]
    data = sanitize_for_json(arrow_table.to_pydict())

    # Apply Shield column masking to the result data (same as /query).
    if masking_directives:
        result_columns = [col["name"] for col in schema]
        data = apply_masking(data, masking_directives, result_columns)

    response = {
        "table": table_identifier,
        "schema": schema,
        "data": data,
        "row_count": arrow_table.num_rows,
        "total_count": total_count,
        "limit": limit,
        "offset": offset,
    }

    # Include time travel info if used
    if resolved_snapshot_id is not None:
        response["snapshot_id"] = resolved_snapshot_id
    if as_of_timestamp is not None:
        response["as_of"] = as_of_timestamp.isoformat()

    return response


@router.post("/{catalog_name}/{namespace_name}/{table_name}")
def explore_data_post(
    catalog_name: str,
    namespace_name: str,
    table_name: str,
    request: DataExploreRequest,
    http_request: Request,
):
    """Explore table data with complex filters via POST body.

    Supports time travel via snapshot_id or as_of in request body.

    Time Travel:
    - snapshot_id: Query at a specific snapshot ID
    - as_of: Query as of an ISO timestamp (e.g., "2024-01-15T12:00:00Z")
    """
    # CAT-253: lake data needs query access (schema-only metadata does not).
    require_lake_read(http_request)
    catalog = get_catalog()
    namespace = f"{catalog_name}.{namespace_name}"
    table_identifier = f"{namespace}.{table_name}"

    # Enforce Shield data policies (masking + row filters + access), mirroring
    # the /query path so /data cannot bypass them.
    try:
        masking_directives, row_filter_directives = _check_table_policies_with_masking(
            table_identifier, http_request
        )
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    row_filter_expr = _shield_row_filter_expression(row_filter_directives, table_identifier)

    # Validate time travel params
    if request.snapshot_id is not None and request.as_of is not None:
        raise HTTPException(
            status_code=400,
            detail="Cannot specify both snapshot_id and as_of. Use one or the other."
        )

    # Convert string snapshot_id to int (passed as string to preserve 64-bit precision from JS)
    resolved_snapshot_id: Optional[int] = None
    if request.snapshot_id is not None:
        try:
            resolved_snapshot_id = int(request.snapshot_id)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid snapshot_id: {request.snapshot_id}. Must be a valid integer."
            )

    # Parse as_of timestamp to snapshot_id
    as_of_timestamp = None
    if request.as_of:
        try:
            as_of_timestamp = datetime.fromisoformat(request.as_of.replace("Z", "+00:00"))
            resolved_snapshot_id = catalog.get_snapshot_at_timestamp(table_identifier, as_of_timestamp)
            if resolved_snapshot_id is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"No snapshot found for timestamp {request.as_of}. Table may not have existed at that time."
                )
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid timestamp format: {request.as_of}. Use ISO format (e.g., 2024-01-15T12:00:00Z)."
            )

    # Push the page bound into the Iceberg scan when the full table is not
    # needed in memory (see explore_data_get): no filter and no sort → the first
    # offset+limit rows are the page; cap materialization there (C0-F1).
    # A Shield row filter forces full materialization (see explore_data_get):
    # the limit page bound cannot be pushed when rows are filtered out.
    pushdown = not request.filters and not request.sort_by and row_filter_expr is None
    scan_kwargs: dict = {}
    if resolved_snapshot_id is not None:
        scan_kwargs["snapshot_id"] = resolved_snapshot_id
    if row_filter_expr is not None:
        scan_kwargs["row_filter"] = row_filter_expr

    try:
        iceberg_table = catalog.get_table(table_identifier, use_cache=True)
        if pushdown:
            pushdown_total = iceberg_table.scan(**scan_kwargs).count()
            arrow_table = iceberg_table.scan(
                **scan_kwargs, limit=request.offset + request.limit
            ).to_arrow()
        else:
            pushdown_total = None
            arrow_table = iceberg_table.scan(**scan_kwargs).to_arrow()
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")

    # Apply filters
    if request.filters:
        try:
            arrow_table = _apply_filters_to_arrow(arrow_table, request.filters)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    # Select columns
    if request.columns:
        missing = [c for c in request.columns if c not in arrow_table.column_names]
        if missing:
            raise HTTPException(status_code=400, detail=f"Columns not found: {missing}")
        arrow_table = arrow_table.select(request.columns)

    # Sort
    if request.sort_by:
        sort_desc = request.sort_desc or [False] * len(request.sort_by)
        sort_keys = [
            (col, "descending" if desc else "ascending")
            for col, desc in zip(request.sort_by, sort_desc)
        ]

        for col, _ in sort_keys:
            if col not in arrow_table.column_names:
                raise HTTPException(status_code=400, detail=f"Sort column not found: {col}")

        indices = pc.sort_indices(arrow_table, sort_keys=sort_keys)
        arrow_table = arrow_table.take(indices)

    total_count = pushdown_total if pushdown_total is not None else arrow_table.num_rows

    # Apply pagination
    if request.offset > 0:
        arrow_table = arrow_table.slice(request.offset)
    if arrow_table.num_rows > request.limit:
        arrow_table = arrow_table.slice(0, request.limit)

    schema = [{"name": f.name, "type": str(f.type)} for f in arrow_table.schema]
    data = sanitize_for_json(arrow_table.to_pydict())

    # Apply Shield column masking to the result data (same as /query).
    if masking_directives:
        result_columns = [col["name"] for col in schema]
        data = apply_masking(data, masking_directives, result_columns)

    response = {
        "table": table_identifier,
        "schema": schema,
        "data": data,
        "row_count": arrow_table.num_rows,
        "total_count": total_count,
        "limit": request.limit,
        "offset": request.offset,
    }

    # Include time travel info if used
    if resolved_snapshot_id is not None:
        response["snapshot_id"] = resolved_snapshot_id
    if as_of_timestamp is not None:
        response["as_of"] = as_of_timestamp.isoformat()

    return response


@router.get(
    "/{catalog_name}/{namespace_name}/{table_name}/schema",
    dependencies=[Depends(require_access("catalog", AccessLevel.READER, log_first=True))],
)
def get_data_schema(
    request: Request, catalog_name: str, namespace_name: str, table_name: str
):
    """Get the schema for a table.

    Schema-only metadata: catalog-gated like /tables, not lake-read gated
    (CAT-253) — no data values are returned.
    """
    catalog = get_catalog()
    namespace = f"{catalog_name}.{namespace_name}"
    table_identifier = f"{namespace}.{table_name}"

    # Enforce access-deny policies. Column masking does not apply to a
    # schema-only response (no data values are returned); a denied table,
    # however, must still 403 rather than leak its column layout.
    # TODO(shield): masked column names are still exposed here; if a policy
    # should hide columns entirely from the schema, extend this handler.
    try:
        _check_table_policies_with_masking(table_identifier, request)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))

    try:
        iceberg_table = catalog.get_table(table_identifier, use_cache=True)
        # Schema only — read the Arrow schema from a batch reader instead of
        # materializing the whole table (C0-F1 OOM class); no data is scanned.
        arrow_schema = iceberg_table.scan().to_arrow_batch_reader().schema
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")

    schema = []
    for field in arrow_schema:
        schema.append({
            "name": field.name,
            "type": str(field.type),
            "nullable": field.nullable,
        })

    return {
        "table": table_identifier,
        "schema": schema,
        "column_count": len(schema),
    }


@router.get("/{catalog_name}/{namespace_name}/{table_name}/stats")
def get_data_stats(
    request: Request,
    catalog_name: str,
    namespace_name: str,
    table_name: str,
    columns: Optional[str] = Query(None, description="Comma-separated column names (default: all)"),
):
    """Get basic statistics for table columns."""
    # Min/max/distinct counts are derived from the data: lake-read gated.
    require_lake_read(request)
    catalog = get_catalog()
    namespace = f"{catalog_name}.{namespace_name}"
    table_identifier = f"{namespace}.{table_name}"

    # Enforce access-deny policies before computing stats.
    # TODO(shield): column stats (min/max/etc.) of a masked column can still
    # leak information about its real values; masking is not yet applied to the
    # stats path. Filed as a follow-up — the row-level PII leak on /data
    # (GET/POST data) is closed by this change; stats masking is a smaller,
    # aggregate-level exposure.
    try:
        _check_table_policies_with_masking(table_identifier, request)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))

    try:
        col_list = columns.split(",") if columns else None
        stats = get_column_statistics(catalog, table_identifier, col_list)
        return stats
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")
