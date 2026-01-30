"""Analytics module API routes.

Provides endpoints for:
- Query caching management
- Dashboard/chart sharing
- CSV/Excel exports
- Dashboard permissions (GBAC)
"""

import logging
import os
from datetime import datetime, timedelta
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Header, Query, Response
from fastapi.responses import StreamingResponse
import io

from config.settings import get_app_db_uri
from core.analytics_cache import AnalyticsQueryCache, get_analytics_cache
from core.analytics_export import (
    export_to_csv,
    export_to_excel,
    generate_filename,
    get_content_type,
)
from core.analytics_repository import AnalyticsRepository
from core.bi_repository import BiRepository
from models.analytics import (
    AnalyticsEventType,
    CacheInvalidateRequest,
    CacheInvalidateResponse,
    CacheStats,
    DashboardAccessLevel,
    DashboardPermission,
    DashboardPermissionsResponse,
    DashboardPermissionUpdate,
    ExportFormat,
    ExportRequest,
    ShareAccessType,
    ShareLink,
    ShareLinkCreate,
    ShareLinkVerifyRequest,
    ShareLinkVerifyResponse,
    SharedContent,
    UsageStats,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/analytics", tags=["Analytics"])

# Repository instances (initialized on first use)
_analytics_repository: Optional[AnalyticsRepository] = None
_bi_repository: Optional[BiRepository] = None
_cache: Optional[AnalyticsQueryCache] = None


def get_analytics_repository() -> AnalyticsRepository:
    """Get or create the analytics repository instance."""
    global _analytics_repository
    if _analytics_repository is None:
        connection_string = get_app_db_uri()
        if not connection_string:
            raise HTTPException(
                status_code=500,
                detail="Application database not configured",
            )
        _analytics_repository = AnalyticsRepository(connection_string)
    return _analytics_repository


def get_bi_repository() -> BiRepository:
    """Get or create the BI repository instance."""
    global _bi_repository
    if _bi_repository is None:
        connection_string = get_app_db_uri()
        if not connection_string:
            raise HTTPException(
                status_code=500,
                detail="Application database not configured",
            )
        _bi_repository = BiRepository(connection_string)
    return _bi_repository


def get_cache() -> AnalyticsQueryCache:
    """Get or create the analytics cache instance."""
    global _cache
    if _cache is None:
        repo = get_analytics_repository()
        _cache = get_analytics_cache(repo)
    return _cache


def get_session_or_user_id(x_session_id: Optional[str] = None) -> str:
    """Get session ID or return anonymous identifier."""
    if x_session_id:
        return f"session:{x_session_id}"
    return "anon:default"


def get_share_base_url() -> str:
    """Get the base URL for share links."""
    # Use environment variable or default to localhost
    ui_url = os.getenv("UI_BASE_URL", "http://localhost:3000")
    return f"{ui_url}/share"


# ============================================================================
# Cache Management Endpoints
# ============================================================================


@router.get("/cache/stats", response_model=CacheStats)
def get_cache_stats():
    """Get cache statistics."""
    cache = get_cache()
    stats = cache.get_stats()
    return CacheStats(**stats)


@router.post("/cache/invalidate", response_model=CacheInvalidateResponse)
def invalidate_cache(request: CacheInvalidateRequest):
    """Invalidate cache entries.

    Invalidate by:
    - tables: List of table identifiers
    - dashboard_id: All entries for a dashboard
    - chart_id: All entries for a chart
    """
    cache = get_cache()
    count = 0

    if request.tables:
        count += cache.invalidate_by_tables(request.tables)

    if request.dashboard_id:
        count += cache.invalidate_by_dashboard(request.dashboard_id)

    if request.chart_id:
        count += cache.invalidate_by_chart(request.chart_id)

    return CacheInvalidateResponse(
        invalidated_count=count,
        message=f"Invalidated {count} cache entries",
    )


@router.delete("/cache/clear")
def clear_cache():
    """Clear all cache entries."""
    cache = get_cache()
    count = cache.clear_all()

    return {
        "success": True,
        "cleared_count": count,
        "message": f"Cleared {count} cache entries",
    }


@router.post("/cache/cleanup")
def cleanup_expired_cache():
    """Clean up expired cache entries."""
    cache = get_cache()
    count = cache.cleanup_expired()

    return {
        "success": True,
        "cleaned_count": count,
        "message": f"Cleaned up {count} expired entries",
    }


# ============================================================================
# Share Link Endpoints
# ============================================================================


@router.post("/share", response_model=ShareLink)
def create_share_link(
    request: ShareLinkCreate,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Create a share link for a dashboard or chart."""
    repo = get_analytics_repository()
    bi_repo = get_bi_repository()
    created_by = get_session_or_user_id(x_session_id)

    # Validate that either dashboard_id or chart_id is provided
    if not request.dashboard_id and not request.chart_id:
        raise HTTPException(
            status_code=400,
            detail="Either dashboard_id or chart_id is required",
        )

    # Verify dashboard/chart exists
    if request.dashboard_id:
        dashboard = bi_repo.get_dashboard(request.dashboard_id)
        if not dashboard:
            raise HTTPException(
                status_code=404,
                detail=f"Dashboard not found: {request.dashboard_id}",
            )

    if request.chart_id:
        chart = bi_repo.get_chart(request.chart_id)
        if not chart:
            raise HTTPException(
                status_code=404,
                detail=f"Chart not found: {request.chart_id}",
            )

    share_link = repo.create_share_link(
        dashboard_id=request.dashboard_id,
        chart_id=request.chart_id,
        access_type=request.access_type,
        password=request.password,
        expires_at=request.expires_at,
        allowed_filters=request.allowed_filters,
        created_by=created_by,
    )

    # Add URL
    share_link.url = f"{get_share_base_url()}/{share_link.token}"

    # Log usage
    repo.log_usage(
        event_type=AnalyticsEventType.SHARE_CREATE,
        dashboard_id=request.dashboard_id,
        chart_id=request.chart_id,
        user_id=created_by,
        metadata={"access_type": request.access_type.value},
    )

    return share_link


@router.get("/share/{token}")
def get_shared_content(
    token: str,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Get shared dashboard or chart content.

    This is a public endpoint that returns content for valid share links.
    If the link requires a password, returns a 403 with has_password=true.
    """
    repo = get_analytics_repository()
    bi_repo = get_bi_repository()

    share_link = repo.get_share_link_by_token(token)
    if not share_link:
        raise HTTPException(status_code=404, detail="Share link not found")

    # Check expiration
    if share_link.expires_at and share_link.expires_at < datetime.utcnow():
        raise HTTPException(status_code=410, detail="Share link has expired")

    # Check password
    if share_link.has_password:
        raise HTTPException(
            status_code=403,
            detail={
                "message": "Password required",
                "has_password": True,
            },
        )

    # Increment view count
    repo.increment_share_view_count(token)

    # Get content
    result: dict = {
        "dashboard": None,
        "chart": None,
        "charts": [],
        "access_type": share_link.access_type.value,
        "allowed_filters": share_link.allowed_filters,
    }

    if share_link.dashboard_id:
        dashboard = bi_repo.get_dashboard(share_link.dashboard_id)
        if dashboard:
            result["dashboard"] = dashboard.model_dump()
            charts = bi_repo.list_charts(share_link.dashboard_id)
            result["charts"] = [c.model_dump() for c in charts]

    if share_link.chart_id:
        chart = bi_repo.get_chart(share_link.chart_id)
        if chart:
            result["chart"] = chart.model_dump()

    # Log usage
    session_id = get_session_or_user_id(x_session_id)
    repo.log_usage(
        event_type=AnalyticsEventType.SHARE_VIEW,
        dashboard_id=share_link.dashboard_id,
        chart_id=share_link.chart_id,
        session_id=session_id,
        metadata={"token": token[:8]},
    )

    return result


@router.post("/share/{token}/charts/{chart_id}/execute")
def execute_shared_chart(
    token: str,
    chart_id: UUID,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Execute a chart's query for a shared dashboard/chart.

    This is a public endpoint that allows executing charts that are part of a valid share link.
    """
    from api.routes.bi import execute_chart_query

    repo = get_analytics_repository()
    bi_repo = get_bi_repository()

    # Validate share link
    share_link = repo.get_share_link_by_token(token)
    if not share_link:
        raise HTTPException(status_code=404, detail="Share link not found")

    # Check expiration
    if share_link.expires_at and share_link.expires_at < datetime.utcnow():
        raise HTTPException(status_code=410, detail="Share link has expired")

    # Check password (if protected, don't allow execution without verification)
    if share_link.has_password:
        raise HTTPException(
            status_code=403,
            detail="Password verification required",
        )

    # Verify chart belongs to the shared dashboard or is the shared chart
    chart = bi_repo.get_chart(chart_id)
    if not chart:
        raise HTTPException(status_code=404, detail="Chart not found")

    # Check that the chart belongs to the shared content
    if share_link.dashboard_id:
        if str(chart.dashboard_id) != str(share_link.dashboard_id):
            raise HTTPException(status_code=403, detail="Chart not part of shared dashboard")
    elif share_link.chart_id:
        if str(chart_id) != str(share_link.chart_id):
            raise HTTPException(status_code=403, detail="Chart not shared")
    else:
        raise HTTPException(status_code=403, detail="Invalid share link")

    # Execute the chart query
    try:
        schema, data, row_count, sql = execute_chart_query(
            chart.data_source,
            filter_values=None,
            limit=10000,
        )
    except Exception as e:
        logger.error(f"Failed to execute shared chart {chart_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")

    return {
        "chart_id": str(chart_id),
        "schema": schema,
        "data": data,
        "row_count": row_count,
        "cached": False,
        "executed_at": datetime.utcnow().isoformat(),
    }


@router.post("/share/{token}/verify", response_model=ShareLinkVerifyResponse)
def verify_share_link_password(token: str, request: ShareLinkVerifyRequest):
    """Verify password for a protected share link."""
    repo = get_analytics_repository()

    share_link = repo.get_share_link_by_token(token)
    if not share_link:
        raise HTTPException(status_code=404, detail="Share link not found")

    # Check expiration
    if share_link.expires_at and share_link.expires_at < datetime.utcnow():
        raise HTTPException(status_code=410, detail="Share link has expired")

    # Verify password
    if not repo.verify_share_link_password(token, request.password):
        return ShareLinkVerifyResponse(valid=False)

    return ShareLinkVerifyResponse(
        valid=True,
        access_type=share_link.access_type,
        dashboard_id=share_link.dashboard_id,
        chart_id=share_link.chart_id,
        allowed_filters=share_link.allowed_filters,
    )


@router.delete("/share/{link_id}")
def delete_share_link(
    link_id: UUID,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Revoke/delete a share link."""
    repo = get_analytics_repository()

    if not repo.delete_share_link(link_id):
        raise HTTPException(status_code=404, detail="Share link not found")

    return {"success": True, "message": "Share link deleted"}


@router.get("/share/dashboard/{dashboard_id}/links", response_model=list[ShareLink])
def list_dashboard_share_links(
    dashboard_id: UUID,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """List all share links for a dashboard."""
    repo = get_analytics_repository()
    bi_repo = get_bi_repository()

    # Verify dashboard exists
    if not bi_repo.get_dashboard(dashboard_id):
        raise HTTPException(status_code=404, detail="Dashboard not found")

    links = repo.list_share_links_for_dashboard(dashboard_id)

    # Add URLs
    base_url = get_share_base_url()
    for link in links:
        link.url = f"{base_url}/{link.token}"

    return links


# ============================================================================
# Export Endpoints
# ============================================================================


@router.post("/export/csv")
def export_csv(
    request: ExportRequest,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Export dashboard or chart data to CSV."""
    repo = get_analytics_repository()
    bi_repo = get_bi_repository()

    # Import here to avoid circular import
    from api.routes.bi import execute_chart_query

    if request.chart_id:
        # Export single chart
        chart = bi_repo.get_chart(request.chart_id)
        if not chart:
            raise HTTPException(status_code=404, detail="Chart not found")

        try:
            schema, data, row_count, _ = execute_chart_query(
                chart.data_source,
                request.filter_values,
                limit=100000,
            )
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Query failed: {str(e)}")

        filename = generate_filename(
            chart.name,
            "csv",
            request.filter_values if request.include_filters else None,
        )
        csv_data = export_to_csv(data, schema)

        # Log usage
        repo.log_usage(
            event_type=AnalyticsEventType.EXPORT_CSV,
            chart_id=request.chart_id,
            user_id=get_session_or_user_id(x_session_id),
            metadata={"rows": row_count},
        )

        return StreamingResponse(
            io.BytesIO(csv_data),
            media_type="text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )

    elif request.dashboard_id:
        # Export all charts in dashboard
        dashboard = bi_repo.get_dashboard(request.dashboard_id)
        if not dashboard:
            raise HTTPException(status_code=404, detail="Dashboard not found")

        charts = bi_repo.list_charts(request.dashboard_id)
        if not charts:
            raise HTTPException(status_code=400, detail="Dashboard has no charts")

        # For now, export first chart (TODO: multi-sheet support)
        chart = charts[0]
        try:
            schema, data, row_count, _ = execute_chart_query(
                chart.data_source,
                request.filter_values,
                limit=100000,
            )
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Query failed: {str(e)}")

        filename = generate_filename(
            dashboard.name,
            "csv",
            request.filter_values if request.include_filters else None,
        )
        csv_data = export_to_csv(data, schema)

        # Log usage
        repo.log_usage(
            event_type=AnalyticsEventType.EXPORT_CSV,
            dashboard_id=request.dashboard_id,
            user_id=get_session_or_user_id(x_session_id),
            metadata={"rows": row_count},
        )

        return StreamingResponse(
            io.BytesIO(csv_data),
            media_type="text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )

    raise HTTPException(
        status_code=400,
        detail="Either dashboard_id or chart_id is required",
    )


@router.post("/export/excel")
def export_excel(
    request: ExportRequest,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Export dashboard or chart data to Excel."""
    repo = get_analytics_repository()
    bi_repo = get_bi_repository()

    # Import here to avoid circular import
    from api.routes.bi import execute_chart_query

    if request.chart_id:
        # Export single chart
        chart = bi_repo.get_chart(request.chart_id)
        if not chart:
            raise HTTPException(status_code=404, detail="Chart not found")

        try:
            schema, data, row_count, _ = execute_chart_query(
                chart.data_source,
                request.filter_values,
                limit=100000,
            )
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Query failed: {str(e)}")

        filename = generate_filename(
            chart.name,
            "excel",
            request.filter_values if request.include_filters else None,
        )

        metadata = {
            "Chart": chart.name,
            "Exported": datetime.utcnow().isoformat(),
            "Rows": row_count,
        }
        if request.filter_values:
            metadata["Filters"] = str(request.filter_values)

        try:
            excel_data = export_to_excel(data, schema, sheet_name=chart.name[:31], metadata=metadata)
        except ImportError as e:
            raise HTTPException(status_code=500, detail=str(e))

        # Log usage
        repo.log_usage(
            event_type=AnalyticsEventType.EXPORT_EXCEL,
            chart_id=request.chart_id,
            user_id=get_session_or_user_id(x_session_id),
            metadata={"rows": row_count},
        )

        return StreamingResponse(
            io.BytesIO(excel_data),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )

    elif request.dashboard_id:
        # Export all charts in dashboard
        dashboard = bi_repo.get_dashboard(request.dashboard_id)
        if not dashboard:
            raise HTTPException(status_code=404, detail="Dashboard not found")

        charts = bi_repo.list_charts(request.dashboard_id)
        if not charts:
            raise HTTPException(status_code=400, detail="Dashboard has no charts")

        # For simplicity, export first chart (TODO: multi-sheet support)
        chart = charts[0]
        try:
            schema, data, row_count, _ = execute_chart_query(
                chart.data_source,
                request.filter_values,
                limit=100000,
            )
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Query failed: {str(e)}")

        filename = generate_filename(
            dashboard.name,
            "excel",
            request.filter_values if request.include_filters else None,
        )

        metadata = {
            "Dashboard": dashboard.name,
            "Exported": datetime.utcnow().isoformat(),
            "Rows": row_count,
        }
        if request.filter_values:
            metadata["Filters"] = str(request.filter_values)

        try:
            excel_data = export_to_excel(data, schema, sheet_name="Data", metadata=metadata)
        except ImportError as e:
            raise HTTPException(status_code=500, detail=str(e))

        # Log usage
        repo.log_usage(
            event_type=AnalyticsEventType.EXPORT_EXCEL,
            dashboard_id=request.dashboard_id,
            user_id=get_session_or_user_id(x_session_id),
            metadata={"rows": row_count},
        )

        return StreamingResponse(
            io.BytesIO(excel_data),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )

    raise HTTPException(
        status_code=400,
        detail="Either dashboard_id or chart_id is required",
    )


# ============================================================================
# Dashboard Permission Endpoints
# ============================================================================


@router.get("/dashboards/{dashboard_id}/permissions", response_model=DashboardPermissionsResponse)
def get_dashboard_permissions(
    dashboard_id: UUID,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Get permissions for a dashboard."""
    repo = get_analytics_repository()
    bi_repo = get_bi_repository()

    dashboard = bi_repo.get_dashboard(dashboard_id)
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    permissions = repo.get_dashboard_permissions(dashboard_id)

    return DashboardPermissionsResponse(
        dashboard_id=dashboard_id,
        is_public=dashboard.is_public,
        owner_id=dashboard.owner_id,
        permissions=permissions,
    )


@router.put("/dashboards/{dashboard_id}/permissions", response_model=DashboardPermissionsResponse)
def update_dashboard_permissions(
    dashboard_id: UUID,
    request: DashboardPermissionUpdate,
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Update permissions for a dashboard."""
    repo = get_analytics_repository()
    bi_repo = get_bi_repository()
    user_id = get_session_or_user_id(x_session_id)

    dashboard = bi_repo.get_dashboard(dashboard_id)
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    # Update is_public if provided
    if request.is_public is not None:
        from models.bi import DashboardUpdate
        bi_repo.update_dashboard(
            dashboard_id,
            DashboardUpdate(is_public=request.is_public),
            changed_by=user_id,
        )
        dashboard = bi_repo.get_dashboard(dashboard_id)

    # Update group permissions
    permissions = []
    if request.permissions:
        permissions = repo.set_dashboard_permissions(
            dashboard_id,
            request.permissions,
            granted_by=user_id,
        )

    return DashboardPermissionsResponse(
        dashboard_id=dashboard_id,
        is_public=dashboard.is_public if dashboard else False,
        owner_id=dashboard.owner_id if dashboard else "",
        permissions=permissions,
    )


# ============================================================================
# Usage Statistics Endpoints
# ============================================================================


@router.get("/usage/stats", response_model=UsageStats)
def get_usage_stats(
    days: int = Query(7, ge=1, le=90, description="Number of days to include"),
    x_session_id: Optional[str] = Header(None, alias="X-Session-ID"),
):
    """Get usage statistics for the analytics module."""
    repo = get_analytics_repository()

    period_end = datetime.utcnow()
    period_start = period_end - timedelta(days=days)

    stats = repo.get_usage_stats(period_start, period_end)
    return UsageStats(**stats)


# ============================================================================
# Health Check
# ============================================================================


@router.get("/health")
def analytics_health():
    """Check analytics module health."""
    repo = get_analytics_repository()
    cache = get_cache()

    db_ok = repo.health_check()
    cache_stats = cache.get_stats()

    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
        "cache": {
            "available": cache_stats["valkey_available"],
            "memory_used": cache_stats.get("valkey_memory_used"),
        },
    }
