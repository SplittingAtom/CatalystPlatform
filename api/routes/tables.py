"""Table management endpoints with async execution for improved scalability.

Catalog operations that may be slow (tree building, metadata loading) run in
a thread pool to prevent blocking the async event loop.
"""

import asyncio
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path

from api.middleware.permissions import require_access
from models.auth import AccessLevel
from pydantic import BaseModel, Field
from pyiceberg.exceptions import NoSuchNamespaceError, NoSuchTableError

from core.catalog import Catalog
from models import Catalog as CatalogModel, Namespace, PartitionField, PartitionTransform, Quality, Table

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tables", tags=["Tables"])

# The auth middleware only establishes who is calling: every route names its guard.
READ = [Depends(require_access("catalog", AccessLevel.READER, log_first=True))]
WRITE = [Depends(require_access("catalog", AccessLevel.CONTRIBUTOR, log_first=True))]

# Thread pool for catalog operations
_catalog_executor: Optional[ThreadPoolExecutor] = None


def _get_executor() -> ThreadPoolExecutor:
    """Get or create the catalog thread pool executor."""
    global _catalog_executor
    if _catalog_executor is None:
        max_workers = int(os.getenv("CATALOG_THREAD_POOL_SIZE", "4"))
        _catalog_executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="catalog_"
        )
    return _catalog_executor

# Global catalog instance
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


class FieldDefinition(BaseModel):
    """Field definition for table creation."""
    name: str
    data_type: str
    nullable: bool = True
    description: Optional[str] = None


class PartitionFieldDefinition(BaseModel):
    """Partition field definition for table creation.

    Examples:
        {"source_column": "country"}  # identity partition
        {"source_column": "created_at", "transform": "year"}
        {"source_column": "user_id", "transform": "bucket", "transform_arg": 16}
        {"source_column": "zip_code", "transform": "truncate", "transform_arg": 5}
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
    partition_by: list[PartitionFieldDefinition] = []


def _resolve_table_id(namespace: str, table_name: str) -> str:
    """Build a full table identifier from path-captured namespace and table name.

    The {namespace:path} route parameter captures slashes (e.g., 'baseball/mlb'),
    which must be converted to dots for catalog identifiers ('baseball.mlb.batting').
    """
    return f"{namespace.replace('/', '.')}.{table_name}"


class CatalogDefinition(BaseModel):
    """Catalog definition for API requests."""
    name: str
    description: Optional[str] = None


class NamespaceDefinition(BaseModel):
    """Namespace definition for API requests."""
    name: str
    quality: str = "bronze"
    description: Optional[str] = None


class CreateTableRequest(BaseModel):
    """Request to create a table."""
    catalog: CatalogDefinition
    namespace: NamespaceDefinition
    table: TableDefinition


# =============================================================================
# Schema Evolution Request Models (Phase 2)
# =============================================================================


class SetIdentifierFieldsRequest(BaseModel):
    """Request to set a table's Iceberg identifier fields (upsert keys, D1)."""

    columns: list[str] = Field(
        ..., min_length=1, description="Key column names (order-insensitive)"
    )


class AddColumnRequest(BaseModel):
    """Request to add a new column to a table."""
    name: str
    data_type: str
    nullable: bool = True
    doc: Optional[str] = None
    after: Optional[str] = None


class RenameColumnRequest(BaseModel):
    """Request to rename a column."""
    new_name: str


class UpdateColumnRequest(BaseModel):
    """Request to update a column's type, doc, or nullability."""
    new_type: Optional[str] = None
    doc: Optional[str] = None
    make_optional: bool = False


class ReorderColumnRequest(BaseModel):
    """Request to reorder a column's position."""
    position: str  # "first" or column name to insert after


# =============================================================================
# Row-Level Operation Request Models (Phase 2)
# =============================================================================


class DeleteRowsRequest(BaseModel):
    """Request to delete rows matching a filter.

    The filter is REQUIRED to prevent accidental deletion of all data.
    Set confirm=True to acknowledge this is an intentional delete operation.
    """
    filter: str  # SQL WHERE clause (required)
    confirm: bool = False  # Safety flag


