"""Configuration V2 API routes with database-backed storage."""

import logging
import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.middleware.permissions import (
    require_auth,
    require_contributor,
    require_reader,
    require_super_admin,
)
from config.settings import (
    get_app_db_uri,
    get_hybrid_loader,
)
from core.config_repository import ConfigRepository
from core import event_types
from core.client_ip import get_client_ip as resolve_request_ip
from models.config import (
    AuditLogListResponse,
    ConfigCreate,
    ConfigHistoryItem,
    ConfigItem,
    ConfigListResponse,
    ConfigRollbackRequest,
    ConfigStatus,
    ConfigUpdate,
    FeatureFlag,
    FeatureFlagCreate,
    FeatureFlagListResponse,
    FeatureFlagUpdate,
    ReloadResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/config/v2", tags=["Configuration V2"])

# The auth middleware caches the auth_enabled flag (fail-safe: only ENABLED is
# cached). When that flag is written here, notify the cache so enabling takes
# effect on the next request; disabling stays TTL-delayed (the safe direction).
AUTH_ENABLED_FLAG_KEY = "auth_enabled"

# Who may do what. The auth middleware only establishes who is calling, so
# every route names its guard; test_config_route_guards.py fails for one that
# does not.
READ = [Depends(require_reader("configurations"))]
WRITE = [Depends(require_contributor("configurations"))]
# Pages read a single flag as an ordinary user to decide what to show.
SIGNED_IN = [Depends(require_auth)]

# Flags that switch a security control. "configurations" is a grant for
# managing settings, not for lifting everybody's access checks.
SECURITY_FLAGS = frozenset({
    AUTH_ENABLED_FLAG_KEY,
    "dev_super_admin_bypass",
    "data_policies",
    "query_engine_gbac_enforced",
    "route_permissions_enforced",
    "mcp_sign_in_enabled",
    "web_sign_in_enabled",
    "mcp_dynamic_registration_enabled",
})

MASK = "********"


def _require_flag_writer(key: str, request: Request) -> None:
    """Take a super admin for a flag that switches a security control."""
    if key in SECURITY_FLAGS:
        require_super_admin(request)


def _invalidate_auth_flag_cache(flag: FeatureFlag) -> None:
    """Notify the auth middleware when the auth_enabled flag is written (CAT-117)."""
    if getattr(flag, "flag_key", None) != AUTH_ENABLED_FLAG_KEY:
        return
    try:
        from api.middleware.auth import note_auth_enabled_changed
        note_auth_enabled_changed(bool(flag.enabled))
    except Exception as e:  # never let cache housekeeping break a config write
        logger.warning("Failed to notify auth_enabled cache of flag change: %s", e)

# Global repository instance
_repository: Optional[ConfigRepository] = None

# Cache for settings
_config_cache: dict[str, tuple[any, float]] = {}
_cache_ttl: int = 300  # 5 minutes


def _get_db_connection_string() -> str:
    """Build PostgreSQL connection string for application database."""
    connection_string = get_app_db_uri()
    if not connection_string:
        raise HTTPException(
            status_code=500,
            detail="Application database not configured",
        )
    return connection_string


def get_repository() -> ConfigRepository:
    """Get or create the config repository instance."""
    global _repository
    if _repository is None:
        connection_string = _get_db_connection_string()
        _repository = ConfigRepository(connection_string)
    return _repository


def _get_client_ip(request: Request) -> Optional[str]:
    """Extract client IP from request."""
    resolved = resolve_request_ip(request)
    return None if resolved == "unknown" else resolved


def _mask_secret_value(config: ConfigItem) -> ConfigItem:
    """Mask the value if config is marked as secret."""
    if config.is_secret:
        return ConfigItem(
            id=config.id,
            config_key=config.config_key,
            config_value=MASK,
            environment=config.environment,
            version=config.version,
            description=config.description,
            is_secret=config.is_secret,
            created_at=config.created_at,
            updated_at=config.updated_at,
        )
    return config


def _mask_history(items: list[ConfigHistoryItem], secret_keys: set[str]) -> list[ConfigHistoryItem]:
    """Mask both values of the entries that belong to a secret item."""
    return [
        i.model_copy(update={
            "config_value": MASK,
            "previous_value": None if i.previous_value is None else MASK,
        }) if i.config_key in secret_keys else i
        for i in items
    ]


# ============================================================================
# Static Routes (must come BEFORE path parameter routes)
# ============================================================================


@router.get("", response_model=ConfigListResponse, dependencies=READ)
def list_configs(environment: str = Query("production", description="Environment to list configs for")):
    """List all configurations for an environment."""
    try:
        repo = get_repository()
        configs = repo.get_all(environment)
        masked_configs = [_mask_secret_value(c) for c in configs]
        return ConfigListResponse(configs=masked_configs, total=len(configs), environment=environment)
    except Exception as e:
        logger.error(f"Error listing configs: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status", response_model=ConfigStatus, dependencies=READ)
def get_config_status():
    """Get configuration system status."""
    try:
        repo = get_repository()
        db_available = repo.health_check()
        config_count, flag_count = repo.get_counts() if db_available else (0, 0)

        return ConfigStatus(
            db_available=db_available,
            db_backend=os.getenv("CATALOG_DB_BACKEND", "postgresql"),
            cache_entries=len(_config_cache),
            cache_ttl=_cache_ttl,
            environment=os.getenv("ENVIRONMENT", "production"),
            config_count=config_count,
            flag_count=flag_count,
        )
    except Exception as e:
        logger.error(f"Error getting config status: {e}")
        return ConfigStatus(
            db_available=False,
            db_backend=os.getenv("CATALOG_DB_BACKEND", "unknown"),
            cache_entries=0,
            cache_ttl=_cache_ttl,
            environment=os.getenv("ENVIRONMENT", "production"),
            config_count=0,
            flag_count=0,
        )


@router.get("/status/sources", dependencies=READ)
def get_config_sources():
    """
    Get all configuration values with their sources.

    Returns a dictionary showing where each config value was loaded from:
    - database: Value came from app_config table
    - environment: Value came from .env file or environment variable
    - default: No value found, using hardcoded default
    - cache: Value was served from cache (original source unknown)

    Secret values (containing 'secret', 'password', or 'key') are masked.
    """
    try:
        loader = get_hybrid_loader()
        sources = loader.get_all_sources()

        # Convert to API response format with masking
        result = {}
        for key, config_value in sources.items():
            # Mask sensitive values
            is_sensitive = any(
                s in key.lower() for s in ["secret", "password", "key", "token"]
            )
            masked_value = "********" if is_sensitive and config_value.value else config_value.value

            result[key] = {
                "value": masked_value,
                "source": config_value.source.value,
                "env_var": config_value.env_var,
                "cached": config_value.cached_at is not None,
            }

        # Add summary statistics
        source_counts = {}
        for cv in sources.values():
            source_name = cv.source.value
            source_counts[source_name] = source_counts.get(source_name, 0) + 1

        return {
            "sources": result,
            "summary": {
                "total_keys": len(sources),
                "by_source": source_counts,
                "db_available": loader.is_db_available(),
                "cache_entries": loader.cache_entries,
                "cache_ttl_seconds": loader.cache_ttl,
            },
        }
    except Exception as e:
        logger.error(f"Error getting config sources: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/reload", response_model=ReloadResponse, dependencies=WRITE)
def reload_config(key: Optional[str] = Query(None, description="Specific key to reload, or all if not specified")):
    """Reload configuration cache."""
    global _config_cache

    try:
        if key:
            # Invalidate specific key across all environments
            invalidated = [k for k in _config_cache.keys() if k.startswith(f"{key}:")]
            for k in invalidated:
                _config_cache.pop(k, None)
            return ReloadResponse(
                success=True,
                message=f"Invalidated cache for key: {key}",
                invalidated_keys=invalidated,
            )
        else:
            # Clear entire cache
            invalidated = list(_config_cache.keys())
            _config_cache.clear()
            return ReloadResponse(
                success=True,
                message="Cleared all configuration cache",
                invalidated_keys=invalidated,
            )
    except Exception as e:
        logger.error(f"Error reloading config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Feature Flags Endpoints (must come BEFORE /{key:path} routes)
# ============================================================================


@router.get("/flags", response_model=FeatureFlagListResponse, dependencies=READ)
def list_feature_flags():
    """List all feature flags."""
    try:
        repo = get_repository()
        flags = repo.get_all_flags()
        return FeatureFlagListResponse(flags=flags, total=len(flags))
    except Exception as e:
        logger.error(f"Error listing feature flags: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/flags", response_model=FeatureFlag, status_code=201, dependencies=WRITE)
def create_feature_flag(flag: FeatureFlagCreate, request: Request):
    """Create a new feature flag."""
    _require_flag_writer(flag.flag_key, request)
    try:
        repo = get_repository()

        # Check if already exists
        existing = repo.get_flag(flag.flag_key)
        if existing:
            raise HTTPException(status_code=409, detail=f"Feature flag already exists: {flag.flag_key}")

        result = repo.create_flag(flag, actor="api", actor_ip=_get_client_ip(request))
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating flag: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/flags/{key}", response_model=FeatureFlag, dependencies=SIGNED_IN)
def get_feature_flag(key: str):
    """Get a feature flag by key."""
    try:
        repo = get_repository()
        flag = repo.get_flag(key)
        if not flag:
            raise HTTPException(status_code=404, detail=f"Feature flag not found: {key}")
        return flag
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting flag {key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/flags/{key}", response_model=FeatureFlag, dependencies=WRITE)
def update_feature_flag(key: str, update: FeatureFlagUpdate, request: Request):
    """Update a feature flag."""
    _require_flag_writer(key, request)
    try:
        repo = get_repository()
        result = repo.update_flag(key, update, actor="api", actor_ip=_get_client_ip(request))
        if not result:
            raise HTTPException(status_code=404, detail=f"Feature flag not found: {key}")
        _invalidate_auth_flag_cache(result)
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating flag {key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/flags/{key}/toggle", response_model=FeatureFlag, dependencies=WRITE)
def toggle_feature_flag(key: str, request: Request):
    """Toggle a feature flag's enabled state."""
    _require_flag_writer(key, request)
    try:
        repo = get_repository()
        result = repo.toggle_flag(key, actor="api", actor_ip=_get_client_ip(request))
        if not result:
            raise HTTPException(status_code=404, detail=f"Feature flag not found: {key}")
        _invalidate_auth_flag_cache(result)

        try:
            from core.event_publishers import publish_config_event
            user = getattr(getattr(request, "state", None), "user", None)
            publish_config_event(
                event_types.FLAG_TOGGLED, key,
                user_id=str(getattr(user, "id", "system")),
                user_email=getattr(user, "email", "system"),
                new_value=str(result.enabled),
            )
        except Exception as e:
            logger.warning("Failed to publish flag.toggled event: %s", e)

        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error toggling flag {key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/flags/{key}", status_code=204, dependencies=WRITE)
def delete_feature_flag(key: str, request: Request):
    """Delete a feature flag."""
    _require_flag_writer(key, request)
    try:
        repo = get_repository()
        success = repo.delete_flag(key, actor="api", actor_ip=_get_client_ip(request))
        if not success:
            raise HTTPException(status_code=404, detail=f"Feature flag not found: {key}")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting flag {key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Audit Log Endpoints (must come BEFORE /{key:path} routes)
# ============================================================================


@router.get("/audit", response_model=AuditLogListResponse, dependencies=READ)
def get_audit_log(
    entity_type: Optional[str] = Query(None, description="Filter by entity type (config, feature_flag)"),
    entity_key: Optional[str] = Query(None, description="Filter by entity key"),
    limit: int = Query(100, ge=1, le=500, description="Maximum entries to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
):
    """Get audit log entries."""
    try:
        repo = get_repository()
        logs, total = repo.get_audit_log(entity_type, entity_key, limit, offset)
        secret = repo.secret_keys({e.entity_key for e in logs if e.entity_type == "config"})
        logs = [
            e.model_copy(update={
                "old_value": None if e.old_value is None else MASK,
                "new_value": None if e.new_value is None else MASK,
            }) if e.entity_type == "config" and e.entity_key in secret else e
            for e in logs
        ]
        return AuditLogListResponse(logs=logs, total=total, limit=limit, offset=offset)
    except Exception as e:
        logger.error(f"Error getting audit log: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Configuration CRUD Endpoints (path parameter routes come LAST)
# ============================================================================


@router.post("", response_model=ConfigItem, status_code=201, dependencies=WRITE)
def create_config(config: ConfigCreate, request: Request):
    """Create a new configuration."""
    try:
        repo = get_repository()

        # Check if already exists
        existing = repo.get(config.config_key, config.environment)
        if existing:
            raise HTTPException(
                status_code=409,
                detail=f"Configuration already exists: {config.config_key}",
            )

        result = repo.create(config, actor="api", actor_ip=_get_client_ip(request))

        # Invalidate cache
        cache_key = f"{config.config_key}:{config.environment}"
        _config_cache.pop(cache_key, None)

        return _mask_secret_value(result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{key:path}", response_model=ConfigItem, dependencies=READ)
def get_config(
    key: str,
    environment: str = Query("production", description="Environment"),
):
    """Get a configuration by key."""
    try:
        repo = get_repository()
        config = repo.get(key, environment)
        if not config:
            raise HTTPException(status_code=404, detail=f"Configuration not found: {key}")
        return _mask_secret_value(config)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting config {key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{key:path}", response_model=ConfigItem, dependencies=WRITE)
def update_config(
    key: str,
    update: ConfigUpdate,
    request: Request,
    environment: str = Query("production", description="Environment"),
):
    """Update an existing configuration."""
    try:
        repo = get_repository()
        result = repo.update(key, update, environment, actor="api", actor_ip=_get_client_ip(request))
        if not result:
            raise HTTPException(status_code=404, detail=f"Configuration not found: {key}")

        # Invalidate cache
        cache_key = f"{key}:{environment}"
        _config_cache.pop(cache_key, None)

        return _mask_secret_value(result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating config {key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{key:path}", status_code=204, dependencies=WRITE)
def delete_config(
    key: str,
    request: Request,
    environment: str = Query("production", description="Environment"),
):
    """Delete a configuration."""
    try:
        repo = get_repository()
        success = repo.delete(key, environment, actor="api", actor_ip=_get_client_ip(request))
        if not success:
            raise HTTPException(status_code=404, detail=f"Configuration not found: {key}")

        # Invalidate cache
        cache_key = f"{key}:{environment}"
        _config_cache.pop(cache_key, None)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting config {key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# History & Versioning Endpoints
# ============================================================================


@router.get("/{key:path}/history", response_model=list[ConfigHistoryItem], dependencies=READ)
def get_config_history(
    key: str,
    environment: Optional[str] = Query(None, description="Filter by environment"),
    limit: int = Query(50, ge=1, le=200, description="Maximum entries to return"),
):
    """Get configuration change history."""
    try:
        repo = get_repository()
        history = repo.get_history(key, environment, limit)
        return _mask_history(history, repo.secret_keys({key}))
    except Exception as e:
        logger.error(f"Error getting history for {key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{key:path}/version/{version}", response_model=ConfigHistoryItem, dependencies=READ)
def get_config_version(key: str, version: int):
    """Get a specific version of a configuration."""
    try:
        repo = get_repository()
        history_item = repo.get_version(key, version)
        if not history_item:
            raise HTTPException(status_code=404, detail=f"Version {version} not found for {key}")
        return _mask_history([history_item], repo.secret_keys({key}))[0]
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting version {version} for {key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{key:path}/rollback", response_model=ConfigItem, dependencies=WRITE)
def rollback_config(
    key: str,
    rollback: ConfigRollbackRequest,
    request: Request,
    environment: str = Query("production", description="Environment"),
):
    """Rollback a configuration to a specific version."""
    try:
        repo = get_repository()
        result = repo.rollback(
            key,
            rollback.version,
            environment,
            actor="api",
            actor_ip=_get_client_ip(request),
            reason=rollback.reason,
        )
        if not result:
            raise HTTPException(
                status_code=404,
                detail=f"Configuration or version not found: {key} v{rollback.version}",
            )

        # Invalidate cache
        cache_key = f"{key}:{environment}"
        _config_cache.pop(cache_key, None)

        return _mask_secret_value(result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error rolling back {key} to v{rollback.version}: {e}")
        raise HTTPException(status_code=500, detail=str(e))
