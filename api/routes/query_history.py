"""Query History module API routes."""

import csv
import io
import json
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from api.middleware.auth import get_current_user
from config.settings import get_app_db_uri
from core.query_history_repository import QueryHistoryRepository
from models.auth import CurrentUser
from models.query_history import (
    QueryAnalytics,
    QueryHistoryBulkCreate,
    QueryHistoryCreate,
    QueryHistoryListFilters,
    QueryHistoryListResponse,
    QueryHistoryResponse,
    QueryStatus,
)

router = APIRouter(prefix="/query-history", tags=["QueryHistory"])

# Repository instance (initialized on first use)
_repository: Optional[QueryHistoryRepository] = None


def get_repository() -> QueryHistoryRepository:
    """Get or create the QueryHistory repository instance."""
    global _repository
    if _repository is None:
        connection_string = get_app_db_uri()
        if not connection_string:
            raise HTTPException(
                status_code=500,
                detail="Application database not configured",
            )
        _repository = QueryHistoryRepository(connection_string)
    return _repository


# ============================================================================
# Static routes (must be before /{id} to avoid path conflicts)
# ============================================================================


@router.get("/health")
def query_history_health():
    """Check Query History module health."""
    repo = get_repository()
    db_ok = repo.health_check()
    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
    }


@router.get("/analytics", response_model=QueryAnalytics)
def get_analytics(
    days: int = Query(30, ge=1, le=365, description="Number of days to analyze"),
    user: CurrentUser = Depends(get_current_user),
):
    """Get analytics summary for the current user's query history."""
    repo = get_repository()
    return repo.get_analytics(user.id, days)


@router.get("/export")
def export_history(
    format: str = Query("csv", description="Export format: csv or json"),
    search: Optional[str] = Query(None),
    status: Optional[QueryStatus] = Query(None),
    date_from: Optional[str] = Query(None, alias="dateFrom"),
    date_to: Optional[str] = Query(None, alias="dateTo"),
    min_duration_ms: Optional[int] = Query(None, alias="minDurationMs"),
    max_duration_ms: Optional[int] = Query(None, alias="maxDurationMs"),
    table_filter: Optional[str] = Query(None, alias="tableFilter"),
    backend: Optional[str] = Query(None),
    sort_order: str = Query("desc", alias="sortOrder"),
    user: CurrentUser = Depends(get_current_user),
):
    """Export query history as CSV or JSON."""
    from datetime import datetime as dt

    repo = get_repository()

    filters = QueryHistoryListFilters(
        search=search,
        status=status,
        date_from=dt.fromisoformat(date_from) if date_from else None,
        date_to=dt.fromisoformat(date_to) if date_to else None,
        min_duration_ms=min_duration_ms,
        max_duration_ms=max_duration_ms,
        table_filter=table_filter,
        backend=backend,
        sort_order=sort_order,
    )

    rows = repo.export_all(filters, user.id)

    if format == "json":
        # Serialize datetime and UUID fields
        def serialize(obj):
            if hasattr(obj, "isoformat"):
                return obj.isoformat()
            if isinstance(obj, UUID):
                return str(obj)
            return obj

        json_data = json.dumps(rows, default=serialize, indent=2)
        return StreamingResponse(
            io.BytesIO(json_data.encode()),
            media_type="application/json",
            headers={
                "Content-Disposition": "attachment; filename=query-history.json"
            },
        )

    # CSV format
    output = io.StringIO()
    if rows:
        fieldnames = [
            "id", "sql", "status", "row_count", "duration_ms",
            "error_message", "backend", "tables_referenced",
            "executed_at", "created_at",
        ]
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            csv_row = {}
            for key in fieldnames:
                val = row.get(key)
                if isinstance(val, list):
                    csv_row[key] = ";".join(str(v) for v in val)
                elif hasattr(val, "isoformat"):
                    csv_row[key] = val.isoformat()
                elif isinstance(val, UUID):
                    csv_row[key] = str(val)
                else:
                    csv_row[key] = val
            writer.writerow(csv_row)

    return StreamingResponse(
        io.BytesIO(output.getvalue().encode()),
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=query-history.csv"
        },
    )


# ============================================================================
# CRUD endpoints
# ============================================================================


@router.post("", response_model=QueryHistoryResponse, status_code=201)
def record_query(
    item: QueryHistoryCreate,
    user: CurrentUser = Depends(get_current_user),
):
    """Record a single query execution."""
    repo = get_repository()
    return repo.create(item, user.id)


@router.post("/bulk", status_code=201)
def bulk_import(
    bulk: QueryHistoryBulkCreate,
    user: CurrentUser = Depends(get_current_user),
):
    """Bulk import query history entries (for migration from localStorage)."""
    repo = get_repository()
    count = repo.bulk_create(bulk.items, user.id)
    return {"success": True, "imported": count}


@router.get("", response_model=QueryHistoryListResponse)
def list_history(
    search: Optional[str] = Query(None),
    status: Optional[QueryStatus] = Query(None),
    date_from: Optional[str] = Query(None, alias="dateFrom"),
    date_to: Optional[str] = Query(None, alias="dateTo"),
    min_duration_ms: Optional[int] = Query(None, alias="minDurationMs"),
    max_duration_ms: Optional[int] = Query(None, alias="maxDurationMs"),
    table_filter: Optional[str] = Query(None, alias="tableFilter"),
    backend: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    sort_by: str = Query("executed_at", alias="sortBy"),
    sort_order: str = Query("desc", alias="sortOrder"),
    user: CurrentUser = Depends(get_current_user),
):
    """List query history with filters and pagination."""
    from datetime import datetime as dt

    repo = get_repository()

    filters = QueryHistoryListFilters(
        search=search,
        status=status,
        date_from=dt.fromisoformat(date_from) if date_from else None,
        date_to=dt.fromisoformat(date_to) if date_to else None,
        min_duration_ms=min_duration_ms,
        max_duration_ms=max_duration_ms,
        table_filter=table_filter,
        backend=backend,
        page=page,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
    )

    return repo.list(filters, user.id)


@router.get("/{entry_id}", response_model=QueryHistoryResponse)
def get_entry(
    entry_id: UUID,
    user: CurrentUser = Depends(get_current_user),
):
    """Get a single query history entry."""
    repo = get_repository()
    entry = repo.get(entry_id, user.id)
    if not entry:
        raise HTTPException(status_code=404, detail="History entry not found")
    return entry


@router.delete("/{entry_id}")
def delete_entry(
    entry_id: UUID,
    user: CurrentUser = Depends(get_current_user),
):
    """Delete a single query history entry."""
    repo = get_repository()
    if not repo.delete(entry_id, user.id):
        raise HTTPException(status_code=404, detail="History entry not found")
    return {"success": True, "message": f"Entry {entry_id} deleted"}


@router.delete("")
def clear_all_history(
    confirm: bool = Query(False, description="Must be true to clear all history"),
    user: CurrentUser = Depends(get_current_user),
):
    """Clear all query history for the current user."""
    if not confirm:
        raise HTTPException(
            status_code=400,
            detail="Set confirm=true to clear all history",
        )
    repo = get_repository()
    count = repo.clear_all(user.id)
    return {"success": True, "deleted": count}
