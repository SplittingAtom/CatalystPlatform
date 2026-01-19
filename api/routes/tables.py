"""Table management endpoints."""

from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from core.catalog import Catalog
from models import Database, Domain, Field, Quality, Table

router = APIRouter(prefix="/tables", tags=["Tables"])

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


class DomainDefinition(BaseModel):
    """Domain definition for API requests."""
    name: str
    description: Optional[str] = None


class DatabaseDefinition(BaseModel):
    """Database definition for API requests."""
    name: str
    quality: str = "bronze"
    description: Optional[str] = None


class CreateTableRequest(BaseModel):
    """Request to create a table."""
    domain: DomainDefinition
    database: DatabaseDefinition
    table: TableDefinition


@router.get("")
def list_all_tables():
    """List all tables across all namespaces."""
    catalog = get_catalog()
    return {"tables": catalog.list_all_tables()}


@router.get("/catalog/tree")
def get_catalog_tree():
    """Get full catalog hierarchy as a tree."""
    catalog = get_catalog()
    return {"tree": catalog.get_catalog_tree()}


@router.get("/catalog/domain/{domain}")
def get_domain_info(domain: str):
    """Get information about a domain."""
    catalog = get_catalog()
    try:
        info = catalog.get_domain_info(domain)
        if info["database_count"] == 0:
            raise HTTPException(status_code=404, detail=f"Domain not found: {domain}")
        return info
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/catalog/database/{domain}/{database}")
def get_database_info(domain: str, database: str):
    """Get information about a database namespace."""
    catalog = get_catalog()
    try:
        info = catalog.get_database_info(domain, database)
        return info
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Database not found: {domain}.{database}")


@router.get("/catalog/table/{domain}/{database}/{table_name}")
def get_full_table_info(domain: str, database: str, table_name: str):
    """Get comprehensive table metadata."""
    catalog = get_catalog()
    table_identifier = f"{domain}.{database}.{table_name}"
    try:
        return catalog.get_full_table_metadata(table_identifier)
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


@router.post("")
def create_table(request: CreateTableRequest):
    """Create a new table."""
    catalog = get_catalog()

    try:
        domain = Domain(name=request.domain.name, description=request.domain.description)
        quality = Quality(request.database.quality)
        database = Database(
            name=request.database.name,
            quality=quality,
            description=request.database.description,
        )

        table = Table(name=request.table.name, description=request.table.description)
        for field in request.table.fields:
            table.add_field(
                name=field.name,
                data_type=field.data_type,
                nullable=field.nullable,
                description=field.description,
            )

        table_id = catalog.create_table(domain, database, table)
        return {"table_identifier": table_id}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/{namespace:path}/{table_name}/schema")
def get_table_schema(namespace: str, table_name: str):
    """Get table schema."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"

    try:
        schema = catalog.get_table_schema(table_identifier)
        return {"schema": schema, "table": table_identifier}
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


@router.get("/{namespace:path}/{table_name}/metadata")
def get_table_metadata(namespace: str, table_name: str):
    """Get table metadata."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"

    try:
        metadata = catalog.get_table_metadata(table_identifier)
        return metadata
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


@router.get("/{namespace:path}/{table_name}/snapshots")
def get_table_snapshots(namespace: str, table_name: str):
    """Get table snapshot history."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"

    try:
        snapshots = catalog.get_table_snapshots(table_identifier)
        return {"snapshots": snapshots, "table": table_identifier}
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


@router.delete("/{namespace:path}/{table_name}")
def drop_table(namespace: str, table_name: str):
    """Drop a table."""
    catalog = get_catalog()
    table_identifier = f"{namespace}.{table_name}"

    try:
        catalog.drop_table(table_identifier)
        return {"status": "deleted", "table": table_identifier}
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


# NOTE: This catch-all route MUST be last as it matches any path
@router.get("/{namespace:path}")
def list_tables_in_namespace(namespace: str):
    """List tables in a specific namespace."""
    catalog = get_catalog()
    try:
        tables = catalog.list_tables(namespace)
        return {"tables": tables, "namespace": namespace}
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Namespace not found: {namespace}")
