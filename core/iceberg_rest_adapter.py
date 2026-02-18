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
import re
from typing import Any, Optional
from uuid import UUID

from pydantic import TypeAdapter, ValidationError as PydanticValidationError
from pyiceberg.exceptions import CommitFailedException, NoSuchTableError
from pyiceberg.table import TableRequirement, TableUpdate

from config.settings import get_app_db_uri, get_settings
from core.catalog import Catalog
from models.iceberg_rest import (
    CatalogConfigResponse,
    CreateNamespaceRequest,
    CreateTableRequest,
    CreateViewRequest,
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
    PlanTableScanRequest,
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


_SAFE_COLUMN_NAME_RE = re.compile(r'^[a-zA-Z_][a-zA-Z0-9_.]*$')

_MAX_FILTER_DEPTH = 50


def _filter_dict_to_expression_string(
    filter_dict: dict[str, Any], _depth: int = 0,
) -> str:
    """Convert an Iceberg REST expression JSON object to a PyIceberg filter string.

    Supports the standard Iceberg expression types:
    - Comparison: eq, neq, gt, gte, lt, lte
    - Logical: and, or, not
    - Unary: is-null, not-null, is-nan, not-nan
    - Set: in

    Args:
        filter_dict: Expression JSON per the Iceberg REST spec
        _depth: Internal recursion depth counter

    Returns:
        PyIceberg-parseable filter string, or empty string if unparseable
    """
    if not filter_dict or not isinstance(filter_dict, dict):
        return ""

    if _depth > _MAX_FILTER_DEPTH:
        logger.warning("Filter expression nesting exceeds maximum depth")
        return ""

    expr_type = filter_dict.get("type", "").lower().replace("-", "_")

    # Logical operators
    if expr_type == "and":
        left = _filter_dict_to_expression_string(
            filter_dict.get("left", {}), _depth + 1
        )
        right = _filter_dict_to_expression_string(
            filter_dict.get("right", {}), _depth + 1
        )
        if left and right:
            return f"({left} AND {right})"
        return left or right

    if expr_type == "or":
        left = _filter_dict_to_expression_string(
            filter_dict.get("left", {}), _depth + 1
        )
        right = _filter_dict_to_expression_string(
            filter_dict.get("right", {}), _depth + 1
        )
        if left and right:
            return f"({left} OR {right})"
        return left or right

    if expr_type == "not":
        child = _filter_dict_to_expression_string(
            filter_dict.get("child", {}), _depth + 1
        )
        if child:
            return f"NOT ({child})"
        return ""

    # Unary predicates
    term = filter_dict.get("term", "")
    if not term and expr_type not in ("true", "false"):
        return ""

    # Validate column name to prevent injection
    if term and not _SAFE_COLUMN_NAME_RE.match(term):
        logger.warning(f"Rejected invalid column name in filter: {term!r}")
        return ""

    if expr_type == "is_null":
        return f"{term} IS NULL"
    if expr_type == "not_null":
        return f"{term} IS NOT NULL"
    if expr_type == "is_nan":
        return f"is_nan({term})"
    if expr_type == "not_nan":
        return f"NOT is_nan({term})"

    # Literal value formatting
    value = filter_dict.get("value")

    def _format_value(v: Any) -> str:
        if isinstance(v, str):
            escaped = v.replace("\\", "\\\\").replace("'", "''")
            return f"'{escaped}'"
        if isinstance(v, bool):
            return "true" if v else "false"
        if v is None:
            return "NULL"
        return str(v)

    # Comparison operators
    op_map = {
        "eq": "=",
        "neq": "!=",
        "gt": ">",
        "gte": ">=",
        "lt": "<",
        "lte": "<=",
    }

    if expr_type in op_map:
        if value is None and expr_type not in ("eq", "neq"):
            return ""
        return f"{term} {op_map[expr_type]} {_format_value(value)}"

    # Set membership
    if expr_type == "in":
        values = filter_dict.get("values", [])
        if not values:
            return ""
        formatted = ", ".join(_format_value(v) for v in values)
        return f"{term} IN ({formatted})"

    # Literal true/false
    if expr_type == "true":
        return "TRUE"
    if expr_type == "false":
        return "FALSE"

    logger.warning(f"Unsupported filter expression type: {expr_type}")
    return ""


def _serialize_data_file(
    data_file: Any,
    field_id_to_name: dict[int, str],
) -> dict[str, Any]:
    """Serialize a PyIceberg DataFile to a dict matching the REST spec.

    Args:
        data_file: PyIceberg DataFile object
        field_id_to_name: Mapping of field IDs to field names

    Returns:
        Dict with hyphenated keys matching DataFileInfo schema
    """
    result: dict[str, Any] = {
        "content": (
            data_file.content.value
            if hasattr(data_file.content, "value")
            else str(data_file.content)
        ),
        "file-path": data_file.file_path,
        "file-format": (
            data_file.file_format.value
            if hasattr(data_file.file_format, "value")
            else str(data_file.file_format)
        ),
        "spec-id": data_file.spec_id,
        "record-count": data_file.record_count,
        "file-size-in-bytes": data_file.file_size_in_bytes,
    }

    # Partition data
    if data_file.partition and hasattr(data_file.partition, "__iter__"):
        try:
            partition_dict = {}
            if hasattr(data_file.partition, "__dict__"):
                for k, v in vars(data_file.partition).items():
                    if not k.startswith("_"):
                        partition_dict[k] = v
            elif hasattr(data_file.partition, "record_fields"):
                for key in data_file.partition.record_fields():
                    partition_dict[key] = getattr(data_file.partition, key, None)
            if partition_dict:
                result["partition"] = partition_dict
        except Exception:
            pass

    # Column sizes: Dict[int, int]
    if data_file.column_sizes:
        result["column-sizes"] = {
            str(k): v for k, v in data_file.column_sizes.items()
        }

    # Value counts: Dict[int, int]
    if data_file.value_counts:
        result["value-counts"] = {
            str(k): v for k, v in data_file.value_counts.items()
        }

    # Null value counts: Dict[int, int]
    if data_file.null_value_counts:
        result["null-value-counts"] = {
            str(k): v for k, v in data_file.null_value_counts.items()
        }

    # Lower bounds: Dict[int, bytes] -> Dict[str, hex_string]
    if data_file.lower_bounds:
        result["lower-bounds"] = {
            str(k): v.hex() if isinstance(v, bytes) else str(v)
            for k, v in data_file.lower_bounds.items()
        }

    # Upper bounds: Dict[int, bytes] -> Dict[str, hex_string]
    if data_file.upper_bounds:
        result["upper-bounds"] = {
            str(k): v.hex() if isinstance(v, bytes) else str(v)
            for k, v in data_file.upper_bounds.items()
        }

    # Split offsets
    if data_file.split_offsets:
        result["split-offsets"] = list(data_file.split_offsets)

    return result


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
        self._views_repo = None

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
                "POST /v1/{prefix}/namespaces/{namespace}/tables",
                "GET /v1/{prefix}/namespaces/{namespace}/tables/{table}",
                "HEAD /v1/{prefix}/namespaces/{namespace}/tables/{table}",
                "DELETE /v1/{prefix}/namespaces/{namespace}/tables/{table}",
                "POST /v1/{prefix}/namespaces/{namespace}/tables/{table}",
                "POST /v1/{prefix}/namespaces/{namespace}/tables/{table}/metrics",
                "POST /v1/{prefix}/tables/rename",
                "POST /v1/{prefix}/namespaces/{namespace}/tables/{table}/plan",
                "GET /v1/{prefix}/namespaces/{namespace}/views",
                "POST /v1/{prefix}/namespaces/{namespace}/views",
                "GET /v1/{prefix}/namespaces/{namespace}/views/{view}",
                "POST /v1/{prefix}/namespaces/{namespace}/views/{view}",
                "DELETE /v1/{prefix}/namespaces/{namespace}/views/{view}",
                "HEAD /v1/{prefix}/namespaces/{namespace}/views/{view}",
                "POST /v1/{prefix}/views/rename",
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

    def create_table(
        self, namespace: list[str], request: CreateTableRequest
    ) -> dict:
        """Create a new table via the Iceberg REST Catalog protocol.

        Args:
            namespace: Namespace as list of strings
            request: CreateTableRequest with name, schema, partition spec, etc.

        Returns:
            Dict matching LoadTableResult format (metadata-location, metadata, config)

        Raises:
            ValueError: If validation fails, namespace missing, table exists, or stage-create
        """
        namespace_name = ".".join(namespace)
        table_name = request.name

        # Validate table name
        if not re.match(r"^[a-z][a-z0-9_]*$", table_name):
            raise ValueError(
                f"Invalid table name '{table_name}': must be lowercase, "
                "start with a letter, and contain only letters, numbers, underscores"
            )

        # Check namespace exists
        if not self.namespace_exists(namespace):
            raise ValueError(f"Namespace not found: {namespace_name}")

        # Check table doesn't already exist
        table_identifier = f"{namespace_name}.{table_name}"
        if self.catalog.table_exists(table_identifier):
            raise ValueError(f"Table already exists: {table_identifier}")

        # Stage-create not yet supported
        if request.stage_create:
            raise ValueError("stage-create")

        # Convert Iceberg REST schema to PyIceberg Schema
        schema = self._parse_iceberg_schema_to_pyiceberg(request.schema_)

        # Parse partition spec if provided
        partition_spec = None
        if request.partition_spec and request.partition_spec.fields:
            partition_spec = self._parse_partition_spec(
                request.partition_spec, schema
            )

        # Determine tier from namespace properties
        props = self.catalog.get_namespace_properties(namespace_name)
        tier_name = props.get("quality", "bronze").lower()
        try:
            tier = StorageTier(tier_name)
        except ValueError:
            tier = StorageTier.BRONZE

        target_catalog = self.catalog.get_catalog_for_tier(tier, namespace_name)

        # Build table properties
        properties = dict(request.properties) if request.properties else {}

        # Create the table
        create_kwargs: dict[str, Any] = {
            "identifier": table_identifier,
            "schema": schema,
            "properties": properties,
        }
        if partition_spec:
            create_kwargs["partition_spec"] = partition_spec

        try:
            target_catalog.create_table(**create_kwargs)
            self.catalog._cache_invalidate()
        except Exception as e:
            raise ValueError(f"Failed to create table: {e}") from e

        logger.info(f"Created table {table_identifier}")

        # Return the full table metadata (same format as loadTable)
        return self.load_table_as_dict(namespace, table_name)

    def _parse_iceberg_schema_to_pyiceberg(self, iceberg_schema: IcebergSchema):
        """Convert an Iceberg REST Schema to a PyIceberg Schema.

        Args:
            iceberg_schema: IcebergSchema from the REST request

        Returns:
            PyIceberg Schema instance
        """
        from pyiceberg.schema import Schema
        from pyiceberg.types import NestedField
        from core.catalog import TYPE_MAP

        fields = []
        for field in iceberg_schema.fields:
            type_str = field.type if isinstance(field.type, str) else field.type.type
            iceberg_type = TYPE_MAP.get(type_str.lower())
            if iceberg_type is None:
                raise ValueError(f"Unsupported field type: {type_str}")
            fields.append(
                NestedField(
                    field_id=field.id,
                    name=field.name,
                    field_type=iceberg_type,
                    required=field.required,
                )
            )
        return Schema(*fields)

    def _parse_partition_spec(self, spec, schema):
        """Convert Iceberg REST partition spec to PyIceberg PartitionSpec.

        Args:
            spec: IcebergPartitionSpec from the REST request
            schema: PyIceberg Schema (for field ID validation)

        Returns:
            PyIceberg PartitionSpec
        """
        from pyiceberg.partitioning import PartitionField as PyPartitionField, PartitionSpec
        from pyiceberg.transforms import (
            BucketTransform,
            DayTransform,
            HourTransform,
            IdentityTransform,
            MonthTransform,
            TruncateTransform,
            VoidTransform,
            YearTransform,
        )

        partition_fields = []
        for pf in spec.fields:
            transform_str = pf.transform.lower()

            if transform_str == "identity":
                transform = IdentityTransform()
            elif transform_str == "year":
                transform = YearTransform()
            elif transform_str == "month":
                transform = MonthTransform()
            elif transform_str == "day":
                transform = DayTransform()
            elif transform_str == "hour":
                transform = HourTransform()
            elif transform_str == "void":
                transform = VoidTransform()
            elif transform_str.startswith("bucket["):
                try:
                    n = int(transform_str.split("[")[1].rstrip("]"))
                except ValueError:
                    raise ValueError(f"Invalid bucket count in transform: {pf.transform}")
                transform = BucketTransform(n)
            elif transform_str.startswith("truncate["):
                try:
                    w = int(transform_str.split("[")[1].rstrip("]"))
                except ValueError:
                    raise ValueError(f"Invalid truncate width in transform: {pf.transform}")
                transform = TruncateTransform(w)
            else:
                raise ValueError(f"Unsupported partition transform: {pf.transform}")

            partition_fields.append(
                PyPartitionField(
                    source_id=pf.source_id,
                    field_id=pf.field_id,
                    transform=transform,
                    name=pf.name,
                )
            )

        return PartitionSpec(*partition_fields)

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

    def commit_table(
        self, namespace: list[str], table_name: str, request_body: dict
    ) -> dict:
        """Commit updates to a table (schema evolution, snapshot commits, etc).

        Delegates to PyIceberg's SqlCatalog.commit_table() which handles:
        - Requirement validation (optimistic concurrency)
        - Metadata update calculation
        - Writing new metadata file to S3
        - Updating catalog DB with optimistic concurrency

        Args:
            namespace: Namespace as list of strings
            table_name: Table name
            request_body: Raw request dict with 'requirements' and 'updates'

        Returns:
            Dict matching LoadTableResult format (metadata-location, metadata, config)

        Raises:
            ValueError: If table not found, commit conflicts, or invalid request
        """
        namespace_name = ".".join(namespace)
        table_identifier = f"{namespace_name}.{table_name}"

        # Load the table via tier-aware catalog
        try:
            iceberg_table = self.catalog.get_table(table_identifier)
        except NoSuchTableError as e:
            raise ValueError(f"Table not found: {table_identifier}") from e
        except Exception as e:
            logger.error(f"Failed to load table {table_identifier}: {e}")
            raise ValueError(f"Failed to load table {table_identifier}: {e}") from e

        # Parse requirements and updates into PyIceberg native types
        req_adapter = TypeAdapter(tuple[TableRequirement, ...])
        upd_adapter = TypeAdapter(tuple[TableUpdate, ...])

        try:
            requirements = req_adapter.validate_python(
                request_body.get("requirements", [])
            )
        except PydanticValidationError as e:
            raise ValueError(f"Invalid requirements: {e}") from e

        try:
            updates = upd_adapter.validate_python(
                request_body.get("updates", [])
            )
        except PydanticValidationError as e:
            raise ValueError(f"Invalid updates: {e}") from e

        if not updates:
            raise ValueError("No updates provided in commit request")

        # Commit via PyIceberg (handles optimistic concurrency, S3 write, DB update)
        try:
            iceberg_table.catalog.commit_table(iceberg_table, requirements, updates)
        except CommitFailedException as e:
            raise ValueError(f"Commit conflict: {e}") from e
        except Exception as e:
            logger.error(f"Commit failed for {table_identifier}: {e}")
            raise ValueError(f"Commit failed: {e}") from e

        # Invalidate catalog listing cache
        self.catalog._cache_invalidate()

        logger.info(f"Committed updates to table {table_identifier}")

        # Return updated table metadata with S3 credentials
        return self.load_table_as_dict(namespace, table_name)

    # =========================================================================
    # Scan Planning
    # =========================================================================

    def plan_table_scan(
        self,
        namespace: list[str],
        table_name: str,
        request: PlanTableScanRequest,
    ) -> dict:
        """Plan a table scan, returning file scan tasks without reading data.

        Uses PyIceberg's scan.plan_files() to determine which files a client
        needs to read, enabling partition pruning and predicate pushdown.

        Args:
            namespace: Namespace as list of strings
            table_name: Table name
            request: Scan planning request with optional filters, projections

        Returns:
            Dict matching PlanTableScanResponse schema

        Raises:
            ValueError: If table not found or invalid request parameters
        """
        namespace_str = ".".join(namespace)
        table_identifier = f"{namespace_str}.{table_name}"

        try:
            iceberg_table = self.catalog.get_table(table_identifier)
        except Exception as e:
            raise ValueError(f"Table not found: {table_identifier}") from e

        # Validate mutual exclusion: snapshot_id vs incremental range
        if request.snapshot_id is not None and (
            request.start_snapshot_id is not None
            or request.end_snapshot_id is not None
        ):
            raise ValueError(
                "Cannot specify both snapshot-id and start-snapshot-id/end-snapshot-id"
            )

        # Build scan kwargs
        scan_kwargs: dict[str, Any] = {}

        if request.snapshot_id is not None:
            scan_kwargs["snapshot_id"] = request.snapshot_id

        if request.select:
            scan_kwargs["selected_fields"] = tuple(request.select)

        if request.filter:
            filter_str = _filter_dict_to_expression_string(request.filter)
            if filter_str:
                scan_kwargs["row_filter"] = filter_str

        scan_kwargs["case_sensitive"] = request.case_sensitive

        # Create scan and plan files
        scan = iceberg_table.scan(**scan_kwargs)
        file_tasks = list(scan.plan_files())

        # Build field ID to name mapping from current schema
        schema = iceberg_table.schema()
        field_id_to_name = {
            field.field_id: field.name for field in schema.fields
        }

        # Collect delete files and assign indices
        delete_file_map: dict[str, int] = {}  # file_path -> index
        delete_files_list: list[dict] = []

        for task in file_tasks:
            if hasattr(task, "delete_files") and task.delete_files:
                for df in task.delete_files:
                    path = df.file_path
                    if path not in delete_file_map:
                        delete_file_map[path] = len(delete_files_list)
                        delete_files_list.append(
                            _serialize_data_file(df, field_id_to_name)
                        )

        # Build file scan task responses
        scan_tasks = []
        for task in file_tasks:
            data_file_dict = _serialize_data_file(
                task.file, field_id_to_name
            )

            delete_refs = None
            if hasattr(task, "delete_files") and task.delete_files:
                delete_refs = [
                    delete_file_map[df.file_path]
                    for df in task.delete_files
                    if df.file_path in delete_file_map
                ]

            scan_task: dict[str, Any] = {"data-file": data_file_dict}
            if delete_refs:
                scan_task["delete-file-references"] = delete_refs

            scan_tasks.append(scan_task)

        # Resolve S3 credentials
        s3_config = self.resolve_s3_credentials(
            namespace_str, iceberg_table.location()
        )

        result: dict[str, Any] = {
            "status": "completed",
            "file-scan-tasks": scan_tasks,
            "delete-files": delete_files_list,
            "plan-tasks": [],
            "storage-credentials": [s3_config],
            "schema": {
                "field-id-to-name": {
                    str(fid): name for fid, name in field_id_to_name.items()
                }
            },
        }

        logger.info(
            f"Planned scan for {table_identifier}: "
            f"{len(scan_tasks)} file tasks, {len(delete_files_list)} delete files"
        )

        return result

    # =========================================================================
    # View Operations (Iceberg REST View Spec)
    # =========================================================================

    def _get_views_repository(self):
        """Lazy-load the views repository."""
        if self._views_repo is None:
            from config.settings import get_catalog_db_uri

            db_uri = get_catalog_db_uri()
            if db_uri:
                from core.views_repository import ViewsRepository

                self._views_repo = ViewsRepository(db_uri)
        return self._views_repo

    def _view_to_iceberg_dict(self, view, version_history=None) -> dict:
        """Convert a Catalyst View to Iceberg ViewMetadata dict.

        Args:
            view: Catalyst View model instance
            version_history: Optional ViewVersionHistory for full version list

        Returns:
            Dict matching IcebergViewMetadata JSON structure
        """
        # Build schemas from view schema
        schemas = []
        if view.schema_:
            fields = [
                {
                    "id": f.id,
                    "name": f.name,
                    "required": f.required,
                    "type": f.type,
                    **({"doc": f.doc} if f.doc else {}),
                }
                for f in view.schema_
            ]
            schemas.append({
                "type": "struct",
                "schema-id": 0,
                "fields": fields,
            })
        else:
            schemas.append({
                "type": "struct",
                "schema-id": 0,
                "fields": [],
            })

        # Build versions list
        versions = []
        version_log = []

        if version_history and version_history.versions:
            for v in version_history.versions:
                ts_ms = int(v.created_at.timestamp() * 1000)
                versions.append({
                    "version-id": v.version_id,
                    "timestamp-ms": ts_ms,
                    "schema-id": 0,  # Single schema entry at index 0
                    "summary": {"operation": v.change_type.value},
                    "representations": [
                        {"type": "sql", "sql": v.sql, "dialect": "duckdb"}
                    ],
                    "default-catalog": view.catalog,
                    "default-namespace": [view.catalog, view.namespace],
                })
                version_log.append({
                    "version-id": v.version_id,
                    "timestamp-ms": ts_ms,
                })
        else:
            # Single version from view itself
            ts_ms = int(view.created_at.timestamp() * 1000)
            versions.append({
                "version-id": view.version,
                "timestamp-ms": ts_ms,
                "schema-id": 0,
                "summary": {"operation": "create"},
                "representations": [
                    {"type": "sql", "sql": view.sql, "dialect": "duckdb"}
                ],
                "default-catalog": view.catalog,
                "default-namespace": [view.catalog, view.namespace],
            })
            version_log.append({
                "version-id": view.version,
                "timestamp-ms": ts_ms,
            })

        # Build properties
        properties = {}
        if view.description:
            properties["comment"] = view.description
        if view.tags:
            properties["tags"] = ",".join(t.name for t in view.tags)

        return {
            "view-uuid": str(view.view_uuid),
            "format-version": 1,
            "location": f"catalyst://views/{view.view_uuid}",
            "current-version-id": view.version,
            "versions": versions,
            "version-log": version_log,
            "schemas": schemas,
            "properties": properties,
        }

    def list_views(
        self,
        namespace: list[str],
        page_token: Optional[str] = None,
        page_size: Optional[int] = None,
    ) -> ListTablesResponse:
        """List views in a namespace.

        Args:
            namespace: Namespace as list of strings (e.g., ["baseball", "mlb"])
            page_token: Base64-encoded offset for pagination
            page_size: Maximum number of results to return

        Returns:
            ListTablesResponse with view identifiers
        """
        # Namespace format: [catalog, ns] -> catalog="baseball", ns="mlb"
        if len(namespace) < 2:
            return ListTablesResponse(identifiers=[], next_page_token=None)

        catalog_name = namespace[0]
        ns_name = ".".join(namespace[1:])

        # System UUID for unauthenticated requests
        system_uuid = UUID("00000000-0000-0000-0000-000000000000")

        repo = self._get_views_repository()
        if not repo:
            return ListTablesResponse(identifiers=[], next_page_token=None)

        views = repo.list_views_in_namespace(catalog_name, ns_name, system_uuid)

        identifiers = [
            {"namespace": namespace, "name": v.name} for v in views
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

    def create_view(
        self,
        namespace: list[str],
        request: CreateViewRequest,
        owner_id: UUID,
    ) -> dict:
        """Create a new view via the Iceberg REST protocol.

        Args:
            namespace: Namespace as list of strings
            request: CreateViewRequest with name, schema, view-version
            owner_id: UUID of the creating user

        Returns:
            Dict matching LoadViewResponse format

        Raises:
            ValueError: If namespace invalid, view exists, or creation fails
        """
        if len(namespace) < 2:
            raise ValueError("Namespace must have at least catalog and namespace components")

        catalog_name = namespace[0]
        ns_name = ".".join(namespace[1:])
        view_name = request.name

        # Validate view name
        if not re.match(r"^[a-z][a-z0-9_]*$", view_name):
            raise ValueError(
                f"Invalid view name '{view_name}': must be lowercase, "
                "start with a letter, and contain only letters, numbers, underscores"
            )

        repo = self._get_views_repository()
        if not repo:
            raise ValueError("Views repository not available")

        # Check if view already exists
        existing = repo.get_view_by_identifier(catalog_name, ns_name, view_name)
        if existing:
            raise ValueError(f"View already exists: {catalog_name}.{ns_name}.{view_name}")

        # Extract SQL from view-version representations
        sql = ""
        if request.view_version and request.view_version.representations:
            for rep in request.view_version.representations:
                if rep.type == "sql":
                    sql = rep.sql
                    break

        if not sql:
            raise ValueError("View must have at least one SQL representation")

        # Build ViewCreate
        from models.views import ViewCreate, ViewVisibility

        view_create = ViewCreate(
            name=view_name,
            catalog=catalog_name,
            namespace=ns_name,
            sql=sql,
            description=request.properties.get("comment"),
            visibility=ViewVisibility.PUBLIC,
        )

        # Infer schema fields from request schema
        from models.views import ViewField

        schema_fields = None
        if request.schema_ and request.schema_.fields:
            schema_fields = [
                ViewField(
                    id=f.id,
                    name=f.name,
                    type=f.type if isinstance(f.type, str) else f.type.type,
                    required=f.required,
                )
                for f in request.schema_.fields
            ]

        view = repo.create_view(view_create, owner_id, schema=schema_fields)

        # Convert to Iceberg format
        metadata = self._view_to_iceberg_dict(view)

        return {
            "metadata-location": f"catalyst://views/{view.view_uuid}",
            "metadata": metadata,
            "config": {},
        }

    def load_view(self, namespace: list[str], view_name: str) -> dict:
        """Load view metadata in Iceberg format.

        Args:
            namespace: Namespace as list of strings
            view_name: View name

        Returns:
            Dict matching LoadViewResponse format

        Raises:
            ValueError: If view not found
        """
        if len(namespace) < 2:
            raise ValueError("Namespace must have at least catalog and namespace components")

        catalog_name = namespace[0]
        ns_name = ".".join(namespace[1:])

        repo = self._get_views_repository()
        if not repo:
            raise ValueError(f"View not found: {catalog_name}.{ns_name}.{view_name}")

        view = repo.get_view_by_identifier(catalog_name, ns_name, view_name)
        if not view:
            raise ValueError(f"View not found: {catalog_name}.{ns_name}.{view_name}")

        # Get version history for full metadata
        version_history = repo.get_version_history(view.id)

        metadata = self._view_to_iceberg_dict(view, version_history)

        return {
            "metadata-location": f"catalyst://views/{view.view_uuid}",
            "metadata": metadata,
            "config": {},
        }

    def replace_view(
        self,
        namespace: list[str],
        view_name: str,
        request: dict,
        user_id: UUID,
    ) -> dict:
        """Replace a view (commit a new version).

        Args:
            namespace: Namespace as list of strings
            view_name: View name
            request: Raw request dict with updates
            user_id: UUID of the updating user

        Returns:
            Dict matching LoadViewResponse format

        Raises:
            ValueError: If view not found
        """
        if len(namespace) < 2:
            raise ValueError("Namespace must have at least catalog and namespace components")

        catalog_name = namespace[0]
        ns_name = ".".join(namespace[1:])

        repo = self._get_views_repository()
        if not repo:
            raise ValueError(f"View not found: {catalog_name}.{ns_name}.{view_name}")

        view = repo.get_view_by_identifier(catalog_name, ns_name, view_name)
        if not view:
            raise ValueError(f"View not found: {catalog_name}.{ns_name}.{view_name}")

        # Extract SQL from updates (look for add-view-version)
        new_sql = None
        updates = request.get("updates", [])
        for update in updates:
            if update.get("action") == "add-view-version":
                version_data = update.get("view-version", {})
                for rep in version_data.get("representations", []):
                    if rep.get("type") == "sql":
                        new_sql = rep.get("sql")
                        break

        if not new_sql:
            raise ValueError("No SQL representation found in update")

        from models.views import ViewUpdate

        view_update = ViewUpdate(sql=new_sql)
        updated = repo.update_view(view.id, view_update, user_id)
        if not updated:
            raise ValueError(f"Failed to update view: {catalog_name}.{ns_name}.{view_name}")

        version_history = repo.get_version_history(updated.id)
        metadata = self._view_to_iceberg_dict(updated, version_history)

        return {
            "metadata-location": f"catalyst://views/{updated.view_uuid}",
            "metadata": metadata,
            "config": {},
        }

    def drop_view(
        self, namespace: list[str], view_name: str, user_id: UUID
    ) -> None:
        """Drop a view.

        Args:
            namespace: Namespace as list of strings
            view_name: View name
            user_id: UUID of the requesting user

        Raises:
            ValueError: If view not found
        """
        if len(namespace) < 2:
            raise ValueError("Namespace must have at least catalog and namespace components")

        catalog_name = namespace[0]
        ns_name = ".".join(namespace[1:])

        repo = self._get_views_repository()
        if not repo:
            raise ValueError(f"View not found: {catalog_name}.{ns_name}.{view_name}")

        view = repo.get_view_by_identifier(catalog_name, ns_name, view_name)
        if not view:
            raise ValueError(f"View not found: {catalog_name}.{ns_name}.{view_name}")

        deleted = repo.delete_view(view.id, user_id)
        if not deleted:
            raise ValueError(f"Failed to delete view: {catalog_name}.{ns_name}.{view_name}")

        logger.info(f"Dropped view {catalog_name}.{ns_name}.{view_name}")

    def view_exists(self, namespace: list[str], view_name: str) -> bool:
        """Check if a view exists.

        Args:
            namespace: Namespace as list of strings
            view_name: View name

        Returns:
            True if view exists
        """
        if len(namespace) < 2:
            return False

        catalog_name = namespace[0]
        ns_name = ".".join(namespace[1:])

        repo = self._get_views_repository()
        if not repo:
            return False

        view = repo.get_view_by_identifier(catalog_name, ns_name, view_name)
        return view is not None

    def rename_view(self, request: RenameTableRequest) -> None:
        """Rename a view.

        Args:
            request: Source and destination identifiers (same format as RenameTableRequest)

        Raises:
            ValueError: If source not found or destination exists
        """
        source_ns = request.source["namespace"]
        source_name = request.source["name"]
        dest_ns = request.destination["namespace"]
        dest_name = request.destination["name"]

        # Validate destination name
        if not re.match(r"^[a-z][a-z0-9_]*$", dest_name):
            raise ValueError(
                f"Invalid view name '{dest_name}': must be lowercase, "
                "start with a letter, and contain only letters, numbers, underscores"
            )

        if len(source_ns) < 2 or len(dest_ns) < 2:
            raise ValueError("Namespace must have at least catalog and namespace components")

        repo = self._get_views_repository()
        if not repo:
            raise ValueError("Views repository not available")

        source_catalog = source_ns[0]
        source_namespace = ".".join(source_ns[1:])
        dest_catalog = dest_ns[0]
        dest_namespace = ".".join(dest_ns[1:])

        success = repo.rename_view(
            source_catalog, source_namespace, source_name,
            dest_catalog, dest_namespace, dest_name,
        )
        if not success:
            raise ValueError(
                f"Failed to rename view: {source_catalog}.{source_namespace}.{source_name}"
            )

        logger.info(
            f"Renamed view {source_catalog}.{source_namespace}.{source_name} -> "
            f"{dest_catalog}.{dest_namespace}.{dest_name}"
        )
