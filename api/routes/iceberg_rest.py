"""Iceberg REST Catalog API Router.

This module implements the Apache Iceberg REST Catalog specification,
allowing external clients like iceberg-rust to interact with the catalog.

Reference: https://iceberg.apache.org/spec/#rest-catalog

The API is mounted at /v1/{prefix} where {prefix} is typically "catalyst".

CRITICAL: The /tables/{table} endpoint returns S3 credentials in the
'config' field to allow Rust Flight server to read Parquet files directly.

SECURITY: All endpoints except /v1/config require authentication when
auth_enabled feature flag is true.
"""

import json
import logging
import re
import threading
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import Response

from config.settings import is_auth_enabled
from core.iceberg_rest_adapter import IcebergRestAdapter
from core.valkey_client import get_valkey_client
from models.iceberg_rest import (
    CatalogConfigResponse,
    CreateNamespaceRequest,
    IcebergErrorResponse,
    ListNamespacesResponse,
    ListTablesResponse,
    LoadTableResponse,
    NamespaceResponse,
    RenameTableRequest,
    UpdateNamespacePropertiesRequest,
    UpdateNamespacePropertiesResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["Iceberg REST Catalog"])

# Thread-safe singleton adapter
_adapter: Optional[IcebergRestAdapter] = None
_adapter_lock = threading.Lock()

# Namespace component validation pattern
NAMESPACE_PATTERN = re.compile(r'^[a-z][a-z0-9_]*$')

# Valkey cache settings for loadTable responses
TABLE_CACHE_PREFIX = "iceberg:table"
TABLE_CACHE_TTL = 30  # seconds


def _table_cache_key(namespace_str: str, table: str, snapshot_mode: str = "all") -> str:
    """Generate Valkey cache key for a loadTable response."""
    return f"{TABLE_CACHE_PREFIX}:{namespace_str}:{table}:{snapshot_mode}"


def _get_cached_table(cache_key: str) -> Optional[str]:
    """Retrieve cached JSON from Valkey. Returns None on miss or unavailability."""
    try:
        valkey = get_valkey_client()
        if not valkey.is_available():
            return None
        cached = valkey.get(cache_key)
        if cached:
            logger.debug(f"Cache hit for {cache_key}")
        return cached
    except Exception as e:
        logger.warning(f"Cache read error for {cache_key}: {e}")
        return None


def _cache_table(cache_key: str, json_str: str) -> None:
    """Cache serialized JSON in Valkey with TTL. Silently fails if unavailable."""
    try:
        valkey = get_valkey_client()
        if not valkey.is_available():
            return
        valkey.set(cache_key, json_str, ex=TABLE_CACHE_TTL)
        logger.debug(f"Cached {cache_key} (TTL={TABLE_CACHE_TTL}s)")
    except Exception as e:
        logger.warning(f"Cache write error for {cache_key}: {e}")


def _invalidate_table_cache(namespace_str: str, table: str) -> None:
    """Invalidate all cached entries for a table (all snapshot modes)."""
    try:
        valkey = get_valkey_client()
        if not valkey.is_available():
            return
        keys = [
            _table_cache_key(namespace_str, table, "all"),
            _table_cache_key(namespace_str, table, "refs"),
        ]
        valkey.delete(*keys)
        logger.debug(f"Invalidated cache for {namespace_str}.{table}")
    except Exception as e:
        logger.warning(f"Cache invalidation error: {e}")


def get_adapter() -> IcebergRestAdapter:
    """Get or create the Iceberg REST adapter (thread-safe singleton)."""
    global _adapter
    if _adapter is None:
        with _adapter_lock:
            if _adapter is None:  # Double-check locking
                _adapter = IcebergRestAdapter()
    return _adapter


def set_adapter(adapter: IcebergRestAdapter) -> None:
    """Set the adapter instance (for testing or shared catalog)."""
    global _adapter
    with _adapter_lock:
        _adapter = adapter


async def verify_iceberg_auth(request: Request) -> None:
    """Verify authentication for Iceberg REST Catalog endpoints.

    This dependency checks if auth is enabled and validates the request.
    When auth is disabled, all requests are allowed.
    """
    if not is_auth_enabled():
        return  # Auth disabled, allow all requests

    # Check for Authorization header
    auth_header = request.headers.get("Authorization")
    if not auth_header:
        raise HTTPException(
            status_code=401,
            detail=_error_response(
                401,
                "UnauthorizedException",
                "Authentication required. Provide Authorization: Bearer <token>",
            ),
        )

    # Extract and validate token
    if not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail=_error_response(
                401,
                "UnauthorizedException",
                "Invalid authorization format. Use: Bearer <token>",
            ),
        )

    token = auth_header[7:]  # Remove "Bearer " prefix

    # Validate JWT using the auth middleware's validation
    try:
        from api.middleware.auth import validate_jwt_token
        validate_jwt_token(token)
    except Exception as e:
        logger.warning(f"JWT validation failed: {e}")
        raise HTTPException(
            status_code=401,
            detail=_error_response(401, "UnauthorizedException", "Invalid token"),
        )


