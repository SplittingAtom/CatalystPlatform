"""Pydantic models for Fusion Tables module.

Fusion Tables buffer recent writes in a DuckDB hot tier and periodically
compact them into Iceberg/Parquet files on S3.
"""

import re
from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


class CompactionStrategy(str, Enum):
    """When to trigger automatic compaction."""

    ROW_COUNT = "row_count"
    TIME_BASED = "time_based"
    BOTH = "both"


class CompactionStatus(str, Enum):
    """Status of a compaction run."""

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


# ============================================================================
# Request Models
# ============================================================================


class FusionTableCreate(BaseModel):
    """Request model for creating a Fusion Table."""

    catalog: str = Field(..., min_length=1, max_length=128)
    namespace: str = Field(..., min_length=1, max_length=128)
    table_name: str = Field(..., min_length=1, max_length=128)
    compaction_strategy: CompactionStrategy = Field(default=CompactionStrategy.BOTH)
    row_threshold: int = Field(default=50000, ge=100, le=10_000_000)
    time_threshold_hours: int = Field(default=6, ge=1, le=168)
    target_file_size_mb: int = Field(default=128, ge=1, le=1024)

    @field_validator("catalog", "namespace", "table_name")
    @classmethod
    def validate_identifier(cls, v: str) -> str:
        if not IDENTIFIER_PATTERN.match(v):
            raise ValueError(
                f"Invalid identifier '{v}': must be lowercase, "
                "start with a letter, and contain only letters, numbers, underscores"
            )
        return v


class FusionTableUpdate(BaseModel):
    """Request model for updating Fusion Table compaction settings."""

    compaction_strategy: Optional[CompactionStrategy] = None
    row_threshold: Optional[int] = Field(default=None, ge=100, le=10_000_000)
    time_threshold_hours: Optional[int] = Field(default=None, ge=1, le=168)
    target_file_size_mb: Optional[int] = Field(default=None, ge=1, le=1024)


class IngestRequest(BaseModel):
    """Request model for ingesting rows into the hot tier."""

    rows: list[dict] = Field(..., min_length=1, max_length=10_000)


# ============================================================================
# Response Models
# ============================================================================


class FusionTable(BaseModel):
    """Full response model for a Fusion Table."""

    id: UUID
    catalog_name: str
    namespace: str
    table_name: str
    hot_tier_path: str
    hot_row_count: int
    hot_size_bytes: int
    hot_oldest_timestamp: Optional[datetime] = None
    compaction_strategy: CompactionStrategy
    row_threshold: int
    time_threshold_hours: int
    target_file_size_mb: int
    last_compaction_at: Optional[datetime] = None
    created_by: Optional[UUID] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class FusionTableListResponse(BaseModel):
    """Paginated list response."""

    tables: list[FusionTable]
    total: int
    page: int
    limit: int
    has_more: bool


class IngestResult(BaseModel):
    """Result of an ingestion operation."""

    rows_ingested: int
    hot_row_count: int
    hot_size_bytes: int


class CompactionResult(BaseModel):
    """Result of a compaction operation."""

    rows_compacted: int
    parquet_bytes: int
    duration_ms: int
    status: CompactionStatus


class CompactionHistoryItem(BaseModel):
    """A single compaction history entry."""

    id: UUID
    fusion_table_id: UUID
    started_at: datetime
    completed_at: Optional[datetime] = None
    status: CompactionStatus
    rows_compacted: Optional[int] = None
    parquet_bytes: Optional[int] = None
    parquet_path: Optional[str] = None
    error_message: Optional[str] = None
    duration_ms: Optional[int] = None

    class Config:
        from_attributes = True
