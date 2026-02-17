"""Iceberg REST Catalog Adapter.

This module provides a REST-compatible adapter wrapping PyIceberg catalog operations.
It's used by the REST API to expose catalog functionality to external clients like
the Rust Flight server using iceberg-rust.

Key responsibilities:
1. Convert PyIceberg catalog operations to REST-compatible format
2. Include S3 credentials in table load responses (CRITICAL for iceberg-rust)
3. Handle namespace and table CRUD operations
"""

import base64
import logging
from typing import Any, Optional

from config.settings import get_app_db_uri, get_settings
from core.catalog import Catalog
from models.iceberg_rest import (
    CatalogConfigResponse,
    CreateNamespaceRequest,
    IcebergNestedField,
    IcebergPartitionField,
    IcebergPartitionSpec,
    IcebergSchema,
    IcebergSnapshot,
    IcebergSnapshotRef,
    IcebergSnapshotSummary,
    IcebergSortOrder,
    IcebergTableMetadata,
    ListNamespacesResponse,
    ListTablesResponse,
    LoadTableResponse,
    NamespaceResponse,
    RenameTableRequest,
    UpdateNamespacePropertiesRequest,
    UpdateNamespacePropertiesResponse,
)
from models.storage import StorageTier

logger = logging.getLogger(__name__)


def _encode_page_token(offset: int) -> str:
    """Encode an integer offset as a base64 page token."""
    return base64.b64encode(str(offset).encode()).decode()


def _decode_page_token(token: Optional[str]) -> int:
    """Decode a base64 page token to an integer offset. Returns 0 for None/invalid."""
    if not token:
        return 0
    try:
        return int(base64.b64decode(token).decode())
    except (ValueError, Exception):
        return 0