class OverwriteRowsRequest(BaseModel):
    """Request to overwrite rows matching a filter with new data."""
    filter: str
    data: dict[str, list]  # Columnar format: {"col1": [v1, v2], "col2": [v1, v2]}


@router.get("", dependencies=READ)
async def list_all_tables():
    """List all tables across all namespaces.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    tables = await loop.run_in_executor(
        _get_executor(),
        catalog.list_all_tables
    )
    return {"tables": tables}


@router.get("/catalog/tree", dependencies=READ)
async def get_catalog_tree():
    """Get full catalog hierarchy as a tree.

    Runs in thread pool as this can be slow for large catalogs.
    """
    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    tree = await loop.run_in_executor(
        _get_executor(),
        catalog.get_catalog_tree
    )
    return {"tree": tree}


@router.get("/catalog/{catalog_name}", dependencies=READ)
async def get_catalog_info(catalog_name: str):
    """Get information about a catalog.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        info = await loop.run_in_executor(
            _get_executor(),
            catalog.get_catalog_info,
            catalog_name
        )
        if info["namespace_count"] == 0:
            raise HTTPException(status_code=404, detail=f"Catalog not found: {catalog_name}")
        return info
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/catalog/{catalog_name}/storage", dependencies=READ)
async def get_catalog_storage(catalog_name: str):
    """Get total S3 storage used by all tables in a catalog.

    Calculates storage by summing the size of all objects at each table's location.
    This operation may be slow for catalogs with many tables or large amounts of data.

    Runs in thread pool as S3 listing operations can be slow.
    """
    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        storage_info = await loop.run_in_executor(
            _get_executor(),
            _calculate_catalog_storage,
            catalog,
            catalog_name
        )
        return storage_info
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _calculate_catalog_storage(catalog: Catalog, catalog_name: str) -> dict:
    """Calculate total storage for a catalog by summing all table locations."""
    import boto3
    from botocore.config import Config as BotoConfig
    from urllib.parse import urlparse
    from config.settings import get_app_db_uri

    # Get catalog info to find all tables
    info = catalog.get_catalog_info(catalog_name)
    if info["namespace_count"] == 0:
        raise HTTPException(status_code=404, detail=f"Catalog not found: {catalog_name}")

    # Collect all table locations
    table_locations = []
    for ns in info["namespaces"]:
        namespace = f"{catalog_name}.{ns['name']}"
        tables = catalog.list_tables(namespace)
        for table_name in tables:
            try:
                table = catalog.get_table(f"{namespace}.{table_name}")
                location = table.location()
                if location:
                    table_locations.append({
                        "table": f"{namespace}.{table_name}",
                        "location": location
                    })
            except Exception as e:
                # Skip tables that can't be loaded
                pass

    if not table_locations:
        return {
            "catalog": catalog_name,
            "total_bytes": 0,
            "object_count": 0,
            "table_count": 0,
            "size": {"value": 0, "unit": "B", "formatted": "0 B"},
        }

    # Group locations by bucket for efficient S3 calls
    # Location format: s3://bucket-name/path/to/table
    bucket_prefixes: dict[str, list[str]] = {}
    for loc in table_locations:
        parsed = urlparse(loc["location"])
        if parsed.scheme == "s3":
            bucket = parsed.netloc
            prefix = parsed.path.lstrip("/")
            if bucket not in bucket_prefixes:
                bucket_prefixes[bucket] = []
            bucket_prefixes[bucket].append(prefix)

    # Get storage repository for bucket credentials
    try:
        from core.storage_repository import StorageRepository
        connection_string = get_app_db_uri()
        if connection_string:
            repo = StorageRepository(connection_string)
            buckets = repo.list_buckets(include_disabled=False)
            bucket_creds = {}
            for b in buckets:
                b_with_creds = repo.get_bucket_with_credentials(b.id)
                if b_with_creds and b_with_creds.access_key_id and b_with_creds.secret_access_key:
                    bucket_creds[b_with_creds.bucket_name] = {
                        "endpoint": b_with_creds.endpoint,
                        "access_key": b_with_creds.access_key_id,
                        "secret_key": b_with_creds.secret_access_key,
                        "region": b_with_creds.region,
                    }
        else:
            bucket_creds = {}
    except Exception:
        bucket_creds = {}

    # Fall back to environment credentials if no bucket-specific creds
    from config import get_settings
    settings = get_settings()
    default_creds = {
        "endpoint": settings.s3.endpoint,
        "access_key": settings.s3.access_key,
        "secret_key": settings.s3.secret_key,
        "region": settings.s3.region,
    }

    total_bytes = 0
    total_objects = 0

    for bucket_name, prefixes in bucket_prefixes.items():
        # Use bucket-specific creds or fall back to default
        creds = bucket_creds.get(bucket_name, default_creds)

        try:
            s3_client = boto3.client(
                "s3",
                endpoint_url=creds["endpoint"],
                aws_access_key_id=creds["access_key"],
                aws_secret_access_key=creds["secret_key"],
                region_name=creds["region"],
                config=BotoConfig(signature_version="s3v4"),
            )

            # List objects for each table prefix
            for prefix in prefixes:
                paginator = s3_client.get_paginator("list_objects_v2")
                for page in paginator.paginate(Bucket=bucket_name, Prefix=prefix):
                    if "Contents" in page:
                        for obj in page["Contents"]:
                            total_bytes += obj.get("Size", 0)
                            total_objects += 1
        except Exception as e:
            # Log error but continue with other buckets
            pass

    # Format bytes
    size_info = _format_storage_bytes(total_bytes)

    return {
        "catalog": catalog_name,
        "total_bytes": total_bytes,
        "object_count": total_objects,
        "table_count": len(table_locations),
        "size": size_info,
    }


