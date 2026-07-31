"""Pydantic models for the Feature Store registry (P1).

Spec: "Feature Store — Offline Registry over Iceberg Tables" (3f95f4fa v0.2).
Entities are named join keys (composite keys first-class, D4); feature views
annotate existing Iceberg tables. Training-dataset models land in P2.

Validation philosophy (D2/D3): hard errors are reserved for correctness
breakers; everything suspicious is a structured warning returned in the
response, never a block.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional, Union
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

NAME_PATTERN = r"^[a-z][a-z0-9_]*$"

# ---------------------------------------------------------------------------
# Shared
# ---------------------------------------------------------------------------


class TableRef(BaseModel):
    """Reference to an Iceberg table.

    ``namespace`` is the dotted catalog-qualified namespace used across
    Catalyst (e.g. ``nyc.taxi``); ``name`` is the bare table name.
    """

    namespace: str = Field(min_length=1)
    name: str = Field(min_length=1)

    @property
    def identifier(self) -> str:
        return f"{self.namespace}.{self.name}"


class FeatureColumn(BaseModel):
    """A feature column selected from the underlying table."""

    name: str = Field(min_length=1)
    description: Optional[str] = None


class ValidationWarning(BaseModel):
    """Non-blocking registration warning (D2: warn loudly, don't reject)."""

    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Entities
# ---------------------------------------------------------------------------


class EntityCreate(BaseModel):
    name: str = Field(pattern=NAME_PATTERN, max_length=128)
    description: Optional[str] = None
    key_columns: list[str] = Field(min_length=1)


class Entity(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    description: Optional[str] = None
    key_columns: list[str]
    created_by: str
    created_at: datetime
    feature_view_count: int = 0


class DatasetSummary(BaseModel):
    """Compact training-dataset row for entity pages."""

    id: UUID
    name: str
    output: dict[str, Any]
    status: str
    row_count: Optional[int] = None
    created_by: str
    created_at: datetime


class EntityDetail(Entity):
    feature_views: list["FeatureViewSummary"] = Field(default_factory=list)
    training_datasets: list[DatasetSummary] = Field(default_factory=list)
    candidate_tables: list[str] = Field(
        default_factory=list,
        description="Unregistered tables whose schema contains every entity "
        "key column — candidates to register (populated on request)",
    )
    candidate_scan_truncated: bool = Field(
        default=False,
        description="True when the candidate scan hit its time budget — "
        "candidate_tables is a partial list (CAT-147)",
    )


class EntityListResponse(BaseModel):
    entities: list[Entity]
    total: int


# ---------------------------------------------------------------------------
# Feature views
# ---------------------------------------------------------------------------


class FeatureViewCreate(BaseModel):
    name: str = Field(pattern=NAME_PATTERN, max_length=128)
    entity: str = Field(min_length=1)
    table: TableRef
    event_time_column: str = Field(min_length=1)
    feature_columns: list[FeatureColumn] = Field(min_length=1)
    ttl_days: Optional[float] = Field(default=None, gt=0)
    description: Optional[str] = None
    owner: Optional[str] = None
    tags: list[str] = Field(default_factory=list)


class FeatureViewUpdate(BaseModel):
    """PATCH body — all optional. Column/event-time changes re-validate."""

    event_time_column: Optional[str] = None
    feature_columns: Optional[list[FeatureColumn]] = Field(default=None, min_length=1)
    ttl_days: Optional[float] = Field(default=None, ge=0)  # 0 clears the TTL
    description: Optional[str] = None
    owner: Optional[str] = None
    tags: Optional[list[str]] = None


class FeatureView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    entity: str
    entity_id: UUID
    key_columns: list[str]
    table: TableRef
    event_time_column: str
    feature_columns: list[FeatureColumn]
    ttl_seconds: Optional[int] = None
    description: Optional[str] = None
    owner: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    online_enabled: bool = False
    created_at: datetime
    updated_at: datetime


class FeatureViewSummary(BaseModel):
    id: UUID
    name: str
    entity: str
    table: TableRef
    event_time_column: str
    feature_column_names: list[str]
    ttl_seconds: Optional[int] = None
    owner: Optional[str] = None


class FeatureViewMutationResponse(BaseModel):
    view: FeatureView
    warnings: list[ValidationWarning] = Field(default_factory=list)


class FeatureViewListResponse(BaseModel):
    views: list[FeatureViewSummary]
    total: int


class FeatureFreshness(BaseModel):
    """Freshness of a feature view — max(event_time) from Iceberg column
    stats (manifest upper bounds), never a table scan."""

    max_event_time: Optional[datetime] = None
    age_seconds: Optional[float] = None
    within_ttl: Optional[bool] = None
    computed_from: str = "column-stats"


class FeatureViewDetail(FeatureView):
    freshness: Optional[FeatureFreshness] = None
    used_by_training_datasets: int = 0


# ---------------------------------------------------------------------------
# Catalog badges
# ---------------------------------------------------------------------------


class TableBadge(BaseModel):
    """One registered table, for catalog-listing badges + entity chips."""

    table: str  # full dotted identifier, e.g. "nyc.taxi.yellowcab2022"
    view_name: str
    entity_name: str


class TableBadgeResponse(BaseModel):
    badges: list[TableBadge]


# ---------------------------------------------------------------------------
# Training datasets (P2)
# ---------------------------------------------------------------------------


class SpineTable(BaseModel):
    """Spine sourced from an existing table."""

    type: Literal["table"] = "table"
    identifier: str = Field(min_length=1, description="catalog.namespace.table")
    timestamp_column: str = Field(min_length=1)


class SpineSQL(BaseModel):
    """Spine produced by a SQL query over catalog tables."""

    type: Literal["sql"] = "sql"
    sql: str = Field(min_length=1)
    timestamp_column: str = Field(min_length=1)


Spine = Union[SpineTable, SpineSQL]


class DatasetViewRef(BaseModel):
    """One feature view selected into a dataset, optionally a column subset."""

    view: str = Field(min_length=1, description="feature view name")
    columns: Optional[list[str]] = Field(
        default=None, description="column subset; None selects all view columns"
    )


class DatasetOutput(BaseModel):
    """Output target — always an Iceberg table (D5)."""

    type: Literal["iceberg"] = "iceberg"
    namespace: str = Field(min_length=1, description="dotted catalog.namespace")
    table: str = Field(min_length=1)

    @property
    def identifier(self) -> str:
        return f"{self.namespace}.{self.table}"


class TrainingDatasetCreate(BaseModel):
    name: str = Field(pattern=NAME_PATTERN, max_length=128)
    spine: Spine = Field(discriminator="type")
    feature_views: list[DatasetViewRef] = Field(min_length=1)
    output: DatasetOutput
    timeout_seconds: Optional[int] = Field(
        default=None, ge=60, le=86_400,
        description="build deadline; defaults to the server-side build timeout",
    )


class TrainingDatasetPreviewRequest(BaseModel):
    """Wizard preview — same generated SQL as the build, hard row cap."""

    spine: Spine = Field(discriminator="type")
    feature_views: list[DatasetViewRef] = Field(min_length=1)
    limit: int = Field(default=100, ge=1, le=500)


class TrainingDataset(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    spine: dict[str, Any]
    feature_view_refs: list[dict[str, Any]]
    snapshot_pins: dict[str, Optional[int]]
    output: dict[str, Any]
    status: str
    row_count: Optional[int] = None
    error_message: Optional[str] = None
    build_job_id: Optional[UUID] = None
    created_by: str
    created_at: datetime
    updated_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class PinHealth(BaseModel):
    """Liveness of one snapshot pin (CAT-141 surfaces this in the UI)."""

    table: str
    snapshot_id: Optional[int] = None
    live: bool


class TrainingDatasetDetail(TrainingDataset):
    build_report: dict[str, Any] = Field(default_factory=dict)
    pin_health: list[PinHealth] = Field(default_factory=list)
    pins_live: Optional[int] = None
    pins_total: Optional[int] = None
    regenerable: Optional[bool] = None


class TrainingDatasetListResponse(BaseModel):
    datasets: list[TrainingDataset]
    total: int


class TrainingDatasetPreviewResponse(BaseModel):
    schema_: list[dict[str, Any]] = Field(serialization_alias="schema")
    data: dict[str, list[Any]]
    row_count: int
    warnings: list[ValidationWarning] = Field(default_factory=list)
    generated_sql: str


EntityDetail.model_rebuild()
