# Iceberg Core Features Implementation Spec

> Implementation specification for Partitioning, Time Travel, and Schema Evolution in Catalyst

## Overview

This document specifies the implementation of three critical Apache Iceberg features:

| Feature | Priority | Effort | Impact |
|---------|----------|--------|--------|
| **1. Partitioning** | High | Medium | Query performance, storage optimization |
| **2. Time Travel** | High | Low | Audit, recovery, historical analysis |
| **3. Schema Evolution** | High | Medium | Data governance, agility |

### Dependencies

- PyIceberg >= 0.6.0 (already installed)
- No new external dependencies required

---

## Feature 1: Partitioning

### Current State

The `partition_by` field exists in the model but is **never used**:

```python
# models/catalog.py (line 49)
@dataclass
class Table:
    partition_by: list[str] = field(default_factory=list)  # UNUSED!

# core/catalog.py (line 270-274) - partition_spec not passed
target_catalog.create_table(
    identifier=full_name,
    schema=schema,
    properties=properties,
    # Missing: partition_spec=...  <-- THE GAP
)
```

### Iceberg Partition Transforms

| Transform | Syntax | Description | Example |
|-----------|--------|-------------|---------|
| `identity` | `col` | Exact value | `country` |
| `year` | `year(col)` | Extract year | `year(created_at)` |
| `month` | `month(col)` | Extract year-month | `month(created_at)` |
| `day` | `day(col)` | Extract year-month-day | `day(event_time)` |
| `hour` | `hour(col)` | Extract year-month-day-hour | `hour(event_time)` |
| `bucket` | `bucket(N, col)` | Hash into N buckets | `bucket(16, user_id)` |
| `truncate` | `truncate(W, col)` | Truncate to width W | `truncate(10, zip_code)` |

### Data Model Changes

#### models/catalog.py

```python
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Union
import re


class PartitionTransform(str, Enum):
    """Supported partition transform types."""
    IDENTITY = "identity"
    YEAR = "year"
    MONTH = "month"
    DAY = "day"
    HOUR = "hour"
    BUCKET = "bucket"
    TRUNCATE = "truncate"


@dataclass
class PartitionField:
    """Defines a partition field with transform.

    Examples:
        PartitionField("country")  # identity partition
        PartitionField("created_at", transform="year")
        PartitionField("user_id", transform="bucket", transform_arg=16)
        PartitionField("zip_code", transform="truncate", transform_arg=5)
    """
    source_column: str
    transform: PartitionTransform = PartitionTransform.IDENTITY
    transform_arg: Optional[int] = None  # For bucket(N) and truncate(W)
    name: Optional[str] = None  # Partition field name (defaults to source_column)

    def __post_init__(self):
        # Validate transform_arg is provided for bucket/truncate
        if self.transform in (PartitionTransform.BUCKET, PartitionTransform.TRUNCATE):
            if self.transform_arg is None or self.transform_arg < 1:
                raise ValueError(
                    f"{self.transform.value} transform requires a positive integer argument"
                )
        # Set default name if not provided
        if self.name is None:
            if self.transform == PartitionTransform.IDENTITY:
                self.name = self.source_column
            else:
                self.name = f"{self.source_column}_{self.transform.value}"

    def to_spec_string(self) -> str:
        """Convert to human-readable spec string for API responses."""
        if self.transform == PartitionTransform.IDENTITY:
            return self.source_column
        elif self.transform in (PartitionTransform.BUCKET, PartitionTransform.TRUNCATE):
            return f"{self.transform.value}({self.transform_arg}, {self.source_column})"
        else:
            return f"{self.transform.value}({self.source_column})"

    @classmethod
    def from_string(cls, spec: str) -> "PartitionField":
        """Parse a partition spec string.

        Supports:
            "country"                    -> identity(country)
            "year(created_at)"           -> year transform
            "bucket(16, user_id)"        -> bucket transform with N=16
            "truncate(5, zip_code)"      -> truncate transform with W=5
        """
        spec = spec.strip()

        # Check for transform function pattern: func(args)
        match = re.match(r'^(\w+)\((.+)\)$', spec)
        if match:
            transform_name = match.group(1).lower()
            args = match.group(2)

            try:
                transform = PartitionTransform(transform_name)
            except ValueError:
                raise ValueError(f"Unknown partition transform: {transform_name}")

            if transform in (PartitionTransform.BUCKET, PartitionTransform.TRUNCATE):
                # Parse: N, column_name
                parts = [p.strip() for p in args.split(",")]
                if len(parts) != 2:
                    raise ValueError(
                        f"{transform_name} requires format: {transform_name}(N, column)"
                    )
                try:
                    transform_arg = int(parts[0])
                except ValueError:
                    raise ValueError(f"First argument to {transform_name} must be an integer")
                return cls(
                    source_column=parts[1],
                    transform=transform,
                    transform_arg=transform_arg
                )
            else:
                # Temporal transforms: year(col), month(col), etc.
                return cls(source_column=args.strip(), transform=transform)
        else:
            # Simple column name -> identity transform
            return cls(source_column=spec, transform=PartitionTransform.IDENTITY)


@dataclass
class Table:
    """Represents an Iceberg table."""

    name: str
    fields: list[Field] = field(default_factory=list)
    description: Optional[str] = None
    # CHANGED: from list[str] to list[PartitionField]
    partition_by: list[PartitionField] = field(default_factory=list)

    def __post_init__(self):
        validate_name(self.name, "Table")
        # Convert string partition specs to PartitionField objects
        if self.partition_by:
            converted = []
            for p in self.partition_by:
                if isinstance(p, str):
                    converted.append(PartitionField.from_string(p))
                elif isinstance(p, PartitionField):
                    converted.append(p)
                else:
                    raise ValueError(f"Invalid partition spec: {p}")
            self.partition_by = converted
```