def _parse_namespace(namespace_str: str) -> list[str]:
    """Parse namespace string to list format.

    Iceberg REST API uses URL-encoded namespace paths where components
    are separated by %1F (ASCII unit separator) or dots.

    Args:
        namespace_str: Namespace string (e.g., "baseball%1Fmlb" or "baseball.mlb")

    Returns:
        List of namespace components

    Raises:
        HTTPException: If namespace contains invalid characters
    """
    # Handle both %1F encoding and dot notation
    if "%1F" in namespace_str or "\x1f" in namespace_str:
        parts = namespace_str.replace("%1F", "\x1f").split("\x1f")
    else:
        parts = namespace_str.split(".")

    # Validate each component
    for part in parts:
        if not part:
            raise HTTPException(
                status_code=400,
                detail=_error_response(
                    400,
                    "BadRequestException",
                    "Namespace component cannot be empty",
                ),
            )
        if not NAMESPACE_PATTERN.match(part):
            raise HTTPException(
                status_code=400,
                detail=_error_response(
                    400,
                    "BadRequestException",
                    f"Invalid namespace component '{part}': must be lowercase, "
                    "start with a letter, and contain only letters, numbers, and underscores",
                ),
            )

    return parts


def _error_response(code: int, error_type: str, message: str) -> dict:
    """Create an Iceberg-compliant error response."""
    return {
        "error": {
            "message": message,
            "type": error_type,
            "code": code,
        }
    }


# ============================================================================
# Config Endpoint
# ============================================================================


@router.get("/config", response_model=CatalogConfigResponse)
async def get_catalog_config() -> CatalogConfigResponse:
    """Get catalog configuration.

    Returns default settings and any overrides for the catalog.
    This is the first endpoint clients call to discover catalog capabilities.
    """
    adapter = get_adapter()
    return adapter.get_config()


# ============================================================================
# Namespace Endpoints
# ============================================================================


@router.get("/{prefix}/namespaces", response_model=ListNamespacesResponse)
async def list_namespaces(
    prefix: str = Path(..., description="Catalog prefix (e.g., 'catalyst')"),
    parent: Optional[str] = Query(
        None, description="Parent namespace to list children of"
    ),
    page_token: Optional[str] = Query(None, alias="pageToken"),
    page_size: Optional[int] = Query(None, alias="pageSize", ge=1, le=1000),
    _auth: None = Depends(verify_iceberg_auth),
) -> ListNamespacesResponse:
    """List namespaces in the catalog.

    Args:
        prefix: Catalog prefix (used for multi-catalog support)
        parent: Optional parent namespace to filter by
        page_token: Pagination token for large results
        page_size: Maximum number of namespaces to return (1-1000)

    Returns:
        List of namespaces as arrays of strings
    """
    adapter = get_adapter()
    parent_list = _parse_namespace(parent) if parent else None
    return adapter.list_namespaces(
        parent=parent_list, page_token=page_token, page_size=page_size
    )


