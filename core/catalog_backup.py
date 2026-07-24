"""Catalog backup and restore service with password-based encryption.

This module provides backup and restore functionality for:
- Storage bucket configurations (with encrypted credentials)
- Namespace bucket overrides
- Catalog configuration snapshot (read-only reference)

Security: Uses PBKDF2 with SHA256 for key derivation and Fernet for encryption.
"""

import base64
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from config.settings import get_settings
from models.catalog_backup import (
    BackupCreateResponse,
    BackupListResponse,
    CatalogBackupCreate,
    CatalogBackupData,
    CatalogBackupInfo,
    CatalogConfigSnapshot,
    NamespaceOverrideBackup,
    RestoreRequest,
    RestoreResponse,
    StorageBucketBackup,
)
from models.storage import StorageBucketCreate, StorageTier

logger = logging.getLogger(__name__)

# Backup file directory
BACKUP_DIR = Path(__file__).parent.parent / "backups" / "catalog"

# PBKDF2 parameters
PBKDF2_ITERATIONS = 480000  # OWASP recommendation for 2023+


def _derive_key(password: str, salt: bytes) -> bytes:
    """Derive a Fernet-compatible key from password using PBKDF2."""
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=PBKDF2_ITERATIONS,
    )
    return base64.urlsafe_b64encode(kdf.derive(password.encode()))


def _format_size(size_bytes: int) -> str:
    """Format bytes into human-readable string."""
    for unit in ["B", "KB", "MB", "GB"]:
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TB"


