"""BI (Business Intelligence) module API routes."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Header, Query, Response

from config.settings import get_app_db_uri
from core.bi_repository import BiRepository
from core.catalog import Catalog
from core.query import query_sql, sanitize_for_json
from models.bi import (
    AttachGistRequest,
    AttachGistResponse,
    Chart,
    ChartCreate,
    ChartExecuteRequest,
    ChartExecuteResponse,
    ChartPreviewRequest,
    ChartPreviewResponse,
    ChartSchemaResponse,
    ChartUpdate,
    Dashboard,
    DashboardCreate,
    DashboardListResponse,
    DashboardUpdate,
    DashboardVersion,
    DuplicateDashboardRequest,
    ExecuteAllResponse,
    FilterOptionsRequest,
    FilterOptionsResponse,
    LayoutConfig,
    QuickChartCreate,
    RestoreVersionRequest,
    Template,
    TemplateListResponse,
)

router = APIRouter(prefix="/bi", tags=["Business Intelligence"])

# Repository instance (initialized on first use)
_repository: Optional[BiRepository] = None
_catalog: Optional[Catalog] = None


def get_repository() -> BiRepository:
    """Get or create the BI repository instance."""
    global _repository
    if _repository is None:
        connection_string = get_app_db_uri()
        if not connection_string:
            raise HTTPException(
                status_code=500,
                detail="Application database not configured",
            )
        _repository = BiRepository(connection_string)
    return _repository


def get_catalog() -> Catalog:
    """Get or create the catalog instance."""
    global _catalog
    if _catalog is None:
        _catalog = Catalog()
    return _catalog


def set_catalog(catalog: Catalog) -> None:
    """Set the catalog instance (called from main.py)."""
    global _catalog
    _catalog = catalog


def get_owner_id(x_session_id: Optional[str] = None) -> str:
    """Get owner ID from session header or return anonymous."""
    if x_session_id:
        return f"anon:{x_session_id}"
    return "anon:default"


# ============================================================================
# Dashboard Endpoints
# ============================================================================


@router.get("/dashboards", response_model=DashboardListResponse)
def list_dashboards(
    include_templates: bool = Query(False, description="Include template dashboards"),
    limit: int = Query(50, ge=1, le=100, description="Maximum results"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """List all dashboards for the current user."""
    repo = get_repository()
    owner_id = get_owner_id(x_session_id)

    dashboards, total = repo.list_dashboards(
        owner_id=owner_id,
        include_templates=include_templates,
        limit=limit,
        offset=offset,
    )

    return DashboardListResponse(dashboards=dashboards, total=total)


@router.post("/dashboards", response_model=Dashboard)
def create_dashboard(
    dashboard: DashboardCreate,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Create a new dashboard."""
    repo = get_repository()
    owner_id = get_owner_id(x_session_id)

    return repo.create_dashboard(dashboard, owner_id)


@router.get("/dashboards/{dashboard_id}", response_model=Dashboard)
def get_dashboard(dashboard_id: UUID):
    """Get a dashboard by ID."""
    repo = get_repository()
    dashboard = repo.get_dashboard(dashboard_id)

    if not dashboard:
        raise HTTPException(status_code=404, detail=f"Dashboard not found: {dashboard_id}")

    return dashboard


