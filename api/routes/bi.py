"""BI (Business Intelligence) module API routes."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Header, Query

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


def execute_chart_query(data_source: dict, filter_values: Optional[dict] = None, limit: int = 10000) -> tuple[list, dict, int, str]:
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

    # Apply filter values if provided
    if filter_values:
        for key, value in filter_values.items():
            if value is not None:
                # Simple placeholder replacement
                placeholder = f":{key}"
                if isinstance(value, str):
                    sql = sql.replace(placeholder, f"'{value}'")
                else:
                    sql = sql.replace(placeholder, str(value))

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
def execute_chart(chart_id: UUID, request: ChartExecuteRequest):
    """Execute a chart's query and return the data."""
    repo = get_repository()
    chart = repo.get_chart(chart_id)

    if not chart:
        raise HTTPException(status_code=404, detail=f"Chart not found: {chart_id}")

    try:
        schema, data, row_count, _ = execute_chart_query(
            chart.data_source,
            request.filter_values,
            request.limit,
        )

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


@router.post("/dashboards/{dashboard_id}/execute-all", response_model=ExecuteAllResponse)
def execute_all_charts(
    dashboard_id: UUID,
    filter_values: Optional[dict] = None,
):
    """Execute all charts in a dashboard."""
    repo = get_repository()

    # Verify dashboard exists
    if not repo.get_dashboard(dashboard_id):
        raise HTTPException(status_code=404, detail=f"Dashboard not found: {dashboard_id}")

    charts = repo.list_charts(dashboard_id)
    results = {}

    for chart in charts:
        try:
            schema, data, row_count, _ = execute_chart_query(
                chart.data_source,
                filter_values,
                10000,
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