### Core Implementation

#### core/catalog.py

Add partition spec building and wire to table creation:

```python
from pyiceberg.partitioning import PartitionSpec, PartitionField as IcebergPartitionField
from pyiceberg.transforms import (
    IdentityTransform,
    YearTransform,
    MonthTransform,
    DayTransform,
    HourTransform,
    BucketTransform,
    TruncateTransform,
)

from models.catalog import PartitionField, PartitionTransform


class Catalog:
    # ... existing code ...

    def _build_partition_spec(
        self,
        table: Table,
        schema: Schema
    ) -> Optional[PartitionSpec]:
        """Build PyIceberg PartitionSpec from Table model.

        Args:
            table: Table model with partition_by fields
            schema: Iceberg Schema (needed for field IDs)

        Returns:
            PartitionSpec or None if no partitions defined
        """
        if not table.partition_by:
            return None

        # Build field name to field ID mapping
        field_ids = {f.name: f.field_id for f in schema.fields}

        partition_fields = []
        for i, pf in enumerate(table.partition_by):
            # Validate source column exists
            if pf.source_column not in field_ids:
                raise ValueError(
                    f"Partition column '{pf.source_column}' not found in table schema. "
                    f"Available columns: {list(field_ids.keys())}"
                )

            source_id = field_ids[pf.source_column]

            # Map transform type to PyIceberg transform
            if pf.transform == PartitionTransform.IDENTITY:
                transform = IdentityTransform()
            elif pf.transform == PartitionTransform.YEAR:
                transform = YearTransform()
            elif pf.transform == PartitionTransform.MONTH:
                transform = MonthTransform()
            elif pf.transform == PartitionTransform.DAY:
                transform = DayTransform()
            elif pf.transform == PartitionTransform.HOUR:
                transform = HourTransform()
            elif pf.transform == PartitionTransform.BUCKET:
                transform = BucketTransform(pf.transform_arg)
            elif pf.transform == PartitionTransform.TRUNCATE:
                transform = TruncateTransform(pf.transform_arg)
            else:
                raise ValueError(f"Unsupported transform: {pf.transform}")

            # Partition field IDs start at 1000 by convention
            partition_fields.append(
                IcebergPartitionField(
                    source_id=source_id,
                    field_id=1000 + i,
                    transform=transform,
                    name=pf.name,
                )
            )

        return PartitionSpec(*partition_fields)

    def create_table(
        self,
        catalog: CatalogModel,
        namespace_model: Namespace,
        table: Table
    ) -> str:
        """Create an Iceberg table from our Table model.

        Now supports partition specifications.
        """
        namespace = f"{catalog.name}.{namespace_model.name}"
        full_name = f"{namespace}.{table.name}"

        # Get the appropriate catalog based on tier
        tier = StorageTier(namespace_model.quality.value)
        target_catalog = self.get_catalog_for_tier(tier, namespace)

        # Ensure namespace exists
        self.create_namespace_from_models(catalog, namespace_model)

        # Check if table exists
        existing_tables = [t[2] for t in target_catalog.list_tables(namespace)]
        if table.name in existing_tables:
            return full_name

        schema = self._build_schema(table)

        # Build partition spec (NEW)
        partition_spec = self._build_partition_spec(table, schema)

        # Build properties
        properties = {
            "description": table.description or "",
            "catalog": catalog.name,
            "namespace": namespace_model.name,
            "quality": namespace_model.quality.value,
        }

        # Add bucket info
        bucket = self.resolve_bucket_for_tier(tier, namespace)
        if bucket:
            properties["storage.bucket"] = bucket.bucket_name
            properties["storage.resolution_method"] = bucket.resolution_method

        # Add partition info for metadata visibility
        if table.partition_by:
            properties["partition.spec"] = ",".join(
                pf.to_spec_string() for pf in table.partition_by
            )

        # Create table with partition spec (CHANGED)
        create_kwargs = {
            "identifier": full_name,
            "schema": schema,
            "properties": properties,
        }
        if partition_spec:
            create_kwargs["partition_spec"] = partition_spec

        target_catalog.create_table(**create_kwargs)
        return full_name

    def get_partition_spec(self, table_identifier: str) -> list[dict]:
        """Get the partition specification for a table.

        Returns:
            List of partition field definitions with transform info
        """
        table = self.get_table(table_identifier)
        spec = table.spec()

        if not spec.fields:
            return []

        schema = table.schema()
        field_names = {f.field_id: f.name for f in schema.fields}

        result = []
        for pf in spec.fields:
            source_name = field_names.get(pf.source_id, f"field_{pf.source_id}")
            transform_name = type(pf.transform).__name__.replace("Transform", "").lower()

            field_info = {
                "field_id": pf.field_id,
                "source_column": source_name,
                "transform": transform_name,
                "name": pf.name,
            }

            # Add transform argument for bucket/truncate
            if hasattr(pf.transform, "num_buckets"):
                field_info["transform_arg"] = pf.transform.num_buckets
            elif hasattr(pf.transform, "width"):
                field_info["transform_arg"] = pf.transform.width

            result.append(field_info)

        return result
```

