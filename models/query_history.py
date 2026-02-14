"""Pydantic models for the Query History module."""

from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field


class QueryStatus(str, Enum):
    """Query execution status."""

    SUCCESS = "success"
    ERROR = "error"


class QueryHistoryCreate(BaseModel):
    """Request model for recording a query execution."""

    sql: str = Field(..., min_length=1)
    status: QueryStatus = QueryStatus.SUCCESS
    row_count: Optional[int] = Field(None, alias="rowCount")
    duration_ms: Optional[int] = Field(None, alias="durationMs")
    error_message: Optional[str] = Field(None, alias="errorMessage")
    backend: str = "duckdb"
    tables_referenced: list[str] = Field(default_factory=list, alias="tablesReferenced")
    executed_at: Optional[datetime] = Field(None, alias="executedAt")

    class Config:
        populate_by_name = True


class QueryHistoryResponse(BaseModel):
    """Response model for a single query history entry."""

    id: UUID
    user_id: UUID
    sql: str
    status: QueryStatus
    row_count: Optional[int] = None
    duration_ms: Optional[int] = None
    error_message: Optional[str] = None
    backend: str = "duckdb"
    tables_referenced: list[str] = []
    executed_at: datetime
    created_at: datetime

    class Config:
        from_attributes = True


class QueryHistoryListFilters(BaseModel):
    """Filters for listing query history."""

    search: Optional[str] = None
    status: Optional[QueryStatus] = None
    date_from: Optional[datetime] = Field(None, alias="dateFrom")
    date_to: Optional[datetime] = Field(None, alias="dateTo")
    min_duration_ms: Optional[int] = Field(None, alias="minDurationMs")
    max_duration_ms: Optional[int] = Field(None, alias="maxDurationMs")
    table_filter: Optional[str] = Field(None, alias="tableFilter")
    backend: Optional[str] = None
    page: int = Field(1, ge=1)
    limit: int = Field(50, ge=1, le=200)
    sort_by: str = Field("executed_at", alias="sortBy")
    sort_order: str = Field("desc", alias="sortOrder")

    class Config:
        populate_by_name = True


class QueryHistoryListResponse(BaseModel):
    """Paginated list response for query history."""

    items: list[QueryHistoryResponse]
    total: int
    page: int
    limit: int
    has_more: bool


class QueryHistoryBulkCreate(BaseModel):
    """Request model for bulk importing history entries."""

    items: list[QueryHistoryCreate] = Field(..., max_length=200)


class QueryFrequencyItem(BaseModel):
    """A frequently executed query."""

    sql: str
    execution_count: int
    last_executed: datetime
    avg_duration_ms: Optional[float] = None


class DailyQueryCount(BaseModel):
    """Query count for a single day."""

    date: str
    count: int


class QueryAnalytics(BaseModel):
    """Analytics summary for query history."""

    total_queries: int
    success_count: int
    error_count: int
    avg_duration_ms: Optional[float] = None
    most_frequent: list[QueryFrequencyItem] = []
    slowest: list[QueryHistoryResponse] = []
    queries_per_day: list[DailyQueryCount] = []
