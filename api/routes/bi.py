"""BI (Business Intelligence) module API routes."""

import os
from datetime import datetime
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Header, Query
from pydantic import BaseModel

from core.bi_repository import BiRepository
from core.catalog import Catalog
from core.query import query_sql, sanitize_for_json
from models.bi import (
    Chart,
    ChartCreate,
    ChartExecuteRequest,
    ChartExecuteResponse,
    ChartPreviewRequest,
    ChartPreviewResponse,
    ChartUpdate,
    Dashboard,
    DashboardCreate,
    DashboardListResponse,
    DashboardUpdate,
    DashboardVersion,
    DuplicateDashboardRequest,
    ExecuteAllResponse,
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
        # Build connection string from environment
        host = os.getenv("CATALOG_PG_HOST", "localhost")
        port = os.getenv("CATALOG_PG_PORT", "5432")
        database = os.getenv("CATALOG_PG_DATABASE", "iceberg_catalog")
        user = os.getenv("CATALOG_PG_USER", "catalyst")
        password = os.getenv("CATALOG_PG_PASSWORD", "catalyst_secret")
        connection_string = f"postgresql://{user}:{password}@{host}:{port}/{database}"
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


def execute_chart_query(data_source: dict, filter_values: Optional[dict] = None, limit: int = 10000) -> tuple[list, dict, int, str]:
    """Execute a chart's data source query and return schema, data, row_count, and SQL."""
    catalog = get_catalog()

    # Get SQL from data source
    source_type = data_source.get("type", "sql")

    if source_type == "sql":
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