def _format_storage_bytes(size_bytes: int) -> dict:
    """Format bytes to human-readable size."""
    if size_bytes < 1024:
        return {"value": size_bytes, "unit": "B", "formatted": f"{size_bytes} B"}
    elif size_bytes < 1024 ** 2:
        value = size_bytes / 1024
        return {"value": round(value, 2), "unit": "KB", "formatted": f"{value:.2f} KB"}
    elif size_bytes < 1024 ** 3:
        value = size_bytes / (1024 ** 2)
        return {"value": round(value, 2), "unit": "MB", "formatted": f"{value:.2f} MB"}
    elif size_bytes < 1024 ** 4:
        value = size_bytes / (1024 ** 3)
        return {"value": round(value, 2), "unit": "GB", "formatted": f"{value:.2f} GB"}
    else:
        value = size_bytes / (1024 ** 4)
        return {"value": round(value, 2), "unit": "TB", "formatted": f"{value:.2f} TB"}


@router.get("/catalog/{catalog_name}/{namespace_name}", dependencies=READ)
async def get_namespace_info(catalog_name: str, namespace_name: str, include_snapshots: bool = False):
    """Get information about a namespace.

    Args:
        catalog_name: The catalog name
        namespace_name: The namespace name
        include_snapshots: If True, load full table metadata including snapshots (slower).
                          If False (default), only return table names for fast listing.

    Runs in thread pool as metadata loading can be slow.
    """
    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        info = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.get_namespace_info(catalog_name, namespace_name, include_snapshots=include_snapshots)
        )
        return info
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Namespace not found: {catalog_name}.{namespace_name}")


@router.get("/catalog/{catalog_name}/{namespace_name}/{table_name}", dependencies=READ)
async def get_full_table_info(catalog_name: str, namespace_name: str, table_name: str):
    """Get comprehensive table metadata.

    Runs in thread pool as loading full metadata can be slow.
    """
    catalog = get_catalog()
    table_identifier = f"{catalog_name}.{namespace_name}.{table_name}"
    loop = asyncio.get_event_loop()

    try:
        metadata = await loop.run_in_executor(
            _get_executor(),
            catalog.get_full_table_metadata,
            table_identifier
        )
        return metadata
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


