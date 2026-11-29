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

import asyncio
import json
import logging
import threading
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import Response

from config.settings import is_auth_enabled
from core.iceberg_identifiers import identifier_error
from core.permissions import authorize, parse_permission
from core import iceberg_rest_cache as rest_cache
from core.iceberg_rest_adapter import IcebergRestAdapter
from core.sts_credentials import StsUnavailable
from core.sts_session_policy import AccessMode
from api.iceberg_sts_vending import (
    LocationResolver,
    apply_scoped_credentials,
    strip_credential_keys,
    sts_enabled,
)
from core.valkey_client import get_valkey_client
from models.iceberg_rest import (
    CatalogConfigResponse,
    CreateNamespaceRequest,
    CreateTableRequest,
    CreateViewRequest,
    IcebergErrorResponse,
    ListNamespacesResponse,
    ListTablesResponse,
    LoadTableResponse,
    NamespaceResponse,
    PlanTableScanRequest,
    RegisterTableRequest,
    RenameTableRequest,
    UpdateNamespacePropertiesRequest,
    UpdateNamespacePropertiesResponse,
    UpdateTableRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["Iceberg REST Catalog"])

# Thread-safe singleton adapter
_adapter: Optional[IcebergRestAdapter] = None
_adapter_lock = threading.Lock()

# loadTable response cache. The implementation lives in core so the NATIVE
# write paths (core.catalog) can invalidate it too — when only these REST
# endpoints invalidated, a native drop or schema change left this cache
# answering with the pre-write response for the whole TTL.
# The private aliases keep the existing call sites (and their tests) intact.
_table_cache_key = rest_cache.table_cache_key
_get_cached_table = rest_cache.get_cached_table
_cache_table = rest_cache.cache_table
_invalidate_table_cache = rest_cache.invalidate_table
TABLE_CACHE_PREFIX = rest_cache.TABLE_CACHE_PREFIX
TABLE_CACHE_TTL = rest_cache.TABLE_CACHE_TTL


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

    # An API key (X-API-Key, or Bearer sk_live_/pk_live_ as Rust Flight
    # forwards it) was already validated by AuthMiddleware, which 401s an
    # invalid key before the route runs. Only that exact marker counts; the
    # anonymous, dev-bypass and module-public paths never set it.
    state = getattr(request, "state", None)
    if getattr(state, "authenticated_via", None) == "api_key" and getattr(state, "user", None) is not None:
        return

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


def _forbidden(required: str) -> HTTPException:
    return HTTPException(
        status_code=403,
        detail=_error_response(
            403, "ForbiddenException", f"Access denied: requires {required} permission"
        ),
    )


def iceberg_permission(permission: str):
    """Authenticate (verify_iceberg_auth) and then authorize ``permission``.

    CAT-217: /v1/catalyst used to authenticate only, so any principal could
    drop tables or vend storage credentials. Every route now declares the
    catalog permission it needs (read for loads/lists, write for creates and
    commits, manage for drops), checked with the same authorize() the rest of
    the platform uses (super admins pass; unknown actions fail closed).
    verify_iceberg_auth stays a sub-dependency so tests can override it.
    """
    parse_permission(permission)  # programming error if malformed

    async def dependency(
        request: Request, _auth: None = Depends(verify_iceberg_auth)
    ) -> None:
        if not is_auth_enabled():
            return
        user = getattr(request.state, "user", None)
        if user is None or not authorize(user, permission):
            logger.warning(
                "Iceberg REST denied %s %s: requires %s",
                request.method,
                request.url.path,
                permission,
            )
            raise _forbidden(permission)

    return dependency


CATALOG_READ = iceberg_permission("catalog:read")
CATALOG_WRITE = iceberg_permission("catalog:write")
CATALOG_MANAGE = iceberg_permission("catalog:manage")