class IcebergRestAdapter:
    """Adapter for exposing PyIceberg catalog via REST API.

    This adapter translates between PyIceberg's Python API and the
    Iceberg REST Catalog specification, enabling interoperability with
    clients that speak the REST protocol (e.g., iceberg-rust, Trino).
    """

    def __init__(self, catalog: Optional[Catalog] = None):
        """Initialize the adapter.

        Args:
            catalog: Optional Catalog instance to use. If not provided,
                    a new one will be created on first access.
        """
        self._catalog = catalog
        self._storage_repo = None

    @property
    def catalog(self) -> Catalog:
        """Lazy-load the catalog instance."""
        if self._catalog is None:
            self._catalog = Catalog()
        return self._catalog

    def _get_storage_repository(self):
        """Lazy-load the storage repository for credential resolution."""
        if self._storage_repo is None:
            db_uri = get_app_db_uri()
            if db_uri:
                from core.storage_repository import StorageRepository

                self._storage_repo = StorageRepository(db_uri)
        return self._storage_repo

    def resolve_s3_credentials(
        self, namespace: str, table_location: str
    ) -> dict[str, str]:
        """Resolve S3 credentials for a table based on its namespace tier.

        This is CRITICAL for iceberg-rust to read Parquet files directly from S3.
        The credentials are included in the 'config' field of LoadTableResponse.

        Args:
            namespace: Full namespace (catalog.namespace format)
            table_location: S3 location of the table

        Returns:
            Dict with S3 configuration including credentials
        """
        settings = get_settings()
        config: dict[str, str] = {}

        # Get namespace properties to determine tier
        props = self.catalog.get_namespace_properties(namespace)
        tier_name = props.get("quality", "bronze").lower()

        try:
            tier = StorageTier(tier_name)
        except ValueError:
            tier = StorageTier.BRONZE

        # Try to resolve bucket with credentials
        storage_repo = self._get_storage_repository()
        if storage_repo:
            bucket = storage_repo.resolve_bucket(namespace, tier)
            if bucket:
                config["s3.endpoint"] = bucket.endpoint
                config["s3.region"] = bucket.region

                # Include credentials if available (CRITICAL for iceberg-rust)
                if bucket.access_key_id:
                    config["s3.access-key-id"] = bucket.access_key_id
                if bucket.secret_access_key:
                    config["s3.secret-access-key"] = bucket.secret_access_key

                logger.debug(
                    f"Resolved S3 config for {namespace} (tier={tier_name})"
                )
                return config

        # Fall back to default settings if no bucket configured
        config["s3.endpoint"] = settings.s3.endpoint
        config["s3.region"] = settings.s3.region
        config["s3.access-key-id"] = settings.s3.access_key
        config["s3.secret-access-key"] = settings.s3.secret_key

        logger.debug(f"Using default S3 credentials for {namespace}")
        return config

    # =========================================================================
    # Config Endpoint
    # =========================================================================

    def get_config(self) -> CatalogConfigResponse:
        """Get catalog configuration.

        Returns default and override settings for clients.
        """
        settings = get_settings()
        return CatalogConfigResponse(
            defaults={
                "warehouse": settings.s3.warehouse_path,
                "s3.endpoint": settings.s3.endpoint,
                "s3.region": settings.s3.region,
            },
            overrides={},
            endpoints=[
                "GET /v1/{prefix}/namespaces",
                "POST /v1/{prefix}/namespaces",
                "GET /v1/{prefix}/namespaces/{namespace}",
                "HEAD /v1/{prefix}/namespaces/{namespace}",
                "DELETE /v1/{prefix}/namespaces/{namespace}",
                "POST /v1/{prefix}/namespaces/{namespace}/properties",
                "GET /v1/{prefix}/namespaces/{namespace}/tables",
                "GET /v1/{prefix}/namespaces/{namespace}/tables/{table}",
                "HEAD /v1/{prefix}/namespaces/{namespace}/tables/{table}",
                "DELETE /v1/{prefix}/namespaces/{namespace}/tables/{table}",
                "POST /v1/{prefix}/namespaces/{namespace}/tables/{table}",
                "POST /v1/{prefix}/tables/rename",
            ],
        )

    # =========================================================================
    # Namespace Operations
    # =========================================================================

    def list_namespaces(
        self,
        parent: Optional[list[str]] = None,
        page_token: Optional[str] = None,
        page_size: Optional[int] = None,
    ) -> ListNamespacesResponse:
        """List namespaces in the catalog.

        Args:
            parent: Parent namespace to list children of (e.g., ["baseball"])
            page_token: Base64-encoded offset for pagination
            page_size: Maximum number of results to return

        Returns:
            List of namespaces as arrays of strings
        """
        all_namespaces = self.catalog.list_namespaces()

        if parent:
            parent_prefix = ".".join(parent)
            namespaces = [
                ns.split(".")
                for ns in all_namespaces
                if ns.startswith(f"{parent_prefix}.")
            ]
        else:
            namespaces = [ns.split(".") for ns in all_namespaces]

        # Apply pagination
        next_token = None
        if page_size is not None:
            offset = _decode_page_token(page_token)
            end = offset + page_size
            if end < len(namespaces):
                next_token = _encode_page_token(end)
            namespaces = namespaces[offset:end]

        return ListNamespacesResponse(
            namespaces=namespaces, next_page_token=next_token
        )

    def create_namespace(self, request: CreateNamespaceRequest) -> NamespaceResponse:
        """Create a new namespace.

        Args:
            request: Namespace creation request with name and properties

        Returns:
            The created namespace
        """
        namespace_name = ".".join(request.namespace)
        self.catalog.create_namespace(namespace_name, properties=request.properties)

        return NamespaceResponse(
            namespace=request.namespace, properties=request.properties
        )

    def get_namespace(self, namespace: list[str]) -> NamespaceResponse:
        """Get namespace properties.

        Args:
            namespace: Namespace as list of strings (e.g., ["baseball", "mlb"])

        Returns:
            Namespace with properties

        Raises:
            ValueError: If namespace doesn't exist
        """
        namespace_name = ".".join(namespace)
        props = self.catalog.get_namespace_properties(namespace_name)

        if not props:
            # Check if namespace actually exists
            all_ns = self.catalog.list_namespaces()
            if namespace_name not in all_ns:
                raise ValueError(f"Namespace not found: {namespace_name}")

        return NamespaceResponse(namespace=namespace, properties=props)

    def namespace_exists(self, namespace: list[str]) -> bool:
        """Check if a namespace exists.

        Args:
            namespace: Namespace as list of strings

        Returns:
            True if namespace exists
        """
        namespace_name = ".".join(namespace)
        all_ns = self.catalog.list_namespaces()
        return namespace_name in all_ns

    def drop_namespace(self, namespace: list[str]) -> None:
        """Drop a namespace.

        Args:
            namespace: Namespace as list of strings

        Raises:
            ValueError: If namespace doesn't exist or is not empty
        """
        namespace_name = ".".join(namespace)

        # Check if namespace has tables
        tables = self.catalog.list_tables(namespace_name)
        if tables:
            raise ValueError(
                f"Namespace {namespace_name} is not empty (contains {len(tables)} tables)"
            )

        # PyIceberg's drop_namespace - need to check if this is available
        try:
            self.catalog.catalog.drop_namespace(namespace_name)
        except Exception as e:
            raise ValueError(f"Failed to drop namespace: {e}") from e

    def update_namespace_properties(
        self, namespace: list[str], request: UpdateNamespacePropertiesRequest
    ) -> UpdateNamespacePropertiesResponse:
        """Update namespace properties.

        Args:
            namespace: Namespace as list of strings
            request: Property updates (additions/removals)

        Returns:
            Summary of changes made
        """
        namespace_name = ".".join(namespace)

        # PyIceberg may not support property updates directly
        # This is a simplified implementation
        current_props = self.catalog.get_namespace_properties(namespace_name)

        updated = []
        removed = []
        missing = []

        # Apply removals
        for key in request.removals:
            if key in current_props:
                removed.append(key)
            else:
                missing.append(key)

        # Apply updates
        for key in request.updates:
            updated.append(key)

        # Actually persist the changes via PyIceberg
        self.catalog.catalog.update_namespace_properties(
            namespace_name,
            removals=removed,
            updates=request.updates,
        )
        self.catalog._cache_invalidate()

        return UpdateNamespacePropertiesResponse(
            updated=updated, removed=removed, missing=missing
        )

    # =========================================================================
    # Table Operations
    # =========================================================================

    def list_tables(
        self,
        namespace: list[str],
        page_token: Optional[str] = None,
        page_size: Optional[int] = None,
    ) -> ListTablesResponse:
        """List tables in a namespace.

        Args:
            namespace: Namespace as list of strings
            page_token: Base64-encoded offset for pagination
            page_size: Maximum number of results to return

        Returns:
            List of table identifiers
        """
        namespace_name = ".".join(namespace)
        table_names = self.catalog.list_tables(namespace_name)

        identifiers = [
            {"namespace": namespace, "name": name} for name in table_names
        ]

        # Apply pagination
        next_token = None
        if page_size is not None:
            offset = _decode_page_token(page_token)
            end = offset + page_size
            if end < len(identifiers):
                next_token = _encode_page_token(end)
            identifiers = identifiers[offset:end]

        return ListTablesResponse(
            identifiers=identifiers, next_page_token=next_token
        )

    def table_exists(self, namespace: list[str], table: str) -> bool:
        """Check if a table exists.

        Args:
            namespace: Namespace as list of strings
            table: Table name

        Returns:
            True if table exists
        """
        namespace_name = ".".join(namespace)
        table_identifier = f"{namespace_name}.{table}"
        return self.catalog.table_exists(table_identifier)

    def load_table(self, namespace: list[str], table: str) -> LoadTableResponse:
        """Load table metadata including S3 credentials.

        This is the CRITICAL endpoint for iceberg-rust integration.
        The response includes:
        1. metadata-location: Path to the metadata JSON file
        2. metadata: Full table metadata
        3. config: S3 credentials for reading data files

        Args:
            namespace: Namespace as list of strings
            table: Table name

        Returns:
            Table metadata with S3 credentials in config

        Raises:
            ValueError: If table doesn't exist
        """
        namespace_name = ".".join(namespace)
        table_identifier = f"{namespace_name}.{table}"

        # Load the PyIceberg table
        try:
            iceberg_table = self.catalog.get_table(table_identifier)
        except Exception as e:
            raise ValueError(f"Table not found: {table_identifier}") from e

        # Get table metadata
        metadata = iceberg_table.metadata

        # Build metadata-location (this is the path to the metadata JSON file)
        # In PyIceberg, this is typically at {table_location}/metadata/v{version}.metadata.json
        metadata_location = iceberg_table.metadata_location

        # Convert PyIceberg metadata to REST format
        rest_metadata = self._convert_table_metadata(iceberg_table)

        # Resolve S3 credentials for this table
        s3_config = self.resolve_s3_credentials(
            namespace_name, iceberg_table.location()
        )

        logger.info(
            f"Loaded table {table_identifier} with metadata at {metadata_location}"
        )

        return LoadTableResponse(
            metadata_location=metadata_location,
            metadata=rest_metadata,
            config=s3_config,
        )

    def load_table_as_dict(
        self,
        namespace: list[str],
        table: str,
        snapshot_mode: str = "all",
    ) -> dict:
        """Load table metadata as a plain dict with hyphenated keys.

        Builds the response directly as dicts instead of constructing Pydantic
        models, avoiding ~140 model instantiations and jsonable_encoder overhead.
        The output is JSON-serializable and wire-compatible with LoadTableResponse.

        Args:
            namespace: Namespace as list of strings
            table: Table name
            snapshot_mode: "all" for full snapshot history, "refs" for only
                          snapshots referenced by branches/tags

        Returns:
            Dict with "metadata-location", "metadata", and "config" keys

        Raises:
            ValueError: If table doesn't exist
        """
        namespace_name = ".".join(namespace)
        table_identifier = f"{namespace_name}.{table}"

        try:
            iceberg_table = self.catalog.get_table(table_identifier)
        except Exception as e:
            raise ValueError(f"Table not found: {table_identifier}") from e

        metadata = iceberg_table.metadata
        metadata_location = iceberg_table.metadata_location

        # Build metadata dict with hyphenated keys
        metadata_dict = self._build_metadata_dict(iceberg_table, snapshot_mode)

        # Resolve S3 credentials
        s3_config = self.resolve_s3_credentials(
            namespace_name, iceberg_table.location()
        )

        logger.info(
            f"Loaded table {table_identifier} (dict path, snapshots={snapshot_mode})"
        )

        return {
            "metadata-location": metadata_location,
            "metadata": metadata_dict,
            "config": s3_config,
        }

    def _build_metadata_dict(self, iceberg_table, snapshot_mode: str = "all") -> dict:
        """Build table metadata as a plain dict with hyphenated keys.

        Args:
            iceberg_table: PyIceberg Table instance
            snapshot_mode: "all" or "refs"

        Returns:
            Dict matching IcebergTableMetadata JSON structure
        """
        metadata = iceberg_table.metadata

        # Schemas
        schemas = []
        for schema in metadata.schemas:
            fields = [
                {
                    "id": field.field_id,
                    "name": field.name,
                    "required": field.required,
                    "type": str(field.field_type),
                    **({"doc": field.doc} if field.doc else {}),
                }
                for field in schema.fields
            ]
            schema_dict = {
                "type": "struct",
                "schema-id": schema.schema_id,
                "fields": fields,
            }
            if schema.identifier_field_ids:
                schema_dict["identifier-field-ids"] = list(schema.identifier_field_ids)
            schemas.append(schema_dict)

        # Partition specs
        partition_specs = []
        for spec in metadata.specs().values():
            part_fields = [
                {
                    "field-id": field.field_id,
                    "source-id": field.source_id,
                    "name": field.name,
                    "transform": self._transform_to_string(field.transform),
                }
                for field in spec.fields
            ]
            partition_specs.append({
                "spec-id": spec.spec_id,
                "fields": part_fields,
            })

        # Sort orders
        sort_orders = [
            {"order-id": order.order_id, "fields": []}
            for order in metadata.sort_orders
        ]

        # Snapshots (with filtering)
        snapshots = self._build_snapshots_dict(iceberg_table, snapshot_mode)

        # Refs
        refs = None
        if metadata.refs:
            refs = {}
            for name, ref in metadata.refs.items():
                ref_type = (
                    ref.snapshot_ref_type.value
                    if hasattr(ref.snapshot_ref_type, "value")
                    else str(ref.snapshot_ref_type)
                )
                refs[name] = {
                    "snapshot-id": ref.snapshot_id,
                    "type": ref_type,
                }

        result = {
            "format-version": metadata.format_version,
            "table-uuid": str(metadata.table_uuid),
            "location": metadata.location,
            "last-updated-ms": metadata.last_updated_ms,
            "last-column-id": metadata.last_column_id,
            "current-schema-id": metadata.current_schema_id,
            "schemas": schemas,
            "default-spec-id": metadata.default_spec_id,
            "partition-specs": partition_specs,
            "last-partition-id": metadata.last_partition_id,
            "default-sort-order-id": metadata.default_sort_order_id,
            "sort-orders": sort_orders,
            "properties": dict(metadata.properties) if metadata.properties else {},
        }

        if metadata.last_sequence_number is not None:
            result["last-sequence-number"] = metadata.last_sequence_number

        if metadata.current_snapshot_id is not None:
            result["current-snapshot-id"] = metadata.current_snapshot_id

        if snapshots:
            result["snapshots"] = snapshots

        if refs:
            result["refs"] = refs

        return result

    def _build_snapshots_dict(self, iceberg_table, snapshot_mode: str) -> list[dict]:
        """Build snapshot list as dicts, optionally filtering to refs only.

        Args:
            iceberg_table: PyIceberg Table instance
            snapshot_mode: "all" returns every snapshot, "refs" returns only
                          snapshots referenced by branches/tags or current

        Returns:
            List of snapshot dicts with hyphenated keys
        """
        metadata = iceberg_table.metadata

        # Determine which snapshot IDs to include
        if snapshot_mode == "refs":
            ref_ids = set()
            if metadata.current_snapshot_id is not None:
                ref_ids.add(metadata.current_snapshot_id)
            if metadata.refs:
                for ref in metadata.refs.values():
                    ref_ids.add(ref.snapshot_id)
        else:
            ref_ids = None  # include all

        snapshots = []
        for snap in iceberg_table.snapshots():
            if ref_ids is not None and snap.snapshot_id not in ref_ids:
                continue

            snap_dict: dict = {
                "snapshot-id": snap.snapshot_id,
                "timestamp-ms": snap.timestamp_ms,
            }
            if snap.parent_snapshot_id is not None:
                snap_dict["parent-snapshot-id"] = snap.parent_snapshot_id
            if snap.sequence_number is not None:
                snap_dict["sequence-number"] = snap.sequence_number
            if snap.manifest_list:
                snap_dict["manifest-list"] = snap.manifest_list
            if snap.summary:
                operation = snap.summary.operation
                snap_dict["summary"] = {
                    "operation": operation.value if hasattr(operation, "value") else str(operation),
                }
            if snap.schema_id is not None:
                snap_dict["schema-id"] = snap.schema_id

            snapshots.append(snap_dict)

        return snapshots

    def _convert_table_metadata(self, iceberg_table) -> IcebergTableMetadata:
        """Convert PyIceberg table metadata to REST API format.

        Args:
            iceberg_table: PyIceberg Table instance

        Returns:
            IcebergTableMetadata in REST format
        """
        metadata = iceberg_table.metadata

        # Convert schemas
        schemas = []
        for schema in metadata.schemas:
            fields = []
            for field in schema.fields:
                fields.append(
                    IcebergNestedField(
                        id=field.field_id,
                        name=field.name,
                        required=field.required,
                        type=str(field.field_type),
                        doc=field.doc,
                    )
                )
            schemas.append(
                IcebergSchema(
                    schema_id=schema.schema_id,
                    fields=fields,
                    identifier_field_ids=list(schema.identifier_field_ids)
                    if schema.identifier_field_ids
                    else None,
                )
            )

        # Convert partition specs
        # Note: metadata.specs() returns a dict {spec_id: PartitionSpec}
        partition_specs = []
        for spec in metadata.specs().values():
            part_fields = []
            for field in spec.fields:
                transform_str = self._transform_to_string(field.transform)
                part_fields.append(
                    IcebergPartitionField(
                        field_id=field.field_id,
                        source_id=field.source_id,
                        name=field.name,
                        transform=transform_str,
                    )
                )
            partition_specs.append(
                IcebergPartitionSpec(spec_id=spec.spec_id, fields=part_fields)
            )

        # Convert sort orders
        sort_orders = []
        for order in metadata.sort_orders:
            # Simplified - sort orders need more detailed conversion
            sort_orders.append(IcebergSortOrder(order_id=order.order_id, fields=[]))

        # Convert snapshots
        snapshots = []
        for snap in iceberg_table.snapshots():
            summary = None
            if snap.summary:
                summary = IcebergSnapshotSummary(
                    operation=snap.summary.operation,
                )
            snapshots.append(
                IcebergSnapshot(
                    snapshot_id=snap.snapshot_id,
                    parent_snapshot_id=snap.parent_snapshot_id,
                    sequence_number=snap.sequence_number,
                    timestamp_ms=snap.timestamp_ms,
                    manifest_list=snap.manifest_list,
                    summary=summary,
                    schema_id=snap.schema_id,
                )
            )

        # Convert refs (branches and tags)
        refs: dict[str, IcebergSnapshotRef] = {}
        if metadata.refs:
            for name, ref in metadata.refs.items():
                refs[name] = IcebergSnapshotRef(
                    snapshot_id=ref.snapshot_id,
                    type=ref.snapshot_ref_type.value
                    if hasattr(ref.snapshot_ref_type, "value")
                    else str(ref.snapshot_ref_type),
                )

        return IcebergTableMetadata(
            format_version=metadata.format_version,
            table_uuid=str(metadata.table_uuid),
            location=metadata.location,
            last_sequence_number=metadata.last_sequence_number,
            last_updated_ms=metadata.last_updated_ms,
            last_column_id=metadata.last_column_id,
            current_schema_id=metadata.current_schema_id,
            schemas=schemas,
            default_spec_id=metadata.default_spec_id,
            partition_specs=partition_specs,
            last_partition_id=metadata.last_partition_id,
            default_sort_order_id=metadata.default_sort_order_id,
            sort_orders=sort_orders,
            properties=dict(metadata.properties) if metadata.properties else {},
            current_snapshot_id=metadata.current_snapshot_id,
            snapshots=snapshots if snapshots else None,
            refs=refs if refs else None,
        )

    def _transform_to_string(self, transform) -> str:
        """Convert a PyIceberg transform to string representation.

        Args:
            transform: PyIceberg transform object

        Returns:
            String representation (e.g., "identity", "bucket[16]", "year")
        """
        transform_name = type(transform).__name__.replace("Transform", "").lower()

        # Handle transforms with parameters
        if hasattr(transform, "num_buckets"):
            return f"bucket[{transform.num_buckets}]"
        elif hasattr(transform, "width"):
            return f"truncate[{transform.width}]"
        else:
            return transform_name

    def drop_table(self, namespace: list[str], table: str, purge: bool = False) -> None:
        """Drop a table from the catalog.

        Args:
            namespace: Namespace as list of strings
            table: Table name
            purge: If True, also delete data files (not implemented)

        Raises:
            ValueError: If table doesn't exist
        """
        namespace_name = ".".join(namespace)
        table_identifier = f"{namespace_name}.{table}"

        if not self.catalog.table_exists(table_identifier):
            raise ValueError(f"Table not found: {table_identifier}")

        self.catalog.drop_table(table_identifier)
        logger.info(f"Dropped table {table_identifier}")

    def rename_table(self, request: RenameTableRequest) -> None:
        """Rename a table.

        Args:
            request: Source and destination identifiers

        Raises:
            ValueError: If source doesn't exist or destination exists
        """
        source_ns = ".".join(request.source["namespace"])
        source_name = request.source["name"]
        source_id = f"{source_ns}.{source_name}"

        dest_ns = ".".join(request.destination["namespace"])
        dest_name = request.destination["name"]
        dest_id = f"{dest_ns}.{dest_name}"

        if not self.catalog.table_exists(source_id):
            raise ValueError(f"Source table not found: {source_id}")

        if self.catalog.table_exists(dest_id):
            raise ValueError(f"Destination table already exists: {dest_id}")

        # PyIceberg rename
        try:
            self.catalog.catalog.rename_table(source_id, dest_id)
            logger.info(f"Renamed table {source_id} -> {dest_id}")
        except Exception as e:
            raise ValueError(f"Failed to rename table: {e}") from e