@router.post("", dependencies=WRITE)
def create_table(request: CreateTableRequest):
    """Create a new table with optional partitioning.

    Partition examples:
        - Identity: {"source_column": "country"}
        - Year: {"source_column": "created_at", "transform": "year"}
        - Bucket: {"source_column": "user_id", "transform": "bucket", "transform_arg": 16}
        - Truncate: {"source_column": "zip_code", "transform": "truncate", "transform_arg": 5}
    """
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
        partition_fields: list[PartitionField] = []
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


@router.get("/{namespace:path}/{table_name}/schema", dependencies=READ)
async def get_table_schema(namespace: str, table_name: str):
    """Get the table's current columns (CAT-98).

    ``schema`` carries name/type/nullable/field_id per column; ``columns`` is
    the same list reduced to name + type. Names are the stored ones, i.e.
    after ingestion renames (``2B`` -> ``c_2_b``) — use them in SQL.
    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        schema = await loop.run_in_executor(
            _get_executor(),
            catalog.get_table_schema,
            table_identifier
        )
    except (NoSuchTableError, NoSuchNamespaceError):
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")
    except Exception as e:
        logger.error("Schema lookup failed for %s: %r", table_identifier, e)
        raise HTTPException(status_code=500, detail=f"Could not load the schema of {table_identifier}")
    columns = [{"name": field["name"], "type": field["type"]} for field in schema]
    return {"schema": schema, "columns": columns, "table": table_identifier}


@router.get("/{namespace:path}/{table_name}/metadata", dependencies=READ)
async def get_table_metadata(namespace: str, table_name: str):
    """Get table metadata.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        metadata = await loop.run_in_executor(
            _get_executor(),
            catalog.get_table_metadata,
            table_identifier
        )
        return metadata
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


@router.get("/{namespace:path}/{table_name}/snapshots", dependencies=READ)
async def get_table_snapshots(namespace: str, table_name: str):
    """Get table snapshot history.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        snapshots = await loop.run_in_executor(
            _get_executor(),
            catalog.get_table_snapshots,
            table_identifier
        )
        return {"snapshots": snapshots, "table": table_identifier}
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


@router.get("/{namespace:path}/{table_name}/partitions", dependencies=READ)
async def get_table_partitions(namespace: str, table_name: str):
    """Get table partition specification.

    Returns the partition fields with their transforms, including:
    - field_id: Partition field identifier
    - source_column: The source column being partitioned
    - transform: The partition transform (identity, year, month, day, hour, bucket, truncate)
    - name: The partition field name
    - transform_arg: For bucket/truncate, the transform argument

    Empty list if table is not partitioned.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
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


class RollbackRequest(BaseModel):
    """Request to rollback a table to a previous snapshot.

    snapshot_id is a string to preserve 64-bit precision from JavaScript.
    """
    snapshot_id: str


# =========================================================================
# Schema Evolution Request Models
# =========================================================================


# Column name pattern: lowercase, starts with letter, alphanumeric + underscore
COLUMN_NAME_PATTERN = r"^[a-z][a-z0-9_]*$"


class AddColumnRequest(BaseModel):
    """Request to add a new column to a table."""
    name: str = Field(..., min_length=1, max_length=128, pattern=COLUMN_NAME_PATTERN)
    data_type: str = Field(..., min_length=1, max_length=32)
    nullable: bool = True
    doc: Optional[str] = Field(None, max_length=1024)
    after: Optional[str] = Field(None, max_length=128)


class RenameColumnRequest(BaseModel):
    """Request to rename a column."""
    new_name: str = Field(..., min_length=1, max_length=128, pattern=COLUMN_NAME_PATTERN)


class UpdateColumnRequest(BaseModel):
    """Request to update a column's properties."""
    new_type: Optional[str] = Field(None, max_length=32)
    doc: Optional[str] = Field(None, max_length=1024)
    make_optional: bool = False


class ReorderColumnRequest(BaseModel):
    """Request to reorder a column.

    Position can be:
    - "first" to move column to the beginning
    - "after:{column_name}" to move column after another column
    """
    position: str = Field(..., min_length=1, max_length=140)


