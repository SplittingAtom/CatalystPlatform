"""Table management endpoints with async execution for improved scalability.

Catalog operations that may be slow (tree building, metadata loading) run in
a thread pool to prevent blocking the async event loop.
"""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from core.catalog import Catalog
from models import Catalog as CatalogModel, Namespace, Quality, Table

router = APIRouter(prefix="/tables", tags=["Tables"])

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


class TableDefinition(BaseModel):
    """Table definition for API requests."""
    name: str
    fields: list[FieldDefinition]
    description: Optional[str] = None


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


@router.get("")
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


@router.get("/catalog/tree")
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


@router.get("/catalog/{catalog_name}")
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


@router.get("/catalog/{catalog_name}/{namespace_name}")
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


@router.get("/catalog/{catalog_name}/{namespace_name}/{table_name}")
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


@router.post("")
def create_table(request: CreateTableRequest):
    """Create a new table."""
    catalog = get_catalog()

    try:
        catalog_model = CatalogModel(name=request.catalog.name, description=request.catalog.description)
        quality = Quality(request.namespace.quality)
        namespace_model = Namespace(
            name=request.namespace.name,
            quality=quality,
            description=request.namespace.description,
        )

        table = Table(name=request.table.name, description=request.table.description)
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


@router.get("/{namespace:path}/{table_name}/schema")
async def get_table_schema(namespace: str, table_name: str):
    """Get table schema.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
    loop = asyncio.get_event_loop()

    try:
        schema = await loop.run_in_executor(
            _get_executor(),
            catalog.get_table_schema,
            table_identifier
        )
        return {"schema": schema, "table": table_identifier}
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


@router.get("/{namespace:path}/{table_name}/metadata")
async def get_table_metadata(namespace: str, table_name: str):
    """Get table metadata.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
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


@router.get("/{namespace:path}/{table_name}/snapshots")
async def get_table_snapshots(namespace: str, table_name: str):
    """Get table snapshot history.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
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


@router.delete("/{namespace:path}/{table_name}")
async def drop_table(namespace: str, table_name: str):
    """Drop a table.

    Runs in thread pool to avoid blocking.
    """
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"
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
@router.get("/{namespace:path}")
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
