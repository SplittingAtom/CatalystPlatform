"""Storage bucket repository for multi-bucket S3 configuration.

SECURITY NOTE: Credential Encryption
------------------------------------
This implementation stores S3 secret access keys in the database. In production
environments, these credentials MUST be encrypted at rest. To enable encryption:

1. Set STORAGE_ENCRYPTION_KEY environment variable with a Fernet-compatible key
2. Use `cryptography.fernet.Fernet` to encrypt before storage and decrypt on retrieval
3. Consider using a secrets manager (AWS Secrets Manager, HashiCorp Vault) instead

Example encryption key generation:
    from cryptography.fernet import Fernet
    key = Fernet.generate_key()

The current implementation stores credentials as-is when the encryption key is not
configured, with a warning logged to alert administrators.
"""

import json
import logging
import os
import time
from contextlib import contextmanager
from typing import Any, Generator, Optional
from uuid import UUID

import psycopg2
from psycopg2.extras import RealDictCursor

from models.storage import (
    BucketConnectivityTestResult,
    BucketResolution,
    BucketStatus,
    NamespaceBucketOverride,
    NamespaceBucketOverrideCreate,
    StorageBucket,
    StorageBucketCreate,
    StorageBucketHistoryItem,
    StorageBucketUpdate,
    StorageBucketWithCredentials,
    StorageTier,
)

logger = logging.getLogger(__name__)