# =========================================================================
# Row-Level Operation Request Models
# =========================================================================


class DeleteRowsRequest(BaseModel):
    """Request to delete rows matching a filter.

    WARNING: This operation permanently deletes matching rows.
    Data can be recovered by rolling back to a previous snapshot.
    """
    filter: str = Field(..., min_length=1, max_length=4096)
    confirm: bool = Field(default=False)


class OverwriteRowsRequest(BaseModel):
    """Request to overwrite rows matching a filter.

    The data replaces all rows matching the filter.
    """
    filter: str = Field(..., min_length=1, max_length=4096)
    data: dict  # Columnar format: {"col1": [...], "col2": [...]}


@router.post("/{namespace:path}/{table_name}/rollback", dependencies=WRITE)
async def rollback_table(namespace: str, table_name: str, request: RollbackRequest):
    """Rollback table to a previous snapshot.

    WARNING: This operation modifies the table's current state.
    All data written after the target snapshot will become invisible
    (but not deleted - it can be recovered by rolling forward).

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    # Convert string snapshot_id to int (passed as string to preserve 64-bit precision from JS)
    try:
        snapshot_id_int = int(request.snapshot_id)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid snapshot_id: {request.snapshot_id}. Must be a valid integer."
        )

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.rollback_table(table_identifier, snapshot_id_int)
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# =========================================================================
# Schema Evolution Endpoints
# =========================================================================


@router.get("/{namespace:path}/{table_name}/schema/identifier-fields", dependencies=READ)
async def get_identifier_fields(namespace: str, table_name: str):
    """Get the table's Iceberg identifier fields (upsert-key authority, D1)."""
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        fields = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.get_identifier_fields(table_identifier),
        )
        return {"identifier_fields": fields, "table": table_identifier}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{namespace:path}/{table_name}/schema/identifier-fields", dependencies=WRITE)
async def set_identifier_fields(
    namespace: str, table_name: str, request: SetIdentifierFieldsRequest
):
    """Set the table's identifier fields — the durable upsert-key authority.

    mode=upsert with no per-request key_columns uses these. Optional key
    columns are promoted to required automatically when their data is
    provably NULL-free; otherwise the request fails with the NULL count.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        fields = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.set_identifier_fields(
                table_identifier, request.columns
            ),
        )
        return {"identifier_fields": fields, "table": table_identifier}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{namespace:path}/{table_name}/schema/identifier-fields", dependencies=WRITE)
async def clear_identifier_fields(namespace: str, table_name: str):
    """Clear the table's identifier fields (upsert then requires key_columns)."""
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        fields = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.set_identifier_fields(table_identifier, []),
        )
        return {"identifier_fields": fields, "table": table_identifier}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{namespace:path}/{table_name}/schema/columns", dependencies=WRITE)
async def add_column(namespace: str, table_name: str, request: AddColumnRequest):
    """Add a new column to a table.

    Supports optional positioning with 'after' parameter.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        schema = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.add_column(
                table_identifier,
                column_name=request.name,
                data_type=request.data_type,
                nullable=request.nullable,
                doc=request.doc,
                after=request.after,
            )
        )
        return {"schema": schema, "table": table_identifier}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{namespace:path}/{table_name}/schema/columns/{column_name}", dependencies=WRITE)
async def drop_column(
    namespace: str,
    table_name: str,
    column_name: str = Path(..., pattern=COLUMN_NAME_PATTERN),
):
    """Drop a column from a table.

    Cannot drop columns that are used in the partition spec.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        schema = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.drop_column(table_identifier, column_name)
        )
        return {"schema": schema, "table": table_identifier}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{namespace:path}/{table_name}/schema/columns/{column_name}/rename", dependencies=WRITE)