### API Changes

#### api/routes/tables.py

```python
from typing import Optional, List
from pydantic import BaseModel, Field


class PartitionFieldDefinition(BaseModel):
    """Partition field definition for API requests.

    Examples:
        {"source_column": "country"}  # identity
        {"source_column": "created_at", "transform": "year"}
        {"source_column": "user_id", "transform": "bucket", "transform_arg": 16}
    """
    source_column: str
    transform: str = "identity"
    transform_arg: Optional[int] = None
    name: Optional[str] = None


class TableDefinition(BaseModel):
    """Table definition for API requests."""
    name: str
    fields: list[FieldDefinition]
    description: Optional[str] = None
    partition_by: list[PartitionFieldDefinition] = Field(default_factory=list)


# Update create_table endpoint
@router.post("")
def create_table(request: CreateTableRequest):
    """Create a new table with optional partitioning."""
    catalog = get_catalog()

    try:
        catalog_model = CatalogModel(name=request.catalog.name, description=request.catalog.description)
        quality = Quality(request.namespace.quality)
        namespace_model = Namespace(
            name=request.namespace.name,
            quality=quality,
            description=request.namespace.description,
        )

        # Build partition fields from request
        partition_fields = []
        for pf in request.table.partition_by:
            partition_fields.append(PartitionField(
                source_column=pf.source_column,
                transform=PartitionTransform(pf.transform),
                transform_arg=pf.transform_arg,
                name=pf.name,
            ))

        table = Table(
            name=request.table.name,
            description=request.table.description,
            partition_by=partition_fields,
        )
        for field in request.table.fields:
            table.add_field(
                name=field.name,
                data_type=field.data_type,
                nullable=field.nullable,
                description=field.description,
            )

        table_id = catalog.create_table(catalog_model, namespace_model, table)
        return {"table_identifier": table_id}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# New endpoint: Get partition spec
@router.get("/{namespace:path}/{table_name}/partitions")
async def get_table_partitions(namespace: str, table_name: str):
    """Get table partition specification."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    try:
        partitions = await loop.run_in_executor(
            _get_executor(),
            catalog.get_partition_spec,
            table_identifier
        )
        return {
            "table": table_identifier,
            "partition_spec": partitions,
            "is_partitioned": len(partitions) > 0,
        }
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")
```

### API Request Examples

```json
// Create partitioned table
POST /tables
{
  "catalog": {"name": "analytics"},
  "namespace": {"name": "events", "quality": "bronze"},
  "table": {
    "name": "user_events",
    "fields": [
      {"name": "event_id", "data_type": "string"},
      {"name": "user_id", "data_type": "string"},
      {"name": "event_type", "data_type": "string"},
      {"name": "event_time", "data_type": "timestamp"},
      {"name": "country", "data_type": "string"}
    ],
    "partition_by": [
      {"source_column": "event_time", "transform": "day"},
      {"source_column": "country"}
    ]
  }
}

// Response
{
  "table_identifier": "analytics.events.user_events"
}

// Get partition spec
GET /tables/analytics/events/user_events/partitions

// Response
{
  "table": "analytics.events.user_events",
  "partition_spec": [
    {
      "field_id": 1000,
      "source_column": "event_time",
      "transform": "day",
      "name": "event_time_day"
    },
    {
      "field_id": 1001,
      "source_column": "country",
      "transform": "identity",
      "name": "country"
    }
  ],
  "is_partitioned": true
}
```

---

## Feature 2: Time Travel

### Current State

Catalyst can list snapshots but cannot query historical data:

```python
# This works:
snapshots = catalog.get_table_snapshots(table_identifier)  # ✅

# This is missing:
data = query_table(table_identifier, snapshot_id=123)  # ❌
data = query_table(table_identifier, as_of_timestamp=datetime)  # ❌
```

### Implementation

#### core/catalog.py

Add methods for snapshot-based access:

```python
from datetime import datetime
from typing import Optional


class Catalog:
    # ... existing code ...

    def get_snapshot_at_timestamp(
        self,
        table_identifier: str,
        timestamp: datetime
    ) -> Optional[int]:
        """Get the snapshot ID that was current at a given timestamp.

        Args:
            table_identifier: Full table path
            timestamp: Point in time to query

        Returns:
            Snapshot ID or None if no snapshot existed at that time
        """
        table = self.get_table(table_identifier)
        timestamp_ms = int(timestamp.timestamp() * 1000)

        # Find the snapshot that was current at the given timestamp
        # (latest snapshot with timestamp <= requested timestamp)
        valid_snapshot = None
        for snapshot in table.snapshots():
            if snapshot.timestamp_ms <= timestamp_ms:
                if valid_snapshot is None or snapshot.timestamp_ms > valid_snapshot.timestamp_ms:
                    valid_snapshot = snapshot

        return valid_snapshot.snapshot_id if valid_snapshot else None

    def scan_table_at_snapshot(
        self,
        table_identifier: str,
        snapshot_id: int,
        columns: Optional[list[str]] = None,
        row_filter: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> "pa.Table":
        """Scan a table at a specific snapshot.

        Args:
            table_identifier: Full table path
            snapshot_id: Snapshot ID to read from
            columns: Columns to select (all if None)
            row_filter: Filter expression
            limit: Max rows to return

        Returns:
            PyArrow Table with query results
        """
        import pyarrow as pa

        table = self.get_table(table_identifier)

        # Validate snapshot exists
        valid_ids = {s.snapshot_id for s in table.snapshots()}
        if snapshot_id not in valid_ids:
            raise ValueError(
                f"Snapshot {snapshot_id} not found. "
                f"Valid snapshots: {sorted(valid_ids)}"
            )

        # Build scan kwargs
        scan_kwargs = {"snapshot_id": snapshot_id}

        if columns:
            scan_kwargs["selected_fields"] = tuple(columns)

        if row_filter:
            scan_kwargs["row_filter"] = row_filter

        if limit:
            scan_kwargs["limit"] = limit

        scan = table.scan(**scan_kwargs)
        return scan.to_arrow()

    def rollback_table(
        self,
        table_identifier: str,
        snapshot_id: int
    ) -> dict:
        """Rollback a table to a previous snapshot.

        Args:
            table_identifier: Full table path
            snapshot_id: Snapshot to rollback to

        Returns:
            Dict with rollback result info
        """
        table = self.get_table(table_identifier)

        # Validate snapshot exists
        valid_ids = {s.snapshot_id for s in table.snapshots()}
        if snapshot_id not in valid_ids:
            raise ValueError(f"Snapshot {snapshot_id} not found")

        old_snapshot_id = table.current_snapshot().snapshot_id

        # Perform rollback
        table.manage_snapshots().rollback_to_snapshot(snapshot_id).commit()

        # Reload table to get updated state
        table = self.get_table(table_identifier)
        new_snapshot_id = table.current_snapshot().snapshot_id

        return {
            "table": table_identifier,
            "previous_snapshot_id": old_snapshot_id,
            "current_snapshot_id": new_snapshot_id,
            "rolled_back_to": snapshot_id,
            "success": True,
        }
```

#### core/query.py

Add time travel to query functions:

```python
from datetime import datetime
from typing import Optional, Union


def query_table(
    catalog: Catalog,
    table_identifier: str,
    columns: Optional[list[str]] = None,
    row_filter: Optional[str] = None,
    limit: Optional[int] = None,
    # NEW: Time travel parameters
    snapshot_id: Optional[int] = None,
    as_of_timestamp: Optional[datetime] = None,
) -> pa.Table:
    """
    Query an Iceberg table and return results as a PyArrow Table.

    Args:
        catalog: The catalog instance
        table_identifier: Full table path (catalog.namespace.table)
        columns: Optional list of columns to select (all if None)
        row_filter: Optional filter expression string
        limit: Optional limit on number of rows returned
        snapshot_id: Query at specific snapshot (time travel)
        as_of_timestamp: Query as of specific time (time travel)

    Returns:
        PyArrow Table with query results

    Note:
        Only one of snapshot_id or as_of_timestamp can be specified.
    """
    if snapshot_id and as_of_timestamp:
        raise ValueError("Cannot specify both snapshot_id and as_of_timestamp")

    table = catalog.get_table(table_identifier)

    # Resolve timestamp to snapshot_id if provided
    if as_of_timestamp:
        snapshot_id = catalog.get_snapshot_at_timestamp(table_identifier, as_of_timestamp)
        if snapshot_id is None:
            raise ValueError(
                f"No snapshot found for timestamp {as_of_timestamp}. "
                "Table may not have existed at that time."
            )

    # Build scan kwargs
    selected = tuple(columns) if columns else ("*",)
    scan_kwargs: dict[str, Any] = {"selected_fields": selected}

    if row_filter is not None:
        scan_kwargs["row_filter"] = row_filter

    if limit is not None:
        scan_kwargs["limit"] = limit

    # Add snapshot_id for time travel (NEW)
    if snapshot_id is not None:
        scan_kwargs["snapshot_id"] = snapshot_id

    scan = table.scan(**scan_kwargs)
    return scan.to_arrow()
```

### API Endpoints

#### api/routes/tables.py