class StorageRepository:
    """Repository for storage bucket CRUD operations with tier-based routing."""

    def __init__(self, connection_string: str):
        """Initialize the repository with a PostgreSQL connection string.

        Args:
            connection_string: PostgreSQL connection string
        """
        self._connection_string = connection_string
        self._encryption_key = os.environ.get("STORAGE_ENCRYPTION_KEY")
        if not self._encryption_key:
            logger.warning(
                "STORAGE_ENCRYPTION_KEY not set. S3 credentials will be stored "
                "without encryption. This is NOT recommended for production."
            )

    def _encrypt_secret(self, secret: Optional[str]) -> Optional[str]:
        """Encrypt a secret value for storage.

        If STORAGE_ENCRYPTION_KEY is not set, returns the value as-is with a warning.
        """
        if secret is None:
            return None
        if not self._encryption_key:
            return secret  # Warning already logged in __init__
        try:
            from cryptography.fernet import Fernet

            f = Fernet(self._encryption_key.encode())
            return f.encrypt(secret.encode()).decode()
        except ImportError:
            logger.warning("cryptography package not installed. Storing credentials unencrypted.")
            return secret
        except Exception as e:
            logger.error(f"Failed to encrypt secret: {e}")
            raise ValueError("Failed to encrypt credentials")

    def _decrypt_secret(self, encrypted: Optional[str]) -> Optional[str]:
        """Decrypt a stored secret value.

        If STORAGE_ENCRYPTION_KEY is not set, assumes the value is not encrypted.
        """
        if encrypted is None:
            return None
        if not self._encryption_key:
            return encrypted  # Assume stored unencrypted
        try:
            from cryptography.fernet import Fernet

            f = Fernet(self._encryption_key.encode())
            return f.decrypt(encrypted.encode()).decode()
        except ImportError:
            return encrypted  # Assume stored unencrypted
        except Exception as e:
            logger.warning(f"Failed to decrypt secret (may be unencrypted): {e}")
            return encrypted  # Return as-is, might be unencrypted

    @contextmanager
    def _get_cursor(self) -> Generator[RealDictCursor, None, None]:
        """Get a database cursor with automatic connection management."""
        conn = None
        try:
            conn = psycopg2.connect(self._connection_string)
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            yield cursor
            conn.commit()
        except Exception as e:
            if conn:
                conn.rollback()
            logger.error(f"Database error: {e}")
            raise
        finally:
            if conn:
                conn.close()

    def _log_audit(
        self,
        cursor: RealDictCursor,
        entity_key: str,
        action: str,
        old_value: Any = None,
        new_value: Any = None,
        actor: str = "system",
        actor_ip: Optional[str] = None,
        metadata: Optional[dict] = None,
    ) -> None:
        """Log an audit entry."""
        cursor.execute(
            """
            INSERT INTO audit_log (entity_type, entity_key, action, old_value, new_value, actor, actor_ip, metadata)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                "storage_bucket",
                entity_key,
                action,
                json.dumps(old_value) if old_value is not None else None,
                json.dumps(new_value) if new_value is not None else None,
                actor,
                actor_ip,
                json.dumps(metadata) if metadata else None,
            ),
        )

    def _save_history(
        self,
        cursor: RealDictCursor,
        bucket_id: UUID,
        version: int,
        change_type: str,
        changed_by: str = "system",
        change_reason: Optional[str] = None,
        previous_config: Optional[dict] = None,
        new_config: Optional[dict] = None,
    ) -> None:
        """Save a bucket configuration history entry."""
        cursor.execute(
            """
            INSERT INTO storage_bucket_history
                (bucket_id, version, change_type, changed_by, change_reason, previous_config, new_config)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(bucket_id),
                version,
                change_type,
                changed_by,
                change_reason,
                json.dumps(previous_config) if previous_config else None,
                json.dumps(new_config) if new_config else None,
            ),
        )

    def _parse_tier_array(self, tiers_value) -> list[StorageTier]:
        """Parse PostgreSQL array to list of StorageTier.

        psycopg2 doesn't automatically convert custom enum arrays, so we may
        receive either a Python list (if psycopg2 parsed it) or a string like
        '{bronze,silver,gold}' that needs manual parsing.
        """
        if isinstance(tiers_value, list):
            return [StorageTier(t) for t in tiers_value]

        if isinstance(tiers_value, str):
            # Parse PostgreSQL array literal: {bronze,silver,gold}
            # Remove braces and split by comma
            cleaned = tiers_value.strip('{}')
            if not cleaned:
                return []
            tier_strings = [t.strip().strip('"') for t in cleaned.split(',')]
            return [StorageTier(t) for t in tier_strings if t]

        raise ValueError(f"Unexpected tiers type: {type(tiers_value)}")

    def _row_to_bucket(self, row: dict) -> StorageBucket:
        """Convert a database row to a StorageBucket model."""
        return StorageBucket(
            id=row["id"],
            name=row["name"],
            bucket_name=row["bucket_name"],
            endpoint=row["endpoint"],
            region=row["region"],
            tiers=self._parse_tier_array(row["tiers"]),
            priority=row["priority"],
            warehouse_prefix=row["warehouse_prefix"],
            status=BucketStatus(row["status"]),
            is_default=row["is_default"],
            description=row["description"],
            metadata=row["metadata"] or {},
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            has_custom_credentials=row.get("access_key_id") is not None
            or row.get("secret_access_key_encrypted") is not None,
        )

    def _bucket_to_dict(self, bucket: StorageBucket) -> dict:
        """Convert a bucket to a dictionary for history/audit."""
        return {
            "name": bucket.name,
            "bucket_name": bucket.bucket_name,
            "endpoint": bucket.endpoint,
            "region": bucket.region,
            "tiers": [t.value for t in bucket.tiers],
            "priority": bucket.priority,
            "warehouse_prefix": bucket.warehouse_prefix,
            "status": bucket.status.value,
            "is_default": bucket.is_default,
            "description": bucket.description,
        }

    # =========================================================================
    # Bucket CRUD
    # =========================================================================

    def list_buckets(self, include_disabled: bool = False) -> list[StorageBucket]:
        """List all storage buckets."""
        with self._get_cursor() as cursor:
            if include_disabled:
                cursor.execute(
                    """
                    SELECT id, name, bucket_name, endpoint, region, tiers, priority,
                           warehouse_prefix, status, is_default, description, metadata,
                           access_key_id, secret_access_key_encrypted,
                           created_at, updated_at
                    FROM storage_buckets
                    ORDER BY priority ASC, name ASC
                    """
                )
            else:
                cursor.execute(
                    """
                    SELECT id, name, bucket_name, endpoint, region, tiers, priority,
                           warehouse_prefix, status, is_default, description, metadata,
                           access_key_id, secret_access_key_encrypted,
                           created_at, updated_at
                    FROM storage_buckets
                    WHERE status != 'disabled'
                    ORDER BY priority ASC, name ASC
                    """
                )
            rows = cursor.fetchall()
            return [self._row_to_bucket(row) for row in rows]

    def get_bucket(self, bucket_id: UUID) -> Optional[StorageBucket]:
        """Get a bucket by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, bucket_name, endpoint, region, tiers, priority,
                       warehouse_prefix, status, is_default, description, metadata,
                       access_key_id, secret_access_key_encrypted,
                       created_at, updated_at
                FROM storage_buckets
                WHERE id = %s
                """,
                (str(bucket_id),),
            )
            row = cursor.fetchone()
            if row:
                return self._row_to_bucket(row)
            return None

    def get_bucket_with_credentials(
        self, bucket_id: UUID
    ) -> Optional[StorageBucketWithCredentials]:
        """Get bucket with credentials (internal use only)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, bucket_name, endpoint, region, tiers, priority,
                       warehouse_prefix, status, is_default, description, metadata,
                       access_key_id, secret_access_key_encrypted,
                       created_at, updated_at
                FROM storage_buckets
                WHERE id = %s
                """,
                (str(bucket_id),),
            )
            row = cursor.fetchone()
            if row:
                bucket = self._row_to_bucket(row)
                return StorageBucketWithCredentials(
                    **bucket.model_dump(),
                    access_key_id=row.get("access_key_id"),
                    secret_access_key=self._decrypt_secret(row.get("secret_access_key_encrypted")),
                )
            return None

    def _format_tier_array(self, tiers: list) -> str:
        """Format tiers list as PostgreSQL array literal."""
        # Format as PostgreSQL array literal: ARRAY['bronze','silver']::storage_tier[]
        # Empty arrays need explicit type cast
        if not tiers:
            return "ARRAY[]::storage_tier[]"
        tier_values = ",".join(f"'{t.value}'::storage_tier" for t in tiers)
        return f"ARRAY[{tier_values}]"

    def create_bucket(
        self,
        bucket: StorageBucketCreate,
        actor: str = "system",
        actor_ip: Optional[str] = None,
    ) -> StorageBucket:
        """Create a new storage bucket."""
        with self._get_cursor() as cursor:
            # Build tier array expression for SQL
            tier_array_sql = self._format_tier_array(bucket.tiers)

            # Use string formatting for the array since psycopg2 can't handle enum arrays
            cursor.execute(
                f"""
                INSERT INTO storage_buckets (
                    name, bucket_name, endpoint, region, tiers, priority,
                    warehouse_prefix, is_default, description, metadata,
                    access_key_id, secret_access_key_encrypted
                )
                VALUES (%s, %s, %s, %s, {tier_array_sql}, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, name, bucket_name, endpoint, region, tiers, priority,
                          warehouse_prefix, status, is_default, description, metadata,
                          access_key_id, secret_access_key_encrypted,
                          created_at, updated_at
                """,
                (
                    bucket.name,
                    bucket.bucket_name,
                    bucket.endpoint,
                    bucket.region,
                    bucket.priority,
                    bucket.warehouse_prefix,
                    bucket.is_default,
                    bucket.description,
                    json.dumps(bucket.metadata),
                    bucket.access_key_id,
                    self._encrypt_secret(bucket.secret_access_key),
                ),
            )
            row = cursor.fetchone()
            created_bucket = self._row_to_bucket(row)

            # Save history
            self._save_history(
                cursor,
                created_bucket.id,
                1,
                "create",
                actor,
                new_config=self._bucket_to_dict(created_bucket),
            )

            # Log audit
            self._log_audit(
                cursor,
                bucket.bucket_name,
                "create",
                new_value=self._bucket_to_dict(created_bucket),
                actor=actor,
                actor_ip=actor_ip,
            )

            return created_bucket

    def update_bucket(
        self,
        bucket_id: UUID,
        update: StorageBucketUpdate,
        actor: str = "system",
        actor_ip: Optional[str] = None,
    ) -> Optional[StorageBucket]:
        """Update a storage bucket."""
        with self._get_cursor() as cursor:
            # Get current bucket
            current = self.get_bucket(bucket_id)
            if not current:
                return None

            old_config = self._bucket_to_dict(current)

            # Build dynamic update query
            updates = []
            params = []

            if update.name is not None:
                updates.append("name = %s")
                params.append(update.name)
            if update.tiers is not None:
                # Build tier array expression directly in SQL
                tier_array_sql = self._format_tier_array(update.tiers)
                updates.append(f"tiers = {tier_array_sql}")
            if update.priority is not None:
                updates.append("priority = %s")
                params.append(update.priority)
            if update.status is not None:
                updates.append("status = %s::bucket_status")
                params.append(update.status.value)
            if update.warehouse_prefix is not None:
                updates.append("warehouse_prefix = %s")
                params.append(update.warehouse_prefix)
            if update.is_default is not None:
                updates.append("is_default = %s")
                params.append(update.is_default)
            if update.description is not None:
                updates.append("description = %s")
                params.append(update.description)
            if update.metadata is not None:
                updates.append("metadata = %s")
                params.append(json.dumps(update.metadata))

            if not updates:
                return current

            params.append(str(bucket_id))
            cursor.execute(
                f"""
                UPDATE storage_buckets
                SET {", ".join(updates)}
                WHERE id = %s
                RETURNING id, name, bucket_name, endpoint, region, tiers, priority,
                          warehouse_prefix, status, is_default, description, metadata,
                          access_key_id, secret_access_key_encrypted,
                          created_at, updated_at
                """,
                params,
            )
            row = cursor.fetchone()
            updated_bucket = self._row_to_bucket(row)

            # Get version from history
            cursor.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 as next_version FROM storage_bucket_history WHERE bucket_id = %s",
                (str(bucket_id),),
            )
            next_version = cursor.fetchone()["next_version"]

            # Save history
            self._save_history(
                cursor,
                bucket_id,
                next_version,
                "update",
                actor,
                update.change_reason,
                old_config,
                self._bucket_to_dict(updated_bucket),
            )

            # Log audit
            self._log_audit(
                cursor,
                updated_bucket.bucket_name,
                "update",
                old_value=old_config,
                new_value=self._bucket_to_dict(updated_bucket),
                actor=actor,
                actor_ip=actor_ip,
                metadata={"reason": update.change_reason} if update.change_reason else None,
            )

            return updated_bucket

    def delete_bucket(
        self,
        bucket_id: UUID,
        actor: str = "system",
        actor_ip: Optional[str] = None,
    ) -> bool:
        """Delete a bucket (soft delete by setting status to disabled)."""
        with self._get_cursor() as cursor:
            # Get current bucket for audit
            current = self.get_bucket(bucket_id)
            if not current:
                return False

            # Check if it's the only active default bucket
            if current.is_default:
                cursor.execute(
                    """
                    SELECT COUNT(*) as count FROM storage_buckets
                    WHERE status = 'active' AND id != %s
                    """,
                    (str(bucket_id),),
                )
                if cursor.fetchone()["count"] == 0:
                    raise ValueError("Cannot delete the only active bucket")

            old_config = self._bucket_to_dict(current)

            # Soft delete
            cursor.execute(
                """
                UPDATE storage_buckets
                SET status = 'disabled', is_default = FALSE
                WHERE id = %s
                """,
                (str(bucket_id),),
            )

            # Get version from history
            cursor.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 as next_version FROM storage_bucket_history WHERE bucket_id = %s",
                (str(bucket_id),),
            )
            next_version = cursor.fetchone()["next_version"]

            # Save history
            self._save_history(
                cursor,
                bucket_id,
                next_version,
                "delete",
                actor,
                previous_config=old_config,
            )

            # Log audit
            self._log_audit(
                cursor,
                current.bucket_name,
                "delete",
                old_value=old_config,
                actor=actor,
                actor_ip=actor_ip,
            )

            return True

    # =========================================================================
    # Bucket Resolution
    # =========================================================================

    def resolve_bucket(
        self,
        namespace: str,
        tier: StorageTier,
    ) -> Optional[BucketResolution]:
        """Resolve the appropriate bucket for a namespace and tier."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM resolve_bucket_for_namespace(%s, %s::storage_tier)",
                (namespace, tier.value),
            )
            row = cursor.fetchone()
            if row and row["bucket_id"]:
                # Get credentials if needed
                creds = self.get_bucket_with_credentials(row["bucket_id"])
                return BucketResolution(
                    bucket_id=row["bucket_id"],
                    bucket_name=row["bucket_name"],
                    endpoint=row["endpoint"],
                    warehouse_prefix=row["warehouse_prefix"],
                    warehouse_path=f"s3://{row['bucket_name']}/{row['warehouse_prefix']}",
                    region=row["region"],
                    resolution_method=row["resolution_method"],
                    access_key_id=creds.access_key_id if creds else None,
                    secret_access_key=creds.secret_access_key if creds else None,
                )
            return None

    def get_bucket_for_tier(self, tier: StorageTier) -> Optional[BucketResolution]:
        """Get the primary bucket for a specific tier."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM get_bucket_for_tier(%s::storage_tier)",
                (tier.value,),
            )
            row = cursor.fetchone()
            if row and row["bucket_id"]:
                creds = self.get_bucket_with_credentials(row["bucket_id"])
                return BucketResolution(
                    bucket_id=row["bucket_id"],
                    bucket_name=row["bucket_name"],
                    endpoint=row["endpoint"],
                    warehouse_prefix=row["warehouse_prefix"],
                    warehouse_path=f"s3://{row['bucket_name']}/{row['warehouse_prefix']}",
                    region=row["region"],
                    resolution_method="tier",
                    access_key_id=creds.access_key_id if creds else None,
                    secret_access_key=creds.secret_access_key if creds else None,
                )
            return None

    def get_default_bucket(self) -> Optional[StorageBucket]:
        """Get the default fallback bucket."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, bucket_name, endpoint, region, tiers, priority,
                       warehouse_prefix, status, is_default, description, metadata,
                       access_key_id, secret_access_key_encrypted,
                       created_at, updated_at
                FROM storage_buckets
                WHERE is_default = TRUE AND status = 'active'
                LIMIT 1
                """
            )
            row = cursor.fetchone()
            if row:
                return self._row_to_bucket(row)
            return None

    # =========================================================================
    # Namespace Overrides
    # =========================================================================

    def list_overrides(self) -> list[NamespaceBucketOverride]:
        """List all namespace bucket overrides."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT nbo.id, nbo.namespace_pattern, nbo.bucket_id, nbo.priority,
                       nbo.description, nbo.created_at, sb.bucket_name
                FROM namespace_bucket_overrides nbo
                JOIN storage_buckets sb ON sb.id = nbo.bucket_id
                ORDER BY nbo.priority ASC, nbo.namespace_pattern ASC
                """
            )
            rows = cursor.fetchall()
            return [
                NamespaceBucketOverride(
                    id=row["id"],
                    namespace_pattern=row["namespace_pattern"],
                    bucket_id=row["bucket_id"],
                    bucket_name=row["bucket_name"],
                    priority=row["priority"],
                    description=row["description"],
                    created_at=row["created_at"],
                )
                for row in rows
            ]

    def create_override(
        self,
        override: NamespaceBucketOverrideCreate,
        actor: str = "system",
        actor_ip: Optional[str] = None,
    ) -> NamespaceBucketOverride:
        """Create a namespace bucket override."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO namespace_bucket_overrides (namespace_pattern, bucket_id, priority, description)
                VALUES (%s, %s, %s, %s)
                RETURNING id, namespace_pattern, bucket_id, priority, description, created_at
                """,
                (
                    override.namespace_pattern,
                    str(override.bucket_id),
                    override.priority,
                    override.description,
                ),
            )
            row = cursor.fetchone()

            # Get bucket name
            cursor.execute(
                "SELECT bucket_name FROM storage_buckets WHERE id = %s",
                (str(override.bucket_id),),
            )
            bucket_row = cursor.fetchone()

            # Log audit
            self._log_audit(
                cursor,
                override.namespace_pattern,
                "create",
                new_value={
                    "namespace_pattern": override.namespace_pattern,
                    "bucket_id": str(override.bucket_id),
                    "priority": override.priority,
                },
                actor=actor,
                actor_ip=actor_ip,
                metadata={"entity_type": "namespace_override"},
            )

            return NamespaceBucketOverride(
                id=row["id"],
                namespace_pattern=row["namespace_pattern"],
                bucket_id=row["bucket_id"],
                bucket_name=bucket_row["bucket_name"] if bucket_row else None,
                priority=row["priority"],
                description=row["description"],
                created_at=row["created_at"],
            )

    def delete_override(
        self,
        override_id: int,
        actor: str = "system",
        actor_ip: Optional[str] = None,
    ) -> bool:
        """Delete a namespace override."""
        with self._get_cursor() as cursor:
            # Get current for audit
            cursor.execute(
                "SELECT namespace_pattern, bucket_id, priority FROM namespace_bucket_overrides WHERE id = %s",
                (override_id,),
            )
            current = cursor.fetchone()
            if not current:
                return False

            cursor.execute(
                "DELETE FROM namespace_bucket_overrides WHERE id = %s",
                (override_id,),
            )

            # Log audit
            self._log_audit(
                cursor,
                current["namespace_pattern"],
                "delete",
                old_value={
                    "namespace_pattern": current["namespace_pattern"],
                    "bucket_id": str(current["bucket_id"]),
                    "priority": current["priority"],
                },
                actor=actor,
                actor_ip=actor_ip,
                metadata={"entity_type": "namespace_override"},
            )

            return True

    # =========================================================================
    # History
    # =========================================================================

    def get_bucket_history(
        self,
        bucket_id: UUID,
        limit: int = 50,
    ) -> list[StorageBucketHistoryItem]:
        """Get change history for a bucket."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, bucket_id, version, change_type, changed_by, changed_at,
                       change_reason, previous_config, new_config
                FROM storage_bucket_history
                WHERE bucket_id = %s
                ORDER BY version DESC
                LIMIT %s
                """,
                (str(bucket_id), limit),
            )
            rows = cursor.fetchall()
            return [
                StorageBucketHistoryItem(
                    id=row["id"],
                    bucket_id=row["bucket_id"],
                    version=row["version"],
                    change_type=row["change_type"],
                    changed_by=row["changed_by"],
                    changed_at=row["changed_at"],
                    change_reason=row["change_reason"],
                    previous_config=row["previous_config"],
                    new_config=row["new_config"],
                )
                for row in rows
            ]

    # =========================================================================
    # Connectivity Testing
    # =========================================================================

    def test_bucket_connectivity(self, bucket_id: UUID) -> BucketConnectivityTestResult:
        """Test S3 connectivity for a bucket."""
        bucket = self.get_bucket_with_credentials(bucket_id)
        if not bucket:
            return BucketConnectivityTestResult(
                success=False,
                message="Bucket not found",
            )

        try:
            import boto3
            from botocore.config import Config as BotoConfig
            from botocore.exceptions import ClientError

            # Get credentials (use bucket-specific or fall back to env)
            import os

            access_key = bucket.access_key_id or os.getenv("S3_ACCESS_KEY", "")
            secret_key = bucket.secret_access_key or os.getenv("S3_SECRET_KEY", "")

            start_time = time.time()

            s3_client = boto3.client(
                "s3",
                endpoint_url=bucket.endpoint,
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
                region_name=bucket.region,
                config=BotoConfig(
                    connect_timeout=5,
                    read_timeout=10,
                    retries={"max_attempts": 1},
                ),
            )

            # Test if bucket exists
            try:
                s3_client.head_bucket(Bucket=bucket.bucket_name)
                bucket_exists = True
            except ClientError as e:
                error_code = e.response.get("Error", {}).get("Code", "")
                if error_code == "404":
                    bucket_exists = False
                else:
                    raise

            latency_ms = (time.time() - start_time) * 1000

            # Test read access (list objects)
            can_read = False
            if bucket_exists:
                try:
                    s3_client.list_objects_v2(Bucket=bucket.bucket_name, MaxKeys=1)
                    can_read = True
                except ClientError:
                    pass

            # Test write access (only if bucket exists)
            can_write = False
            if bucket_exists:
                try:
                    test_key = f"{bucket.warehouse_prefix}/.catalyst-test"
                    s3_client.put_object(
                        Bucket=bucket.bucket_name,
                        Key=test_key,
                        Body=b"test",
                    )
                    s3_client.delete_object(Bucket=bucket.bucket_name, Key=test_key)
                    can_write = True
                except ClientError:
                    pass

            return BucketConnectivityTestResult(
                success=bucket_exists and can_read,
                message="Connectivity test successful" if bucket_exists else "Bucket does not exist",
                latency_ms=round(latency_ms, 2),
                bucket_exists=bucket_exists,
                can_read=can_read,
                can_write=can_write,
            )

        except Exception as e:
            # Sanitize error message to prevent credential leaks
            error_msg = str(e)
            if access_key and access_key in error_msg:
                error_msg = error_msg.replace(access_key, "[REDACTED]")
            if secret_key and secret_key in error_msg:
                error_msg = error_msg.replace(secret_key, "[REDACTED]")
            return BucketConnectivityTestResult(
                success=False,
                message=f"Connectivity test failed: {error_msg}",
            )

    # =========================================================================
    # Utility
    # =========================================================================

    def get_tier_coverage(self) -> dict[str, bool]:
        """Check which tiers have active buckets configured."""
        with self._get_cursor() as cursor:
            result = {tier.value: False for tier in StorageTier}

            cursor.execute(
                """
                SELECT DISTINCT unnest(tiers) as tier
                FROM storage_buckets
                WHERE status = 'active'
                """
            )
            for row in cursor.fetchall():
                result[row["tier"]] = True

            return result

    def health_check(self) -> bool:
        """Check if database is accessible."""
        try:
            with self._get_cursor() as cursor:
                cursor.execute("SELECT 1")
                return True
        except Exception:
            return False