@router.put("/dashboards/{dashboard_id}", response_model=Dashboard)
def update_dashboard(
    dashboard_id: UUID,
    update: DashboardUpdate,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Update a dashboard."""
    repo = get_repository()
    owner_id = get_owner_id(x_session_id)

    dashboard = repo.update_dashboard(dashboard_id, update, changed_by=owner_id)
    if not dashboard:
        raise HTTPException(status_code=404, detail=f"Dashboard not found: {dashboard_id}")

    return dashboard


@router.delete("/dashboards/{dashboard_id}")
def delete_dashboard(dashboard_id: UUID):
    """Delete a dashboard."""
    repo = get_repository()

    if not repo.delete_dashboard(dashboard_id):
        raise HTTPException(status_code=404, detail=f"Dashboard not found: {dashboard_id}")

    return {"success": True, "message": f"Dashboard {dashboard_id} deleted"}


@router.post("/dashboards/{dashboard_id}/duplicate", response_model=Dashboard)
def duplicate_dashboard(
    dashboard_id: UUID,
    request: DuplicateDashboardRequest,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Duplicate a dashboard with all its charts."""
    repo = get_repository()
    owner_id = get_owner_id(x_session_id)

    dashboard = repo.duplicate_dashboard(dashboard_id, request.name, owner_id)
    if not dashboard:
        raise HTTPException(status_code=404, detail=f"Dashboard not found: {dashboard_id}")

    return dashboard


# ============================================================================
# Dashboard Version Endpoints
# ============================================================================


@router.get("/dashboards/{dashboard_id}/versions", response_model=list[DashboardVersion])
def get_dashboard_versions(
    dashboard_id: UUID,
    limit: int = Query(50, ge=1, le=100, description="Maximum versions to return"),
):
    """Get version history for a dashboard."""
    repo = get_repository()

    # Verify dashboard exists
    if not repo.get_dashboard(dashboard_id):
        raise HTTPException(status_code=404, detail=f"Dashboard not found: {dashboard_id}")

    return repo.get_dashboard_versions(dashboard_id, limit=limit)


@router.post("/dashboards/{dashboard_id}/versions/{version}/restore", response_model=Dashboard)
def restore_dashboard_version(
    dashboard_id: UUID,
    version: int,
    request: Optional[RestoreVersionRequest] = None,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Restore a dashboard to a specific version."""
    repo = get_repository()
    owner_id = get_owner_id(x_session_id)

    reason = request.reason if request else None
    dashboard = repo.restore_dashboard_version(dashboard_id, version, changed_by=owner_id, reason=reason)

    if not dashboard:
        raise HTTPException(
            status_code=404,
            detail=f"Dashboard {dashboard_id} or version {version} not found",
        )

    return dashboard


# ============================================================================
# Chart Endpoints
# ============================================================================


@router.post("/dashboards/{dashboard_id}/charts", response_model=Chart)
def create_chart(dashboard_id: UUID, chart: ChartCreate):
    """Create a new chart in a dashboard."""
    repo = get_repository()

    # Verify dashboard exists
    if not repo.get_dashboard(dashboard_id):
        raise HTTPException(status_code=404, detail=f"Dashboard not found: {dashboard_id}")

    return repo.create_chart(dashboard_id, chart)


@router.get("/dashboards/{dashboard_id}/charts", response_model=list[Chart])
def list_charts(dashboard_id: UUID):
    """List all charts in a dashboard."""
    repo = get_repository()

    # Verify dashboard exists
    if not repo.get_dashboard(dashboard_id):
        raise HTTPException(status_code=404, detail=f"Dashboard not found: {dashboard_id}")

    return repo.list_charts(dashboard_id)


@router.get("/charts/{chart_id}", response_model=Chart)
def get_chart(chart_id: UUID):
    """Get a chart by ID."""
    repo = get_repository()
    chart = repo.get_chart(chart_id)

    if not chart:
        raise HTTPException(status_code=404, detail=f"Chart not found: {chart_id}")

    return chart


@router.put("/charts/{chart_id}", response_model=Chart)
def update_chart(chart_id: UUID, update: ChartUpdate):
    """Update a chart."""
    repo = get_repository()
    chart = repo.update_chart(chart_id, update)

    if not chart:
        raise HTTPException(status_code=404, detail=f"Chart not found: {chart_id}")

    return chart


@router.delete("/charts/{chart_id}")
def delete_chart(chart_id: UUID):
    """Delete a chart."""
    repo = get_repository()

    if not repo.delete_chart(chart_id):
        raise HTTPException(status_code=404, detail=f"Chart not found: {chart_id}")

    return {"success": True, "message": f"Chart {chart_id} deleted"}


# ============================================================================
# Chart Execution Endpoints
# ============================================================================


def resolve_gist_sql(gist_id: str, version: Optional[int] = None) -> tuple[str, str, int]:
    """Resolve SQL from a gist, returning (sql, title, version)."""
    from core.gists_repository import GistsRepository
    from config.settings import get_app_db_uri
    from uuid import UUID as PyUUID

    connection_string = get_app_db_uri()
    if not connection_string:
        raise HTTPException(status_code=500, detail="Application database not configured")

    gists_repo = GistsRepository(connection_string)

    # Get the gist (returns a Pydantic Gist model)
    gist = gists_repo.get_gist(PyUUID(gist_id))
    if not gist:
        raise HTTPException(status_code=404, detail=f"Gist not found: {gist_id}")

    if gist.language != "sql":
        raise HTTPException(status_code=400, detail=f"Gist is not SQL (language: {gist.language})")

    # If specific version requested, get from version history
    if version is not None:
        versions = gists_repo.get_versions(PyUUID(gist_id))
        target_version = next((v for v in versions if v.version == version), None)
        if not target_version:
            raise HTTPException(status_code=404, detail=f"Gist version {version} not found")
        return target_version.content, gist.title, version

    return gist.content, gist.title, gist.version


import math
import re

# Pattern for validating date strings (YYYY-MM-DD format)
DATE_PATTERN = re.compile(r'^\d{4}-\d{2}-\d{2}$')
# Pattern for validating field names
VALID_FIELD_PATTERN = re.compile(r'^[a-zA-Z_][a-zA-Z0-9_]*$')


def _is_valid_numeric(value) -> bool:
    """Check if value is a valid numeric (not NaN or Infinity)."""
    if not isinstance(value, (int, float)):
        return False
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return False
    return True


def _is_valid_date(value: str) -> bool:
    """Check if value matches YYYY-MM-DD date format."""
    return bool(DATE_PATTERN.match(value))


def build_filter_clause(global_filters: list[dict], filter_values: dict) -> str:
    """Build WHERE clause additions from global filter values.

    Supports filter types:
    - select: WHERE field = 'value'
    - multi-select: WHERE field IN ('a', 'b', 'c')
    - range: WHERE field BETWEEN min AND max
    - date: WHERE field >= 'start' AND field <= 'end'

    All values are properly escaped to prevent SQL injection.
    """
    if not filter_values:
        return ""

    clauses = []
    filter_map = {f.get("id"): f for f in global_filters}

    for filter_id, value in filter_values.items():
        if value is None:
            continue

        filter_config = filter_map.get(filter_id, {})
        field = filter_config.get("field", filter_id)
        filter_type = filter_config.get("filter_type", "select")

        # Escape field name for safety (double quotes escape in SQL identifiers)
        safe_field = field.replace('"', '""')

        if filter_type == "select":
            if isinstance(value, str):
                safe_value = value.replace("'", "''")
                clauses.append(f'"{safe_field}" = \'{safe_value}\'')
            elif _is_valid_numeric(value):
                clauses.append(f'"{safe_field}" = {value}')

        elif filter_type == "multi-select":
            if isinstance(value, list) and len(value) > 0:
                escaped_values = []
                for v in value:
                    if isinstance(v, str):
                        escaped_values.append(f"'{v.replace(chr(39), chr(39)+chr(39))}'")
                    elif _is_valid_numeric(v):
                        escaped_values.append(str(v))
                    # Skip invalid values
                if escaped_values:
                    clauses.append(f'"{safe_field}" IN ({", ".join(escaped_values)})')

        elif filter_type == "range":
            if isinstance(value, dict):
                min_val = value.get("min")
                max_val = value.get("max")

                # Validate that values are valid numbers
                min_valid = min_val is not None and _is_valid_numeric(min_val)
                max_valid = max_val is not None and _is_valid_numeric(max_val)

                if min_valid and max_valid:
                    clauses.append(f'"{safe_field}" BETWEEN {min_val} AND {max_val}')
                elif min_valid:
                    clauses.append(f'"{safe_field}" >= {min_val}')
                elif max_valid:
                    clauses.append(f'"{safe_field}" <= {max_val}')

        elif filter_type == "date":
            if isinstance(value, dict):
                start = value.get("start")
                end = value.get("end")

                # Validate date formats and escape values
                start_valid = start and isinstance(start, str) and _is_valid_date(start)
                end_valid = end and isinstance(end, str) and _is_valid_date(end)

                if start_valid:
                    safe_start = start.replace("'", "''")
                if end_valid:
                    safe_end = end.replace("'", "''")

                if start_valid and end_valid:
                    clauses.append(f'"{safe_field}" >= \'{safe_start}\' AND "{safe_field}" <= \'{safe_end}\'')
                elif start_valid:
                    clauses.append(f'"{safe_field}" >= \'{safe_start}\'')
                elif end_valid:
                    clauses.append(f'"{safe_field}" <= \'{safe_end}\'')

            elif isinstance(value, str) and _is_valid_date(value):
                # Single date value
                safe_value = value.replace("'", "''")
                clauses.append(f'"{safe_field}" = \'{safe_value}\'')

    return " AND ".join(clauses) if clauses else ""


def execute_chart_query(
    data_source: dict,
    filter_values: Optional[dict] = None,
    limit: int = 10000,
    global_filters: Optional[list[dict]] = None
) -> tuple[list, dict, int, str]:
    """Execute a chart's data source query and return schema, data, row_count, and SQL."""
    catalog = get_catalog()

    # Get SQL from data source
    source_type = data_source.get("type", "sql")

    if source_type == "gist":
        # Resolve SQL from gist
        gist_id = data_source.get("gist_id", "")
        gist_version = data_source.get("gist_version")
        resolved_sql = data_source.get("resolved_sql")

        if resolved_sql:
            sql = resolved_sql
        else:
            sql, _, _ = resolve_gist_sql(gist_id, gist_version)
    elif source_type == "sql":
        sql = data_source.get("sql", "")
    else:
        # Visual builder - construct SQL from configuration
        table = data_source.get("table", "")
        columns = data_source.get("columns", ["*"])
        filters = data_source.get("filters", [])
        group_by = data_source.get("group_by", [])
        order_by = data_source.get("order_by", [])
        query_limit = data_source.get("limit", limit)

        # Build SELECT clause
        select_cols = ", ".join(columns) if columns else "*"

        # Build WHERE clause
        where_parts = []
        for f in filters:
            field = f.get("field", "")
            op = f.get("operator", "=")
            value = f.get("value")
            if field and value is not None:
                if op == "contains":
                    where_parts.append(f"{field} LIKE '%{value}%'")
                elif op == "in":
                    vals = ", ".join([f"'{v}'" if isinstance(v, str) else str(v) for v in value])
                    where_parts.append(f"{field} IN ({vals})")
                else:
                    if isinstance(value, str):
                        where_parts.append(f"{field} {op} '{value}'")
                    else:
                        where_parts.append(f"{field} {op} {value}")

        where_clause = f" WHERE {' AND '.join(where_parts)}" if where_parts else ""

        # Build GROUP BY clause
        group_clause = f" GROUP BY {', '.join(group_by)}" if group_by else ""

        # Build ORDER BY clause
        order_parts = []
        for o in order_by:
            col = o.get("column", "")
            direction = o.get("direction", "ASC")
            if col:
                order_parts.append(f"{col} {direction}")
        order_clause = f" ORDER BY {', '.join(order_parts)}" if order_parts else ""

        sql = f"SELECT {select_cols} FROM {table}{where_clause}{group_clause}{order_clause} LIMIT {query_limit}"

    # Apply global filter values if provided
    if filter_values and global_filters:
        filter_clause = build_filter_clause(global_filters, filter_values)
        if filter_clause:
            # Inject filter clause into SQL
            sql_upper = sql.upper()
            if " WHERE " in sql_upper:
                # Find the WHERE clause and append to it
                where_idx = sql_upper.find(" WHERE ")
                # Find end of WHERE clause (before GROUP BY, ORDER BY, LIMIT, etc.)
                end_markers = [" GROUP BY", " ORDER BY", " LIMIT", " HAVING"]
                end_idx = len(sql)
                for marker in end_markers:
                    marker_idx = sql_upper.find(marker, where_idx)
                    if marker_idx != -1 and marker_idx < end_idx:
                        end_idx = marker_idx
                # Insert additional conditions
                sql = sql[:end_idx] + " AND " + filter_clause + sql[end_idx:]
            else:
                # No WHERE clause, need to add one
                # Find position before GROUP BY, ORDER BY, LIMIT, etc.
                end_markers = [" GROUP BY", " ORDER BY", " LIMIT", " HAVING"]
                end_idx = len(sql)
                for marker in end_markers:
                    marker_idx = sql_upper.find(marker)
                    if marker_idx != -1 and marker_idx < end_idx:
                        end_idx = marker_idx
                sql = sql[:end_idx] + " WHERE " + filter_clause + sql[end_idx:]

    # Also support simple placeholder replacement for backwards compatibility
    if filter_values:
        for key, value in filter_values.items():
            if value is not None:
                placeholder = f":{key}"
                if placeholder in sql:
                    if isinstance(value, str):
                        # Escape single quotes to prevent SQL injection
                        safe_value = value.replace("'", "''")
                        sql = sql.replace(placeholder, f"'{safe_value}'")
                    elif _is_valid_numeric(value):
                        sql = sql.replace(placeholder, str(value))
                    # Skip invalid values

    # Apply limit if not already in query
    sql_upper = sql.upper()
    if "LIMIT" not in sql_upper:
        sql = f"{sql} LIMIT {limit}"

    # Execute query
    result = query_sql(catalog, sql)
    schema = [{"name": f.name, "type": str(f.type)} for f in result.schema]
    data = sanitize_for_json(result.to_pydict())

    return schema, data, result.num_rows, sql


@router.post("/charts/{chart_id}/execute", response_model=ChartExecuteResponse)
def execute_chart(chart_id: UUID, request: ChartExecuteRequest, response: Response):
    """Execute a chart's query and return the data.

    Caching is enabled when the chart has a cache_ttl > 0 and Valkey is available.
    Response includes X-Cache-Status header (HIT/MISS/BYPASS).
    """
    from core.analytics_cache import get_analytics_cache
    import json

    repo = get_repository()
    chart = repo.get_chart(chart_id)

    if not chart:
        raise HTTPException(status_code=404, detail=f"Chart not found: {chart_id}")

    # Check if caching is enabled for this chart
    cache_ttl = chart.cache_ttl or 0
    use_cache = cache_ttl > 0

    if use_cache:
        try:
            cache = get_analytics_cache()

            # Build cache key from data source and filters
            cache_key_data = json.dumps(chart.data_source, sort_keys=True, default=str)
            query_hash = cache.compute_hash(cache_key_data, request.filter_values)

            # Try to get from cache
            cached_result = cache.get(query_hash)
            if cached_result:
                response.headers["X-Cache-Status"] = "HIT"
                return ChartExecuteResponse(
                    chart_id=chart_id,
                    schema_=cached_result.get("schema", []),
                    data=cached_result.get("data", {}),
                    row_count=cached_result.get("row_count", 0),
                    cached=True,
                    executed_at=datetime.utcnow(),
                )

            response.headers["X-Cache-Status"] = "MISS"
        except Exception as e:
            # Cache errors shouldn't block query execution
            import logging
            logging.getLogger(__name__).warning(f"Cache error: {e}")
            response.headers["X-Cache-Status"] = "ERROR"
            use_cache = False
    else:
        response.headers["X-Cache-Status"] = "BYPASS"

    try:
        schema, data, row_count, sql = execute_chart_query(
            chart.data_source,
            request.filter_values,
            request.limit,
        )

        # Cache the result if caching is enabled
        if use_cache and cache_ttl > 0:
            try:
                # Extract table identifiers from SQL for cache invalidation
                table_identifiers = extract_table_identifiers(sql)

                cache.set(
                    query_hash,
                    {"schema": schema, "data": data, "row_count": row_count},
                    ttl=cache_ttl,
                    chart_id=chart_id,
                    dashboard_id=chart.dashboard_id,
                    table_identifiers=table_identifiers,
                )
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning(f"Failed to cache result: {e}")

        return ChartExecuteResponse(
            chart_id=chart_id,
            schema_=schema,
            data=data,
            row_count=row_count,
            cached=False,
            executed_at=datetime.utcnow(),
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Query execution failed: {str(e)}")


def extract_table_identifiers(sql: str) -> list[str]:
    """Extract table identifiers from SQL query.

    Simple regex-based extraction for common patterns:
    - FROM catalog.namespace.table
    - JOIN catalog.namespace.table
    """
    import re

    tables = []
    # Match FROM/JOIN followed by table identifier
    pattern = r'(?:FROM|JOIN)\s+([a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*){0,2})'
    matches = re.findall(pattern, sql, re.IGNORECASE)
    for match in matches:
        if match and match not in tables:
            tables.append(match)

    return tables


@router.post("/charts/preview", response_model=ChartPreviewResponse)
def preview_chart(request: ChartPreviewRequest):
    """Preview a chart query without saving."""
    try:
        data_source = request.data_source.model_dump()
        schema, data, row_count, sql = execute_chart_query(
            data_source,
            request.filter_values,
            request.limit,
        )

        return ChartPreviewResponse(
            schema_=schema,
            data=data,
            row_count=row_count,
            sql=sql,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Preview failed: {str(e)}")


@router.post("/charts/{chart_id}/attach-gist", response_model=AttachGistResponse)
def attach_gist_to_chart(chart_id: UUID, request: AttachGistRequest):
    """Attach a gist to a chart as its data source and auto-configure axes."""
    repo = get_repository()
    chart = repo.get_chart(chart_id)

    if not chart:
        raise HTTPException(status_code=404, detail=f"Chart not found: {chart_id}")

    try:
        # Resolve the gist SQL
        sql, gist_title, gist_version = resolve_gist_sql(request.gist_id, request.version)

        # Execute a sample query to get schema
        schema, data, row_count, _ = execute_chart_query(
            {"type": "sql", "sql": sql},
            None,
            100,  # Sample limit
        )

        # Categorize columns for auto-configuration
        numeric_types = {"int", "long", "float", "double", "decimal", "numeric", "integer", "bigint", "smallint"}
        numeric_columns = []
        all_columns = []

        for col in schema:
            col_name = col.get("name", "")
            col_type = col.get("type", "").lower()
            all_columns.append(col_name)
            if any(t in col_type for t in numeric_types):
                numeric_columns.append(col_name)

        # Auto-configure axes: X = first column, Y = first numeric (or second column)
        x_field = all_columns[0] if all_columns else None
        y_field = None
        if numeric_columns:
            # Prefer a numeric column that's not the x_field
            y_candidates = [c for c in numeric_columns if c != x_field]
            y_field = y_candidates[0] if y_candidates else (numeric_columns[0] if numeric_columns else None)
        elif len(all_columns) > 1:
            y_field = all_columns[1]

        # Build chart config with auto-populated axes
        from models.bi import ChartUpdate, GistDataSource, ChartConfig

        new_data_source = GistDataSource(
            gist_id=request.gist_id,
            gist_version=gist_version if request.version else None,
            resolved_sql=sql,
        )

        # Create chart config with axes and title from gist
        new_config = ChartConfig(
            title=gist_title,
            x_axis={"field": x_field} if x_field else None,
            y_axis={"field": y_field} if y_field else None,
        )

        update = ChartUpdate(
            name=gist_title,  # Set chart name to gist title
            data_source=new_data_source,
            chart_config=new_config,
        )
        repo.update_chart(chart_id, update)

        return AttachGistResponse(
            chart_id=str(chart_id),
            gist_id=request.gist_id,
            gist_title=gist_title,
            gist_version=gist_version,
            schema_=schema,
            sample_data=data,
            row_count=row_count,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to attach gist: {str(e)}")


@router.get("/charts/{chart_id}/schema", response_model=ChartSchemaResponse)
def get_chart_schema(chart_id: UUID):
    """Get the schema (columns) of a chart's data source for mapping."""
    repo = get_repository()
    chart = repo.get_chart(chart_id)

    if not chart:
        raise HTTPException(status_code=404, detail=f"Chart not found: {chart_id}")

    try:
        # Execute query to get schema
        schema, _, _, _ = execute_chart_query(
            chart.data_source,
            None,
            1,  # Just need schema, not data
        )

        # Categorize columns by type
        numeric_types = {"int", "long", "float", "double", "decimal", "numeric", "integer", "bigint", "smallint"}
        date_types = {"date", "timestamp", "datetime", "time"}

        numeric_columns = []
        category_columns = []
        date_columns = []

        for col in schema:
            col_name = col.get("name", "")
            col_type = col.get("type", "").lower()

            # Check for numeric
            if any(t in col_type for t in numeric_types):
                numeric_columns.append(col_name)
                # Numeric columns can also be used as categories (e.g., year, id)
                category_columns.append(col_name)
            # Check for date/time
            elif any(t in col_type for t in date_types):
                date_columns.append(col_name)
                category_columns.append(col_name)  # Dates can also be categories
            else:
                category_columns.append(col_name)

        return ChartSchemaResponse(
            chart_id=str(chart_id),
            schema_=schema,
            numeric_columns=numeric_columns,
            category_columns=category_columns,
            date_columns=date_columns,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to get schema: {str(e)}")


@router.post("/dashboards/{dashboard_id}/charts/quick", response_model=Chart)
def create_quick_chart(dashboard_id: UUID, request: QuickChartCreate):
    """Create a quick chart (used for drag-drop). Creates empty chart awaiting data source."""
    repo = get_repository()

    # Verify dashboard exists
    if not repo.get_dashboard(dashboard_id):
        raise HTTPException(status_code=404, detail=f"Dashboard not found: {dashboard_id}")

    from models.bi import ChartCreate, SqlDataSource

    # Create chart with placeholder data source
    chart_create = ChartCreate(
        name=f"New {request.chart_type.value.title()} Chart",
        chart_type=request.chart_type,
        data_source=SqlDataSource(sql="-- Drop a saved SQL query here"),
        layout_config=request.position or LayoutConfig(),
    )

    return repo.create_chart(dashboard_id, chart_create)


@router.post("/dashboards/{dashboard_id}/filter-options", response_model=FilterOptionsResponse)
def get_filter_options(
    dashboard_id: UUID,
    request: FilterOptionsRequest,
):
    """Get distinct values for a filter dropdown."""
    repo = get_repository()
    catalog = get_catalog()

    # Verify dashboard exists
    dashboard = repo.get_dashboard(dashboard_id)
    if not dashboard:
        raise HTTPException(status_code=404, detail=f"Dashboard not found: {dashboard_id}")

    # If data_source provided, use it. Otherwise, get from first chart with a valid source
    data_source = request.data_source
    if not data_source:
        charts = repo.list_charts(dashboard_id)
        for chart in charts:
            if chart.data_source and chart.data_source.get("type") in ("sql", "gist"):
                data_source = chart.data_source
                break

    if not data_source:
        return FilterOptionsResponse(field=request.field, options=[], total_count=0)

    try:
        # Build SQL to get distinct values
        source_type = data_source.get("type", "sql")

        if source_type == "gist":
            gist_id = data_source.get("gist_id", "")
            gist_version = data_source.get("gist_version")
            resolved_sql = data_source.get("resolved_sql")
            if resolved_sql:
                base_sql = resolved_sql
            else:
                base_sql, _, _ = resolve_gist_sql(gist_id, gist_version)
        elif source_type == "sql":
            base_sql = data_source.get("sql", "")
        else:
            # Visual builder - use table
            table = data_source.get("table", "")
            base_sql = f"SELECT * FROM {table}"

        # Escape field name
        safe_field = request.field.replace('"', '""')

        # Wrap the base SQL as a subquery and select distinct values
        sql = f'SELECT DISTINCT "{safe_field}" AS value FROM ({base_sql}) sub WHERE "{safe_field}" IS NOT NULL ORDER BY "{safe_field}" LIMIT {request.limit}'

        result = query_sql(catalog, sql)
        options = [row[0] for row in result.to_pylist()]

        return FilterOptionsResponse(
            field=request.field,
            options=options,
            total_count=len(options),
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to get filter options: {str(e)}")


@router.post("/dashboards/{dashboard_id}/execute-all", response_model=ExecuteAllResponse)
def execute_all_charts(
    dashboard_id: UUID,
    filter_values: Optional[dict] = None,
):
    """Execute all charts in a dashboard."""
    repo = get_repository()

    # Get dashboard to access global_filters
    dashboard = repo.get_dashboard(dashboard_id)
    if not dashboard:
        raise HTTPException(status_code=404, detail=f"Dashboard not found: {dashboard_id}")

    # Convert FilterConfig objects to dicts for the filter builder
    global_filters = [f.model_dump() if hasattr(f, 'model_dump') else f for f in dashboard.global_filters]

    charts = repo.list_charts(dashboard_id)
    results = {}

    for chart in charts:
        try:
            schema, data, row_count, _ = execute_chart_query(
                chart.data_source,
                filter_values,
                10000,
                global_filters,
            )
            results[str(chart.id)] = ChartExecuteResponse(
                chart_id=chart.id,
                schema_=schema,
                data=data,
                row_count=row_count,
                cached=False,
                executed_at=datetime.utcnow(),
            )
        except Exception as e:
            # Include error in results
            results[str(chart.id)] = ChartExecuteResponse(
                chart_id=chart.id,
                schema_=[],
                data={},
                row_count=0,
                cached=False,
                executed_at=datetime.utcnow(),
            )

    return ExecuteAllResponse(
        dashboard_id=dashboard_id,
        results=results,
        executed_at=datetime.utcnow(),
    )


# ============================================================================
# Template Endpoints
# ============================================================================


@router.get("/templates", response_model=TemplateListResponse)
def list_templates(
    category: Optional[str] = Query(None, description="Filter by category"),
    tags: Optional[str] = Query(None, description="Comma-separated tags to filter by"),
):
    """List available dashboard templates."""
    repo = get_repository()

    tag_list = tags.split(",") if tags else None
    templates = repo.list_templates(category=category, tags=tag_list)

    return TemplateListResponse(templates=templates, total=len(templates))


@router.get("/templates/{template_id}", response_model=Template)
def get_template(template_id: UUID):
    """Get a template by ID."""
    repo = get_repository()
    template = repo.get_template(template_id)

    if not template:
        raise HTTPException(status_code=404, detail=f"Template not found: {template_id}")

    return template


# ============================================================================
# Health Check
# ============================================================================


@router.get("/health")
def bi_health():
    """Check BI module health."""
    repo = get_repository()
    db_ok = repo.health_check()

    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
    }