```python
from datetime import datetime
from typing import Optional


@router.get("/{namespace:path}/{table_name}/data")
async def get_table_data(
    namespace: str,
    table_name: str,
    columns: Optional[str] = None,  # Comma-separated
    limit: int = 1000,
    # Time travel parameters (NEW)
    snapshot_id: Optional[int] = None,
    as_of: Optional[str] = None,  # ISO timestamp
):
    """Get table data with optional time travel.

    Args:
        namespace: Table namespace
        table_name: Table name
        columns: Comma-separated column names (optional)
        limit: Max rows to return
        snapshot_id: Query at specific snapshot ID
        as_of: Query as of ISO timestamp (e.g., "2024-01-15T12:00:00Z")

    Note:
        Only one of snapshot_id or as_of can be specified.
    """
    from core.query import query_table, sanitize_for_json

    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    # Parse timestamp if provided
    as_of_timestamp = None
    if as_of:
        try:
            as_of_timestamp = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid timestamp format: {as_of}. Use ISO format."
            )

    # Parse columns
    column_list = [c.strip() for c in columns.split(",")] if columns else None

    try:
        def _query():
            arrow_table = query_table(
                catalog,
                table_identifier,
                columns=column_list,
                limit=limit,
                snapshot_id=snapshot_id,
                as_of_timestamp=as_of_timestamp,
            )
            return arrow_table

        arrow_table = await loop.run_in_executor(_get_executor(), _query)

        # Convert to response format
        schema = [
            {"name": f.name, "type": str(f.type)}
            for f in arrow_table.schema
        ]
        data = sanitize_for_json(arrow_table.to_pydict())

        response = {
            "table": table_identifier,
            "schema": schema,
            "data": data,
            "row_count": arrow_table.num_rows,
        }

        # Include time travel info if used
        if snapshot_id:
            response["snapshot_id"] = snapshot_id
        if as_of_timestamp:
            response["as_of"] = as_of_timestamp.isoformat()

        return response

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


@router.post("/{namespace:path}/{table_name}/rollback")
async def rollback_table(
    namespace: str,
    table_name: str,
    snapshot_id: int,
):
    """Rollback table to a previous snapshot.

    WARNING: This operation modifies the table's current state.
    All data written after the target snapshot will become invisible.
    """
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.rollback_table(table_identifier, snapshot_id)
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
```

#### api/routes/query.py

Update SQL endpoint to support time travel:

```python
class SQLQueryRequest(BaseModel):
    """Request body for SQL queries."""
    sql: str
    # Time travel for all referenced tables (NEW)
    snapshot_id: Optional[int] = None
    as_of: Optional[str] = None  # ISO timestamp


@router.post("/sql")
async def execute_sql(request: SQLQueryRequest):
    """Execute SQL query with optional time travel.

    When snapshot_id or as_of is provided, ALL tables in the query
    will be read at that point in time.
    """
    # ... implementation
```

### API Examples

```bash
# Get current data
GET /tables/baseball/bronze/batting/data?limit=100

# Get data at specific snapshot
GET /tables/baseball/bronze/batting/data?snapshot_id=1234567890&limit=100

# Get data as of timestamp
GET /tables/baseball/bronze/batting/data?as_of=2024-01-15T12:00:00Z&limit=100

# Rollback table
POST /tables/baseball/bronze/batting/rollback?snapshot_id=1234567890

# Response
{
  "table": "baseball.bronze.batting",
  "previous_snapshot_id": 9999999999,
  "current_snapshot_id": 1234567890,
  "rolled_back_to": 1234567890,
  "success": true
}
```

---

## Feature 3: Schema Evolution

### Current State

Schemas are immutable after table creation. No API exists to modify schemas.

### Supported Operations

Per Iceberg spec, these schema changes are safe:

| Operation | Safe? | Notes |
|-----------|-------|-------|
| Add column | ✅ | Always safe, nullable by default |
| Drop column | ✅ | Column becomes invisible |
| Rename column | ✅ | Field ID preserved |
| Reorder columns | ✅ | Field IDs preserved |
| Widen type | ✅ | int→long, float→double |
| Make optional | ✅ | required→nullable |
| Update doc | ✅ | Metadata only |

**Not safe** (require data rewrite):
- Narrow type (long→int)
- Change type (string→int)
- Make required (nullable→required)

### Implementation

#### core/catalog.py