class CatalogBackupService:
    """Service for creating and restoring catalog backups."""

    def __init__(self, storage_repository, connection_string: Optional[str] = None):
        """Initialize the backup service.

        Args:
            storage_repository: StorageRepository instance for bucket operations
            connection_string: Optional database connection string (for audit logging)
        """
        self._storage_repo = storage_repository
        self._connection_string = connection_string
        # NOTE: the backup directory is created lazily (only when a backup is
        # actually written) rather than eagerly here. Eagerly creating it made
        # simple read paths (e.g. list_backups) fail with HTTP 500 whenever the
        # process ran on a read-only filesystem — the mkdir raised OSError from
        # the constructor and took down every endpoint that builds the service.

    def _ensure_backup_dir(self) -> None:
        """Ensure the backup directory exists (needed only for writes).

        Raises:
            ValueError: If the directory cannot be created (e.g. the filesystem
                is read-only). Callers surface this as a clear write error.
        """
        try:
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise ValueError(
                f"Backup directory is not writable ({BACKUP_DIR}): {e}"
            )

    def _validate_filename(self, filename: str) -> Path:
        """Validate filename to prevent path traversal attacks.

        Args:
            filename: Backup filename to validate

        Returns:
            Safe path within backup directory

        Raises:
            ValueError: If filename is invalid or attempts path traversal
        """
        # Only allow specific pattern: catalog_backup_YYYYMMDD_HHMMSS.json.enc
        if not re.match(r'^catalog_backup_\d{8}_\d{6}\.json\.enc$', filename):
            raise ValueError("Invalid backup filename format")

        filepath = BACKUP_DIR / filename

        # Defense in depth: ensure resolved path is within backup directory
        try:
            filepath.resolve().relative_to(BACKUP_DIR.resolve())
        except ValueError:
            raise ValueError("Invalid backup path")

        return filepath

    def _get_catalog_config(self) -> CatalogConfigSnapshot:
        """Get current catalog configuration from environment."""
        settings = get_settings()
        return CatalogConfigSnapshot(
            catalog_name=settings.catalog.name,
            pg_host=settings.catalog.pg_host,
            pg_port=settings.catalog.pg_port,
            pg_database=settings.catalog.pg_database,
            pg_user=settings.catalog.pg_user,
        )

    def _collect_bucket_data(self) -> list[StorageBucketBackup]:
        """Collect all storage buckets with credentials for backup."""
        buckets = []
        for bucket in self._storage_repo.list_buckets(include_disabled=True):
            # Get bucket with credentials
            bucket_with_creds = self._storage_repo.get_bucket_with_credentials(bucket.id)
            if bucket_with_creds:
                buckets.append(
                    StorageBucketBackup(
                        id=str(bucket.id),
                        name=bucket.name,
                        bucket_name=bucket.bucket_name,
                        endpoint=bucket.endpoint,
                        region=bucket.region,
                        tiers=[t.value for t in bucket.tiers],
                        priority=bucket.priority,
                        warehouse_prefix=bucket.warehouse_prefix,
                        status=bucket.status.value,
                        is_default=bucket.is_default,
                        description=bucket.description,
                        metadata=bucket.metadata,
                        access_key_id=bucket_with_creds.access_key_id,
                        secret_access_key=bucket_with_creds.secret_access_key,
                    )
                )
        return buckets

    def _collect_override_data(self) -> list[NamespaceOverrideBackup]:
        """Collect all namespace overrides for backup."""
        overrides = []
        for override in self._storage_repo.list_overrides():
            overrides.append(
                NamespaceOverrideBackup(
                    id=override.id,
                    namespace_pattern=override.namespace_pattern,
                    bucket_id=str(override.bucket_id),
                    bucket_name=override.bucket_name,
                    priority=override.priority,
                    description=override.description,
                )
            )
        return overrides

    def create_backup(self, request: CatalogBackupCreate) -> BackupCreateResponse:
        """Create a password-protected backup of catalog and storage config.

        The backup file format is: [16-byte salt][encrypted JSON data]
        The salt is used for PBKDF2 key derivation.

        Args:
            request: Backup creation request with password

        Returns:
            BackupCreateResponse with backup details
        """
        try:
            # Ensure the backup directory exists before writing (lazy creation;
            # raises ValueError with a clear message on a read-only filesystem).
            self._ensure_backup_dir()

            # Generate random salt for this backup
            salt = os.urandom(16)

            # Derive encryption key from password
            key = _derive_key(request.password, salt)
            fernet = Fernet(key)

            # Collect backup data
            catalog_config = self._get_catalog_config()
            storage_buckets = self._collect_bucket_data()
            namespace_overrides = self._collect_override_data()

            # Create backup data structure
            backup_data = CatalogBackupData(
                version=1,
                created_at=datetime.now(timezone.utc),
                catalog_config=catalog_config,
                storage_buckets=storage_buckets,
                namespace_overrides=namespace_overrides,
                encrypted=True,
                encryption_salt=base64.b64encode(salt).decode(),
            )

            # Serialize to JSON
            json_data = backup_data.model_dump_json(indent=2)

            # Encrypt the JSON data
            encrypted_data = fernet.encrypt(json_data.encode())

            # Generate filename with timestamp
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            filename = f"catalog_backup_{timestamp}.json.enc"
            filepath = BACKUP_DIR / filename

            # Write salt header + encrypted backup
            with open(filepath, "wb") as f:
                f.write(salt)  # 16 bytes salt header
                f.write(encrypted_data)

            size_bytes = filepath.stat().st_size

            logger.info(
                f"Created catalog backup: {filename} "
                f"({len(storage_buckets)} buckets, {len(namespace_overrides)} overrides)"
            )

            return BackupCreateResponse(
                success=True,
                message="Backup created successfully",
                filename=filename,
                size_bytes=size_bytes,
                size_formatted=_format_size(size_bytes),
                bucket_count=len(storage_buckets),
                override_count=len(namespace_overrides),
            )

        except Exception as e:
            logger.error(f"Failed to create backup: {e}")
            raise ValueError(f"Backup creation failed: {e}")

    def list_backups(self) -> BackupListResponse:
        """List all available catalog backups.

        Returns:
            BackupListResponse with list of backup info
        """
        backups = []

        # The backup directory is created lazily on first write. If it does not
        # exist yet (no backups taken, or not provisioned in this environment),
        # there is simply nothing to list — return an empty result rather than
        # attempting to create it (which fails on a read-only filesystem).
        if not BACKUP_DIR.exists():
            return BackupListResponse(backups=[], total=0)

        for filepath in sorted(BACKUP_DIR.glob("catalog_backup_*.json.enc"), reverse=True):
            try:
                stat = filepath.stat()
                # Parse timestamp from filename
                # Format: catalog_backup_YYYYMMDD_HHMMSS.json.enc
                parts = filepath.stem.replace(".json", "").split("_")
                if len(parts) >= 4:
                    date_str = parts[2]
                    time_str = parts[3]
                    created_at = datetime.strptime(f"{date_str}_{time_str}", "%Y%m%d_%H%M%S")
                else:
                    created_at = datetime.fromtimestamp(stat.st_mtime)

                backups.append(
                    CatalogBackupInfo(
                        filename=filepath.name,
                        created_at=created_at,
                        size_bytes=stat.st_size,
                        size_formatted=_format_size(stat.st_size),
                        includes_credentials=True,  # All backups include encrypted credentials
                        bucket_count=0,  # Unknown without decrypting
                        override_count=0,  # Unknown without decrypting
                    )
                )
            except Exception as e:
                logger.warning(f"Failed to parse backup file {filepath}: {e}")

        return BackupListResponse(backups=backups, total=len(backups))

    def get_backup_info(self, filename: str, password: str) -> CatalogBackupInfo:
        """Get detailed info about a backup by decrypting it.

        Args:
            filename: Backup filename
            password: Password to decrypt the backup

        Returns:
            CatalogBackupInfo with full details
        """
        filepath = self._validate_filename(filename)
        if not filepath.exists():
            raise FileNotFoundError(f"Backup file not found: {filename}")

        # Read and decrypt
        with open(filepath, "rb") as f:
            encrypted_data = f.read()

        backup_data = self._decrypt_backup(encrypted_data, password)
        stat = filepath.stat()

        return CatalogBackupInfo(
            filename=filename,
            created_at=backup_data.created_at,
            size_bytes=stat.st_size,
            size_formatted=_format_size(stat.st_size),
            includes_credentials=backup_data.encrypted,
            bucket_count=len(backup_data.storage_buckets),
            override_count=len(backup_data.namespace_overrides),
        )

    def _decrypt_backup(self, encrypted_data: bytes, password: str) -> CatalogBackupData:
        """Decrypt backup data with password.

        Args:
            encrypted_data: Encrypted backup bytes
            password: Decryption password

        Returns:
            Decrypted CatalogBackupData
        """
        # First, we need to try decryption to get the salt
        # The salt is stored in the encrypted data after decryption
        # We need to try common salts or store salt separately

        # Actually, we need to store salt in a header or try decryption
        # For simplicity, let's prepend salt to the encrypted file

        # Check if this is a new format with salt header
        if len(encrypted_data) < 16:
            raise ValueError("Invalid backup file format")

        # Try to decrypt assuming salt is prepended (16 bytes)
        salt = encrypted_data[:16]
        ciphertext = encrypted_data[16:]

        try:
            key = _derive_key(password, salt)
            fernet = Fernet(key)
            decrypted = fernet.decrypt(ciphertext)
            data = json.loads(decrypted.decode())
            return CatalogBackupData(**data)
        except InvalidToken:
            # Try without salt prefix (old format or wrong password)
            raise ValueError("Invalid password or corrupted backup file")
        except json.JSONDecodeError:
            raise ValueError("Backup file is corrupted")

    def download_backup(self, filename: str) -> tuple[bytes, str]:
        """Get backup file content for download.

        Args:
            filename: Backup filename

        Returns:
            Tuple of (file content, content type)
        """
        filepath = self._validate_filename(filename)
        if not filepath.exists():
            raise FileNotFoundError(f"Backup file not found: {filename}")

        with open(filepath, "rb") as f:
            content = f.read()

        return content, "application/octet-stream"

    def delete_backup(self, filename: str) -> bool:
        """Delete a backup file.

        Args:
            filename: Backup filename

        Returns:
            True if deleted successfully
        """
        filepath = self._validate_filename(filename)
        if not filepath.exists():
            raise FileNotFoundError(f"Backup file not found: {filename}")

        filepath.unlink()
        logger.info(f"Deleted catalog backup: {filename}")
        return True

    def restore_backup(self, request: RestoreRequest) -> RestoreResponse:
        """Restore catalog configuration from backup.

        Args:
            request: Restore request with filename, password, and options

        Returns:
            RestoreResponse with results
        """
        filepath = self._validate_filename(request.filename)
        if not filepath.exists():
            raise FileNotFoundError(f"Backup file not found: {request.filename}")

        # Read and decrypt
        with open(filepath, "rb") as f:
            encrypted_data = f.read()

        try:
            backup_data = self._decrypt_backup(encrypted_data, request.password)
        except ValueError as e:
            return RestoreResponse(
                success=False,
                message=str(e),
                warnings=[],
            )

        warnings = []
        buckets_restored = 0
        buckets_updated = 0
        buckets_skipped = 0
        overrides_restored = 0

        # Restore storage buckets
        if request.restore_buckets:
            existing_buckets = {b.name: b for b in self._storage_repo.list_buckets(include_disabled=True)}

            for bucket_backup in backup_data.storage_buckets:
                try:
                    if bucket_backup.name in existing_buckets:
                        existing = existing_buckets[bucket_backup.name]
                        # Check if S3 bucket name matches
                        if existing.bucket_name != bucket_backup.bucket_name:
                            warnings.append(
                                f"Skipped bucket '{bucket_backup.name}': "
                                f"existing S3 bucket '{existing.bucket_name}' differs from backup "
                                f"'{bucket_backup.bucket_name}'"
                            )
                            buckets_skipped += 1
                            continue
                        # Update existing bucket (can't update bucket_name/endpoint via API)
                        # Just skip and warn
                        warnings.append(
                            f"Bucket '{bucket_backup.name}' already exists, skipping"
                        )
                        buckets_updated += 1
                    else:
                        # Create new bucket
                        create_data = StorageBucketCreate(
                            name=bucket_backup.name,
                            bucket_name=bucket_backup.bucket_name,
                            endpoint=bucket_backup.endpoint,
                            region=bucket_backup.region,
                            tiers=[StorageTier(t) for t in bucket_backup.tiers],
                            priority=bucket_backup.priority,
                            warehouse_prefix=bucket_backup.warehouse_prefix,
                            is_default=bucket_backup.is_default,
                            description=bucket_backup.description,
                            metadata=bucket_backup.metadata,
                            access_key_id=bucket_backup.access_key_id,
                            secret_access_key=bucket_backup.secret_access_key,
                        )
                        self._storage_repo.create_bucket(create_data, actor="backup_restore")
                        buckets_restored += 1
                        logger.info(f"Restored bucket: {bucket_backup.name}")

                except Exception as e:
                    warnings.append(f"Failed to restore bucket '{bucket_backup.name}': {e}")

        # Restore namespace overrides
        if request.restore_overrides:
            # Get fresh bucket list for ID mapping
            current_buckets = {b.name: b for b in self._storage_repo.list_buckets(include_disabled=True)}

            # Delete existing overrides
            existing_overrides = self._storage_repo.list_overrides()
            for override in existing_overrides:
                try:
                    self._storage_repo.delete_override(override.id, actor="backup_restore")
                except Exception as e:
                    warnings.append(f"Failed to delete existing override '{override.namespace_pattern}': {e}")

            # Recreate from backup
            for override_backup in backup_data.namespace_overrides:
                try:
                    # Find bucket by name (ID may have changed)
                    bucket_name = override_backup.bucket_name
                    if bucket_name and bucket_name in current_buckets:
                        bucket_id = current_buckets[bucket_name].id
                    else:
                        # Try to find by original bucket_name (S3 bucket name)
                        found = False
                        for b in current_buckets.values():
                            if b.bucket_name == bucket_name:
                                bucket_id = b.id
                                found = True
                                break
                        if not found:
                            warnings.append(
                                f"Skipped override '{override_backup.namespace_pattern}': "
                                f"bucket '{bucket_name}' not found"
                            )
                            continue

                    from models.storage import NamespaceBucketOverrideCreate
                    create_data = NamespaceBucketOverrideCreate(
                        namespace_pattern=override_backup.namespace_pattern,
                        bucket_id=bucket_id,
                        priority=override_backup.priority,
                        description=override_backup.description,
                    )
                    self._storage_repo.create_override(create_data, actor="backup_restore")
                    overrides_restored += 1
                    logger.info(f"Restored override: {override_backup.namespace_pattern}")

                except Exception as e:
                    warnings.append(
                        f"Failed to restore override '{override_backup.namespace_pattern}': {e}"
                    )

        # Add note about catalog config
        if backup_data.catalog_config:
            warnings.append(
                "Note: Catalog configuration is environment-based and cannot be "
                "auto-restored. Update .env file manually if needed."
            )

        return RestoreResponse(
            success=True,
            message="Restore completed",
            buckets_restored=buckets_restored,
            buckets_updated=buckets_updated,
            buckets_skipped=buckets_skipped,
            overrides_restored=overrides_restored,
            warnings=warnings,
        )

