"""Iceberg catalog management with multi-bucket support."""

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Optional

import pyarrow as pa
from pyiceberg.catalog import load_catalog
from pyiceberg.catalog.sql import SqlCatalog
from pyiceberg.partitioning import PartitionField as IcebergPartitionField, PartitionSpec
from pyiceberg.schema import Schema
from pyiceberg.transforms import (
    BucketTransform,
    DayTransform,
    HourTransform,
    IdentityTransform,
    MonthTransform,
    TruncateTransform,
    YearTransform,
)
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
from models.catalog import PartitionField, PartitionTransform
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

# Allowed type widenings for schema evolution
# Maps (from_type, to_type) -> resulting Iceberg type
ALLOWED_TYPE_WIDENINGS = {
    ("int", "long"): LongType(),
    ("integer", "long"): LongType(),
    ("float", "double"): DoubleType(),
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

    def _build_partition_spec(self, table: Table, schema: Schema) -> Optional[PartitionSpec]:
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

        Supports partition specifications via table.partition_by.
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

        # Build partition spec if partitions are defined
        partition_spec = self._build_partition_spec(table, schema)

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

        # Add partition info for metadata visibility
        if table.partition_by:
            properties["partition.spec"] = ",".join(
                pf.to_spec_string() for pf in table.partition_by
            )

        # Create table with partition spec if defined
        create_kwargs = {
            "identifier": full_name,
            "schema": schema,
            "properties": properties,
        }
        if partition_spec:
            create_kwargs["partition_spec"] = partition_spec

        target_catalog.create_table(**create_kwargs)
        return full_name

    def create_table_from_arrow(
        self,
        namespace: str,
        table_name: str,
        arrow_schema: pa.Schema,
        properties: Optional[dict[str, str]] = None,
        tier: Optional[StorageTier] = None,
        force: bool = False,
        partition_by: Optional[list[PartitionField]] = None,
    ) -> str:
        """Create an Iceberg table from an Arrow schema.

        Args:
            namespace: The namespace (catalog.namespace format)
            table_name: Name for the new table
            arrow_schema: PyArrow schema defining the table structure
            properties: Optional table properties
            tier: Optional quality tier for bucket routing (defaults to bronze)
            force: Skip existence check (use after dropping a table)
            partition_by: Optional list of partition field definitions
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

        # Build partition spec if partitions are defined
        partition_spec = None
        if partition_by:
            # Build field name to field ID mapping
            field_ids = {f.name: f.field_id for f in schema.fields}

            partition_fields = []
            for i, pf in enumerate(partition_by):
                if pf.source_column not in field_ids:
                    raise ValueError(
                        f"Partition column '{pf.source_column}' not found in schema. "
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

                partition_fields.append(
                    IcebergPartitionField(
                        source_id=source_id,
                        field_id=1000 + i,
                        transform=transform,
                        name=pf.name,
                    )
                )

            partition_spec = PartitionSpec(*partition_fields)

        # Build properties with bucket info
        table_properties = dict(properties or {})
        bucket = self.resolve_bucket_for_tier(tier, namespace)
        if bucket:
            table_properties["storage.bucket"] = bucket.bucket_name
            table_properties["storage.resolution_method"] = bucket.resolution_method

        # Add partition info for metadata visibility
        if partition_by:
            table_properties["partition.spec"] = ",".join(
                pf.to_spec_string() for pf in partition_by
            )

        # Create table with partition spec if defined
        create_kwargs = {
            "identifier": full_name,
            "schema": schema,
            "properties": table_properties,
        }
        if partition_spec:
            create_kwargs["partition_spec"] = partition_spec

        target_catalog.create_table(**create_kwargs)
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

    def get_partition_spec(self, table_identifier: str) -> list[dict[str, Any]]:
        """Get the partition specification for a table.

        Args:
            table_identifier: Full table path (catalog.namespace.table)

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

            field_info: dict[str, Any] = {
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

    def get_snapshot_at_timestamp(
        self,
        table_identifier: str,
        timestamp: datetime,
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
    ) -> pa.Table:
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
        table = self.get_table(table_identifier)

        # Validate snapshot exists
        valid_ids = {s.snapshot_id for s in table.snapshots()}
        if snapshot_id not in valid_ids:
            raise ValueError(
                f"Snapshot {snapshot_id} not found. "
                f"Valid snapshots: {sorted(valid_ids)}"
            )

        # Build scan kwargs
        scan_kwargs: dict[str, Any] = {"snapshot_id": snapshot_id}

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
        snapshot_id: int,
    ) -> dict[str, Any]:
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

        current_snapshot = table.current_snapshot()
        old_snapshot_id = current_snapshot.snapshot_id if current_snapshot else None

        # Perform rollback
        table.manage_snapshots().rollback_to_snapshot(snapshot_id).commit()

        # Reload table to get updated state
        table = self.get_table(table_identifier)
        current_snapshot = table.current_snapshot()
        new_snapshot_id = current_snapshot.snapshot_id if current_snapshot else None

        return {
            "table": table_identifier,
            "previous_snapshot_id": old_snapshot_id,
            "current_snapshot_id": new_snapshot_id,
            "rolled_back_to": snapshot_id,
            "success": True,
        }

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

    # =========================================================================
    # Schema Evolution Methods (Phase 2)
    # =========================================================================

    def _validate_column_name(self, name: str) -> None:
        """Validate column name follows naming convention.

        Names must be lowercase, start with a letter, and contain only
        letters, numbers, and underscores.
        """
        import re

        pattern = r"^[a-z][a-z0-9_]*$"
        if not re.match(pattern, name):
            raise ValueError(
                f"Invalid column name '{name}'. Names must be lowercase, "
                "start with a letter, and contain only letters, numbers, and underscores."
            )

    def add_column(
        self,
        table_identifier: str,
        column_name: str,
        data_type: str,
        nullable: bool = True,
        doc: Optional[str] = None,
        after: Optional[str] = None,
    ) -> dict[str, Any]:
        """Add a new column to an Iceberg table.

        Args:
            table_identifier: Full table path (catalog.namespace.table)
            column_name: Name of the new column
            data_type: Iceberg data type (string, long, double, etc.)
            nullable: Whether the column allows nulls (default True)
            doc: Optional documentation string
            after: Optional column name to insert after (None = append at end)

        Returns:
            Dict with operation result including new schema

        Raises:
            ValueError: If column name invalid or already exists, or type unknown
        """
        self._validate_column_name(column_name)

        iceberg_type = TYPE_MAP.get(data_type.lower())
        if iceberg_type is None:
            raise ValueError(
                f"Unknown data type: {data_type}. "
                f"Valid types: {list(TYPE_MAP.keys())}"
            )

        table = self.get_table(table_identifier)
        schema = table.schema()

        # Check column doesn't already exist
        existing_names = {f.name for f in schema.fields}
        if column_name in existing_names:
            raise ValueError(f"Column '{column_name}' already exists in table")

        # Validate 'after' column exists if specified
        if after is not None and after not in existing_names:
            raise ValueError(
                f"Column '{after}' not found. Cannot insert after non-existent column."
            )

        # Use PyIceberg's UpdateSchema API
        with table.update_schema() as update:
            if after is not None:
                # Add column after specified position
                update.add_column(
                    column_name,
                    iceberg_type,
                    doc=doc,
                    required=not nullable,
                )
                update.move_after(column_name, after)
            else:
                # Append at end
                update.add_column(
                    column_name,
                    iceberg_type,
                    doc=doc,
                    required=not nullable,
                )

        # Reload table to get updated schema
        table = self.get_table(table_identifier)
        new_schema = [
            {
                "name": f.name,
                "type": str(f.field_type),
                "nullable": not f.required,
                "field_id": f.field_id,
            }
            for f in table.schema().fields
        ]

        return {
            "table": table_identifier,
            "operation": "add_column",
            "column_added": column_name,
            "success": True,
            "schema": new_schema,
        }

    def drop_column(self, table_identifier: str, column_name: str) -> dict[str, Any]:
        """Drop a column from an Iceberg table.

        Args:
            table_identifier: Full table path
            column_name: Name of column to drop

        Returns:
            Dict with operation result

        Raises:
            ValueError: If column doesn't exist or is a partition column
        """
        table = self.get_table(table_identifier)
        schema = table.schema()

        # Check column exists
        existing_names = {f.name: f.field_id for f in schema.fields}
        if column_name not in existing_names:
            raise ValueError(f"Column '{column_name}' not found in table")

        # Check if column is used in partitioning
        spec = table.spec()
        partition_source_ids = {pf.source_id for pf in spec.fields}
        column_field_id = existing_names[column_name]

        if column_field_id in partition_source_ids:
            raise ValueError(
                f"Cannot drop column '{column_name}' because it is used in partitioning. "
                "Drop the partition first if you need to remove this column."
            )

        # Use PyIceberg's UpdateSchema API
        with table.update_schema() as update:
            update.delete_column(column_name)

        # Reload table to get updated schema
        table = self.get_table(table_identifier)
        new_schema = [
            {
                "name": f.name,
                "type": str(f.field_type),
                "nullable": not f.required,
                "field_id": f.field_id,
            }
            for f in table.schema().fields
        ]

        return {
            "table": table_identifier,
            "operation": "drop_column",
            "column_dropped": column_name,
            "success": True,
            "schema": new_schema,
        }

    def rename_column(
        self,
        table_identifier: str,
        old_name: str,
        new_name: str,
    ) -> dict[str, Any]:
        """Rename a column in an Iceberg table.

        Field IDs are preserved, ensuring time travel works correctly.

        Args:
            table_identifier: Full table path
            old_name: Current column name
            new_name: New column name

        Returns:
            Dict with operation result

        Raises:
            ValueError: If old column doesn't exist, new name invalid, or new name exists
        """
        self._validate_column_name(new_name)

        table = self.get_table(table_identifier)
        schema = table.schema()

        # Check old column exists
        existing_names = {f.name for f in schema.fields}
        if old_name not in existing_names:
            raise ValueError(f"Column '{old_name}' not found in table")

        # Check new name doesn't already exist
        if new_name in existing_names:
            raise ValueError(f"Column '{new_name}' already exists in table")

        # Use PyIceberg's UpdateSchema API
        with table.update_schema() as update:
            update.rename_column(old_name, new_name)

        # Reload table to get updated schema
        table = self.get_table(table_identifier)
        new_schema = [
            {
                "name": f.name,
                "type": str(f.field_type),
                "nullable": not f.required,
                "field_id": f.field_id,
            }
            for f in table.schema().fields
        ]

        return {
            "table": table_identifier,
            "operation": "rename_column",
            "old_name": old_name,
            "new_name": new_name,
            "success": True,
            "schema": new_schema,
        }

    def update_column(
        self,
        table_identifier: str,
        column_name: str,
        new_type: Optional[str] = None,
        doc: Optional[str] = None,
        make_optional: bool = False,
    ) -> dict[str, Any]:
        """Update a column's type, documentation, or nullability.

        Only type widening is allowed (int→long, float→double).

        Args:
            table_identifier: Full table path
            column_name: Name of column to update
            new_type: New data type (only widening allowed)
            doc: New documentation string
            make_optional: If True, make column nullable

        Returns:
            Dict with operation result

        Raises:
            ValueError: If column doesn't exist or type change not allowed
        """
        table = self.get_table(table_identifier)
        schema = table.schema()

        # Find the column
        column_field = None
        for field in schema.fields:
            if field.name == column_name:
                column_field = field
                break

        if column_field is None:
            raise ValueError(f"Column '{column_name}' not found in table")

        changes_made = []

        with table.update_schema() as update:
            # Handle type widening
            if new_type is not None:
                current_type = str(column_field.field_type).lower()
                new_type_lower = new_type.lower()

                # Check if this is an allowed widening
                key = (current_type, new_type_lower)
                if key not in ALLOWED_TYPE_WIDENINGS:
                    raise ValueError(
                        f"Cannot change column type from '{current_type}' to '{new_type}'. "
                        f"Only widening is allowed: int→long, float→double."
                    )

                iceberg_type = ALLOWED_TYPE_WIDENINGS[key]
                update.update_column(column_name, field_type=iceberg_type)
                changes_made.append(f"type: {current_type} → {new_type_lower}")

            # Handle documentation update
            if doc is not None:
                update.update_column(column_name, doc=doc)
                changes_made.append("doc updated")

            # Handle making column optional (nullable)
            if make_optional and column_field.required:
                update.make_column_optional(column_name)
                changes_made.append("made optional")

        # Reload table to get updated schema
        table = self.get_table(table_identifier)
        new_schema = [
            {
                "name": f.name,
                "type": str(f.field_type),
                "nullable": not f.required,
                "field_id": f.field_id,
            }
            for f in table.schema().fields
        ]

        return {
            "table": table_identifier,
            "operation": "update_column",
            "column": column_name,
            "changes": changes_made,
            "success": True,
            "schema": new_schema,
        }

    def reorder_column(
        self,
        table_identifier: str,
        column_name: str,
        position: str,
    ) -> dict[str, Any]:
        """Change a column's position in the schema.

        Args:
            table_identifier: Full table path
            column_name: Name of column to move
            position: "first" to move to beginning, or name of column to insert after

        Returns:
            Dict with operation result

        Raises:
            ValueError: If column doesn't exist or position invalid
        """
        table = self.get_table(table_identifier)
        schema = table.schema()

        existing_names = {f.name for f in schema.fields}

        # Check column exists
        if column_name not in existing_names:
            raise ValueError(f"Column '{column_name}' not found in table")

        # Validate position
        if position.lower() != "first" and position not in existing_names:
            raise ValueError(
                f"Invalid position '{position}'. Use 'first' or an existing column name."
            )

        if position == column_name:
            raise ValueError("Cannot move column after itself")

        with table.update_schema() as update:
            if position.lower() == "first":
                update.move_first(column_name)
            else:
                update.move_after(column_name, position)

        # Reload table to get updated schema
        table = self.get_table(table_identifier)
        new_schema = [
            {
                "name": f.name,
                "type": str(f.field_type),
                "nullable": not f.required,
                "field_id": f.field_id,
            }
            for f in table.schema().fields
        ]

        return {
            "table": table_identifier,
            "operation": "reorder_column",
            "column": column_name,
            "position": position,
            "success": True,
            "schema": new_schema,
        }

    def get_schema_history(self, table_identifier: str) -> dict[str, Any]:
        """Get the schema evolution history for a table.

        Returns all schema versions with their field definitions.

        Args:
            table_identifier: Full table path

        Returns:
            Dict with table identifier and list of schema versions
        """
        table = self.get_table(table_identifier)

        # Get all schema versions from table metadata
        # PyIceberg provides access to schema history through metadata
        schema_versions = []

        # Get current schema
        current_schema = table.schema()
        schema_versions.append({
            "schema_id": current_schema.schema_id,
            "fields": [
                {
                    "field_id": f.field_id,
                    "name": f.name,
                    "type": str(f.field_type),
                    "nullable": not f.required,
                    "doc": f.doc,
                }
                for f in current_schema.fields
            ],
            "is_current": True,
        })

        # Try to get historical schemas from metadata if available
        try:
            metadata = table.metadata
            if hasattr(metadata, "schemas"):
                for schema in metadata.schemas:
                    if schema.schema_id != current_schema.schema_id:
                        schema_versions.append({
                            "schema_id": schema.schema_id,
                            "fields": [
                                {
                                    "field_id": f.field_id,
                                    "name": f.name,
                                    "type": str(f.field_type),
                                    "nullable": not f.required,
                                    "doc": f.doc,
                                }
                                for f in schema.fields
                            ],
                            "is_current": False,
                        })
        except Exception as e:
            logger.warning(f"Could not retrieve historical schemas: {e}")

        # Sort by schema_id
        schema_versions.sort(key=lambda s: s["schema_id"])

        return {
            "table": table_identifier,
            "current_schema_id": current_schema.schema_id,
            "schema_versions": schema_versions,
        }

    # =========================================================================
    # Row-Level Operations (Phase 2)
    # =========================================================================

    def delete_rows(
        self,
        table_identifier: str,
        filter_expression: str,
    ) -> dict[str, Any]:
        """Delete rows matching a filter expression.

        IMPORTANT: A filter expression is required to prevent accidental
        deletion of all data. Use TRUNCATE if you want to delete all rows.

        Args:
            table_identifier: Full table path
            filter_expression: SQL-like filter expression (e.g., "year < 1950")

        Returns:
            Dict with operation result including new snapshot ID

        Raises:
            ValueError: If filter is empty or invalid
        """
        if not filter_expression or not filter_expression.strip():
            raise ValueError(
                "Filter expression is required for delete_rows. "
                "This prevents accidental deletion of all data."
            )

        table = self.get_table(table_identifier)

        # Get snapshot before delete for comparison
        old_snapshot = table.current_snapshot()
        old_snapshot_id = old_snapshot.snapshot_id if old_snapshot else None

        # Perform delete using PyIceberg
        table.delete(delete_filter=filter_expression)

        # Reload table to get new snapshot
        table = self.get_table(table_identifier)
        new_snapshot = table.current_snapshot()
        new_snapshot_id = new_snapshot.snapshot_id if new_snapshot else None

        return {
            "table": table_identifier,
            "operation": "delete_rows",
            "filter": filter_expression,
            "previous_snapshot_id": old_snapshot_id,
            "snapshot_id": new_snapshot_id,
            "success": True,
        }

    def overwrite_filtered(
        self,
        table_identifier: str,
        data: pa.Table,
        filter_expression: str,
    ) -> dict[str, Any]:
        """Replace rows matching a filter with new data.

        This is a two-step operation:
        1. Delete rows matching the filter
        2. Append the new data

        Args:
            table_identifier: Full table path
            data: PyArrow Table with new data
            filter_expression: SQL-like filter expression

        Returns:
            Dict with operation result

        Raises:
            ValueError: If filter is empty
        """
        if not filter_expression or not filter_expression.strip():
            raise ValueError(
                "Filter expression is required for overwrite_filtered. "
                "Use 'overwrite' mode for full table replacement."
            )

        table = self.get_table(table_identifier)

        # Get snapshot before operation
        old_snapshot = table.current_snapshot()
        old_snapshot_id = old_snapshot.snapshot_id if old_snapshot else None

        # Perform overwrite using PyIceberg's overwrite method
        table.overwrite(data, overwrite_filter=filter_expression)

        # Reload table to get new snapshot
        table = self.get_table(table_identifier)
        new_snapshot = table.current_snapshot()
        new_snapshot_id = new_snapshot.snapshot_id if new_snapshot else None

        return {
            "table": table_identifier,
            "operation": "overwrite_filtered",
            "filter": filter_expression,
            "rows_written": len(data),
            "previous_snapshot_id": old_snapshot_id,
            "snapshot_id": new_snapshot_id,
            "success": True,
        }