```python
from pyiceberg.types import (
    BinaryType, BooleanType, DateType, DoubleType, FloatType,
    IntegerType, LongType, StringType, TimestampType,
)


class Catalog:
    # ... existing code ...

    def add_column(
        self,
        table_identifier: str,
        column_name: str,
        data_type: str,
        nullable: bool = True,
        doc: Optional[str] = None,
        after: Optional[str] = None,
    ) -> dict:
        """Add a new column to a table.

        Args:
            table_identifier: Full table path
            column_name: Name for the new column
            data_type: Iceberg type (string, long, double, etc.)
            nullable: Whether column allows nulls (default True)
            doc: Optional column documentation
            after: Position after this column (None = end)

        Returns:
            Dict with updated schema info
        """
        table = self.get_table(table_identifier)

        # Validate column name doesn't exist
        existing_names = {f.name for f in table.schema().fields}
        if column_name in existing_names:
            raise ValueError(f"Column '{column_name}' already exists")

        # Validate and convert type
        iceberg_type = TYPE_MAP.get(data_type.lower())
        if iceberg_type is None:
            raise ValueError(
                f"Unknown data type: {data_type}. "
                f"Valid types: {list(TYPE_MAP.keys())}"
            )

        # Perform schema update
        with table.update_schema() as update:
            if after:
                # Validate 'after' column exists
                if after not in existing_names:
                    raise ValueError(f"Column '{after}' not found for positioning")
                update.add_column(column_name, iceberg_type, doc=doc, required=not nullable)
                update.move_after(column_name, after)
            else:
                update.add_column(column_name, iceberg_type, doc=doc, required=not nullable)

        # Return updated schema
        return self.get_table_schema(table_identifier)

    def drop_column(
        self,
        table_identifier: str,
        column_name: str,
    ) -> dict:
        """Drop a column from a table.

        Note: The column data is not deleted, it becomes invisible.

        Args:
            table_identifier: Full table path
            column_name: Column to drop

        Returns:
            Dict with updated schema info
        """
        table = self.get_table(table_identifier)

        # Validate column exists
        existing_names = {f.name for f in table.schema().fields}
        if column_name not in existing_names:
            raise ValueError(f"Column '{column_name}' not found")

        # Check if column is used in partition spec
        partition_cols = {pf.name for pf in table.spec().fields}
        if column_name in partition_cols:
            raise ValueError(
                f"Cannot drop column '{column_name}': used in partition spec"
            )

        with table.update_schema() as update:
            update.delete_column(column_name)

        return self.get_table_schema(table_identifier)

    def rename_column(
        self,
        table_identifier: str,
        old_name: str,
        new_name: str,
    ) -> dict:
        """Rename a column.

        Args:
            table_identifier: Full table path
            old_name: Current column name
            new_name: New column name

        Returns:
            Dict with updated schema info
        """
        table = self.get_table(table_identifier)

        # Validate old column exists
        existing_names = {f.name for f in table.schema().fields}
        if old_name not in existing_names:
            raise ValueError(f"Column '{old_name}' not found")

        # Validate new name doesn't exist
        if new_name in existing_names:
            raise ValueError(f"Column '{new_name}' already exists")

        # Validate new name format
        from models.catalog import validate_name
        validate_name(new_name, "Column")

        with table.update_schema() as update:
            update.rename_column(old_name, new_name)

        return self.get_table_schema(table_identifier)

    def update_column(
        self,
        table_identifier: str,
        column_name: str,
        new_type: Optional[str] = None,
        new_doc: Optional[str] = None,
        make_optional: bool = False,
    ) -> dict:
        """Update column properties.

        Args:
            table_identifier: Full table path
            column_name: Column to update
            new_type: Widen type (int→long, float→double)
            new_doc: Update documentation
            make_optional: Make column nullable

        Returns:
            Dict with updated schema info
        """
        table = self.get_table(table_identifier)

        # Validate column exists
        existing_fields = {f.name: f for f in table.schema().fields}
        if column_name not in existing_fields:
            raise ValueError(f"Column '{column_name}' not found")

        current_field = existing_fields[column_name]

        with table.update_schema() as update:
            if new_type:
                # Validate type widening is allowed
                current_type = str(current_field.field_type).lower()
                new_type_lower = new_type.lower()

                allowed_widenings = {
                    ("int", "long"): LongType(),
                    ("integer", "long"): LongType(),
                    ("float", "double"): DoubleType(),
                }

                key = (current_type, new_type_lower)
                if key not in allowed_widenings:
                    raise ValueError(
                        f"Cannot change type from {current_type} to {new_type}. "
                        f"Only widening conversions allowed: int→long, float→double"
                    )

                iceberg_type = allowed_widenings[key]
                update.update_column(column_name, field_type=iceberg_type)

            if new_doc is not None:
                update.update_column(column_name, doc=new_doc)

            if make_optional and current_field.required:
                update.make_column_optional(column_name)

        return self.get_table_schema(table_identifier)

    def reorder_columns(
        self,
        table_identifier: str,
        column_name: str,
        position: str,  # "first" or column name to position after
    ) -> dict:
        """Reorder a column.

        Args:
            table_identifier: Full table path
            column_name: Column to move
            position: "first" or name of column to position after

        Returns:
            Dict with updated schema info
        """
        table = self.get_table(table_identifier)

        # Validate column exists
        existing_names = {f.name for f in table.schema().fields}
        if column_name not in existing_names:
            raise ValueError(f"Column '{column_name}' not found")

        with table.update_schema() as update:
            if position.lower() == "first":
                update.move_first(column_name)
            else:
                if position not in existing_names:
                    raise ValueError(f"Column '{position}' not found for positioning")
                update.move_after(column_name, position)

        return self.get_table_schema(table_identifier)

    def get_schema_history(self, table_identifier: str) -> list[dict]:
        """Get schema evolution history.

        Returns list of schema versions with their changes.
        """
        table = self.get_table(table_identifier)
        metadata = table.metadata

        history = []
        for schema in metadata.schemas:
            fields = [
                {
                    "field_id": f.field_id,
                    "name": f.name,
                    "type": str(f.field_type),
                    "required": f.required,
                    "doc": f.doc,
                }
                for f in schema.fields
            ]
            history.append({
                "schema_id": schema.schema_id,
                "fields": fields,
                "field_count": len(fields),
            })

        return history
```

### API Endpoints

#### api/routes/tables.py

