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
from typing import Any, Iterator, Optional
from uuid import UUID

from psycopg2.extras import RealDictCursor

from core.base_repository import BaseRepository
from core.valkey_client import get_valkey_client
from models.storage import (
    BrowseBucketResponse,
    BucketConnectivityTestResult,
    BucketFolder,
    BucketMetrics,
    BucketObject,
    BucketResolution,
    BucketStatus,
    FormattedSize,
    LogsStorageConfig,
    NamespaceBucketOverride,
    NamespaceBucketOverrideCreate,
    StorageBucket,
    StorageBucketCreate,
    StorageBucketHistoryItem,
    StorageBucketUpdate,
    StorageBucketWithCredentials,
    StorageCategory,
    StorageTier,
    UnstructuredStorageConfig,
)

logger = logging.getLogger(__name__)

# Cache key prefixes and TTL
CACHE_PREFIX = "storage:bucket"
CACHE_TTL_SECONDS = 300  # 5 minutes


class StorageRepository(BaseRepository):
    """Repository for storage bucket CRUD operations with tier-based routing."""

    def __init__(self, connection_string: str):
        """Initialize the repository with a PostgreSQL connection string.

        Args:
            connection_string: PostgreSQL connection string
        """
        super().__init__(connection_string)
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

    # =========================================================================
    # Cache Helpers
    # =========================================================================

    def _cache_key_resolve(self, namespace: str, tier: str) -> str:
        """Generate cache key for bucket resolution."""
        return f"{CACHE_PREFIX}:resolve:{namespace}:{tier}"

    def _cache_key_tier(self, tier: str) -> str:
        """Generate cache key for tier-based bucket lookup."""
        return f"{CACHE_PREFIX}:tier:{tier}"

    def _get_cached_resolution(self, cache_key: str) -> Optional[BucketResolution]:
        """Retrieve cached bucket resolution from Valkey.

        Returns None if cache miss or Valkey unavailable (graceful degradation).
        """
        try:
            valkey = get_valkey_client()
            if not valkey.is_available():
                return None

            cached = valkey.get(cache_key)
            if cached:
                data = json.loads(cached)
                logger.debug(f"Cache hit for {cache_key}")
                return BucketResolution(**data)
        except Exception as e:
            logger.warning(f"Cache read error for {cache_key}: {e}")
        return None

    def _cache_resolution(
        self,
        cache_key: str,
        resolution: BucketResolution,
        ttl: int = CACHE_TTL_SECONDS,
    ) -> None:
        """Cache bucket resolution in Valkey.

        Silently fails if Valkey unavailable (graceful degradation).
        """
        try:
            valkey = get_valkey_client()
            if not valkey.is_available():
                return

            # Serialize to JSON, converting UUID to string
            data = resolution.model_dump()
            data["bucket_id"] = str(data["bucket_id"])
            valkey.set(cache_key, json.dumps(data), ex=ttl)
            logger.debug(f"Cached resolution for {cache_key} (TTL={ttl}s)")
        except Exception as e:
            logger.warning(f"Cache write error for {cache_key}: {e}")

    def _invalidate_bucket_cache(self) -> None:
        """Invalidate all bucket-related cache entries.

        Called after any bucket CRUD operation to ensure cache consistency.
        Uses pattern matching to clear all storage:bucket:* keys.
        """
        try:
            valkey = get_valkey_client()
            if not valkey.is_available():
                return

            client = valkey.client
            if client is None:
                return

            # Find and delete all bucket cache keys
            # Using SCAN to avoid blocking on large keyspaces
            cursor = 0
            deleted_count = 0
            pattern = f"{CACHE_PREFIX}:*"

            while True:
                cursor, keys = client.scan(cursor=cursor, match=pattern, count=100)
                if keys:
                    deleted_count += client.delete(*keys)
                if cursor == 0:
                    break

            if deleted_count > 0:
                logger.info(f"Invalidated {deleted_count} bucket cache entries")
        except Exception as e:
            logger.warning(f"Cache invalidation error: {e}")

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
            category=StorageCategory(row.get("category", "iceberg")),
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
            "category": bucket.category.value,
            "status": bucket.status.value,
            "is_default": bucket.is_default,
            "description": bucket.description,
        }

    # =========================================================================
    # Bucket CRUD
    # =========================================================================

    def list_buckets(
        self,
        include_disabled: bool = False,
        category: Optional[StorageCategory] = None,
    ) -> list[StorageBucket]:
        """List storage buckets, optionally filtered by category."""
        with self._get_cursor() as cursor:
            conditions = []
            params: list = []

            if not include_disabled:
                conditions.append("status != 'disabled'")

            if category is not None:
                conditions.append("category = %s")
                params.append(category.value)

            where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

            cursor.execute(
                f"""
                SELECT id, name, bucket_name, endpoint, region, tiers, priority,
                       warehouse_prefix, status, is_default, description, metadata,
                       access_key_id, secret_access_key_encrypted,
                       category, created_at, updated_at
                FROM storage_buckets
                {where_clause}
                ORDER BY priority ASC, name ASC
                """,
                params if params else None,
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
                       category, created_at, updated_at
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
                       category, created_at, updated_at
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
                    access_key_id, secret_access_key_encrypted, category
                )
                VALUES (%s, %s, %s, %s, {tier_array_sql}, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, name, bucket_name, endpoint, region, tiers, priority,
                          warehouse_prefix, status, is_default, description, metadata,
                          access_key_id, secret_access_key_encrypted,
                          category, created_at, updated_at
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
                    bucket.category.value,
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

            # Invalidate bucket cache
            self._invalidate_bucket_cache()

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
                          category, created_at, updated_at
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

            # Invalidate bucket cache
            self._invalidate_bucket_cache()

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

            # Invalidate bucket cache
            self._invalidate_bucket_cache()

            return True

    # =========================================================================
    # Bucket Resolution
    # =========================================================================

    def resolve_bucket(
        self,
        namespace: str,
        tier: StorageTier,
    ) -> Optional[BucketResolution]:
        """Resolve the appropriate bucket for a namespace and tier.

        Uses Valkey cache with graceful degradation to database if cache unavailable.
        """
        # Check cache first
        cache_key = self._cache_key_resolve(namespace, tier.value)
        cached = self._get_cached_resolution(cache_key)
        if cached:
            return cached

        # Cache miss - query database
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM resolve_bucket_for_namespace(%s, %s::storage_tier)",
                (namespace, tier.value),
            )
            row = cursor.fetchone()
            if row and row["bucket_id"]:
                # Get credentials if needed
                creds = self.get_bucket_with_credentials(row["bucket_id"])
                resolution = BucketResolution(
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
                # Cache the result
                self._cache_resolution(cache_key, resolution)
                return resolution
            return None

    def get_bucket_for_tier(self, tier: StorageTier) -> Optional[BucketResolution]:
        """Get the primary bucket for a specific tier.

        Uses Valkey cache with graceful degradation to database if cache unavailable.
        """
        # Check cache first
        cache_key = self._cache_key_tier(tier.value)
        cached = self._get_cached_resolution(cache_key)
        if cached:
            return cached

        # Cache miss - query database
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM get_bucket_for_tier(%s::storage_tier)",
                (tier.value,),
            )
            row = cursor.fetchone()
            if row and row["bucket_id"]:
                creds = self.get_bucket_with_credentials(row["bucket_id"])
                resolution = BucketResolution(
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
                # Cache the result
                self._cache_resolution(cache_key, resolution)
                return resolution
            return None

    def get_default_bucket(self) -> Optional[StorageBucket]:
        """Get the default fallback bucket."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, name, bucket_name, endpoint, region, tiers, priority,
                       warehouse_prefix, status, is_default, description, metadata,
                       access_key_id, secret_access_key_encrypted,
                       category, created_at, updated_at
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

            # Invalidate bucket cache (overrides affect resolution)
            self._invalidate_bucket_cache()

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

            # Invalidate bucket cache (overrides affect resolution)
            self._invalidate_bucket_cache()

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

            # Require bucket-specific credentials - no env fallback
            access_key = bucket.access_key_id
            secret_key = bucket.secret_access_key

            if not access_key or not secret_key:
                logger.warning(
                    f"Bucket '{bucket.name}' (id={bucket_id}) has no credentials configured. "
                    "Set access_key_id and secret_access_key in the bucket configuration."
                )
                return BucketConnectivityTestResult(
                    success=False,
                    message="Bucket credentials not configured. Please set access_key_id and secret_access_key.",
                )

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

    # =========================================================================
    # Category-Specific Config
    # =========================================================================

    def get_logs_config(self) -> LogsStorageConfig:
        """Get workload logs storage configuration."""
        buckets = self.list_buckets(category=StorageCategory.LOGS)
        if not buckets:
            return LogsStorageConfig(configured=False)

        bucket = buckets[0]
        meta = bucket.metadata or {}
        return LogsStorageConfig(
            configured=True,
            bucket_id=bucket.id,
            bucket_name=bucket.bucket_name,
            retention_days=meta.get("retention_days", 90),
            log_format=meta.get("log_format", "jsonl"),
            compression=meta.get("compression", "gzip"),
            partition_by=meta.get("partition_by", "date"),
            sources=meta.get("sources", {
                "scheduled_jobs": True,
                "reactor_workloads": True,
                "function_executions": True,
                "pipeline_runs": False,
            }),
        )

    def get_unstructured_config(self) -> UnstructuredStorageConfig:
        """Get unstructured data storage configuration."""
        buckets = self.list_buckets(category=StorageCategory.UNSTRUCTURED)
        if not buckets:
            return UnstructuredStorageConfig(configured=False)

        bucket = buckets[0]
        meta = bucket.metadata or {}
        return UnstructuredStorageConfig(
            configured=True,
            bucket_id=bucket.id,
            bucket_name=bucket.bucket_name,
            max_file_size_mb=meta.get("max_file_size_mb", 500),
            allowed_extensions=meta.get(
                "allowed_extensions",
                ["pdf", "csv", "json", "png", "jpg", "parquet", "zip"],
            ),
            public_read=meta.get("public_read", False),
        )

    def update_category_config(
        self,
        bucket_id: UUID,
        metadata_updates: dict,
        actor: str = "system",
        actor_ip: Optional[str] = None,
    ) -> Optional[StorageBucket]:
        """Update category-specific settings stored in the metadata JSONB column."""
        bucket = self.get_bucket(bucket_id)
        if not bucket:
            return None

        merged = {**(bucket.metadata or {}), **metadata_updates}
        return self.update_bucket(
            bucket_id,
            StorageBucketUpdate(metadata=merged, change_reason="Update category settings"),
            actor=actor,
            actor_ip=actor_ip,
        )

    # =========================================================================
    # S3 File Browser
    # =========================================================================

    @staticmethod
    def _format_bytes(size_bytes: int) -> FormattedSize:
        """Convert bytes to human-readable format."""
        if size_bytes == 0:
            return FormattedSize(value=0, unit="B", formatted="0 B")

        units = ["B", "KB", "MB", "GB", "TB", "PB"]
        unit_index = 0
        size = float(size_bytes)

        while size >= 1024 and unit_index < len(units) - 1:
            size /= 1024
            unit_index += 1

        # Format with appropriate precision
        if unit_index == 0:
            formatted = f"{int(size)} {units[unit_index]}"
        else:
            formatted = f"{size:.2f} {units[unit_index]}"

        return FormattedSize(value=round(size, 2), unit=units[unit_index], formatted=formatted)

    @staticmethod
    def _build_full_prefix(warehouse_prefix: str, user_prefix: str) -> str:
        """Combine warehouse prefix with user navigation prefix."""
        if not warehouse_prefix:
            return user_prefix
        base = warehouse_prefix.rstrip("/")
        if not user_prefix:
            return f"{base}/"
        return f"{base}/{user_prefix.lstrip('/')}"

    @staticmethod
    def _strip_warehouse_prefix(full_prefix: str, warehouse_prefix: str) -> str:
        """Remove warehouse prefix from a full S3 prefix to get user-visible path."""
        if not warehouse_prefix:
            return full_prefix
        base = warehouse_prefix.rstrip("/") + "/"
        if full_prefix.startswith(base):
            return full_prefix[len(base) :]
        return full_prefix

    def _parse_common_prefixes(
        self,
        response: dict,
        warehouse_prefix: str,
    ) -> list[BucketFolder]:
        """Extract folder names from S3 CommonPrefixes."""
        folders = []
        for cp in response.get("CommonPrefixes", []):
            full_prefix = cp["Prefix"]
            # Remove warehouse prefix to get user-visible prefix
            visible_prefix = self._strip_warehouse_prefix(full_prefix, warehouse_prefix)
            # Extract display name (last folder segment)
            name = visible_prefix.rstrip("/").split("/")[-1]
            if name:  # Skip empty names
                folders.append(BucketFolder(name=name, prefix=visible_prefix))
        return folders

    def _parse_contents(
        self,
        response: dict,
        warehouse_prefix: str,
    ) -> list[BucketObject]:
        """Extract object details from S3 Contents."""
        objects = []
        for obj in response.get("Contents", []):
            full_key = obj["Key"]
            # Remove warehouse prefix from key for display
            visible_key = self._strip_warehouse_prefix(full_key, warehouse_prefix)
            name = visible_key.split("/")[-1]
            # Skip "folder" objects (zero-byte keys ending in / or empty names)
            if not name or full_key.endswith("/"):
                continue
            objects.append(
                BucketObject(
                    key=visible_key,
                    name=name,
                    size=obj["Size"],
                    size_formatted=self._format_bytes(obj["Size"]),
                    last_modified=obj["LastModified"],
                    etag=obj["ETag"].strip('"'),
                    storage_class=obj.get("StorageClass", "STANDARD"),
                )
            )
        return objects

    def _get_bucket_metrics_quick(self, bucket: StorageBucketWithCredentials) -> BucketMetrics:
        """Get bucket metrics without full enumeration (uses cached/quick stats)."""
        # For now, return placeholder metrics
        # A full implementation would cache these or use S3 inventory
        return BucketMetrics(
            total_bytes=0,
            total_objects=0,
            size=self._format_bytes(0),
            tiers=bucket.tiers,
            status=bucket.status,
        )

    def browse_bucket(
        self,
        bucket_id: UUID,
        prefix: str = "",
        delimiter: str = "/",
        max_keys: int = 100,
        continuation_token: Optional[str] = None,
    ) -> Optional[BrowseBucketResponse]:
        """Browse contents of an S3 bucket.

        Args:
            bucket_id: The storage bucket configuration ID
            prefix: S3 prefix to list (folder path), relative to warehouse_prefix
            delimiter: Hierarchy delimiter (default: "/")
            max_keys: Items per page (1-1000)
            continuation_token: Pagination token from previous response

        Returns:
            BrowseBucketResponse with folders and objects, or None if bucket not found
        """
        import boto3
        from botocore.config import Config as BotoConfig
        from botocore.exceptions import ClientError

        # Get bucket with credentials
        bucket = self.get_bucket_with_credentials(bucket_id)
        if not bucket:
            return None

        # Require bucket-specific credentials - no env fallback
        access_key = bucket.access_key_id
        secret_key = bucket.secret_access_key

        if not access_key or not secret_key:
            logger.warning(
                f"Bucket '{bucket.name}' (id={bucket_id}) has no credentials configured. "
                "Set access_key_id and secret_access_key in the bucket configuration."
            )
            raise ValueError(
                f"Bucket '{bucket.name}' has no credentials configured. "
                "Please set access_key_id and secret_access_key in the bucket configuration."
            )

        # Create S3 client
        s3_client = boto3.client(
            "s3",
            endpoint_url=bucket.endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=bucket.region,
            config=BotoConfig(
                connect_timeout=5,
                read_timeout=30,
                retries={"max_attempts": 2},
            ),
        )

        # Build full prefix including warehouse prefix
        full_prefix = self._build_full_prefix(bucket.warehouse_prefix, prefix)

        # Validate prefix doesn't try path traversal
        if ".." in prefix:
            raise ValueError("Invalid prefix: path traversal not allowed")

        # Build request parameters
        params = {
            "Bucket": bucket.bucket_name,
            "Prefix": full_prefix,
            "Delimiter": delimiter,
            "MaxKeys": max_keys,
        }
        if continuation_token:
            params["ContinuationToken"] = continuation_token

        try:
            response = s3_client.list_objects_v2(**params)
        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "")
            error_message = e.response.get("Error", {}).get("Message", str(e))
            if error_code == "AccessDenied":
                raise PermissionError(f"Access denied to bucket: {error_message}")
            raise RuntimeError(f"S3 error: {error_code} - {error_message}")

        # Parse folders and objects
        folders = self._parse_common_prefixes(response, bucket.warehouse_prefix)
        objects = self._parse_contents(response, bucket.warehouse_prefix)

        # Get bucket metrics (quick version)
        metrics = self._get_bucket_metrics_quick(bucket)

        return BrowseBucketResponse(
            bucket_id=str(bucket_id),
            bucket_name=bucket.bucket_name,
            display_name=bucket.name,
            prefix=prefix,
            metrics=metrics,
            folders=folders,
            objects=objects,
            is_truncated=response.get("IsTruncated", False),
            next_continuation_token=response.get("NextContinuationToken"),
            key_count=response.get("KeyCount", 0),
        )

    def iter_iceberg_tables(
        self, bucket_id: UUID
    ) -> Iterator[dict[str, Any]]:
        """Walk the warehouse prefix hierarchically and yield Iceberg tables.

        Uses ``Delimiter="/"`` to list only immediate subfolders at each level,
        so data/ directories (with potentially millions of parquet files) are
        skipped entirely. Only ``metadata/`` directories are opened with a
        recursive listing — typically a handful of files each.

        Yields event dicts:

        - ``{"type": "progress", "prefixes_listed": <int>, "tables_found": <int>}``
          after each listed prefix.
        - ``{"type": "table", "data": {namespace, table_name, metadata_location,
          size_bytes, last_modified}}`` when a table's current metadata is
          resolved.
        - ``{"type": "done", "total_discovered": <int>, "scanned": <int>}`` at the
          end (``scanned`` = prefixes listed, kept for UI backwards compatibility).
        """
        import boto3
        from botocore.config import Config as BotoConfig
        from botocore.exceptions import ClientError

        bucket = self.get_bucket_with_credentials(bucket_id)
        if not bucket:
            raise ValueError(f"Bucket not found: {bucket_id}")
        access_key = bucket.access_key_id
        secret_key = bucket.secret_access_key
        if not access_key or not secret_key:
            raise ValueError(f"Bucket '{bucket.name}' has no credentials configured.")

        s3_client = boto3.client(
            "s3",
            endpoint_url=bucket.endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=bucket.region,
            config=BotoConfig(
                connect_timeout=10,
                read_timeout=60,
                retries={"max_attempts": 3, "mode": "standard"},
            ),
        )

        warehouse_prefix = (bucket.warehouse_prefix or "").strip("/")
        root_prefix = f"{warehouse_prefix}/" if warehouse_prefix else ""
        # Max nesting depth safety net (catalog.namespace paths are typically 1–3 deep)
        max_depth = 8
        # Per-table time budget when searching metadata/ for the latest .metadata.json.
        # Some tables have tens of thousands of snapshots; MinIO paginates at
        # ~100 keys/sec, so a hard page cap keeps a single outlier table from
        # blocking the whole scan. If we exceed the budget we emit whatever
        # latest we have and mark it partial.
        per_table_max_pages = int(os.getenv("ICEBERG_SCAN_METADATA_MAX_PAGES", "40"))
        per_table_deadline_s = float(os.getenv("ICEBERG_SCAN_METADATA_BUDGET_S", "25"))
        metadata_page_size = int(os.getenv("ICEBERG_SCAN_METADATA_PAGE_SIZE", "500"))

        def list_subfolders(prefix: str) -> list[str]:
            """Return immediate subfolders (CommonPrefixes) under ``prefix``."""
            subfolders: list[str] = []
            paginator = s3_client.get_paginator("list_objects_v2")
            for page in paginator.paginate(
                Bucket=bucket.bucket_name,
                Prefix=prefix,
                Delimiter="/",
                PaginationConfig={"PageSize": 1000},
            ):
                for cp in page.get("CommonPrefixes") or []:
                    subfolders.append(cp["Prefix"])
            return subfolders

        def find_latest_metadata(
            metadata_prefix: str,
        ) -> tuple[Optional[tuple[str, int, Any]], bool]:
            """Stream-track the latest ``*.metadata.json`` file at the top of a
            ``metadata/`` directory. Returns ``(latest, partial)`` where
            ``latest`` is ``(key, size, last_modified)`` or ``None``, and
            ``partial`` is True if we bailed out before exhausting the directory.
            Bounded by ``per_table_max_pages`` and ``per_table_deadline_s``.
            """
            latest: Optional[tuple[str, int, Any]] = None
            partial = False
            started = time.time()
            pages_read = 0
            token: Optional[str] = None
            while True:
                if pages_read >= per_table_max_pages:
                    partial = True
                    break
                if time.time() - started > per_table_deadline_s:
                    partial = True
                    break
                kwargs = {
                    "Bucket": bucket.bucket_name,
                    "Prefix": metadata_prefix,
                    "MaxKeys": metadata_page_size,
                }
                if token:
                    kwargs["ContinuationToken"] = token
                resp = s3_client.list_objects_v2(**kwargs)
                pages_read += 1
                for obj in resp.get("Contents") or []:
                    key = obj["Key"]
                    if not key.endswith(".metadata.json"):
                        continue
                    tail = key[len(metadata_prefix):]
                    if "/" in tail:
                        continue
                    # Iceberg metadata.json files use zero-padded sequence
                    # prefixes (e.g. 00042-<uuid>.metadata.json). Lexicographic
                    # max corresponds to the newest snapshot. Tie-break on
                    # LastModified for non-standard naming.
                    cand = (key, obj.get("Size", 0), obj.get("LastModified"))
                    if latest is None or cand[0] > latest[0] or (
                        cand[0] == latest[0] and (cand[2] or 0) > (latest[2] or 0)
                    ):
                        latest = cand
                if not resp.get("IsTruncated"):
                    break
                token = resp.get("NextContinuationToken")
                if not token:
                    break
            return latest, partial

        def finalize(
            metadata_prefix: str,
            latest: Optional[tuple[str, int, Any]],
            partial: bool,
        ) -> Optional[dict[str, Any]]:
            if latest is None:
                return None
            latest_key, size_bytes, last_modified = latest
            logical = metadata_prefix
            if root_prefix and logical.startswith(root_prefix):
                logical = logical[len(root_prefix):]
            logical_parts = logical.rstrip("/").split("/")
            if logical_parts and logical_parts[-1] == "metadata":
                logical_parts = logical_parts[:-1]
            if len(logical_parts) < 2:
                return None
            return {
                "namespace": ".".join(logical_parts[:-1]),
                "table_name": logical_parts[-1],
                "metadata_location": f"s3://{bucket.bucket_name}/{latest_key}",
                "size_bytes": size_bytes,
                "last_modified": last_modified,
                "metadata_scan_partial": partial,
            }

        prefixes_listed = 0
        tables_found = 0
        # BFS queue of (prefix, depth)
        queue: list[tuple[str, int]] = [(root_prefix, 0)]

        try:
            while queue:
                prefix, depth = queue.pop(0)
                try:
                    subfolders = list_subfolders(prefix)
                except ClientError as e:
                    error_code = e.response.get("Error", {}).get("Code", "")
                    error_message = e.response.get("Error", {}).get("Message", str(e))
                    if error_code == "AccessDenied":
                        raise PermissionError(f"Access denied to bucket: {error_message}")
                    raise RuntimeError(f"S3 error: {error_code} - {error_message}")

                prefixes_listed += 1
                yield {
                    "type": "progress",
                    "prefixes_listed": prefixes_listed,
                    "scanned": prefixes_listed,
                    "tables_found": tables_found,
                }

                metadata_subfolder = None
                for sf in subfolders:
                    tail = sf.rstrip("/").rsplit("/", 1)[-1]
                    if tail == "metadata":
                        metadata_subfolder = sf
                        break

                if metadata_subfolder is not None:
                    # This prefix is a table directory. Stream-track the latest
                    # metadata.json without holding the full list in memory —
                    # some tables (long-running ingestion jobs) have tens of
                    # thousands of snapshots.
                    latest, partial = find_latest_metadata(metadata_subfolder)
                    finalized = finalize(metadata_subfolder, latest, partial)
                    if finalized is not None:
                        tables_found += 1
                        yield {"type": "table", "data": finalized}
                    # Don't descend into data/, metadata/, or any other siblings
                    continue

                if depth >= max_depth:
                    continue

                # Recurse into subfolders, skipping internal Iceberg dirs that
                # never host catalog tables.
                for sf in subfolders:
                    tail = sf.rstrip("/").rsplit("/", 1)[-1]
                    if tail in ("data", "metadata"):
                        continue
                    queue.append((sf, depth + 1))
        except (PermissionError, RuntimeError):
            raise
        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "")
            error_message = e.response.get("Error", {}).get("Message", str(e))
            if error_code == "AccessDenied":
                raise PermissionError(f"Access denied to bucket: {error_message}")
            raise RuntimeError(f"S3 error: {error_code} - {error_message}")

        yield {
            "type": "done",
            "total_discovered": tables_found,
            "scanned": prefixes_listed,
        }

    def scan_for_iceberg_tables(self, bucket_id: UUID) -> list[dict[str, Any]]:
        """Non-streaming convenience wrapper around ``iter_iceberg_tables``.

        Returns a sorted list of discovered tables. See ``iter_iceberg_tables``
        for the walk strategy.
        """
        discovered: list[dict[str, Any]] = []
        for event in self.iter_iceberg_tables(bucket_id):
            if event["type"] == "table":
                discovered.append(event["data"])
        discovered.sort(key=lambda d: (d["namespace"], d["table_name"]))
        return discovered

