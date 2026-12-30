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
from core.iceberg_identifiers import identifier_error
from core.iceberg_location_guard import (
    LocationRejected,
    check_commit_updates,
    check_path_properties,
    find_overlap,
    registered_footprints,
    reject_warehouse_root,
    require_canonical,
)
from core.sts_credentials import get_sts_vendor
from models.iceberg_rest import (
    CatalogConfigResponse,
    CreateNamespaceRequest,
    CreateTableRequest,
    CreateViewRequest,
    IcebergSchema,
    ListNamespacesResponse,
    ListTablesResponse,
    NamespaceResponse,
    PlanTableScanRequest,
    RenameTableRequest,
    UpdateNamespacePropertiesRequest,
    UpdateNamespacePropertiesResponse,
)
from models.storage import StorageTier

logger = logging.getLogger(__name__)


def sts_vending_enabled() -> bool:
    """Whether STS credential vending is on (stricter REST location rules)."""
    return get_sts_vendor().settings.enabled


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

    def table_location(self, namespace: list[str], table: str) -> str:
        """The table's base location (CAT-287 credential scoping).

        Raises:
            ValueError: table not found
        """
        identifier = ".".join([*namespace, table])
        try:
            return self.catalog.get_table(identifier, use_cache=True).location()
        except Exception as e:
            raise ValueError(f"Table not found: {identifier}") from e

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
            # prefix tells spec clients (PyIceberg RestCatalog, Trino, ...)
            # to route requests to /v1/catalyst/* without manual config.
            # The OAuth shim exists for engines bootstrapping with
            # credential=, but the spec deprecates it — advertise that.
            overrides={
                "prefix": settings.catalog.name,
                "oauth2-token-endpoint-deprecated": "true",
            },
            endpoints=[
                "GET /v1/{prefix}/namespaces",
                "POST /v1/{prefix}/namespaces",
                "GET /v1/{prefix}/namespaces/{namespace}",
                "HEAD /v1/{prefix}/namespaces/{namespace}",
                "DELETE /v1/{prefix}/namespaces/{namespace}",
                "POST /v1/{prefix}/namespaces/{namespace}/properties",
                "GET /v1/{prefix}/namespaces/{namespace}/tables",
                "POST /v1/{prefix}/namespaces/{namespace}/tables",
                "POST /v1/{prefix}/namespaces/{namespace}/register",
                "GET /v1/{prefix}/namespaces/{namespace}/tables/{table}",
                "HEAD /v1/{prefix}/namespaces/{namespace}/tables/{table}",
                "DELETE /v1/{prefix}/namespaces/{namespace}/tables/{table}",
                "POST /v1/{prefix}/namespaces/{namespace}/tables/{table}",
                "POST /v1/{prefix}/namespaces/{namespace}/tables/{table}/metrics",
                "POST /v1/{prefix}/tables/rename",
                "POST /v1/{prefix}/transactions/commit",
                "POST /v1/oauth/tokens",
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

        Raises:
            ValueError: If the namespace already exists (spec: 409)
        """
        namespace_name = ".".join(request.namespace)

        # Catalyst's Catalog.create_namespace swallows duplicate errors, but
        # the Iceberg REST spec requires 409 AlreadyExistsException.
        if self.namespace_exists(request.namespace):
            raise ValueError(f"Namespace already exists: {namespace_name}")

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
        # Spec allows arbitrary UTF-8; the lowercase gate is opt-in strict
        # mode (ICEBERG_STRICT_IDENTIFIERS). Baseline rules always apply.
        name_error = identifier_error(table_name, "Table name")
        if name_error:
            raise ValueError(name_error)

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

        # Validate the request schema through PyIceberg's own model — full
        # spec type coverage (decimal, struct, list, map, fixed, uuid, ...)
        schema = self._parse_request_schema(request.schema_)

        # Validate and apply write-order through PyIceberg's SortOrder model
        sort_order = None
        if request.write_order is not None:
            sort_order = self._parse_request_sort_order(request.write_order)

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

        # Client-supplied location: validate-within-tier (decision Q3) —
        # honor it only inside the namespace's tier bucket, else 400.
        location = None
        if request.location:
            location = self._validate_location_within_tier(
                request.location, tier, namespace_name
            )

        # CAT-287 H1: the effective location (client-supplied or the default
        # PyIceberg will pick) may not reach the warehouse root or another table.
        effective_location = location or self._default_table_location(
            props, tier, namespace_name, table_name
        )
        self._check_new_table_location(
            effective_location, tier, namespace_name, table_name
        )

        target_catalog = self.catalog.get_catalog_for_tier(tier, namespace_name)

        # Build table properties
        properties = dict(request.properties) if request.properties else {}
        check_path_properties(properties, effective_location)

        # Resolve and gate the format version (explicit field wins over a
        # format-version property, which wins over the configured default)
        properties["format-version"] = str(
            self._resolve_format_version(request, properties)
        )

        # Create the table
        create_kwargs: dict[str, Any] = {
            "identifier": table_identifier,
            "schema": schema,
            "properties": properties,
        }
        if partition_spec:
            create_kwargs["partition_spec"] = partition_spec
        if sort_order is not None:
            create_kwargs["sort_order"] = sort_order
        if location:
            create_kwargs["location"] = location

        try:
            target_catalog.create_table(**create_kwargs)
            self.catalog._cache_invalidate()
        except Exception as e:
            raise ValueError(f"Failed to create table: {e}") from e

        logger.info(f"Created table {table_identifier}")

        # Return the full table metadata (same format as loadTable)
        return self.load_table_as_dict(namespace, table_name)

    def _parse_request_schema(self, iceberg_schema: IcebergSchema):
        """Validate a REST request schema through PyIceberg's Schema model.

        Covers every spec type in both primitive string form ("long",
        "decimal(10, 2)") and nested JSON-object form (struct/list/map),
        replacing the old TYPE_MAP lookup that rejected anything complex.

        Args:
            iceberg_schema: IcebergSchema from the REST request

        Returns:
            PyIceberg Schema instance

        Raises:
            ValueError: If the schema is not a valid Iceberg schema
        """
        from pydantic import ValidationError
        from pyiceberg.schema import Schema

        schema_dict = iceberg_schema.model_dump(
            mode="json", by_alias=True, exclude_none=True
        )
        try:
            return Schema.model_validate(schema_dict)
        except ValidationError as e:
            raise ValueError(f"Invalid table schema: {e}") from e

    def _resolve_format_version(
        self, request: CreateTableRequest, properties: dict[str, str]
    ) -> int:
        """Resolve the table format version for createTable and gate v3.

        Precedence: explicit format-version field > format-version property >
        ICEBERG_DEFAULT_FORMAT_VERSION (default 2). v3 requires the
        iceberg_v3_writes feature flag — and is then still rejected because
        PyIceberg 0.11.x cannot write v3 (apache/iceberg-python#1551);
        existing tables upgrade via the table-maintenance endpoint instead.

        Raises:
            ValueError: Invalid version, or a gated/unsupported v3 request
        """
        from config.settings import is_feature_enabled

        raw = request.format_version
        if raw is None and "format-version" in properties:
            try:
                raw = int(properties["format-version"])
            except (TypeError, ValueError):
                raise ValueError(
                    f"Invalid format-version property: "
                    f"{properties['format-version']!r}"
                ) from None
        if raw is None:
            raw = get_settings().catalog.default_format_version

        if raw not in (1, 2, 3):
            raise ValueError(
                f"Unsupported format-version {raw}: expected 1, 2, or 3"
            )

        if raw == 3:
            if not is_feature_enabled("iceberg_v3_writes"):
                raise ValueError(
                    "format-version=3 requires the iceberg_v3_writes feature "
                    "flag, which is disabled"
                )
            raise ValueError(
                "format-version=3 table creation is not yet supported by "
                "PyIceberg 0.11.x (apache/iceberg-python#1551); create the "
                "table as v2 and upgrade it via the table-maintenance "
                "format-version upgrade endpoint"
            )

        return raw

    def register_table(self, namespace: list[str], request) -> dict:
        """Register an existing metadata file as a table (spec registerTable).

        Adopts a table whose metadata/data already exist in storage — same
        capability bucket adoption uses — with the Q3 guardrail: the
        metadata location must be inside the namespace's tier bucket.

        Args:
            namespace: Namespace as list of strings
            request: RegisterTableRequest (name + metadata-location)

        Returns:
            Dict matching LoadTableResult format

        Raises:
            ValueError: On invalid name, missing namespace, existing table,
                        or out-of-tier metadata location
        """
        namespace_name = ".".join(namespace)
        table_name = request.name

        name_error = identifier_error(table_name, "Table name")
        if name_error:
            raise ValueError(name_error)

        if not self.namespace_exists(namespace):
            raise ValueError(f"Namespace not found: {namespace_name}")

        table_identifier = f"{namespace_name}.{table_name}"
        if self.catalog.table_exists(table_identifier):
            raise ValueError(f"Table already exists: {table_identifier}")

        props = self.catalog.get_namespace_properties(namespace_name)
        try:
            tier = StorageTier(props.get("quality", "bronze").lower())
        except ValueError:
            tier = StorageTier.BRONZE

        # Guardrail (decision Q3): reject metadata outside the tier bucket.
        self._validate_location_within_tier(
            request.metadata_location, tier, namespace_name
        )
        # CAT-287 H1: the table location the metadata declares gets the same
        # rules as a create, and the metadata may not sit in another table.
        table_location = self._validate_location_within_tier(
            self._metadata_file_table_location(
                request.metadata_location, tier, namespace_name
            ),
            tier,
            namespace_name,
        )
        self._check_new_table_location(
            table_location, tier, namespace_name, table_name,
            extra_paths=(request.metadata_location.rsplit("/", 1)[0],),
        )

        self.catalog.register_table(
            namespace=namespace_name,
            table_name=table_name,
            metadata_location=request.metadata_location,
        )
        self.catalog._cache_invalidate()

        logger.info(f"Registered table {table_identifier}")
        return self.load_table_as_dict(namespace, table_name)

    def _tier_warehouse_root(self, tier: StorageTier, namespace_name: str) -> str:
        bucket = self.catalog.resolve_bucket_for_tier(tier, namespace_name)
        root = bucket.warehouse_path if bucket is not None else get_settings().s3.warehouse_path
        return root.rstrip("/")

    def _default_table_location(
        self, props: dict, tier: StorageTier, namespace_name: str, table_name: str
    ) -> str:
        """The location PyIceberg assigns when the client gives none."""
        namespace_location = (props or {}).get("location")
        if namespace_location:
            return f"{namespace_location.rstrip('/')}/{table_name}"
        root = self._tier_warehouse_root(tier, namespace_name)
        return f"{root}/{namespace_name}/{table_name}"

    def _check_new_table_location(
        self,
        location: str,
        tier: StorageTier,
        namespace_name: str,
        table_name: str,
        extra_paths: tuple[str, ...] = (),
    ) -> None:
        """CAT-287 H1 rules for a new table's location (raises LocationRejected).

        Always: not the warehouse root (or above it), and no overlap with any
        registered table. With STS on: canonical ``<root>/<ns>/<table>`` or below.
        """
        root = self._tier_warehouse_root(tier, namespace_name)
        reject_warehouse_root(location, root)
        if sts_vending_enabled():
            require_canonical(location, root, namespace_name, table_name)
        footprints = registered_footprints(self.catalog)
        for path in (location, *extra_paths):
            if find_overlap(path, footprints) is not None:
                raise LocationRejected("table location overlaps another table's location")

    def _metadata_file_table_location(
        self, metadata_location: str, tier: StorageTier, namespace_name: str
    ) -> str:
        """The ``location`` declared inside a metadata file (register pre-check)."""
        from pyiceberg.io import load_file_io
        from pyiceberg.serializers import FromInputFile

        target = self.catalog.get_catalog_for_tier(tier, namespace_name)
        try:
            io = load_file_io(properties=target.properties, location=metadata_location)
            return FromInputFile.table_metadata(io.new_input(metadata_location)).location
        except Exception as e:
            logger.warning("Cannot read metadata file for register: %s", type(e).__name__)
            raise ValueError("cannot read the metadata file at metadata-location") from e

    def _validate_location_within_tier(
        self, location: str, tier: StorageTier, namespace_name: str
    ) -> str:
        """Validate a client-supplied table location against the tier bucket.

        Decision Q3 ("July Iceberg improvements"): honor a location only if
        it falls inside the namespace's tier bucket warehouse — silently
        honoring arbitrary locations would break tier routing and credential
        resolution; silently ignoring (the old behavior) falsified loadTable.

        Returns:
            The normalized location (trailing slash stripped)

        Raises:
            ValueError: If the location is outside the tier bucket (spec: 400)
        """
        normalized_root = self._tier_warehouse_root(tier, namespace_name)
        normalized = location.rstrip("/")
        # Prefix must match at a path boundary — "s3://bucket-evil/..."
        # must not pass a "s3://bucket" root check.
        if normalized != normalized_root and not normalized.startswith(
            normalized_root + "/"
        ):
            raise ValueError(
                f"location '{location}' is outside the namespace's "
                f"{tier.value} tier bucket — expected a path under "
                f"{normalized_root}/"
            )
        return normalized

    def _parse_request_sort_order(self, sort_order):
        """Validate a REST write-order through PyIceberg's SortOrder model.

        Args:
            sort_order: IcebergSortOrder from the REST request

        Returns:
            PyIceberg SortOrder instance

        Raises:
            ValueError: If the write-order is not a valid Iceberg sort order
        """
        from pydantic import ValidationError
        from pyiceberg.table.sorting import SortOrder

        order_dict = sort_order.model_dump(
            mode="json", by_alias=True, exclude_none=True
        )
        try:
            return SortOrder.model_validate(order_dict)
        except ValidationError as e:
            raise ValueError(f"Invalid write-order: {e}") from e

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

    def load_table_as_dict(
        self,
        namespace: list[str],
        table: str,
        snapshot_mode: str = "all",
    ) -> dict:
        """Load table metadata as a plain dict with hyphenated spec keys.

        This is the CRITICAL response for external engines (iceberg-rust,
        PyIceberg RestCatalog, Trino): metadata-location, full spec-shaped
        metadata, and S3 credentials in config.

        The metadata body is PyIceberg's own serialization of TableMetadata —
        the same models that write metadata.json — so complex types, sort
        orders, snapshot summaries, snapshot-log, metadata-log, statistics,
        and future v3 fields all serialize to spec without hand-rolled code.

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
            iceberg_table = self.catalog.get_table(table_identifier, use_cache=True)
        except Exception as e:
            raise ValueError(f"Table not found: {table_identifier}") from e

        metadata_location = iceberg_table.metadata_location

        metadata_dict = iceberg_table.metadata.model_dump(
            mode="json", by_alias=True, exclude_none=True
        )
        if snapshot_mode == "refs":
            metadata_dict["snapshots"] = self._filter_snapshots_to_refs(
                metadata_dict
            )

        # Resolve S3 credentials
        s3_config = self.resolve_s3_credentials(
            namespace_name, iceberg_table.location()
        )

        logger.info(
            f"Loaded table {table_identifier} (snapshots={snapshot_mode})"
        )

        return {
            "metadata-location": metadata_location,
            "metadata": metadata_dict,
            "config": s3_config,
        }

    @staticmethod
    def _filter_snapshots_to_refs(metadata_dict: dict) -> list[dict]:
        """Filter a dumped metadata dict's snapshots to ref'd ones only.

        Keeps snapshots referenced by a branch/tag or by current-snapshot-id,
        preserving the pre-existing snapshot_mode="refs" behavior as a
        post-step on PyIceberg's serialized output.
        """
        ref_ids = set()
        current_id = metadata_dict.get("current-snapshot-id")
        if current_id is not None:
            ref_ids.add(current_id)
        for ref in (metadata_dict.get("refs") or {}).values():
            ref_ids.add(ref["snapshot-id"])

        return [
            snap
            for snap in metadata_dict.get("snapshots") or []
            if snap["snapshot-id"] in ref_ids
        ]

    def drop_table(self, namespace: list[str], table: str, purge: bool = False) -> None:
        """Drop a table from the catalog.

        Args:
            namespace: Namespace as list of strings
            table: Table name
            purge: If True, also delete data and metadata files
                   (DROP TABLE PURGE semantics; emits table.purged)

        Raises:
            ValueError: If table doesn't exist
        """
        namespace_name = ".".join(namespace)
        table_identifier = f"{namespace_name}.{table}"

        if not self.catalog.table_exists(table_identifier):
            raise ValueError(f"Table not found: {table_identifier}")

        self.catalog.drop_table(table_identifier, purge=purge)
        logger.info(f"Dropped table {table_identifier} (purge={purge})")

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

        # Load the table FRESH (use_cache=False): this is a write/commit path and
        # committing against a stale point-in-time cached table is unsafe — see the
        # get_table() contract. The read cache is only for read-only load paths.
        try:
            iceberg_table = self.catalog.get_table(table_identifier, use_cache=False)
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
        check_commit_updates(updates, iceberg_table.location())  # CAT-287 H1

        # Commit via PyIceberg (handles optimistic concurrency, S3 write, DB update)
        try:
            iceberg_table.catalog.commit_table(iceberg_table, requirements, updates)
        except CommitFailedException as e:
            # The committer built on an old version, possibly one this process
            # served from its cache (another process committed since). Drop it,
            # or every retry reloads the same old version until the TTL ends.
            self.catalog.invalidate_table_cache(table_identifier)
            raise ValueError(f"Commit conflict: {e}") from e
        except Exception as e:
            logger.error(f"Commit failed for {table_identifier}: {e}")
            raise ValueError(f"Commit failed: {e}") from e

        # Invalidate catalog listing cache
        self.catalog._cache_invalidate()

        logger.info(f"Committed updates to table {table_identifier}")

        # Return updated table metadata with S3 credentials
        return self.load_table_as_dict(namespace, table_name)

    def commit_transaction(self, request_body: dict) -> None:
        """Atomically commit updates across multiple tables (spec commitTransaction).

        Two-phase: every table's requirements are validated and its new
        metadata file staged first (no catalog changes); then all metadata
        pointers flip inside a single database transaction with per-table
        optimistic checks — any conflict rolls back everything. A failed
        transaction can orphan staged metadata files, the same tradeoff
        PyIceberg's own single-table commit takes.

        Decision Q6: commits spanning different catalog instances (tier
        buckets) are rejected with 400 rather than faking atomicity.

        Args:
            request_body: Raw dict with 'table-changes': [{identifier,
                          requirements, updates}, ...]

        Raises:
            ValueError: "not found" → 404, "Commit conflict" → 409,
                        anything else → 400 at the route
        """
        from pyiceberg.catalog.sql import IcebergTables
        from sqlalchemy import update as sa_update
        from sqlalchemy.orm import Session

        changes = request_body.get("table-changes") or []
        if not changes:
            raise ValueError("No table-changes provided in transaction commit")

        req_adapter = TypeAdapter(tuple[TableRequirement, ...])
        upd_adapter = TypeAdapter(tuple[TableUpdate, ...])

        parsed = []
        for index, change in enumerate(changes):
            ident = change.get("identifier") or {}
            ns_parts = ident.get("namespace") or []
            name = ident.get("name")
            if not ns_parts or not name:
                raise ValueError(
                    f"table-changes[{index}] is missing identifier "
                    "namespace/name"
                )
            identifier = ".".join([*ns_parts, name])

            try:
                requirements = req_adapter.validate_python(
                    change.get("requirements", [])
                )
            except PydanticValidationError as e:
                raise ValueError(
                    f"Invalid requirements for {identifier}: {e}"
                ) from e
            try:
                updates = upd_adapter.validate_python(change.get("updates", []))
            except PydanticValidationError as e:
                raise ValueError(f"Invalid updates for {identifier}: {e}") from e
            if not updates:
                raise ValueError(f"No updates provided for {identifier}")

            try:
                table = self.catalog.get_table(identifier)
            except Exception as e:
                raise ValueError(f"Table not found: {identifier}") from e
            check_commit_updates(updates, table.location())  # CAT-287 H1

            parsed.append((identifier, table, requirements, updates))

        # Q6: single-catalog only. Tier catalogs share the Postgres catalog
        # database but differ by bucket credentials; atomicity is only real
        # within one catalog instance.
        catalog_instances = {id(table.catalog) for _, table, _, _ in parsed}
        if len(catalog_instances) > 1:
            raise ValueError(
                "Transaction spans multiple tier catalogs — cross-catalog "
                "commits are not supported; commit tables from one tier "
                "bucket per transaction"
            )
        catalog_impl = parsed[0][1].catalog

        # Phase 1: validate every requirement and stage new metadata files.
        staged = []
        for identifier, table, requirements, updates in parsed:
            try:
                staged_table = catalog_impl._update_and_stage_table(
                    table, table.name(), requirements, updates
                )
            except CommitFailedException as e:
                raise ValueError(
                    f"Commit conflict: requirement failed for {identifier}: {e}"
                ) from e
            if staged_table.metadata == table.metadata:
                continue  # no-op change for this table
            catalog_impl._write_metadata(
                metadata=staged_table.metadata,
                io=staged_table.io,
                metadata_path=staged_table.metadata_location,
            )
            staged.append((identifier, table, staged_table))

        # Phase 2: flip all pointers in ONE transaction — all or nothing.
        with Session(catalog_impl.engine) as session, session.begin():
            for identifier, table, staged_table in staged:
                namespace_str, _, table_name = identifier.rpartition(".")
                stmt = (
                    sa_update(IcebergTables)
                    .where(
                        IcebergTables.catalog_name == catalog_impl.name,
                        IcebergTables.table_namespace == namespace_str,
                        IcebergTables.table_name == table_name,
                        IcebergTables.metadata_location
                        == table.metadata_location,
                    )
                    .values(
                        metadata_location=staged_table.metadata_location,
                        previous_metadata_location=table.metadata_location,
                    )
                )
                result = session.execute(stmt)
                if result.rowcount < 1:
                    # raising inside session.begin() rolls back every update
                    raise ValueError(
                        f"Commit conflict: {identifier} was updated by "
                        "another process"
                    )

        self.catalog._cache_invalidate()
        logger.info(
            f"Committed transaction across {len(staged)} table(s): "
            f"{[identifier for identifier, _, _ in staged]}"
        )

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
