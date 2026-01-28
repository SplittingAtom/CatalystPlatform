"""Iceberg catalog management with multi-bucket support."""

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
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
from config.settings import get_app_db_uri
from models import Catalog as CatalogModel, Namespace, Table
from models.storage import BucketResolution, StorageTier

logger = logging.getLogger(__name__)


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
    """Manages the Iceberg catalog and table operations with multi-bucket support."""

    def __init__(self):
        self.settings = get_settings()
        self._catalog: Optional[SqlCatalog] = None
        self._bucket_catalogs: dict[str, SqlCatalog] = {}  # Cache catalogs by bucket
        self._storage_repo = None

    def _get_storage_repository(self):
        """Lazy-load the storage repository."""
        if self._storage_repo is None:
            db_uri = get_app_db_uri()
            if db_uri:
                from core.storage_repository import StorageRepository

                self._storage_repo = StorageRepository(db_uri)
        return self._storage_repo

    @property
    def catalog(self) -> SqlCatalog:
        """Lazy-load the default catalog connection."""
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

    def _get_catalog_for_bucket(self, bucket: BucketResolution) -> SqlCatalog:
        """Get or create a catalog instance for a specific bucket.

        This allows tables to be stored in different S3 buckets based on tier.
        """
        cache_key = f"{bucket.bucket_name}:{bucket.endpoint}"

        if cache_key not in self._bucket_catalogs:
            # Use bucket-specific credentials if available, otherwise fall back to default
            access_key = bucket.access_key_id or self.settings.s3.access_key
            secret_key = bucket.secret_access_key or self.settings.s3.secret_key

            self._bucket_catalogs[cache_key] = load_catalog(
                self.settings.catalog.name,
                **{
                    "type": "sql",
                    "uri": self.settings.catalog.database_uri,
                    "warehouse": bucket.warehouse_path,
                    "py-io-impl": "pyiceberg.io.fsspec.FsspecFileIO",
                    "s3.endpoint": bucket.endpoint,
                    "s3.access-key-id": access_key,
                    "s3.secret-access-key": secret_key,
                    "s3.region": bucket.region,
                },
            )
            logger.info(f"Created catalog for bucket: {bucket.bucket_name}")

        return self._bucket_catalogs[cache_key]

    def resolve_bucket_for_tier(self, tier: StorageTier, namespace: Optional[str] = None) -> Optional[BucketResolution]:
        """Resolve the appropriate bucket for a tier and optional namespace.

        Returns None if no bucket is configured.
        """
        storage_repo = self._get_storage_repository()
        if not storage_repo:
            return None

        if namespace:
            return storage_repo.resolve_bucket(namespace, tier)
        else:
            return storage_repo.get_bucket_for_tier(tier)

    def get_catalog_for_tier(self, tier: StorageTier, namespace: Optional[str] = None) -> SqlCatalog:
        """Get the appropriate catalog for a tier.

        If multi-bucket is enabled and a bucket is configured for this tier,
        returns a catalog configured for that bucket. Otherwise returns the default catalog.
        """
        bucket = self.resolve_bucket_for_tier(tier, namespace)
        if bucket:
            return self._get_catalog_for_bucket(bucket)
        return self.catalog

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
        """Create a namespace (catalog.namespace format)."""
        from pyiceberg.exceptions import NamespaceAlreadyExistsError

        try:
            self.catalog.create_namespace(namespace, properties=properties or {})
        except NamespaceAlreadyExistsError:
            pass  # Namespace already exists, that's fine

        return namespace

    def create_namespace_from_models(self, catalog: CatalogModel, namespace_model: Namespace) -> str:
        """Create a namespace from catalog/namespace models.

        If multi-bucket storage is enabled, creates namespace in the appropriate bucket.
        """
        namespace = f"{catalog.name}.{namespace_model.name}"
        properties = {
            "catalog": catalog.name,
            "quality": namespace_model.quality.value,
            "description": namespace_model.description or "",
        }

        # Get the appropriate catalog based on tier
        tier = StorageTier(namespace_model.quality.value)
        target_catalog = self.get_catalog_for_tier(tier, namespace)

        from pyiceberg.exceptions import NamespaceAlreadyExistsError

        try:
            target_catalog.create_namespace(namespace, properties=properties)
        except NamespaceAlreadyExistsError:
            pass

        return namespace

    def create_table(self, catalog: CatalogModel, namespace_model: Namespace, table: Table) -> str:
        """Create an Iceberg table from our Table model.

        If multi-bucket storage is enabled, creates table in the bucket
        configured for the namespace's quality tier.
        """
        namespace = f"{catalog.name}.{namespace_model.name}"
        full_name = f"{namespace}.{table.name}"

        # Get the appropriate catalog based on tier
        tier = StorageTier(namespace_model.quality.value)
        target_catalog = self.get_catalog_for_tier(tier, namespace)

        # Ensure namespace exists in target catalog
        self.create_namespace_from_models(catalog, namespace_model)

        # Check if table exists
        existing_tables = [t[2] for t in target_catalog.list_tables(namespace)]
        if table.name in existing_tables:
            return full_name

        schema = self._build_schema(table)

        # Build properties including bucket info if multi-bucket enabled
        properties = {
            "description": table.description or "",
            "catalog": catalog.name,
            "namespace": namespace_model.name,
            "quality": namespace_model.quality.value,
        }

        # Add bucket info to properties for traceability
        bucket = self.resolve_bucket_for_tier(tier, namespace)
        if bucket:
            properties["storage.bucket"] = bucket.bucket_name
            properties["storage.resolution_method"] = bucket.resolution_method

        target_catalog.create_table(
            identifier=full_name,
            schema=schema,
            properties=properties,
        )
        return full_name

    def create_table_from_arrow(
        self,
        namespace: str,
        table_name: str,
        arrow_schema: pa.Schema,
        properties: Optional[dict[str, str]] = None,
        tier: Optional[StorageTier] = None,
        force: bool = False,
    ) -> str:
        """Create an Iceberg table from an Arrow schema.

        Args:
            namespace: The namespace (catalog.namespace format)
            table_name: Name for the new table
            arrow_schema: PyArrow schema defining the table structure
            properties: Optional table properties
            tier: Optional quality tier for bucket routing (defaults to bronze)
            force: Skip existence check (use after dropping a table)
        """
        # Determine tier from namespace or default to bronze
        if tier is None:
            # Try to extract tier from namespace (e.g., "baseball.bronze" -> bronze)
            parts = namespace.split(".")
            if len(parts) >= 2:
                try:
                    tier = StorageTier(parts[1].lower())
                except ValueError:
                    tier = StorageTier.BRONZE
            else:
                tier = StorageTier.BRONZE

        # Get the appropriate catalog based on tier
        target_catalog = self.get_catalog_for_tier(tier, namespace)

        # Ensure namespace exists
        from pyiceberg.exceptions import NamespaceAlreadyExistsError

        try:
            target_catalog.create_namespace(namespace, properties={})
        except NamespaceAlreadyExistsError:
            pass

        full_name = f"{namespace}.{table_name}"

        # Check if table exists (skip if force=True)
        if not force:
            existing_tables = [t[2] for t in target_catalog.list_tables(namespace)]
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

        # Build properties with bucket info
        table_properties = dict(properties or {})
        bucket = self.resolve_bucket_for_tier(tier, namespace)
        if bucket:
            table_properties["storage.bucket"] = bucket.bucket_name
            table_properties["storage.resolution_method"] = bucket.resolution_method

        target_catalog.create_table(
            identifier=full_name,
            schema=schema,
            properties=table_properties,
        )
        return full_name

    def get_table(self, table_identifier: str):
        """Get an Iceberg table by its full identifier (catalog.namespace.table).

        Uses the appropriate catalog with correct S3 credentials based on the
        table's namespace quality tier (bronze/silver/gold).
        """
        # Parse identifier to get namespace
        parts = table_identifier.split(".")
        if len(parts) >= 2:
            namespace = f"{parts[0]}.{parts[1]}"

            # Get namespace properties to determine quality tier
            props = self.get_namespace_properties(namespace)
            tier_name = props.get("quality", "bronze").lower()

            try:
                tier = StorageTier(tier_name)
                # Use bucket-specific catalog with correct credentials
                bucket = self.resolve_bucket_for_tier(tier, namespace)
                if bucket:
                    logger.debug(f"Loading table {table_identifier} from bucket {bucket.bucket_name}")
                    target_catalog = self._get_catalog_for_bucket(bucket)
                    return target_catalog.load_table(table_identifier)
            except ValueError:
                # Not a recognized tier, fall back to default catalog
                logger.debug(f"Unknown tier '{tier_name}' for {table_identifier}, using default catalog")

        # Fall back to default catalog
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
        """List all namespaces in the catalog (two-level: catalog.namespace)."""
        result = []
        # Get top-level namespaces (catalogs)
        for catalog_ns in self.catalog.list_namespaces():
            # Get sub-namespaces within the catalog
            sub_namespaces = self.catalog.list_namespaces(catalog_ns)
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
                catalog_name, namespace_name = parts[0], parts[1]
                if catalog_name not in tree:
                    tree[catalog_name] = {"namespaces": {}}
                if namespace_name not in tree[catalog_name]["namespaces"]:
                    # Get namespace properties to extract quality tier
                    props = self.get_namespace_properties(namespace)
                    quality = props.get("quality", "bronze")
                    tree[catalog_name]["namespaces"][namespace_name] = {"tables": [], "quality": quality}

                tables = self.list_tables(namespace)
                tree[catalog_name]["namespaces"][namespace_name]["tables"] = tables

        return tree

    def get_namespace_properties(self, namespace: str) -> dict[str, str]:
        """Get properties of a namespace."""
        try:
            props = self.catalog.load_namespace_properties(namespace)
            return dict(props) if props else {}
        except Exception:
            return {}

    def get_catalog_info(self, catalog_name: str) -> dict[str, Any]:
        """Get information about a catalog (top-level namespace)."""
        namespaces = []
        table_count = 0

        # Find all namespaces in this catalog
        for namespace in self.list_namespaces():
            parts = namespace.split(".")
            if len(parts) >= 2 and parts[0] == catalog_name:
                ns_name = parts[1]
                ns_tables = self.list_tables(namespace)
                namespaces.append({
                    "name": ns_name,
                    "table_count": len(ns_tables),
                })
                table_count += len(ns_tables)

        return {
            "catalog": catalog_name,
            "namespace_count": len(namespaces),
            "table_count": table_count,
            "namespaces": namespaces,
        }

    def _load_table_info(self, namespace: str, table_name: str) -> dict[str, Any]:
        """Load full info for a single table including snapshot."""
        try:
            table = self.get_table(f"{namespace}.{table_name}")
            snapshot = table.current_snapshot()
            return {
                "name": table_name,
                "location": table.location(),
                "current_snapshot_id": snapshot.snapshot_id if snapshot else None,
                "last_updated_ms": snapshot.timestamp_ms if snapshot else None,
            }
        except Exception as e:
            logger.warning(f"Failed to load table {namespace}.{table_name}: {e}")
            return {"name": table_name, "error": "Failed to load"}

    def get_namespace_info(
        self, catalog_name: str, namespace_name: str, include_snapshots: bool = False
    ) -> dict[str, Any]:
        """Get information about a namespace.

        Args:
            catalog_name: The catalog name
            namespace_name: The namespace name
            include_snapshots: If True, load full table metadata including snapshots.
                              If False (default), only return table names for fast listing.
        """
        namespace = f"{catalog_name}.{namespace_name}"
        props = self.get_namespace_properties(namespace)
        tables = self.list_tables(namespace)

        if include_snapshots and tables:
            # Load table info sequentially to avoid thread-safety issues with PyIceberg
            # Each table load requires catalog database access which isn't thread-safe
            table_info = []
            for table_name in sorted(tables):
                table_info.append(self._load_table_info(namespace, table_name))
        else:
            # Fast path: just return table names without loading full metadata
            # This is the default and recommended for listing views
            table_info = [{"name": name} for name in sorted(tables)]

        return {
            "namespace": namespace,
            "catalog": catalog_name,
            "namespace_name": namespace_name,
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
        catalog_name = parts[0] if len(parts) > 0 else ""
        namespace_name = parts[1] if len(parts) > 1 else ""
        table_name = parts[2] if len(parts) > 2 else ""

        return {
            "identifier": table_identifier,
            "catalog": catalog_name,
            "namespace": namespace_name,
            "table": table_name,
            "location": table.location(),
            "properties": dict(table.properties),
            "schema": schema_fields,
            "current_snapshot_id": snapshot.snapshot_id if snapshot else None,
            "last_updated_ms": snapshot.timestamp_ms if snapshot else None,
            "snapshot_count": len(snapshots),
            "snapshots": snapshots,
        }