async def rename_column(
    namespace: str,
    table_name: str,
    column_name: str = Path(..., pattern=COLUMN_NAME_PATTERN),
    request: RenameColumnRequest = ...,
):
    """Rename a column in a table.

    Field IDs are preserved, ensuring time travel works correctly.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        schema = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.rename_column(table_identifier, column_name, request.new_name)
        )
        return {"schema": schema, "table": table_identifier}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.patch("/{namespace:path}/{table_name}/schema/columns/{column_name}", dependencies=WRITE)
async def update_column(
    namespace: str,
    table_name: str,
    column_name: str = Path(..., pattern=COLUMN_NAME_PATTERN),
    request: UpdateColumnRequest = ...,
):
    """Update a column's properties (type, doc, nullability).

    Type widening is only allowed for:
    - int/integer -> long
    - float -> double

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        schema = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.update_column(
                table_identifier,
                column_name,
                new_type=request.new_type,
                doc=request.doc,
                make_optional=request.make_optional,
            )
        )
        return {"schema": schema, "table": table_identifier}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{namespace:path}/{table_name}/schema/columns/{column_name}/position", dependencies=WRITE)
async def reorder_column(
    namespace: str,
    table_name: str,
    column_name: str = Path(..., pattern=COLUMN_NAME_PATTERN),
    request: ReorderColumnRequest = ...,
):
    """Reorder a column in the table schema.

    Position can be:
    - "first" to move column to the beginning
    - "after:{column_name}" to move column after another column

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        schema = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.reorder_column(table_identifier, column_name, request.position)
        )
        return {"schema": schema, "table": table_identifier}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{namespace:path}/{table_name}/schema/history", dependencies=READ)
async def get_schema_history(namespace: str, table_name: str):
    """Get the schema version history for a table.

    Returns all schema versions with field information.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        history = await loop.run_in_executor(
            _get_executor(),
            catalog.get_schema_history,
            table_identifier
        )
        return {
            "table": table_identifier,
            "schema_count": len(history),
            "schemas": history,
        }
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


# =========================================================================
# Row-Level Operation Endpoints
# =========================================================================


@router.delete("/{namespace:path}/{table_name}/data", dependencies=WRITE)
async def delete_rows(namespace: str, table_name: str, request: DeleteRowsRequest):
    """Delete rows from a table matching a filter expression.

    WARNING: This operation permanently deletes matching rows.
    Data can be recovered by rolling back to a previous snapshot.

    Requires:
    - A non-empty filter expression (to prevent accidental full table delete)
    - confirm=True in the request body

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        result = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.delete_rows(
                table_identifier,
                filter_expression=request.filter,
                confirm=request.confirm,
            )
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{namespace:path}/{table_name}/data", dependencies=WRITE)
async def overwrite_rows(namespace: str, table_name: str, request: OverwriteRowsRequest):
    """Overwrite rows matching a filter with new data.

    The provided data replaces all rows matching the filter.
    Requires a non-empty filter expression.

    Data format: {"col1": [val1, val2, ...], "col2": [val1, val2, ...]}

    Runs in thread pool to avoid blocking.
    """
    import pyarrow as pa

    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        # Convert columnar data to PyArrow table
        arrow_table = pa.table(request.data)

        result = await loop.run_in_executor(
            _get_executor(),
            lambda: catalog.overwrite_filtered(
                table_identifier,
                arrow_table=arrow_table,
                filter_expression=request.filter,
            )
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{namespace:path}/{table_name}", dependencies=WRITE)
async def drop_table(namespace: str, table_name: str):
    """Drop a table.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = _resolve_table_id(namespace, table_name)
    loop = asyncio.get_event_loop()

    try:
        await loop.run_in_executor(
            _get_executor(),
            catalog.drop_table,
            table_identifier
        )
        return {"status": "deleted", "table": table_identifier}
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


# NOTE: This catch-all route MUST be last as it matches any path
@router.get("/{namespace:path}", dependencies=READ)
async def list_tables_in_namespace(namespace: str):
    """List tables in a specific namespace.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    loop = asyncio.get_event_loop()

    try:
        tables = await loop.run_in_executor(
            _get_executor(),
            catalog.list_tables,
            namespace
        )
        return {"tables": tables, "namespace": namespace}
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Namespace not found: {namespace}")
