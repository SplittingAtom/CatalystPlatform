"""Iceberg catalog management."""

from typing import Any, Optional

import pyarrow as pa
from pyiceberg.catalog import load_catalog
from pyiceberg.catalog.sql import SqlCatalog
from pyiceberg.schema import Schema
from pyiceberg.types import (
    BinaryType,
    BooleanType,
    DateType,
    DoubleType,
    FloatType,
    IntegerType,
    LongType,
    NestedField,
    StringType,
    TimestampType,
)

from config import get_settings
from models import Database, Domain, Field, Quality, Table


# Mapping from simple type names to Iceberg types
TYPE_MAP = {
    "string": StringType(),
    "long": LongType(),
    "int": IntegerType(),
    "integer": IntegerType(),
    "double": DoubleType(),
    "float": FloatType(),
    "boolean": BooleanType(),
    "bool": BooleanType(),
    "timestamp": TimestampType(),
    "date": DateType(),
    "binary": BinaryType(),
}

# Mapping from Arrow types to Iceberg types
ARROW_TYPE_MAP = {
    pa.string(): "string",
    pa.large_string(): "string",
    pa.int8(): "integer",
    pa.int16(): "integer",
    pa.int32(): "integer",
    pa.int64(): "long",
    pa.uint8(): "integer",
    pa.uint16(): "integer",
    pa.uint32(): "long",
    pa.uint64(): "long",
    pa.float16(): "float",
    pa.float32(): "float",
    pa.float64(): "double",
    pa.bool_(): "boolean",
    pa.date32(): "date",
    pa.date64(): "date",
}


def arrow_type_to_iceberg(arrow_type: pa.DataType) -> str:
    """Convert Arrow type to Iceberg type string."""
    if arrow_type in ARROW_TYPE_MAP:
        return ARROW_TYPE_MAP[arrow_type]
    if pa.types.is_timestamp(arrow_type):
        return "timestamp"
    if pa.types.is_date(arrow_type):
        return "date"
    if pa.types.is_binary(arrow_type) or pa.types.is_large_binary(arrow_type):
        return "binary"
    if pa.types.is_boolean(arrow_type):
        return "boolean"
    if pa.types.is_integer(arrow_type):
        return "long"
    if pa.types.is_floating(arrow_type):
        return "double"
    # Default to string for unknown types
    return "string"