def may_receive_storage_credentials(request: Request, table_id: Optional[str] = None) -> bool:
    """Whether a table route may vend bucket credentials to this caller (CAT-217, H1).

    Personal API keys (pk_live_, including the instance keys injected into
    workspace and agent pods) get table metadata only: bucket-wide
    credentials would bypass GBAC and Shield. Service accounts are
    admin-provisioned and receive them — by sk_live_ key (Rust Flight's
    flight-rust-catalog loads tables with one) or by an Iceberg OAuth token
    minted for the account (CAT-254). JWT users receive them for
    ``table_id`` only when they pass the lake-read gate and Shield has no
    deny/mask/row filter for them on it (api.iceberg_credential_policy);
    narrowing further is credential vending v2 (CAT-81).
    """
    if not is_auth_enabled():
        return True
    user = getattr(request.state, "user", None)
    is_service_account = bool(getattr(user, "is_service_account", False))
    if getattr(request.state, "authenticated_via", None) == "api_key" or is_service_account:
        return is_service_account

    from api.iceberg_credential_policy import user_may_receive_credentials

    return user_may_receive_credentials(user, table_id)


def table_load_access_mode(request: Request) -> AccessMode:
    """Credential scope for loadTable / loadCredentials (CAT-287 M4).

    Appenders (pyiceberg, Java) load the table, write data files, then
    commit, so they need write scope BEFORE the commit. Callers holding
    ``catalog:write`` may commit this table anyway (the commit route requires
    exactly that and answers with write scope), so vending write scope on load
    grants nothing new; everyone else stays read-only. The
    X-Iceberg-Access-Delegation header only selects vended-credentials vs
    remote-signing; it carries no read/write intent to honor. With auth
    disabled every caller may commit, so they get write scope too.
    """
    if not is_auth_enabled():
        return AccessMode.WRITE
    user = getattr(request.state, "user", None)
    if user is not None and authorize(user, "catalog:write"):
        return AccessMode.WRITE
    return AccessMode.READ


def _strip_storage_credentials(payload: dict) -> dict:
    """``payload`` without any credential material (new dict)."""
    scrubbed = {k: v for k, v in payload.items() if k != "storage-credentials"}
    if isinstance(payload.get("config"), dict):
        scrubbed["config"] = strip_credential_keys(payload["config"])
    return scrubbed


def scrub_storage_credentials(
    request: Request, payload: dict, table_id: Optional[str] = None,
) -> dict:
    """``payload`` without storage credentials unless the caller may have them.

    Every route that answers with table data goes through this decision
    (loadTable, create, register, commit, scan planning), so no path vends
    what loadTable would withhold (CAT-217). Returns a new dict; the input is
    not modified.
    """
    if may_receive_storage_credentials(request, table_id):
        return payload
    return _strip_storage_credentials(payload)


def _sts_unavailable(detail: str) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail=_error_response(503, "ServiceUnavailableException", detail),
    )


def vend_storage_credentials(
    request: Request,
    payload: dict,
    table_id: Optional[str],
    mode: AccessMode,
    location_resolver: Optional[LocationResolver] = None,
) -> dict:
    """The credential part of a table response (CAT-217 gate, then CAT-287 STS).

    Callers that may not receive credentials get metadata only. With
    ICEBERG_STS_ENABLED the static bucket keys are replaced by table-scoped
    STS credentials; a mint failure never falls back to static keys: reads
    answer 503, writes (already applied) answer metadata only so the client
    does not retry a successful commit.
    """
    if not may_receive_storage_credentials(request, table_id):
        return _strip_storage_credentials(payload)
    try:
        return apply_scoped_credentials(request, payload, mode, location_resolver)
    except StsUnavailable as exc:
        if mode is AccessMode.WRITE:
            logger.warning("STS credentials unavailable after write on %s; "
                           "answering without credentials: %s", table_id, exc)
            return _strip_storage_credentials(payload)
        raise _sts_unavailable(f"Storage credentials unavailable: {exc}")


def _stored_location(
    adapter: IcebergRestAdapter, namespace_list: list[str], table: str,
) -> LocationResolver:
    """Resolver for the catalog's stored location (STS scope source, CAT-287 H1)."""
    return lambda: adapter.table_location(namespace_list, table)


