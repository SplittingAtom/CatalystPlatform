"""Storage bucket configuration API routes."""

import json
import logging
from datetime import datetime
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from api.middleware.permissions import require_access
from models.auth import AccessLevel

from config.settings import get_app_db_uri
from core.storage_repository import StorageRepository
from core.client_ip import get_client_ip as resolve_request_ip
from models.storage import (
    AdoptIcebergTableResult,
    AdoptIcebergTablesRequest,
    AdoptIcebergTablesResponse,
    BrowseBucketResponse,
    BucketConnectivityTestResult,
    BucketResolution,
    ConnectionTestRequest,
    DiscoveredIcebergTable,
    LogsStorageConfig,
    LogsStorageConfigUpdate,
    NamespaceBucketOverride,
    NamespaceBucketOverrideCreate,
    NamespaceOverrideListResponse,
    ScanIcebergTablesResponse,
    StorageBucket,
    StorageBucketCreate,
    StorageBucketHistoryItem,
    StorageBucketListResponse,
    StorageBucketUpdate,
    StorageCategory,
    StorageStatusResponse,
    StorageTier,
    UnstructuredStorageConfig,
    UnstructuredStorageConfigUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/storage", tags=["Storage"])

# The auth middleware only establishes who is calling: every route names its guard.
# Where tables live is catalog information; the settings of a bucket and the raw
# objects in it are the platform's configuration.
CATALOG_READ = [Depends(require_access("catalog", AccessLevel.READER, log_first=True))]
READ = [Depends(require_access("configurations", AccessLevel.READER, log_first=True))]
WRITE = [Depends(require_access("configurations", AccessLevel.CONTRIBUTOR, log_first=True))]

# Global repository instance
_repository: Optional[StorageRepository] = None


def _get_db_connection_string() -> str:
    """Build PostgreSQL connection string for application database."""
    connection_string = get_app_db_uri()
    if not connection_string:
        raise HTTPException(
            status_code=500,
            detail="Application database not configured",
        )
    return connection_string


def get_repository() -> StorageRepository:
    """Get or create the storage repository instance."""
    global _repository
    if _repository is None:
        connection_string = _get_db_connection_string()
        _repository = StorageRepository(connection_string)
    return _repository


def _get_client_ip(request: Request) -> Optional[str]:
    """Extract client IP from request."""
    resolved = resolve_request_ip(request)
    return None if resolved == "unknown" else resolved


# ============================================================================
# Status Endpoint
# ============================================================================


@router.get("/status", response_model=StorageStatusResponse, dependencies=CATALOG_READ)
def get_storage_status():
    """Get storage system status."""
    try:
        repo = get_repository()
        buckets = repo.list_buckets()
        default_bucket = repo.get_default_bucket()
        tier_coverage = repo.get_tier_coverage()

        return StorageStatusResponse(
            multi_bucket_enabled=True,  # Always enabled (kept for backward compatibility)
            bucket_count=len(buckets),
            default_bucket=default_bucket.bucket_name if default_bucket else None,
            tier_coverage=tier_coverage,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting storage status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Bucket CRUD Endpoints
# ============================================================================


@router.get("/buckets", response_model=StorageBucketListResponse, dependencies=CATALOG_READ)
def list_buckets(
    include_disabled: bool = Query(False, description="Include disabled buckets"),
    category: Optional[StorageCategory] = Query(
        None, description="Filter by storage category (iceberg, logs, unstructured)"
    ),
):
    """List storage buckets, optionally filtered by category."""
    try:
        repo = get_repository()
        buckets = repo.list_buckets(include_disabled, category=category)
        return StorageBucketListResponse(buckets=buckets, total=len(buckets))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing buckets: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/buckets", response_model=StorageBucket, status_code=201, dependencies=WRITE)
def create_bucket(bucket: StorageBucketCreate, request: Request):
    """Create a new storage bucket."""
    try:
        repo = get_repository()
        result = repo.create_bucket(bucket, actor="api", actor_ip=_get_client_ip(request))
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating bucket: {e}")
        if "unique_bucket_endpoint" in str(e):
            raise HTTPException(
                status_code=409,
                detail=f"Bucket already exists: {bucket.bucket_name} at {bucket.endpoint}",
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/buckets/{bucket_id}", response_model=StorageBucket, dependencies=CATALOG_READ)
def get_bucket(bucket_id: UUID):
    """Get a storage bucket by ID."""
    try:
        repo = get_repository()
        bucket = repo.get_bucket(bucket_id)
        if not bucket:
            raise HTTPException(status_code=404, detail=f"Bucket not found: {bucket_id}")
        return bucket
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting bucket {bucket_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/buckets/{bucket_id}", response_model=StorageBucket, dependencies=WRITE)
def update_bucket(bucket_id: UUID, update: StorageBucketUpdate, request: Request):
    """Update a storage bucket."""
    try:
        repo = get_repository()
        result = repo.update_bucket(
            bucket_id, update, actor="api", actor_ip=_get_client_ip(request)
        )
        if not result:
            raise HTTPException(status_code=404, detail=f"Bucket not found: {bucket_id}")
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating bucket {bucket_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/buckets/{bucket_id}", status_code=204, dependencies=WRITE)
def delete_bucket(bucket_id: UUID, request: Request):
    """Delete (disable) a storage bucket."""
    try:
        repo = get_repository()
        success = repo.delete_bucket(
            bucket_id, actor="api", actor_ip=_get_client_ip(request)
        )
        if not success:
            raise HTTPException(status_code=404, detail=f"Bucket not found: {bucket_id}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting bucket {bucket_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# S3 File Browser
# ============================================================================


@router.get("/buckets/{bucket_id}/browse", response_model=BrowseBucketResponse, dependencies=READ)
def browse_bucket(
    bucket_id: UUID,
    prefix: str = Query(default="", description="S3 prefix (folder path) to list"),
    delimiter: str = Query(default="/", description="Hierarchy delimiter"),
    max_keys: int = Query(default=100, ge=1, le=1000, description="Items per page"),
    continuation_token: Optional[str] = Query(
        default=None, description="Pagination token from previous response"
    ),
):
    """Browse contents of an S3 bucket.

    Navigate the folder hierarchy within a bucket's warehouse prefix.
    Returns folders (common prefixes) and objects with metadata.

    **Path Handling:**
    - Paths are relative to the bucket's `warehouse_prefix`
    - Use empty prefix ("") to list the root
    - Use folder prefix from response to navigate into folders

    **Pagination:**
    - Default page size is 100 items (max 1000)
    - If `is_truncated` is true, use `next_continuation_token` for next page

    **Example:**
    ```
    GET /storage/buckets/{id}/browse                    # List root
    GET /storage/buckets/{id}/browse?prefix=bronze/     # List bronze folder
    GET /storage/buckets/{id}/browse?prefix=bronze/customers/2024/
    ```
    """
    try:
        repo = get_repository()
        result = repo.browse_bucket(
            bucket_id=bucket_id,
            prefix=prefix,
            delimiter=delimiter,
            max_keys=max_keys,
            continuation_token=continuation_token,
        )
        if not result:
            raise HTTPException(status_code=404, detail=f"Bucket not found: {bucket_id}")
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error browsing bucket {bucket_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Bucket Testing
# ============================================================================


@router.post("/buckets/{bucket_id}/test", response_model=BucketConnectivityTestResult, dependencies=WRITE)
def test_bucket_connectivity(bucket_id: UUID):
    """Test S3 connectivity for a bucket."""
    try:
        repo = get_repository()
        result = repo.test_bucket_connectivity(bucket_id)
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error testing bucket {bucket_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/test-connection", response_model=BucketConnectivityTestResult, dependencies=WRITE)
def test_connection(request: ConnectionTestRequest):
    """Test S3 connectivity without creating a bucket.

    This endpoint allows testing connection settings before adding a bucket.
    Useful for validating endpoint, credentials, and bucket existence.
    """
    import os
    import time

    try:
        import boto3
        from botocore.config import Config as BotoConfig
        from botocore.exceptions import ClientError, EndpointConnectionError, NoCredentialsError

        # Use provided credentials or fall back to environment
        access_key = request.access_key_id or os.getenv("S3_ACCESS_KEY", "")
        secret_key = request.secret_access_key or os.getenv("S3_SECRET_KEY", "")

        if not access_key or not secret_key:
            return BucketConnectivityTestResult(
                success=False,
                message="No credentials provided and no default credentials configured in environment",
            )

        start_time = time.time()

        try:
            s3_client = boto3.client(
                "s3",
                endpoint_url=request.endpoint,
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
                region_name=request.region,
                config=BotoConfig(
                    connect_timeout=5,
                    read_timeout=10,
                    retries={"max_attempts": 1},
                ),
            )
        except Exception as e:
            return BucketConnectivityTestResult(
                success=False,
                message=f"Failed to create S3 client: {str(e)}",
            )

        # Test if bucket exists
        bucket_exists = False
        try:
            s3_client.head_bucket(Bucket=request.bucket_name)
            bucket_exists = True
        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "")
            error_message = e.response.get("Error", {}).get("Message", "")
            http_status = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)

            # Check for 404 / bucket not found
            if error_code in ("404", "NoSuchBucket") or http_status == 404:
                return BucketConnectivityTestResult(
                    success=False,
                    message=f"Bucket '{request.bucket_name}' does not exist. Create the bucket first or check the bucket name.",
                    latency_ms=round((time.time() - start_time) * 1000, 2),
                    bucket_exists=False,
                    can_read=False,
                    can_write=False,
                )
            # Check for 403 / access denied
            elif error_code in ("403", "AccessDenied", "Forbidden") or http_status == 403:
                return BucketConnectivityTestResult(
                    success=False,
                    message=(
                        f"Access denied to bucket '{request.bucket_name}'. "
                        "Possible causes:\n"
                        "• The bucket exists but your credentials don't have access\n"
                        "• The bucket policy blocks access from this location\n"
                        "• Check that the Access Key has s3:GetBucketLocation and s3:ListBucket permissions"
                    ),
                    latency_ms=round((time.time() - start_time) * 1000, 2),
                    bucket_exists=None,  # Can't determine - bucket may exist but no access
                    can_read=False,
                    can_write=False,
                )
            elif error_code == "InvalidAccessKeyId":
                return BucketConnectivityTestResult(
                    success=False,
                    message="Invalid access key ID. The Access Key ID does not exist. Check your credentials.",
                    latency_ms=round((time.time() - start_time) * 1000, 2),
                    bucket_exists=None,
                    can_read=False,
                    can_write=False,
                )
            elif error_code == "SignatureDoesNotMatch":
                return BucketConnectivityTestResult(
                    success=False,
                    message="Invalid secret access key. The signature does not match - check your Secret Access Key.",
                    latency_ms=round((time.time() - start_time) * 1000, 2),
                    bucket_exists=None,
                    can_read=False,
                    can_write=False,
                )
            else:
                return BucketConnectivityTestResult(
                    success=False,
                    message=f"S3 error: {error_code} - {error_message}",
                    latency_ms=round((time.time() - start_time) * 1000, 2),
                    bucket_exists=None,
                    can_read=False,
                    can_write=False,
                )
        except EndpointConnectionError:
            return BucketConnectivityTestResult(
                success=False,
                message=f"Cannot connect to endpoint '{request.endpoint}'. Check the URL and network connectivity.",
                bucket_exists=None,
                can_read=False,
                can_write=False,
            )
        except NoCredentialsError:
            return BucketConnectivityTestResult(
                success=False,
                message="No credentials provided. Provide access key and secret key.",
                bucket_exists=None,
                can_read=False,
                can_write=False,
            )

        latency_ms = round((time.time() - start_time) * 1000, 2)

        # Test read access (list objects)
        can_read = False
        if bucket_exists:
            try:
                s3_client.list_objects_v2(Bucket=request.bucket_name, MaxKeys=1)
                can_read = True
            except ClientError as e:
                error_code = e.response.get("Error", {}).get("Code", "")
                if error_code == "AccessDenied":
                    pass  # No read permission, but bucket exists
                else:
                    logger.warning(f"Read test error: {e}")

        # Test write access (only if bucket exists)
        can_write = False
        if bucket_exists:
            try:
                test_key = f"{request.warehouse_prefix}/.catalyst-connection-test"
                s3_client.put_object(
                    Bucket=request.bucket_name,
                    Key=test_key,
                    Body=b"connection-test",
                )
                s3_client.delete_object(Bucket=request.bucket_name, Key=test_key)
                can_write = True
            except ClientError as e:
                error_code = e.response.get("Error", {}).get("Code", "")
                if error_code == "AccessDenied":
                    pass  # No write permission
                else:
                    logger.warning(f"Write test error: {e}")

        # Build result message
        if bucket_exists and can_read and can_write:
            message = "Connection successful! Bucket exists with full read/write access."
        elif bucket_exists and can_read:
            message = "Connection successful! Bucket exists with read access (no write permission)."
        elif bucket_exists:
            message = "Connection successful! Bucket exists but no read/write permissions."
        else:
            message = "Bucket does not exist."

        return BucketConnectivityTestResult(
            success=bucket_exists and can_read,
            message=message,
            latency_ms=latency_ms,
            bucket_exists=bucket_exists,
            can_read=can_read,
            can_write=can_write,
        )

    except Exception as e:
        # Sanitize error message to prevent credential leaks
        error_msg = str(e)
        if request.access_key_id and request.access_key_id in error_msg:
            error_msg = error_msg.replace(request.access_key_id, "[REDACTED]")
        if request.secret_access_key and request.secret_access_key in error_msg:
            error_msg = error_msg.replace(request.secret_access_key, "[REDACTED]")

        logger.error(f"Error testing connection: {error_msg}")
        return BucketConnectivityTestResult(
            success=False,
            message=f"Connection test failed: {error_msg}",
        )


# ============================================================================
# Bucket History
# ============================================================================


@router.get("/buckets/{bucket_id}/history", response_model=list[StorageBucketHistoryItem], dependencies=READ)
def get_bucket_history(
    bucket_id: UUID,
    limit: int = Query(50, ge=1, le=200, description="Maximum entries to return"),
):
    """Get change history for a bucket."""
    try:
        repo = get_repository()

        # Verify bucket exists
        bucket = repo.get_bucket(bucket_id)
        if not bucket:
            raise HTTPException(status_code=404, detail=f"Bucket not found: {bucket_id}")

        history = repo.get_bucket_history(bucket_id, limit)
        return history
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting history for bucket {bucket_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Bucket Resolution
# ============================================================================


@router.get("/resolve", response_model=BucketResolution, dependencies=CATALOG_READ)
def resolve_bucket(
    namespace: str = Query(..., description="Namespace (e.g., 'baseball.bronze')"),
    tier: StorageTier = Query(..., description="Quality tier (sandbox, bronze, silver, gold)"),
):
    """Resolve the appropriate bucket for a namespace and tier.

    This endpoint returns the bucket that would be used for storing data
    in the specified namespace with the given quality tier.
    """
    try:
        repo = get_repository()
        resolution = repo.resolve_bucket(namespace, tier)
        if not resolution:
            raise HTTPException(
                status_code=404,
                detail=f"No bucket configured for tier '{tier.value}'. Configure a bucket or set a default.",
            )
        # Don't expose credentials in API response
        return BucketResolution(
            bucket_id=resolution.bucket_id,
            bucket_name=resolution.bucket_name,
            endpoint=resolution.endpoint,
            warehouse_prefix=resolution.warehouse_prefix,
            warehouse_path=resolution.warehouse_path,
            region=resolution.region,
            resolution_method=resolution.resolution_method,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error resolving bucket for {namespace}/{tier}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/tier/{tier}", response_model=BucketResolution, dependencies=CATALOG_READ)
def get_bucket_for_tier(tier: StorageTier):
    """Get the primary bucket configured for a specific tier."""
    try:
        repo = get_repository()
        resolution = repo.get_bucket_for_tier(tier)
        if not resolution:
            raise HTTPException(
                status_code=404,
                detail=f"No bucket configured for tier '{tier.value}'",
            )
        # Don't expose credentials
        return BucketResolution(
            bucket_id=resolution.bucket_id,
            bucket_name=resolution.bucket_name,
            endpoint=resolution.endpoint,
            warehouse_prefix=resolution.warehouse_prefix,
            warehouse_path=resolution.warehouse_path,
            region=resolution.region,
            resolution_method=resolution.resolution_method,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting bucket for tier {tier}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Category-Specific Config Endpoints
# ============================================================================


@router.get("/logs/config", response_model=LogsStorageConfig, dependencies=READ)
def get_logs_config():
    """Get workload logs storage configuration."""
    try:
        repo = get_repository()
        return repo.get_logs_config()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting logs config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/logs/config", response_model=LogsStorageConfig, dependencies=WRITE)
def update_logs_config(update: LogsStorageConfigUpdate, request: Request):
    """Update workload logs storage configuration (metadata settings only)."""
    try:
        repo = get_repository()
        config = repo.get_logs_config()
        if not config.configured or not config.bucket_id:
            raise HTTPException(
                status_code=404,
                detail="No logs storage bucket configured. Create a bucket with category='logs' first.",
            )

        metadata_updates = {}
        if update.retention_days is not None:
            metadata_updates["retention_days"] = update.retention_days
        if update.log_format is not None:
            metadata_updates["log_format"] = update.log_format
        if update.compression is not None:
            metadata_updates["compression"] = update.compression
        if update.partition_by is not None:
            metadata_updates["partition_by"] = update.partition_by
        if update.sources is not None:
            metadata_updates["sources"] = update.sources

        if metadata_updates:
            repo.update_category_config(
                config.bucket_id,
                metadata_updates,
                actor="api",
                actor_ip=_get_client_ip(request),
            )

        return repo.get_logs_config()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating logs config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/unstructured/config", response_model=UnstructuredStorageConfig, dependencies=READ)
def get_unstructured_config():
    """Get unstructured data storage configuration."""
    try:
        repo = get_repository()
        return repo.get_unstructured_config()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting unstructured config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/unstructured/config", response_model=UnstructuredStorageConfig, dependencies=WRITE)
def update_unstructured_config(update: UnstructuredStorageConfigUpdate, request: Request):
    """Update unstructured data storage configuration (metadata settings only)."""
    try:
        repo = get_repository()
        config = repo.get_unstructured_config()
        if not config.configured or not config.bucket_id:
            raise HTTPException(
                status_code=404,
                detail="No unstructured storage bucket configured. Create a bucket with category='unstructured' first.",
            )

        metadata_updates = {}
        if update.max_file_size_mb is not None:
            metadata_updates["max_file_size_mb"] = update.max_file_size_mb
        if update.allowed_extensions is not None:
            metadata_updates["allowed_extensions"] = update.allowed_extensions
        if update.public_read is not None:
            metadata_updates["public_read"] = update.public_read

        if metadata_updates:
            repo.update_category_config(
                config.bucket_id,
                metadata_updates,
                actor="api",
                actor_ip=_get_client_ip(request),
            )

        return repo.get_unstructured_config()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating unstructured config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Namespace Overrides
# ============================================================================


@router.get("/overrides", response_model=NamespaceOverrideListResponse, dependencies=READ)
def list_overrides():
    """List all namespace bucket overrides."""
    try:
        repo = get_repository()
        overrides = repo.list_overrides()
        return NamespaceOverrideListResponse(overrides=overrides, total=len(overrides))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing overrides: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/overrides", response_model=NamespaceBucketOverride, status_code=201, dependencies=WRITE)
def create_override(override: NamespaceBucketOverrideCreate, request: Request):
    """Create a namespace bucket override.

    Overrides allow routing specific namespaces to a particular bucket,
    regardless of the tier-based routing. Useful for special cases like
    keeping all data for a specific domain in one bucket.

    Pattern examples:
    - "sales.*" - matches all namespaces starting with "sales."
    - "analytics.gold.*" - matches analytics.gold and sub-namespaces
    """
    try:
        repo = get_repository()

        # Verify bucket exists
        bucket = repo.get_bucket(override.bucket_id)
        if not bucket:
            raise HTTPException(
                status_code=404, detail=f"Bucket not found: {override.bucket_id}"
            )

        result = repo.create_override(
            override, actor="api", actor_ip=_get_client_ip(request)
        )
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating override: {e}")
        if "unique_namespace_pattern" in str(e):
            raise HTTPException(
                status_code=409,
                detail=f"Override already exists for pattern: {override.namespace_pattern}",
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/overrides/{override_id}", status_code=204, dependencies=WRITE)
def delete_override(override_id: int, request: Request):
    """Delete a namespace bucket override."""
    try:
        repo = get_repository()
        success = repo.delete_override(
            override_id, actor="api", actor_ip=_get_client_ip(request)
        )
        if not success:
            raise HTTPException(status_code=404, detail=f"Override not found: {override_id}")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting override {override_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Iceberg Table Discovery (Scan & Adopt)
# ============================================================================


@router.post(
    "/buckets/{bucket_id}/scan-iceberg",
    response_model=ScanIcebergTablesResponse,
    dependencies=WRITE,
)
def scan_bucket_for_iceberg_tables(bucket_id: UUID):
    """Scan a bucket for existing Iceberg tables.

    Walks the bucket's warehouse prefix looking for `.../metadata/*.metadata.json`
    files. For each table directory found, selects the most recently modified
    metadata file and cross-references the identifier against the current catalog.
    Tables already registered are flagged via `already_registered=true`; unregistered
    tables are candidates for adoption via `/adopt-iceberg`.
    """
    from api.main import get_catalog

    try:
        repo = get_repository()
        bucket = repo.get_bucket(bucket_id)
        if not bucket:
            raise HTTPException(status_code=404, detail=f"Bucket not found: {bucket_id}")

        discovered = repo.scan_for_iceberg_tables(bucket_id)
        catalog = get_catalog()
        registered = set(catalog.list_all_tables())

        tables = []
        already = 0
        for item in discovered:
            identifier = f"{item['namespace']}.{item['table_name']}"
            is_registered = identifier in registered
            if is_registered:
                already += 1
            tables.append(
                DiscoveredIcebergTable(
                    namespace=item["namespace"],
                    table_name=item["table_name"],
                    metadata_location=item["metadata_location"],
                    size_bytes=item.get("size_bytes", 0),
                    last_modified=item.get("last_modified"),
                    already_registered=is_registered,
                )
            )

        return ScanIcebergTablesResponse(
            bucket_id=bucket_id,
            bucket_name=bucket.bucket_name,
            warehouse_prefix=bucket.warehouse_prefix,
            total_discovered=len(tables),
            already_registered_count=already,
            new_count=len(tables) - already,
            tables=tables,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error scanning bucket {bucket_id} for iceberg tables: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/buckets/{bucket_id}/scan-iceberg/stream", dependencies=WRITE)
def scan_bucket_for_iceberg_tables_stream(bucket_id: UUID):
    """Stream bucket scan results as newline-delimited JSON.

    Each line is one event:

    - ``{"type": "start", "bucket_id": ..., "bucket_name": ..., "warehouse_prefix": ...}``
    - ``{"type": "progress", "scanned": <int>, "tables_found": <int>}``
    - ``{"type": "table", "data": {...DiscoveredIcebergTable...}}``
    - ``{"type": "done", "total_discovered": ..., "already_registered_count": ..., "new_count": ...}``
    - ``{"type": "error", "message": "..."}`` (terminal)

    Long scans can take tens of minutes on large buckets; this variant exists
    so the UI can render tables as they are found instead of waiting for the
    entire walk to complete.
    """
    from api.main import get_catalog

    def _default(o):
        if isinstance(o, datetime):
            return o.isoformat()
        if isinstance(o, UUID):
            return str(o)
        raise TypeError(f"Not JSON serializable: {type(o)}")

    def line(event: dict) -> bytes:
        return (json.dumps(event, default=_default) + "\n").encode("utf-8")

    def events():
        try:
            repo = get_repository()
            bucket = repo.get_bucket(bucket_id)
            if not bucket:
                yield line({"type": "error", "message": f"Bucket not found: {bucket_id}"})
                return

            yield line(
                {
                    "type": "start",
                    "bucket_id": str(bucket_id),
                    "bucket_name": bucket.bucket_name,
                    "warehouse_prefix": bucket.warehouse_prefix,
                }
            )

            catalog = get_catalog()
            registered = set(catalog.list_all_tables())

            total = 0
            already = 0
            new = 0
            for event in repo.iter_iceberg_tables(bucket_id):
                if event["type"] == "table":
                    data = event["data"]
                    identifier = f"{data['namespace']}.{data['table_name']}"
                    is_registered = identifier in registered
                    data["already_registered"] = is_registered
                    total += 1
                    if is_registered:
                        already += 1
                    else:
                        new += 1
                    yield line({"type": "table", "data": data})
                elif event["type"] == "done":
                    yield line(
                        {
                            "type": "done",
                            "total_discovered": total,
                            "already_registered_count": already,
                            "new_count": new,
                            "scanned": event.get("scanned", 0),
                        }
                    )
                else:
                    yield line(event)
        except ValueError as e:
            yield line({"type": "error", "message": str(e), "status": 400})
        except PermissionError as e:
            yield line({"type": "error", "message": str(e), "status": 403})
        except RuntimeError as e:
            yield line({"type": "error", "message": str(e), "status": 502})
        except Exception as e:
            logger.error(f"Error streaming iceberg scan for {bucket_id}: {e}")
            yield line({"type": "error", "message": str(e), "status": 500})

    return StreamingResponse(
        events(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/buckets/{bucket_id}/adopt-iceberg",
    response_model=AdoptIcebergTablesResponse,
    dependencies=WRITE,
)
def adopt_iceberg_tables(bucket_id: UUID, payload: AdoptIcebergTablesRequest):
    """Register discovered Iceberg tables into the catalog.

    Each entry in `tables` is registered via PyIceberg's `register_table`, which
    points the catalog at an existing metadata.json on S3 without rewriting any
    data. Namespaces are created on-demand. Per-table errors are collected and
    returned; the endpoint does not fail the whole request if one table fails.
    """
    from api.main import get_catalog

    # Verify bucket exists (sanity check; bucket_id in URL lets us scope future
    # permission checks to the owning bucket)
    repo = get_repository()
    bucket = repo.get_bucket(bucket_id)
    if not bucket:
        raise HTTPException(status_code=404, detail=f"Bucket not found: {bucket_id}")

    catalog = get_catalog()
    results: list[AdoptIcebergTableResult] = []
    adopted = 0
    failed = 0

    for item in payload.tables:
        identifier = f"{item.namespace}.{item.table_name}"
        try:
            catalog.register_table(
                namespace=item.namespace,
                table_name=item.table_name,
                metadata_location=item.metadata_location,
                namespace_properties={"source": "adopted"},
                bucket_id=bucket_id,
            )
            adopted += 1
            results.append(AdoptIcebergTableResult(identifier=identifier, success=True))
        except Exception as e:
            failed += 1
            logger.warning(f"Failed to adopt {identifier}: {e}")
            results.append(
                AdoptIcebergTableResult(identifier=identifier, success=False, error=str(e))
            )

    return AdoptIcebergTablesResponse(
        adopted_count=adopted,
        failed_count=failed,
        results=results,
    )