class Catalog:
    """Manages the Iceberg catalog and table operations."""

    def __init__(self):
        self.settings = get_settings()
        self._catalog: Optional[SqlCatalog] = None

    @property
    def catalog(self) -> SqlCatalog:
        """Lazy-load the catalog connection."""
        if self._catalog is None:
            self._catalog = load_catalog(
                self.settings.catalog.name,
                **{
                    "type": "sql",
                    "uri": self.settings.catalog.database_uri,
                    "warehouse": self.settings.s3.warehouse_path,
                    "py-io-impl": "pyiceberg.io.fsspec.FsspecFileIO",
                    "s3.endpoint": self.settings.s3.endpoint,
                    "s3.access-key-id": self.settings.s3.access_key,
                    "s3.secret-access-key": self.settings.s3.secret_key,
                    "s3.region": self.settings.s3.region,
                },
            )
        return self._catalog

    def _build_schema(self, table: Table) -> Schema:
        """Convert our Table model to an Iceberg Schema."""
        fields = []
        for i, f in enumerate(table.fields, start=1):
            iceberg_type = TYPE_MAP.get(f.data_type.lower())
            if iceberg_type is None:
                raise ValueError(f"Unknown data type: {f.data_type}")
            fields.append(
                NestedField(
                    field_id=i,
                    name=f.name,
                    field_type=iceberg_type,
                    required=not f.nullable,
                )
            )
        return Schema(*fields)

    def create_namespace(self, namespace: str, properties: Optional[dict[str, str]] = None) -> str:
        """Create a namespace (domain.database format)."""
        from pyiceberg.exceptions import NamespaceAlreadyExistsError

        try:
            self.catalog.create_namespace(namespace, properties=properties or {})
        except NamespaceAlreadyExistsError:
            pass  # Namespace already exists, that's fine

        return namespace

    def create_namespace_from_models(self, domain: Domain, database: Database) -> str:
        """Create a namespace from domain/database models."""
        namespace = f"{domain.name}.{database.name}"
        properties = {
            "domain": domain.name,
            "quality": database.quality.value,
            "description": database.description or "",
        }
        return self.create_namespace(namespace, properties)

    def create_table(self, domain: Domain, database: Database, table: Table) -> str:
        """Create an Iceberg table from our Table model."""
        namespace = self.create_namespace_from_models(domain, database)
        full_name = f"{namespace}.{table.name}"

        # Check if table exists
        existing_tables = [t[2] for t in self.catalog.list_tables(namespace)]
        if table.name in existing_tables:
            return full_name

        schema = self._build_schema(table)
        self.catalog.create_table(
            identifier=full_name,
            schema=schema,
            properties={
                "description": table.description or "",
                "domain": domain.name,
                "database": database.name,
                "quality": database.quality.value,
            },
        )
        return full_name

    def create_table_from_arrow(
        self,
        namespace: str,
        table_name: str,
        arrow_schema: pa.Schema,
        properties: Optional[dict[str, str]] = None,
    ) -> str:
        """Create an Iceberg table from an Arrow schema."""
        # Ensure namespace exists
        self.create_namespace(namespace)

        full_name = f"{namespace}.{table_name}"

        # Check if table exists
        existing_tables = [t[2] for t in self.catalog.list_tables(namespace)]
        if table_name in existing_tables:
            return full_name

        # Convert Arrow schema to Iceberg schema
        fields = []
        for i, arrow_field in enumerate(arrow_schema, start=1):
            iceberg_type_name = arrow_type_to_iceberg(arrow_field.type)
            iceberg_type = TYPE_MAP.get(iceberg_type_name, StringType())
            fields.append(
                NestedField(
                    field_id=i,
                    name=arrow_field.name,
                    field_type=iceberg_type,
                    required=not arrow_field.nullable,
                )
            )

        schema = Schema(*fields)
        self.catalog.create_table(
            identifier=full_name,
            schema=schema,
            properties=properties or {},
        )
        return full_name

    def get_table(self, table_identifier: str):
        """Get an Iceberg table by its full identifier (domain.database.table)."""
        return self.catalog.load_table(table_identifier)

    def get_table_schema(self, table_identifier: str) -> list[dict[str, Any]]:
        """Get table schema as a list of field dictionaries."""
        table = self.get_table(table_identifier)
        return [
            {
                "name": field.name,
                "type": str(field.field_type),
                "nullable": not field.required,
                "field_id": field.field_id,
            }
            for field in table.schema().fields
        ]

    def get_table_metadata(self, table_identifier: str) -> dict[str, Any]:
        """Get table metadata including properties and location."""
        table = self.get_table(table_identifier)
        return {
            "identifier": table_identifier,
            "location": table.location(),
            "properties": dict(table.properties),
            "current_snapshot_id": table.current_snapshot().snapshot_id if table.current_snapshot() else None,
        }

    def get_table_snapshots(self, table_identifier: str) -> list[dict[str, Any]]:
        """Get list of table snapshots."""
        table = self.get_table(table_identifier)
        snapshots = []
        for snapshot in table.snapshots():
            snapshots.append(
                {
                    "snapshot_id": snapshot.snapshot_id,
                    "parent_snapshot_id": snapshot.parent_snapshot_id,
                    "timestamp_ms": snapshot.timestamp_ms,
                    "operation": snapshot.summary.operation if snapshot.summary else None,
                    "summary": snapshot.summary.model_dump() if snapshot.summary else {},
                }
            )
        return snapshots

    def list_namespaces(self) -> list[str]:
        """List all namespaces in the catalog (two-level: domain.database)."""
        result = []
        # Get top-level namespaces (domains)
        for domain_ns in self.catalog.list_namespaces():
            # Get sub-namespaces (databases within the domain)
            sub_namespaces = self.catalog.list_namespaces(domain_ns)
            for ns in sub_namespaces:
                result.append(".".join(ns))
        return result

    def list_all_tables(self) -> list[str]:
        """List all tables across all namespaces."""
        result = []
        for namespace in self.list_namespaces():
            for table_tuple in self.catalog.list_tables(namespace):
                result.append(".".join(table_tuple))
        return result

    def list_tables(self, namespace: str) -> list[str]:
        """List all tables in a namespace."""
        return [t[2] for t in self.catalog.list_tables(namespace)]

    def drop_table(self, table_identifier: str) -> None:
        """Drop a table from the catalog."""
        self.catalog.drop_table(table_identifier)

    def table_exists(self, table_identifier: str) -> bool:
        """Check if a table exists."""
        try:
            self.catalog.load_table(table_identifier)
            return True
        except Exception:
            return False

    def get_catalog_tree(self) -> dict[str, Any]:
        """Get full catalog hierarchy as a tree structure."""
        tree: dict[str, Any] = {}

        for namespace in self.list_namespaces():
            parts = namespace.split(".")
            if len(parts) >= 2:
                domain, database = parts[0], parts[1]
                if domain not in tree:
                    tree[domain] = {"databases": {}}
                if database not in tree[domain]["databases"]:
                    # Get namespace properties to extract quality tier
                    props = self.get_namespace_properties(namespace)
                    quality = props.get("quality", "bronze")
                    tree[domain]["databases"][database] = {"tables": [], "quality": quality}

                tables = self.list_tables(namespace)
                tree[domain]["databases"][database]["tables"] = tables

        return tree

    def get_namespace_properties(self, namespace: str) -> dict[str, str]:
        """Get properties of a namespace."""
        try:
            props = self.catalog.load_namespace_properties(namespace)
            return dict(props) if props else {}
        except Exception:
            return {}

    def get_domain_info(self, domain: str) -> dict[str, Any]:
        """Get information about a domain (top-level namespace)."""
        databases = []
        table_count = 0

        # Find all databases in this domain
        for namespace in self.list_namespaces():
            parts = namespace.split(".")
            if len(parts) >= 2 and parts[0] == domain:
                db_name = parts[1]
                db_tables = self.list_tables(namespace)
                databases.append({
                    "name": db_name,
                    "table_count": len(db_tables),
                })
                table_count += len(db_tables)

        return {
            "domain": domain,
            "database_count": len(databases),
            "table_count": table_count,
            "databases": databases,
        }

    def get_database_info(self, domain: str, database: str) -> dict[str, Any]:
        """Get information about a database namespace."""
        namespace = f"{domain}.{database}"
        props = self.get_namespace_properties(namespace)
        tables = self.list_tables(namespace)

        # Get summary info for each table
        table_info = []
        for table_name in tables:
            try:
                table = self.get_table(f"{namespace}.{table_name}")
                snapshot = table.current_snapshot()
                table_info.append({
                    "name": table_name,
                    "location": table.location(),
                    "current_snapshot_id": snapshot.snapshot_id if snapshot else None,
                    "last_updated_ms": snapshot.timestamp_ms if snapshot else None,
                })
            except Exception:
                table_info.append({"name": table_name, "error": "Failed to load"})

        return {
            "namespace": namespace,
            "domain": domain,
            "database": database,
            "properties": props,
            "table_count": len(tables),
            "tables": table_info,
        }

    def get_full_table_metadata(self, table_identifier: str) -> dict[str, Any]:
        """Get comprehensive table metadata including snapshots and statistics."""
        table = self.get_table(table_identifier)
        snapshot = table.current_snapshot()

        # Get schema info
        schema_fields = [
            {
                "field_id": field.field_id,
                "name": field.name,
                "type": str(field.field_type),
                "nullable": not field.required,
            }
            for field in table.schema().fields
        ]

        # Get snapshot history
        snapshots = []
        for snap in table.snapshots():
            snapshots.append({
                "snapshot_id": snap.snapshot_id,
                "parent_snapshot_id": snap.parent_snapshot_id,
                "timestamp_ms": snap.timestamp_ms,
                "operation": snap.summary.operation if snap.summary else None,
                "summary": snap.summary.model_dump() if snap.summary else {},
            })

        # Parse table identifier
        parts = table_identifier.split(".")
        domain = parts[0] if len(parts) > 0 else ""
        database = parts[1] if len(parts) > 1 else ""
        table_name = parts[2] if len(parts) > 2 else ""

        return {
            "identifier": table_identifier,
            "domain": domain,
            "database": database,
            "table": table_name,
            "location": table.location(),
            "properties": dict(table.properties),
            "schema": schema_fields,
            "current_snapshot_id": snapshot.snapshot_id if snapshot else None,
            "last_updated_ms": snapshot.timestamp_ms if snapshot else None,
            "snapshot_count": len(snapshots),
            "snapshots": snapshots,
        }
