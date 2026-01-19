"""Pydantic models for configuration management API."""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


# ============================================================================
# Configuration Request Models
# ============================================================================


class ConfigCreate(BaseModel):
    """Request model for creating a new configuration."""

    config_key: str = Field(..., description="Dot-notation key like 's3.endpoint'")
    config_value: Any = Field(..., description="Configuration value (any JSON-serializable type)")
    environment: str = Field(default="production", description="Environment name")
    description: Optional[str] = Field(default=None, description="Human-readable description")
    is_secret: bool = Field(default=False, description="Whether to mask value in responses")


class ConfigUpdate(BaseModel):
    """Request model for updating an existing configuration."""

    config_value: Any = Field(..., description="New configuration value")
    description: Optional[str] = Field(default=None, description="Updated description")
    change_reason: Optional[str] = Field(default=None, description="Reason for the change")


class ConfigRollbackRequest(BaseModel):
    """Request model for rolling back to a previous version."""

    version: int = Field(..., description="Target version to rollback to")
    reason: Optional[str] = Field(default=None, description="Reason for rollback")


# ============================================================================
# Configuration Response Models
# ============================================================================


class ConfigItem(BaseModel):
    """Response model for a configuration item."""

    id: int
    config_key: str
    config_value: Any
    environment: str
    version: int
    description: Optional[str]
    is_secret: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class ConfigHistoryItem(BaseModel):
    """Response model for a configuration history entry."""

    id: int
    config_key: str
    config_value: Any
    version: int
    environment: str
    change_type: str
    changed_by: str
    changed_at: datetime
    change_reason: Optional[str]
    previous_value: Optional[Any]

    class Config:
        from_attributes = True


class ConfigListResponse(BaseModel):
    """Response model for listing configurations."""

    configs: list[ConfigItem]
    total: int
    environment: str


# ============================================================================
# Feature Flag Models
# ============================================================================


class FeatureFlagCreate(BaseModel):
    """Request model for creating a feature flag."""

    flag_key: str = Field(..., description="Unique flag identifier")
    enabled: bool = Field(default=False, description="Whether the flag is enabled")
    description: Optional[str] = Field(default=None, description="Flag description")
    metadata: Optional[dict[str, Any]] = Field(default=None, description="Additional metadata")


class FeatureFlagUpdate(BaseModel):
    """Request model for updating a feature flag."""

    enabled: Optional[bool] = Field(default=None, description="New enabled state")
    description: Optional[str] = Field(default=None, description="Updated description")
    metadata: Optional[dict[str, Any]] = Field(default=None, description="Updated metadata")


class FeatureFlag(BaseModel):
    """Response model for a feature flag."""

    id: int
    flag_key: str
    enabled: bool
    description: Optional[str]
    metadata: Optional[dict[str, Any]]
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class FeatureFlagListResponse(BaseModel):
    """Response model for listing feature flags."""

    flags: list[FeatureFlag]
    total: int


# ============================================================================
# Audit Log Models
# ============================================================================


class AuditLogItem(BaseModel):
    """Response model for an audit log entry."""

    id: int
    entity_type: str
    entity_key: str
    action: str
    old_value: Optional[Any]
    new_value: Optional[Any]
    actor: str
    actor_ip: Optional[str]
    performed_at: datetime
    metadata: Optional[dict[str, Any]]

    class Config:
        from_attributes = True


class AuditLogListResponse(BaseModel):
    """Response model for listing audit logs."""

    logs: list[AuditLogItem]
    total: int
    limit: int
    offset: int


# ============================================================================
# Status Models
# ============================================================================


class ConfigStatus(BaseModel):
    """Response model for configuration system status."""

    db_available: bool = Field(..., description="Whether database is accessible")
    db_backend: str = Field(..., description="Database backend type")
    cache_entries: int = Field(..., description="Number of cached config entries")
    cache_ttl: int = Field(..., description="Cache TTL in seconds")
    environment: str = Field(..., description="Current environment")
    config_count: int = Field(..., description="Total number of configurations")
    flag_count: int = Field(..., description="Total number of feature flags")


class ReloadResponse(BaseModel):
    """Response model for cache reload operation."""

    success: bool
    message: str
    invalidated_keys: Optional[list[str]] = None
