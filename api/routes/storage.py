"""Storage bucket configuration API routes."""

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request

from config.settings import get_app_db_uri, is_feature_enabled
from core.storage_repository import StorageRepository
from models.storage import (
    BucketConnectivityTestResult,
    BucketResolution,
    NamespaceBucketOverride,
    NamespaceBucketOverrideCreate,
    NamespaceOverrideListResponse,
    StorageBucket,
    StorageBucketCreate,
    StorageBucketHistoryItem,
    StorageBucketListResponse,
    StorageBucketUpdate,
    StorageStatusResponse,
    StorageTier,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/storage", tags=["Storage"])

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
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def _check_feature_enabled() -> None:
    """Check if multi-bucket storage feature is enabled."""
    if not is_feature_enabled("multi_bucket_storage"):
        raise HTTPException(
            status_code=403,
            detail="Multi-bucket storage feature is not enabled. Enable the 'multi_bucket_storage' feature flag.",
        )


# ============================================================================
# Status Endpoint
# ============================================================================


@router.get("/status", response_model=StorageStatusResponse)
def get_storage_status():
    """Get storage system status including feature flag state."""
    try:
        multi_bucket_enabled = is_feature_enabled("multi_bucket_storage")

        if multi_bucket_enabled:
            repo = get_repository()
            buckets = repo.list_buckets()
            default_bucket = repo.get_default_bucket()
            tier_coverage = repo.get_tier_coverage()

            return StorageStatusResponse(
                multi_bucket_enabled=True,
                bucket_count=len(buckets),
                default_bucket=default_bucket.bucket_name if default_bucket else None,
                tier_coverage=tier_coverage,
            )
        else:
            # Return status indicating single-bucket mode (env-based)
            from config.settings import get_settings

            settings = get_settings()
            return StorageStatusResponse(
                multi_bucket_enabled=False,
                bucket_count=1,
                default_bucket=settings.s3.bucket,
                tier_coverage={"sandbox": True, "bronze": True, "silver": True, "gold": True},
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting storage status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Bucket CRUD Endpoints
# ============================================================================


@router.get("/buckets", response_model=StorageBucketListResponse)
def list_buckets(
    include_disabled: bool = Query(False, description="Include disabled buckets"),
):
    """List all storage buckets."""
    _check_feature_enabled()
    try:
        repo = get_repository()
        buckets = repo.list_buckets(include_disabled)
        return StorageBucketListResponse(buckets=buckets, total=len(buckets))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing buckets: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/buckets", response_model=StorageBucket, status_code=201)
def create_bucket(bucket: StorageBucketCreate, request: Request):
    """Create a new storage bucket."""
    _check_feature_enabled()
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


@router.get("/buckets/{bucket_id}", response_model=StorageBucket)
def get_bucket(bucket_id: UUID):
    """Get a storage bucket by ID."""
    _check_feature_enabled()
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


@router.put("/buckets/{bucket_id}", response_model=StorageBucket)
def update_bucket(bucket_id: UUID, update: StorageBucketUpdate, request: Request):
    """Update a storage bucket."""
    _check_feature_enabled()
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


@router.delete("/buckets/{bucket_id}", status_code=204)
def delete_bucket(bucket_id: UUID, request: Request):
    """Delete (disable) a storage bucket."""
    _check_feature_enabled()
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
# Bucket Testing
# ============================================================================


@router.post("/buckets/{bucket_id}/test", response_model=BucketConnectivityTestResult)
def test_bucket_connectivity(bucket_id: UUID):
    """Test S3 connectivity for a bucket."""
    _check_feature_enabled()
    try:
        repo = get_repository()
        result = repo.test_bucket_connectivity(bucket_id)
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error testing bucket {bucket_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Bucket History
# ============================================================================


@router.get("/buckets/{bucket_id}/history", response_model=list[StorageBucketHistoryItem])
def get_bucket_history(
    bucket_id: UUID,
    limit: int = Query(50, ge=1, le=200, description="Maximum entries to return"),
):
    """Get change history for a bucket."""
    _check_feature_enabled()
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


@router.get("/resolve", response_model=BucketResolution)
def resolve_bucket(
    namespace: str = Query(..., description="Namespace (e.g., 'baseball.bronze')"),
    tier: StorageTier = Query(..., description="Quality tier (sandbox, bronze, silver, gold)"),
):
    """Resolve the appropriate bucket for a namespace and tier.

    This endpoint returns the bucket that would be used for storing data
    in the specified namespace with the given quality tier.
    """
    _check_feature_enabled()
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


@router.get("/tier/{tier}", response_model=BucketResolution)
def get_bucket_for_tier(tier: StorageTier):
    """Get the primary bucket configured for a specific tier."""
    _check_feature_enabled()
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
# Namespace Overrides
# ============================================================================


@router.get("/overrides", response_model=NamespaceOverrideListResponse)
def list_overrides():
    """List all namespace bucket overrides."""
    _check_feature_enabled()
    try:
        repo = get_repository()
        overrides = repo.list_overrides()
        return NamespaceOverrideListResponse(overrides=overrides, total=len(overrides))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing overrides: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/overrides", response_model=NamespaceBucketOverride, status_code=201)
def create_override(override: NamespaceBucketOverrideCreate, request: Request):
    """Create a namespace bucket override.

    Overrides allow routing specific namespaces to a particular bucket,
    regardless of the tier-based routing. Useful for special cases like
    keeping all data for a specific domain in one bucket.

    Pattern examples:
    - "sales.*" - matches all namespaces starting with "sales."
    - "analytics.gold.*" - matches analytics.gold and sub-namespaces
    """
    _check_feature_enabled()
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


@router.delete("/overrides/{override_id}", status_code=204)
def delete_override(override_id: int, request: Request):
    """Delete a namespace bucket override."""
    _check_feature_enabled()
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