@router.post("/{prefix}/namespaces", response_model=NamespaceResponse, status_code=200)
async def create_namespace(
    request: CreateNamespaceRequest,
    prefix: str = Path(..., description="Catalog prefix"),
    _auth: None = Depends(verify_iceberg_auth),
) -> NamespaceResponse:
    """Create a new namespace.

    Args:
        prefix: Catalog prefix
        request: Namespace name and properties

    Returns:
        The created namespace

    Raises:
        409: Namespace already exists
    """
    adapter = get_adapter()
    try:
        return adapter.create_namespace(request)
    except Exception as e:
        if "already exists" in str(e).lower():
            raise HTTPException(
                status_code=409,
                detail=_error_response(
                    409,
                    "AlreadyExistsException",
                    f"Namespace already exists: {'.'.join(request.namespace)}",
                ),
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{prefix}/namespaces/{namespace}", response_model=NamespaceResponse)
async def get_namespace(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    _auth: None = Depends(verify_iceberg_auth),
) -> NamespaceResponse:
    """Get namespace properties.

    Args:
        prefix: Catalog prefix
        namespace: Namespace name (URL-encoded with %1F separator or dot notation)

    Returns:
        Namespace with properties

    Raises:
        404: Namespace not found
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    try:
        return adapter.get_namespace(namespace_list)
    except ValueError as e:
        raise HTTPException(
            status_code=404,
            detail=_error_response(404, "NoSuchNamespaceException", str(e)),
        )


@router.head("/{prefix}/namespaces/{namespace}", status_code=204)
async def namespace_exists(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    _auth: None = Depends(verify_iceberg_auth),
) -> None:
    """Check if a namespace exists.

    Returns 204 if exists, 404 if not.
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    if not adapter.namespace_exists(namespace_list):
        raise HTTPException(
            status_code=404,
            detail=_error_response(
                404, "NoSuchNamespaceException", f"Namespace not found: {namespace}"
            ),
        )
    # Return 204 No Content if exists


@router.delete("/{prefix}/namespaces/{namespace}", status_code=204)
async def drop_namespace(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    _auth: None = Depends(verify_iceberg_auth),
) -> None:
    """Drop a namespace.

    The namespace must be empty (no tables).

    Raises:
        404: Namespace not found
        409: Namespace not empty
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    try:
        adapter.drop_namespace(namespace_list)
    except ValueError as e:
        if "not found" in str(e).lower():
            raise HTTPException(
                status_code=404,
                detail=_error_response(404, "NoSuchNamespaceException", str(e)),
            )
        if "not empty" in str(e).lower():
            raise HTTPException(
                status_code=409,
                detail=_error_response(409, "NamespaceNotEmptyException", str(e)),
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "/{prefix}/namespaces/{namespace}/properties",
    response_model=UpdateNamespacePropertiesResponse,
)
async def update_namespace_properties(
    request: UpdateNamespacePropertiesRequest,
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    _auth: None = Depends(verify_iceberg_auth),
) -> UpdateNamespacePropertiesResponse:
    """Update namespace properties.

    Args:
        prefix: Catalog prefix
        namespace: Namespace name
        request: Property removals and updates

    Returns:
        Summary of property changes
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    try:
        return adapter.update_namespace_properties(namespace_list, request)
    except ValueError as e:
        raise HTTPException(
            status_code=404,
            detail=_error_response(404, "NoSuchNamespaceException", str(e)),
        )


# ============================================================================
# Table Endpoints
# ============================================================================


@router.get(
    "/{prefix}/namespaces/{namespace}/tables", response_model=ListTablesResponse
)
async def list_tables(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    page_token: Optional[str] = Query(None, alias="pageToken"),
    page_size: Optional[int] = Query(None, alias="pageSize", ge=1, le=1000),
    _auth: None = Depends(verify_iceberg_auth),
) -> ListTablesResponse:
    """List tables in a namespace.

    Args:
        prefix: Catalog prefix
        namespace: Namespace name
        page_token: Pagination token
        page_size: Maximum number of tables to return (1-1000)

    Returns:
        List of table identifiers
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    return adapter.list_tables(
        namespace_list, page_token=page_token, page_size=page_size
    )


@router.get(
    "/{prefix}/namespaces/{namespace}/tables/{table}",
    response_model=LoadTableResponse,
)
async def load_table(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    table: str = Path(..., description="Table name"),
    snapshots: str = Query("all", description="Snapshot mode: 'all' or 'refs'"),
    _auth: None = Depends(verify_iceberg_auth),
) -> Response:
    """Load table metadata including S3 credentials.

    CRITICAL ENDPOINT: This is the key endpoint for iceberg-rust integration.
    The response includes S3 credentials in the 'config' field to allow
    the Rust Flight server to read Parquet files directly from S3.

    Response 'config' field includes:
    - s3.endpoint: S3 endpoint URL
    - s3.region: AWS region
    - s3.access-key-id: Access key for the bucket
    - s3.secret-access-key: Secret key for the bucket

    Args:
        prefix: Catalog prefix
        namespace: Namespace name
        table: Table name
        snapshots: Snapshot mode - "all" returns full history, "refs" returns
                   only snapshots referenced by branches/tags

    Returns:
        Table metadata with S3 credentials

    Raises:
        404: Table not found
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    namespace_str = ".".join(namespace_list)
    snapshot_mode = snapshots if snapshots in ("all", "refs") else "all"

    logger.info(f"Loading table: {namespace_str}.{table} (snapshots={snapshot_mode})")

    # Check Valkey cache for metadata (credentials resolved separately)
    cache_key = _table_cache_key(namespace_str, table, snapshot_mode)
    cached_json = _get_cached_table(cache_key)
    if cached_json is not None:
        # Cache stores metadata only -- resolve credentials on every request
        cached_dict = json.loads(cached_json)
        cached_dict["config"] = adapter.resolve_s3_credentials(
            namespace_str, cached_dict["metadata"].get("location", "")
        )
        json_str = json.dumps(cached_dict, separators=(",", ":"))
        return Response(content=json_str, media_type="application/json")

    # Cache miss: build response as dict (skips Pydantic construction)
    try:
        response_dict = adapter.load_table_as_dict(
            namespace_list, table, snapshot_mode=snapshot_mode
        )
        logger.debug(
            f"Table {table} loaded with config keys: {list(response_dict.get('config', {}).keys())}"
        )
    except ValueError as e:
        logger.warning(f"Table not found: {namespace}.{table}: {e}")
        raise HTTPException(
            status_code=404,
            detail=_error_response(404, "NoSuchTableException", str(e)),
        )

    # Cache metadata only (no S3 credentials) for subsequent requests
    cache_dict = {
        "metadata-location": response_dict["metadata-location"],
        "metadata": response_dict["metadata"],
    }
    _cache_table(cache_key, json.dumps(cache_dict, separators=(",", ":")))

    json_str = json.dumps(response_dict, separators=(",", ":"))
    return Response(content=json_str, media_type="application/json")


@router.head(
    "/{prefix}/namespaces/{namespace}/tables/{table}",
    status_code=204,
)
async def table_exists(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    table: str = Path(..., description="Table name"),
    _auth: None = Depends(verify_iceberg_auth),
) -> None:
    """Check if a table exists.

    Returns 204 if exists, 404 if not.
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    if not adapter.table_exists(namespace_list, table):
        raise HTTPException(
            status_code=404,
            detail=_error_response(
                404,
                "NoSuchTableException",
                f"Table not found: {'.'.join(namespace_list)}.{table}",
            ),
        )


@router.delete(
    "/{prefix}/namespaces/{namespace}/tables/{table}",
    status_code=204,
)
async def drop_table(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    table: str = Path(..., description="Table name"),
    purge_requested: bool = Query(False, alias="purgeRequested"),
    _auth: None = Depends(verify_iceberg_auth),
) -> None:
    """Drop a table from the catalog.

    Args:
        prefix: Catalog prefix
        namespace: Namespace name
        table: Table name
        purge_requested: If true, also delete data files (not implemented)

    Raises:
        404: Table not found
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    try:
        adapter.drop_table(namespace_list, table, purge=purge_requested)
        _invalidate_table_cache(".".join(namespace_list), table)
    except ValueError as e:
        raise HTTPException(
            status_code=404,
            detail=_error_response(404, "NoSuchTableException", str(e)),
        )


@router.post("/{prefix}/tables/rename", status_code=204)
async def rename_table(
    request: RenameTableRequest,
    prefix: str = Path(..., description="Catalog prefix"),
    _auth: None = Depends(verify_iceberg_auth),
) -> None:
    """Rename a table.

    Args:
        prefix: Catalog prefix
        request: Source and destination table identifiers

    Raises:
        404: Source table not found
        409: Destination table already exists
    """
    adapter = get_adapter()
    try:
        adapter.rename_table(request)
        # Invalidate cache for both source and destination
        src_ns = ".".join(request.source["namespace"])
        src_name = request.source["name"]
        _invalidate_table_cache(src_ns, src_name)
        dest_ns = ".".join(request.destination["namespace"])
        dest_name = request.destination["name"]
        _invalidate_table_cache(dest_ns, dest_name)
    except ValueError as e:
        if "not found" in str(e).lower():
            raise HTTPException(
                status_code=404,
                detail=_error_response(404, "NoSuchTableException", str(e)),
            )
        if "already exists" in str(e).lower():
            raise HTTPException(
                status_code=409,
                detail=_error_response(409, "AlreadyExistsException", str(e)),
            )
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Table Update Endpoint (Commit)
# ============================================================================


@router.post(
    "/{prefix}/namespaces/{namespace}/tables/{table}",
    status_code=200,
)
async def commit_table_update(
    request: dict,  # Generic dict for now - full implementation would use UpdateTableRequest
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    table: str = Path(..., description="Table name"),
    _auth: None = Depends(verify_iceberg_auth),
) -> dict:
    """Commit updates to a table (schema evolution, snapshot commit, etc).

    This is a complex endpoint that handles:
    - Schema updates
    - Partition spec changes
    - Snapshot commits
    - Property updates

    For now, returns a stub response. Full implementation would handle
    atomic table updates.
    """
    # TODO: Implement full table update logic
    logger.warning(f"Table update not fully implemented: {namespace}.{table}")
    raise HTTPException(
        status_code=501,
        detail=_error_response(
            501, "UnsupportedOperationException", "Table updates not yet implemented"
        ),
    )
