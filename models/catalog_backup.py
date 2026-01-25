"""Catalog backup and restore models for Iceberg and storage configuration."""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class CatalogBackupCreate(BaseModel):
    """Request to create a new catalog backup."""

    password: str = Field(
        ...,
        min_length=8,
        description="Password for encrypting sensitive data (min 8 characters)",
    )


class CatalogBackupInfo(BaseModel):
    """Information about a catalog backup file."""

    filename: str
    created_at: datetime
    size_bytes: int
    size_formatted: str
    includes_credentials: bool
    bucket_count: int
    override_count: int


class CatalogConfigSnapshot(BaseModel):
    """Snapshot of catalog configuration (read-only reference)."""

    catalog_name: str
    pg_host: str
    pg_port: int
    pg_database: str
    pg_user: str


class StorageBucketBackup(BaseModel):
    """Storage bucket data for backup, including credentials."""

    id: str
    name: str
    bucket_name: str
    endpoint: str
    region: str
    tiers: list[str]
    priority: int
    warehouse_prefix: str
    status: str
    is_default: bool
    description: Optional[str]
    metadata: dict[str, Any]
    access_key_id: Optional[str]
    secret_access_key: Optional[str]


class NamespaceOverrideBackup(BaseModel):
    """Namespace override data for backup."""

    id: int
    namespace_pattern: str
    bucket_id: str
    bucket_name: Optional[str]
    priority: int
    description: Optional[str]


class CatalogBackupData(BaseModel):
    """Full backup data structure."""

    version: int = 1
    created_at: datetime
    catalog_config: CatalogConfigSnapshot
    storage_buckets: list[StorageBucketBackup]
    namespace_overrides: list[NamespaceOverrideBackup]
    encrypted: bool = True
    encryption_salt: str = Field(..., description="Base64-encoded salt for key derivation")


class RestoreRequest(BaseModel):
    """Request to restore from a backup."""

    filename: str = Field(
        ...,
        pattern=r'^catalog_backup_\d{8}_\d{6}\.json\.enc$',
        description="Backup filename to restore from",
    )
    password: str = Field(..., min_length=8, description="Password used when creating the backup")
    restore_buckets: bool = Field(default=True, description="Whether to restore storage buckets")
    restore_overrides: bool = Field(default=True, description="Whether to restore namespace overrides")


class RestoreResponse(BaseModel):
    """Response from a restore operation."""

    success: bool
    message: str
    buckets_restored: int = 0
    buckets_updated: int = 0
    buckets_skipped: int = 0
    overrides_restored: int = 0
    warnings: list[str] = Field(default_factory=list)


class BackupCreateResponse(BaseModel):
    """Response from creating a backup."""

    success: bool
    message: str
    filename: str
    size_bytes: int
    size_formatted: str
    bucket_count: int
    override_count: int


class BackupListResponse(BaseModel):
    """Response listing available backups."""

    backups: list[CatalogBackupInfo]
    total: int


class BackupDeleteResponse(BaseModel):
    """Response from deleting a backup."""

    success: bool
    message: str