```python
from pydantic import BaseModel
from typing import Optional


class AddColumnRequest(BaseModel):
    """Request to add a column."""
    name: str
    data_type: str
    nullable: bool = True
    doc: Optional[str] = None
    after: Optional[str] = None  # Position after this column


class RenameColumnRequest(BaseModel):
    """Request to rename a column."""
    old_name: str
    new_name: str


class UpdateColumnRequest(BaseModel):
    """Request to update column properties."""
    new_type: Optional[str] = None  # Only widening: int→long, float→double
    doc: Optional[str] = None
    make_optional: bool = False


class ReorderColumnRequest(BaseModel):
    """Request to reorder a column."""
    position: str  # "first" or column name to position after


# Schema evolution endpoints

@router.post("/{namespace:path}/{table_name}/schema/columns")
async def add_column(
    namespace: str,
    table_name: str,
    request: AddColumnRequest,
):
    """Add a new column to the table schema."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.add_column(
                table_identifier,
                request.name,
                request.data_type,
                request.nullable,
                request.doc,
                request.after,
            )
        )
        return {"schema": result, "message": f"Column '{request.name}' added"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/{namespace:path}/{table_name}/schema/columns/{column_name}")
async def drop_column(
    namespace: str,
    table_name: str,
    column_name: str,
):
    """Drop a column from the table schema."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.drop_column(table_identifier, column_name)
        )
        return {"schema": result, "message": f"Column '{column_name}' dropped"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.put("/{namespace:path}/{table_name}/schema/columns/{column_name}/rename")
async def rename_column(
    namespace: str,
    table_name: str,
    column_name: str,
    request: RenameColumnRequest,
):
    """Rename a column."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    # Validate path param matches request
    if column_name != request.old_name:
        raise HTTPException(
            status_code=400,
            detail=f"Path column '{column_name}' doesn't match request old_name '{request.old_name}'"
        )

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.rename_column(
                table_identifier,
                request.old_name,
                request.new_name,
            )
        )
        return {"schema": result, "message": f"Column renamed: {request.old_name} → {request.new_name}"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.patch("/{namespace:path}/{table_name}/schema/columns/{column_name}")
async def update_column(
    namespace: str,
    table_name: str,
    column_name: str,
    request: UpdateColumnRequest,
):
    """Update column properties (type widening, doc, nullability)."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.update_column(
                table_identifier,
                column_name,
                request.new_type,
                request.doc,
                request.make_optional,
            )
        )
        return {"schema": result, "message": f"Column '{column_name}' updated"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.put("/{namespace:path}/{table_name}/schema/columns/{column_name}/position")
async def reorder_column(
    namespace: str,
    table_name: str,
    column_name: str,
    request: ReorderColumnRequest,
):
    """Reorder a column."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.reorder_columns(
                table_identifier,
                column_name,
                request.position,
            )
        )
        return {"schema": result, "message": f"Column '{column_name}' moved"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/{namespace:path}/{table_name}/schema/history")
async def get_schema_history(
    namespace: str,
    table_name: str,
):
    """Get schema evolution history."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    try:
        history = await loop.run_in_executor(
            _get_executor(),
            catalog.get_schema_history,
            table_identifier
        )
        return {
            "table": table_identifier,
            "schema_versions": history,
            "version_count": len(history),
        }
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")
```

### API Examples

```bash
# Add column
POST /tables/baseball/bronze/batting/schema/columns
{
  "name": "batting_avg",
  "data_type": "double",
  "nullable": true,
  "doc": "Calculated batting average",
  "after": "hits"
}

# Drop column
DELETE /tables/baseball/bronze/batting/schema/columns/deprecated_field

# Rename column
PUT /tables/baseball/bronze/batting/schema/columns/old_name/rename
{
  "old_name": "old_name",
  "new_name": "new_name"
}

# Widen column type (int → long)
PATCH /tables/baseball/bronze/batting/schema/columns/year
{
  "new_type": "long"
}

# Make column optional
PATCH /tables/baseball/bronze/batting/schema/columns/player_id
{
  "make_optional": true
}

# Update column documentation
PATCH /tables/baseball/bronze/batting/schema/columns/runs
{
  "doc": "Total runs scored in the season"
}

# Reorder column
PUT /tables/baseball/bronze/batting/schema/columns/player_name/position
{
  "position": "first"
}

# Get schema history
GET /tables/baseball/bronze/batting/schema/history

# Response
{
  "table": "baseball.bronze.batting",
  "schema_versions": [
    {
      "schema_id": 0,
      "fields": [...original fields...],
      "field_count": 10
    },
    {
      "schema_id": 1,
      "fields": [...with batting_avg added...],
      "field_count": 11
    }
  ],
  "version_count": 2
}
```

---

## TypeScript Types

### ui/src/types/tables.ts

```typescript
// Partitioning types
export type PartitionTransform =
  | "identity"
  | "year"
  | "month"
  | "day"
  | "hour"
  | "bucket"
  | "truncate";

export interface PartitionField {
  sourceColumn: string;
  transform: PartitionTransform;
  transformArg?: number; // For bucket(N) and truncate(W)
  name?: string;
}

export interface PartitionSpec {
  table: string;
  partitionSpec: Array<{
    fieldId: number;
    sourceColumn: string;
    transform: string;
    name: string;
    transformArg?: number;
  }>;
  isPartitioned: boolean;
}

// Time travel types
export interface Snapshot {
  snapshotId: number;
  parentSnapshotId?: number;
  timestampMs: number;
  operation?: string;
  summary: Record<string, string>;
}

export interface TimeTravelOptions {
  snapshotId?: number;
  asOf?: string; // ISO timestamp
}

export interface RollbackResult {
  table: string;
  previousSnapshotId: number;
  currentSnapshotId: number;
  rolledBackTo: number;
  success: boolean;
}

// Schema evolution types
export interface SchemaField {
  fieldId: number;
  name: string;
  type: string;
  required: boolean;
  doc?: string;
}

export interface AddColumnRequest {
  name: string;
  dataType: string;
  nullable?: boolean;
  doc?: string;
  after?: string;
}

export interface RenameColumnRequest {
  oldName: string;
  newName: string;
}

export interface UpdateColumnRequest {
  newType?: string;
  doc?: string;
  makeOptional?: boolean;
}

export interface ReorderColumnRequest {
  position: string; // "first" or column name
}

export interface SchemaVersion {
  schemaId: number;
  fields: SchemaField[];
  fieldCount: number;
}

export interface SchemaHistory {
  table: string;
  schemaVersions: SchemaVersion[];
  versionCount: number;
}
```