async def _table_response(
    request: Request,
    payload: dict,
    namespace_list: list[str],
    table: str,
    mode: AccessMode = AccessMode.READ,
    location_resolver: Optional[LocationResolver] = None,
) -> Response:
    """JSON response for a table-returning route, credentials vended per caller.

    The vending decision may consult Shield, the flag store and MinIO STS
    (blocking I/O), so it runs off the event loop.
    """
    table_id = ".".join([*namespace_list, table])
    body = await asyncio.to_thread(
        vend_storage_credentials, request, payload, table_id, mode, location_resolver,
    )
    return Response(content=json.dumps(body, separators=(",", ":")), media_type="application/json")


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

    # Baseline validation always applies; the legacy lowercase-only gate is
    # opt-in strict mode (ICEBERG_STRICT_IDENTIFIERS, default off — the spec
    # allows arbitrary UTF-8 identifiers).
    for part in parts:
        error = identifier_error(part, "Namespace component")
        if error:
            raise HTTPException(
                status_code=400,
                detail=_error_response(400, "BadRequestException", error),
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
    _auth: None = Depends(CATALOG_READ),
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
    _auth: None = Depends(CATALOG_WRITE),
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
        logger.error(f"Iceberg REST internal error: {e}")
        raise HTTPException(
            status_code=500,
            detail=_error_response(500, "InternalServerError", str(e)),
        )


@router.get("/{prefix}/namespaces/{namespace}", response_model=NamespaceResponse)
async def get_namespace(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    _auth: None = Depends(CATALOG_READ),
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
    _auth: None = Depends(CATALOG_READ),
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
    _auth: None = Depends(CATALOG_MANAGE),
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
        logger.error(f"Iceberg REST internal error: {e}")
        raise HTTPException(
            status_code=500,
            detail=_error_response(500, "InternalServerError", str(e)),
        )


@router.post(
    "/{prefix}/namespaces/{namespace}/properties",
    response_model=UpdateNamespacePropertiesResponse,
)
async def update_namespace_properties(
    request: UpdateNamespacePropertiesRequest,
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    _auth: None = Depends(CATALOG_WRITE),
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
    _auth: None = Depends(CATALOG_READ),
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


@router.post(
    "/{prefix}/namespaces/{namespace}/tables",
    status_code=200,
)
async def create_table(
    http_request: Request,
    request: CreateTableRequest,
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    _auth: None = Depends(CATALOG_WRITE),
) -> Response:
    """Create a new table in a namespace.

    Args:
        prefix: Catalog prefix
        namespace: Namespace name
        request: Table creation request with name, schema, partition spec, etc.

    Returns:
        LoadTableResult format (metadata-location, metadata, config)

    Raises:
        404: Namespace not found
        409: Table already exists
        501: Stage-create not supported
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    try:
        response_dict = adapter.create_table(namespace_list, request)
        return await _table_response(
            http_request, response_dict, namespace_list, request.name, AccessMode.WRITE,
            _stored_location(adapter, namespace_list, request.name),
        )
    except ValueError as e:
        msg = str(e)
        if "not found" in msg.lower():
            raise HTTPException(
                status_code=404,
                detail=_error_response(404, "NoSuchNamespaceException", msg),
            )
        if "already exists" in msg.lower():
            raise HTTPException(
                status_code=409,
                detail=_error_response(409, "AlreadyExistsException", msg),
            )
        if "stage-create" in msg.lower():
            raise HTTPException(
                status_code=501,
                detail=_error_response(
                    501,
                    "UnsupportedOperationException",
                    "Stage-create is not yet supported",
                ),
            )
        raise HTTPException(
            status_code=400,
            detail=_error_response(400, "BadRequestException", msg),
        )


@router.post(
    "/{prefix}/namespaces/{namespace}/register",
    status_code=200,
)
async def register_table(
    http_request: Request,
    request: RegisterTableRequest,
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    _auth: None = Depends(CATALOG_WRITE),
) -> Response:
    """Register an existing metadata file as a table (spec registerTable).

    Args:
        prefix: Catalog prefix
        namespace: Namespace name
        request: Table name and metadata-location

    Returns:
        LoadTableResult format (metadata-location, metadata, config)

    Raises:
        404: Namespace not found
        409: Table already exists
        400: Invalid name or metadata location outside the tier bucket
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    try:
        response_dict = adapter.register_table(namespace_list, request)
        return await _table_response(
            http_request, response_dict, namespace_list, request.name, AccessMode.WRITE,
            _stored_location(adapter, namespace_list, request.name),
        )
    except ValueError as e:
        msg = str(e)
        if "not found" in msg.lower():
            raise HTTPException(
                status_code=404,
                detail=_error_response(404, "NoSuchNamespaceException", msg),
            )
        if "already exists" in msg.lower():
            raise HTTPException(
                status_code=409,
                detail=_error_response(409, "AlreadyExistsException", msg),
            )
        raise HTTPException(
            status_code=400,
            detail=_error_response(400, "BadRequestException", msg),
        )


@router.get(
    "/{prefix}/namespaces/{namespace}/tables/{table}",
    response_model=LoadTableResponse,
)
async def load_table(
    request: Request,
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    table: str = Path(..., description="Table name"),
    snapshots: str = Query("all", description="Snapshot mode: 'all' or 'refs'"),
    _auth: None = Depends(CATALOG_READ),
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
        return await _table_response(
            request, cached_dict, namespace_list, table, table_load_access_mode(request),
            _stored_location(adapter, namespace_list, table),
        )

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

    return await _table_response(
        request, response_dict, namespace_list, table, table_load_access_mode(request),
        _stored_location(adapter, namespace_list, table),
    )


@router.head(
    "/{prefix}/namespaces/{namespace}/tables/{table}",
    status_code=204,
)
async def table_exists(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    table: str = Path(..., description="Table name"),
    _auth: None = Depends(CATALOG_READ),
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
    _auth: None = Depends(CATALOG_MANAGE),
) -> None:
    """Drop a table from the catalog.

    Args:
        prefix: Catalog prefix
        namespace: Namespace name
        table: Table name
        purge_requested: If true, also delete data and metadata files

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
    _auth: None = Depends(CATALOG_WRITE),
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
        logger.error(f"Iceberg REST internal error: {e}")
        raise HTTPException(
            status_code=500,
            detail=_error_response(500, "InternalServerError", str(e)),
        )


@router.post("/{prefix}/transactions/commit", status_code=204)
async def commit_transaction(
    request: Request,
    prefix: str = Path(..., description="Catalog prefix"),
    _auth: None = Depends(CATALOG_WRITE),
) -> None:
    """Atomically commit updates across multiple tables (spec commitTransaction).

    All requirements are validated first; metadata pointers flip in a single
    database transaction — any conflict applies nothing.

    Raises:
        404: A referenced table doesn't exist
        409: A requirement failed or a concurrent commit won
        400: Malformed request or cross-catalog transaction
    """
    adapter = get_adapter()
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(
            status_code=400,
            detail=_error_response(
                400, "BadRequestException", "Request body must be valid JSON"
            ),
        )

    try:
        adapter.commit_transaction(body)
        # Invalidate the loadTable cache for every table in the transaction
        for change in body.get("table-changes") or []:
            ident = change.get("identifier") or {}
            ns_parts = ident.get("namespace") or []
            name = ident.get("name")
            if ns_parts and name:
                _invalidate_table_cache(".".join(ns_parts), name)
    except ValueError as e:
        msg = str(e)
        if "not found" in msg.lower():
            raise HTTPException(
                status_code=404,
                detail=_error_response(404, "NoSuchTableException", msg),
            )
        if "commit conflict" in msg.lower():
            raise HTTPException(
                status_code=409,
                detail=_error_response(409, "CommitFailedException", msg),
            )
        raise HTTPException(
            status_code=400,
            detail=_error_response(400, "BadRequestException", msg),
        )


# ============================================================================
# Table Update Endpoint (Commit)
# ============================================================================


@router.post(
    "/{prefix}/namespaces/{namespace}/tables/{table}",
    status_code=200,
)
async def commit_table_update(
    http_request: Request,
    request: UpdateTableRequest,
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    table: str = Path(..., description="Table name"),
    _auth: None = Depends(CATALOG_WRITE),
) -> Response:
    """Commit updates to a table (schema evolution, snapshot commit, etc).

    This endpoint handles:
    - Schema evolution (add-schema, set-current-schema)
    - Partition spec changes (add-partition-spec, set-default-spec)
    - Snapshot commits (add-snapshot, set-snapshot-ref)
    - Property management (set-properties, remove-properties)
    - Sort order changes (add-sort-order, set-default-sort-order)

    Requirements (preconditions) are validated before applying updates.
    Uses optimistic concurrency via PyIceberg's commit_table.

    Args:
        prefix: Catalog prefix
        namespace: Namespace name
        table: Table name
        request: UpdateTableRequest with requirements and updates

    Returns:
        LoadTableResult format (metadata-location, metadata, config)

    Raises:
        400: Invalid request (bad update action, malformed body)
        404: Table not found
        409: Commit conflict (requirement not met)
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    namespace_str = ".".join(namespace_list)
    try:
        response_dict = adapter.commit_table(
            namespace_list, table, request.model_dump(by_alias=True)
        )
        _invalidate_table_cache(namespace_str, table)
        return await _table_response(
            http_request, response_dict, namespace_list, table, AccessMode.WRITE,
            _stored_location(adapter, namespace_list, table),
        )
    except ValueError as e:
        msg = str(e)
        if "not found" in msg.lower():
            raise HTTPException(
                status_code=404,
                detail=_error_response(404, "NoSuchTableException", msg),
            )
        if "conflict" in msg.lower():
            raise HTTPException(
                status_code=409,
                detail=_error_response(409, "CommitFailedException", msg),
            )
        raise HTTPException(
            status_code=400,
            detail=_error_response(400, "BadRequestException", msg),
        )


# ============================================================================
# Table Metrics Endpoint
# ============================================================================


@router.post(
    "/{prefix}/namespaces/{namespace}/tables/{table}/metrics",
    status_code=204,
)
async def report_metrics(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    table: str = Path(..., description="Table name"),
    _auth: None = Depends(CATALOG_READ),
) -> None:
    """Accept a metrics report from a client (no-op).

    Engines like Spark send scan and commit metrics after every operation.
    This endpoint accepts the report and discards it to avoid client-side
    warnings about missing endpoints.
    """


# ============================================================================
# Scan Planning Endpoints
# ============================================================================


@router.post(
    "/{prefix}/namespaces/{namespace}/tables/{table}/plan",
    status_code=200,
)
async def plan_table_scan(
    http_request: Request,
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    table: str = Path(..., description="Table name"),
    body: PlanTableScanRequest = PlanTableScanRequest(),
    _auth: None = Depends(CATALOG_READ),
) -> Response:
    """Plan a table scan and return file scan tasks.

    Returns the list of data files that need to be read for a scan,
    including partition pruning and predicate pushdown information.
    This enables clients to read only the necessary Parquet files.

    Args:
        prefix: Catalog prefix
        namespace: Namespace name
        table: Table name
        body: Scan plan request with optional filters, projections, snapshot

    Returns:
        PlanTableScanResponse with file scan tasks and S3 credentials

    Raises:
        400: Invalid filter or snapshot parameters
        404: Table not found
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)

    try:
        result = adapter.plan_table_scan(namespace_list, table, body)
        return await _table_response(
            http_request, result, namespace_list, table,
            location_resolver=lambda: adapter.table_location(namespace_list, table),
        )
    except ValueError as e:
        msg = str(e)
        if "not found" in msg.lower():
            raise HTTPException(
                status_code=404,
                detail=_error_response(404, "NoSuchTableException", msg),
            )
        raise HTTPException(
            status_code=400,
            detail=_error_response(400, "BadRequestException", msg),
        )


@router.post(
    "/{prefix}/namespaces/{namespace}/tables/{table}/tasks",
    status_code=501,
)
async def fetch_scan_tasks(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    table: str = Path(..., description="Table name"),
    _auth: None = Depends(CATALOG_READ),
) -> Response:
    """Fetch scan tasks for an async plan (not yet supported).

    All scan planning currently returns results inline (synchronous).
    This endpoint is reserved for future async planning support.
    """
    raise HTTPException(
        status_code=501,
        detail=_error_response(
            501,
            "UnsupportedOperationException",
            "Async scan planning is not yet supported. "
            "Use POST .../plan which returns results inline.",
        ),
    )


def _credentials_body(request: Request, namespace_list: list[str], table: str) -> dict:
    """Body of loadCredentials (blocking: catalog, Shield, STS)."""
    table_id = ".".join([*namespace_list, table])
    if not may_receive_storage_credentials(request, table_id):
        return {"storage-credentials": []}
    adapter = get_adapter()
    try:
        location = adapter.table_location(namespace_list, table)
    except ValueError as e:
        raise HTTPException(
            status_code=404, detail=_error_response(404, "NoSuchTableException", str(e)),
        )
    base = adapter.resolve_s3_credentials(".".join(namespace_list), location)
    payload = {"metadata": {"location": location}, "config": base}
    try:
        out = apply_scoped_credentials(request, payload, table_load_access_mode(request))
    except StsUnavailable as exc:
        raise _sts_unavailable(f"Storage credentials unavailable: {exc}")
    if "storage-credentials" in out:
        return {"storage-credentials": out["storage-credentials"]}
    return {"storage-credentials": [{"prefix": location, "config": out["config"]}]}


@router.get("/{prefix}/namespaces/{namespace}/tables/{table}/credentials")
async def load_table_credentials(
    request: Request,
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    table: str = Path(..., description="Table name"),
    _auth: None = Depends(CATALOG_READ),
) -> Response:
    """Refresh vended storage credentials for a table (spec loadCredentials, CAT-287).

    Available only with ICEBERG_STS_ENABLED: without STS there is nothing
    short-lived to refresh, so the endpoint answers 501 and clients keep
    using loadTable. Same caller gate and scope as loadTable: write scope for
    callers holding catalog:write (M4), read scope otherwise.
    """
    if not sts_enabled():
        raise HTTPException(
            status_code=501,
            detail=_error_response(
                501, "UnsupportedOperationException",
                "Credential refresh requires STS credential vending",
            ),
        )
    namespace_list = _parse_namespace(namespace)
    body = await asyncio.to_thread(_credentials_body, request, namespace_list, table)
    return Response(content=json.dumps(body, separators=(",", ":")), media_type="application/json")


# ============================================================================
# View Endpoints (Iceberg REST View Spec)
# ============================================================================

# System UUID for unauthenticated operations
_SYSTEM_UUID = "00000000-0000-0000-0000-000000000000"


def _get_user_id_from_request(request: Request) -> Optional[str]:
    """Extract user ID from the request.

    Returns the JWT 'sub' claim when auth is enabled, or a system UUID when disabled.
    """
    from uuid import UUID as _UUID

    if not is_auth_enabled():
        return _SYSTEM_UUID

    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        return _SYSTEM_UUID

    token = auth_header[7:]
    try:
        import jwt

        from config.settings import get_settings

        settings = get_settings()
        payload = jwt.decode(
            token, settings.supabase_jwt_secret, algorithms=["HS256"],
            options={"verify_aud": False},
        )
        return payload.get("sub", _SYSTEM_UUID)
    except Exception as e:
        logger.warning(f"Failed to extract user ID from JWT: {e}")
        return _SYSTEM_UUID


@router.get("/{prefix}/namespaces/{namespace}/views")
async def list_views(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    page_token: Optional[str] = Query(None, alias="pageToken"),
    page_size: Optional[int] = Query(None, alias="pageSize", ge=1, le=1000),
    _auth: None = Depends(CATALOG_READ),
) -> dict:
    """List views in a namespace.

    Returns view identifiers in the same format as listTables.
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    result = adapter.list_views(
        namespace_list, page_token=page_token, page_size=page_size
    )
    response: dict[str, Any] = {"identifiers": result.identifiers}
    if result.next_page_token:
        response["next-page-token"] = result.next_page_token
    return response


@router.post("/{prefix}/namespaces/{namespace}/views", status_code=200)
async def create_view(
    body: CreateViewRequest,
    request: Request,
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    _auth: None = Depends(CATALOG_WRITE),
) -> Response:
    """Create a new view in a namespace.

    Raises:
        404: Namespace not found
        409: View already exists
    """
    from uuid import UUID as _UUID

    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    user_id = _get_user_id_from_request(request)

    try:
        response_dict = adapter.create_view(
            namespace_list, body, _UUID(user_id)
        )
        json_str = json.dumps(response_dict, separators=(",", ":"))
        return Response(content=json_str, media_type="application/json")
    except ValueError as e:
        msg = str(e)
        if "not found" in msg.lower():
            raise HTTPException(
                status_code=404,
                detail=_error_response(404, "NoSuchNamespaceException", msg),
            )
        if "already exists" in msg.lower():
            raise HTTPException(
                status_code=409,
                detail=_error_response(409, "AlreadyExistsException", msg),
            )
        raise HTTPException(
            status_code=400,
            detail=_error_response(400, "BadRequestException", msg),
        )


@router.get("/{prefix}/namespaces/{namespace}/views/{view}")
async def load_view(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    view: str = Path(..., description="View name"),
    _auth: None = Depends(CATALOG_READ),
) -> Response:
    """Load view metadata in Iceberg format.

    Raises:
        404: View not found
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    try:
        response_dict = adapter.load_view(namespace_list, view)
        json_str = json.dumps(response_dict, separators=(",", ":"))
        return Response(content=json_str, media_type="application/json")
    except ValueError as e:
        raise HTTPException(
            status_code=404,
            detail=_error_response(404, "NoSuchViewException", str(e)),
        )


@router.post("/{prefix}/namespaces/{namespace}/views/{view}", status_code=200)
async def replace_view(
    body: dict,
    request: Request,
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    view: str = Path(..., description="View name"),
    _auth: None = Depends(CATALOG_WRITE),
) -> Response:
    """Replace a view (commit a new version).

    Raises:
        404: View not found
    """
    from uuid import UUID as _UUID

    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    user_id = _get_user_id_from_request(request)

    try:
        response_dict = adapter.replace_view(
            namespace_list, view, body, _UUID(user_id)
        )
        json_str = json.dumps(response_dict, separators=(",", ":"))
        return Response(content=json_str, media_type="application/json")
    except ValueError as e:
        raise HTTPException(
            status_code=404,
            detail=_error_response(404, "NoSuchViewException", str(e)),
        )


@router.delete("/{prefix}/namespaces/{namespace}/views/{view}", status_code=204)
async def drop_view(
    request: Request,
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    view: str = Path(..., description="View name"),
    _auth: None = Depends(CATALOG_MANAGE),
) -> None:
    """Drop a view.

    Raises:
        404: View not found
    """
    from uuid import UUID as _UUID

    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    user_id = _get_user_id_from_request(request)

    try:
        adapter.drop_view(namespace_list, view, _UUID(user_id))
    except ValueError as e:
        raise HTTPException(
            status_code=404,
            detail=_error_response(404, "NoSuchViewException", str(e)),
        )


@router.head("/{prefix}/namespaces/{namespace}/views/{view}", status_code=204)
async def view_exists(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    view: str = Path(..., description="View name"),
    _auth: None = Depends(CATALOG_READ),
) -> None:
    """Check if a view exists.

    Returns 204 if exists, 404 if not.
    """
    adapter = get_adapter()
    namespace_list = _parse_namespace(namespace)
    if not adapter.view_exists(namespace_list, view):
        raise HTTPException(
            status_code=404,
            detail=_error_response(
                404,
                "NoSuchViewException",
                f"View not found: {'.'.join(namespace_list)}.{view}",
            ),
        )


@router.post("/{prefix}/views/rename", status_code=204)
async def rename_view(
    request: RenameTableRequest,
    prefix: str = Path(..., description="Catalog prefix"),
    _auth: None = Depends(CATALOG_WRITE),
) -> None:
    """Rename a view.

    Uses the same request format as renameTable.

    Raises:
        404: Source view not found
        409: Destination view already exists
    """
    adapter = get_adapter()
    try:
        adapter.rename_view(request)
    except ValueError as e:
        msg = str(e)
        if "not found" in msg.lower():
            raise HTTPException(
                status_code=404,
                detail=_error_response(404, "NoSuchViewException", msg),
            )
        if "already exists" in msg.lower():
            raise HTTPException(
                status_code=409,
                detail=_error_response(409, "AlreadyExistsException", msg),
            )
        logger.error(f"Iceberg REST internal error: {e}")
        raise HTTPException(
            status_code=500,
            detail=_error_response(500, "InternalServerError", str(e)),
        )


@router.post(
    "/{prefix}/namespaces/{namespace}/register-view",
    status_code=501,
)
async def register_view(
    prefix: str = Path(..., description="Catalog prefix"),
    namespace: str = Path(..., description="Namespace name"),
    _auth: None = Depends(CATALOG_WRITE),
) -> dict:
    """Register a view (not supported).

    Catalyst views are DB-backed, not file-backed. Registration is not applicable.
    """
    raise HTTPException(
        status_code=501,
        detail=_error_response(
            501,
            "UnsupportedOperationException",
            "View registration is not supported. Catalyst views are database-backed.",
        ),
    )