---

## Testing Requirements

### Unit Tests

```python
# tests/test_partitioning.py

def test_partition_field_from_string_identity():
    pf = PartitionField.from_string("country")
    assert pf.source_column == "country"
    assert pf.transform == PartitionTransform.IDENTITY

def test_partition_field_from_string_year():
    pf = PartitionField.from_string("year(created_at)")
    assert pf.source_column == "created_at"
    assert pf.transform == PartitionTransform.YEAR

def test_partition_field_from_string_bucket():
    pf = PartitionField.from_string("bucket(16, user_id)")
    assert pf.source_column == "user_id"
    assert pf.transform == PartitionTransform.BUCKET
    assert pf.transform_arg == 16

def test_build_partition_spec():
    """Test building PyIceberg partition spec from model."""

def test_create_partitioned_table():
    """Test creating a table with partitions."""


# tests/test_time_travel.py

def test_scan_at_snapshot():
    """Test reading table at specific snapshot."""

def test_scan_as_of_timestamp():
    """Test reading table as of timestamp."""

def test_rollback_table():
    """Test rolling back to previous snapshot."""

def test_rollback_invalid_snapshot():
    """Test error on invalid snapshot ID."""


# tests/test_schema_evolution.py

def test_add_column():
    """Test adding a column."""

def test_drop_column():
    """Test dropping a column."""

def test_rename_column():
    """Test renaming a column."""

def test_widen_column_int_to_long():
    """Test widening int to long."""

def test_widen_column_invalid():
    """Test error on invalid type change."""

def test_make_column_optional():
    """Test making column nullable."""

def test_reorder_column_first():
    """Test moving column to first position."""

def test_schema_history():
    """Test schema version history."""
```

### Integration Tests

```python
# tests/integration/test_iceberg_features.py

async def test_partitioned_table_e2e():
    """Create partitioned table, ingest data, verify partitions."""

async def test_time_travel_e2e():
    """Create table, modify, query historical state."""

async def test_schema_evolution_e2e():
    """Create table, evolve schema, verify data accessibility."""
```

---

## Implementation Checklist

### Phase 1: Partitioning (Week 1-2)

- [ ] Add `PartitionTransform` enum to `models/catalog.py`
- [ ] Add `PartitionField` dataclass with parsing
- [ ] Update `Table` model to use `list[PartitionField]`
- [ ] Add `_build_partition_spec()` to `core/catalog.py`
- [ ] Wire partition spec into `create_table()`
- [ ] Wire partition spec into `create_table_from_arrow()`
- [ ] Add `get_partition_spec()` method
- [ ] Update `/tables` POST endpoint for partitions
- [ ] Add `/tables/{table}/partitions` GET endpoint
- [ ] Update TypeScript types
- [ ] Write unit tests
- [ ] Write integration tests
- [ ] Update API documentation

### Phase 2: Time Travel (Week 2-3)

- [ ] Add `get_snapshot_at_timestamp()` to `core/catalog.py`
- [ ] Add `scan_table_at_snapshot()` to `core/catalog.py`
- [ ] Add `rollback_table()` to `core/catalog.py`
- [ ] Update `query_table()` with time travel params
- [ ] Add `snapshot_id` and `as_of` to table data endpoint
- [ ] Add `/tables/{table}/rollback` POST endpoint
- [ ] Update query SQL endpoint for time travel
- [ ] Update TypeScript types
- [ ] Write unit tests
- [ ] Write integration tests
- [ ] Update API documentation

### Phase 3: Schema Evolution (Week 3-4)

- [ ] Add `add_column()` to `core/catalog.py`
- [ ] Add `drop_column()` to `core/catalog.py`
- [ ] Add `rename_column()` to `core/catalog.py`
- [ ] Add `update_column()` to `core/catalog.py`
- [ ] Add `reorder_columns()` to `core/catalog.py`
- [ ] Add `get_schema_history()` to `core/catalog.py`
- [ ] Add schema evolution API endpoints
- [ ] Add Pydantic request models
- [ ] Update TypeScript types
- [ ] Write unit tests
- [ ] Write integration tests
- [ ] Update API documentation
- [ ] Add UI components for schema management

---

## References

- [Apache Iceberg Specification](https://iceberg.apache.org/spec/)
- [PyIceberg Documentation](https://py.iceberg.apache.org/)
- [PyIceberg Schema Evolution](https://py.iceberg.apache.org/api/#schema-evolution)
- [PyIceberg Partitioning](https://py.iceberg.apache.org/api/#partitioning)
- Catalyst gap analysis: retired 2026-07 — see docs/neutron.md "Open Iceberg REST Catalog" for the current supported surface
