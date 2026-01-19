"""Configuration repository for database-backed configuration management."""

import json
import logging
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Generator, Optional

import psycopg2
from psycopg2.extras import RealDictCursor

from models.config import (
    AuditLogItem,
    ConfigCreate,
    ConfigHistoryItem,
    ConfigItem,
    ConfigUpdate,
    FeatureFlag,
    FeatureFlagCreate,
    FeatureFlagUpdate,
)

logger = logging.getLogger(__name__)


class ConfigRepository:
    """Repository for configuration CRUD operations with versioning and audit logging."""

    def __init__(self, connection_string: str):
        """Initialize the repository with a PostgreSQL connection string.

        Args:
            connection_string: PostgreSQL connection string (e.g., postgresql://user:pass@host:port/db)
        """
        self._connection_string = connection_string
        self._connection: Optional[psycopg2.extensions.connection] = None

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
        entity_type: str,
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
                entity_type,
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
        config_key: str,
        config_value: Any,
        version: int,
        environment: str,
        change_type: str,
        changed_by: str = "system",
        change_reason: Optional[str] = None,
        previous_value: Any = None,
    ) -> None:
        """Save a configuration history entry."""
        cursor.execute(
            """
            INSERT INTO config_history (config_key, config_value, version, environment, change_type, changed_by, change_reason, previous_value)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                config_key,
                json.dumps(config_value),
                version,
                environment,
                change_type,
                changed_by,
                change_reason,
                json.dumps(previous_value) if previous_value is not None else None,
            ),
        )

    # =========================================================================
    # Configuration CRUD
    # =========================================================================

    def get(self, key: str, environment: str = "production") -> Optional[ConfigItem]:
        """Get a configuration by key and environment."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, config_key, config_value, environment, version, description, is_secret, created_at, updated_at
                FROM app_config
                WHERE config_key = %s AND environment = %s
                """,
                (key, environment),
            )
            row = cursor.fetchone()
            if row:
                return ConfigItem(
                    id=row["id"],
                    config_key=row["config_key"],
                    config_value=row["config_value"],
                    environment=row["environment"],
                    version=row["version"],
                    description=row["description"],
                    is_secret=row["is_secret"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
            return None

    def get_all(self, environment: str = "production") -> list[ConfigItem]:
        """Get all configurations for an environment."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, config_key, config_value, environment, version, description, is_secret, created_at, updated_at
                FROM app_config
                WHERE environment = %s
                ORDER BY config_key
                """,
                (environment,),
            )
            rows = cursor.fetchall()
            return [
                ConfigItem(
                    id=row["id"],
                    config_key=row["config_key"],
                    config_value=row["config_value"],
                    environment=row["environment"],
                    version=row["version"],
                    description=row["description"],
                    is_secret=row["is_secret"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
                for row in rows
            ]

    def create(
        self,
        config: ConfigCreate,
        actor: str = "system",
        actor_ip: Optional[str] = None,
    ) -> ConfigItem:
        """Create a new configuration."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO app_config (config_key, config_value, environment, description, is_secret)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, config_key, config_value, environment, version, description, is_secret, created_at, updated_at
                """,
                (
                    config.config_key,
                    json.dumps(config.config_value),
                    config.environment,
                    config.description,
                    config.is_secret,
                ),
            )
            row = cursor.fetchone()

            # Save history
            self._save_history(
                cursor,
                config.config_key,
                config.config_value,
                row["version"],
                config.environment,
                "create",
                actor,
            )

            # Log audit
            self._log_audit(
                cursor,
                "config",
                config.config_key,
                "create",
                new_value=config.config_value,
                actor=actor,
                actor_ip=actor_ip,
            )

            return ConfigItem(
                id=row["id"],
                config_key=row["config_key"],
                config_value=row["config_value"],
                environment=row["environment"],
                version=row["version"],
                description=row["description"],
                is_secret=row["is_secret"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def update(
        self,
        key: str,
        update: ConfigUpdate,
        environment: str = "production",
        actor: str = "system",
        actor_ip: Optional[str] = None,
    ) -> Optional[ConfigItem]:
        """Update an existing configuration."""
        with self._get_cursor() as cursor:
            # Get current value for history
            cursor.execute(
                "SELECT config_value, version FROM app_config WHERE config_key = %s AND environment = %s",
                (key, environment),
            )
            current = cursor.fetchone()
            if not current:
                return None

            old_value = current["config_value"]
            new_version = current["version"] + 1

            # Update config
            cursor.execute(
                """
                UPDATE app_config
                SET config_value = %s, version = %s, description = COALESCE(%s, description)
                WHERE config_key = %s AND environment = %s
                RETURNING id, config_key, config_value, environment, version, description, is_secret, created_at, updated_at
                """,
                (
                    json.dumps(update.config_value),
                    new_version,
                    update.description,
                    key,
                    environment,
                ),
            )
            row = cursor.fetchone()

            # Save history
            self._save_history(
                cursor,
                key,
                update.config_value,
                new_version,
                environment,
                "update",
                actor,
                update.change_reason,
                old_value,
            )

            # Log audit
            self._log_audit(
                cursor,
                "config",
                key,
                "update",
                old_value=old_value,
                new_value=update.config_value,
                actor=actor,
                actor_ip=actor_ip,
                metadata={"reason": update.change_reason} if update.change_reason else None,
            )

            return ConfigItem(
                id=row["id"],
                config_key=row["config_key"],
                config_value=row["config_value"],
                environment=row["environment"],
                version=row["version"],
                description=row["description"],
                is_secret=row["is_secret"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def delete(
        self,
        key: str,
        environment: str = "production",
        actor: str = "system",
        actor_ip: Optional[str] = None,
    ) -> bool:
        """Delete a configuration."""
        with self._get_cursor() as cursor:
            # Get current value for audit
            cursor.execute(
                "SELECT config_value, version FROM app_config WHERE config_key = %s AND environment = %s",
                (key, environment),
            )
            current = cursor.fetchone()
            if not current:
                return False

            # Delete config
            cursor.execute(
                "DELETE FROM app_config WHERE config_key = %s AND environment = %s",
                (key, environment),
            )

            # Save history
            self._save_history(
                cursor,
                key,
                current["config_value"],
                current["version"],
                environment,
                "delete",
                actor,
            )

            # Log audit
            self._log_audit(
                cursor,
                "config",
                key,
                "delete",
                old_value=current["config_value"],
                actor=actor,
                actor_ip=actor_ip,
            )

            return True

    # =========================================================================
    # History & Versioning
    # =========================================================================

    def get_history(
        self,
        key: str,
        environment: Optional[str] = None,
        limit: int = 50,
    ) -> list[ConfigHistoryItem]:
        """Get configuration change history."""
        with self._get_cursor() as cursor:
            if environment:
                cursor.execute(
                    """
                    SELECT id, config_key, config_value, version, environment, change_type, changed_by, changed_at, change_reason, previous_value
                    FROM config_history
                    WHERE config_key = %s AND environment = %s
                    ORDER BY version DESC
                    LIMIT %s
                    """,
                    (key, environment, limit),
                )
            else:
                cursor.execute(
                    """
                    SELECT id, config_key, config_value, version, environment, change_type, changed_by, changed_at, change_reason, previous_value
                    FROM config_history
                    WHERE config_key = %s
                    ORDER BY version DESC
                    LIMIT %s
                    """,
                    (key, limit),
                )
            rows = cursor.fetchall()
            return [
                ConfigHistoryItem(
                    id=row["id"],
                    config_key=row["config_key"],
                    config_value=row["config_value"],
                    version=row["version"],
                    environment=row["environment"],
                    change_type=row["change_type"],
                    changed_by=row["changed_by"],
                    changed_at=row["changed_at"],
                    change_reason=row["change_reason"],
                    previous_value=row["previous_value"],
                )
                for row in rows
            ]

    def get_version(self, key: str, version: int) -> Optional[ConfigHistoryItem]:
        """Get a specific version of a configuration."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, config_key, config_value, version, environment, change_type, changed_by, changed_at, change_reason, previous_value
                FROM config_history
                WHERE config_key = %s AND version = %s
                """,
                (key, version),
            )
            row = cursor.fetchone()
            if row:
                return ConfigHistoryItem(
                    id=row["id"],
                    config_key=row["config_key"],
                    config_value=row["config_value"],
                    version=row["version"],
                    environment=row["environment"],
                    change_type=row["change_type"],
                    changed_by=row["changed_by"],
                    changed_at=row["changed_at"],
                    change_reason=row["change_reason"],
                    previous_value=row["previous_value"],
                )
            return None

    def rollback(
        self,
        key: str,
        version: int,
        environment: str = "production",
        actor: str = "system",
        actor_ip: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> Optional[ConfigItem]:
        """Rollback a configuration to a specific version."""
        with self._get_cursor() as cursor:
            # Get target version from history
            cursor.execute(
                """
                SELECT config_value FROM config_history
                WHERE config_key = %s AND version = %s AND environment = %s
                """,
                (key, version, environment),
            )
            target = cursor.fetchone()
            if not target:
                return None

            # Get current value
            cursor.execute(
                "SELECT config_value, version FROM app_config WHERE config_key = %s AND environment = %s",
                (key, environment),
            )
            current = cursor.fetchone()
            if not current:
                return None

            old_value = current["config_value"]
            new_version = current["version"] + 1

            # Update to rollback value
            cursor.execute(
                """
                UPDATE app_config
                SET config_value = %s, version = %s
                WHERE config_key = %s AND environment = %s
                RETURNING id, config_key, config_value, environment, version, description, is_secret, created_at, updated_at
                """,
                (json.dumps(target["config_value"]), new_version, key, environment),
            )
            row = cursor.fetchone()

            # Save history
            self._save_history(
                cursor,
                key,
                target["config_value"],
                new_version,
                environment,
                "rollback",
                actor,
                reason or f"Rollback to version {version}",
                old_value,
            )

            # Log audit
            self._log_audit(
                cursor,
                "config",
                key,
                "rollback",
                old_value=old_value,
                new_value=target["config_value"],
                actor=actor,
                actor_ip=actor_ip,
                metadata={"target_version": version, "reason": reason},
            )

            return ConfigItem(
                id=row["id"],
                config_key=row["config_key"],
                config_value=row["config_value"],
                environment=row["environment"],
                version=row["version"],
                description=row["description"],
                is_secret=row["is_secret"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    # =========================================================================
    # Feature Flags
    # =========================================================================

    def get_flag(self, key: str) -> Optional[FeatureFlag]:
        """Get a feature flag by key."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, flag_key, enabled, description, metadata, created_at, updated_at
                FROM feature_flags
                WHERE flag_key = %s
                """,
                (key,),
            )
            row = cursor.fetchone()
            if row:
                return FeatureFlag(
                    id=row["id"],
                    flag_key=row["flag_key"],
                    enabled=row["enabled"],
                    description=row["description"],
                    metadata=row["metadata"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
            return None

    def get_all_flags(self) -> list[FeatureFlag]:
        """Get all feature flags."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, flag_key, enabled, description, metadata, created_at, updated_at
                FROM feature_flags
                ORDER BY flag_key
                """
            )
            rows = cursor.fetchall()
            return [
                FeatureFlag(
                    id=row["id"],
                    flag_key=row["flag_key"],
                    enabled=row["enabled"],
                    description=row["description"],
                    metadata=row["metadata"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
                for row in rows
            ]

    def create_flag(
        self,
        flag: FeatureFlagCreate,
        actor: str = "system",
        actor_ip: Optional[str] = None,
    ) -> FeatureFlag:
        """Create a new feature flag."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO feature_flags (flag_key, enabled, description, metadata)
                VALUES (%s, %s, %s, %s)
                RETURNING id, flag_key, enabled, description, metadata, created_at, updated_at
                """,
                (
                    flag.flag_key,
                    flag.enabled,
                    flag.description,
                    json.dumps(flag.metadata) if flag.metadata else None,
                ),
            )
            row = cursor.fetchone()

            # Log audit
            self._log_audit(
                cursor,
                "feature_flag",
                flag.flag_key,
                "create",
                new_value={"enabled": flag.enabled, "description": flag.description},
                actor=actor,
                actor_ip=actor_ip,
            )

            return FeatureFlag(
                id=row["id"],
                flag_key=row["flag_key"],
                enabled=row["enabled"],
                description=row["description"],
                metadata=row["metadata"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def update_flag(
        self,
        key: str,
        update: FeatureFlagUpdate,
        actor: str = "system",
        actor_ip: Optional[str] = None,
    ) -> Optional[FeatureFlag]:
        """Update a feature flag."""
        with self._get_cursor() as cursor:
            # Get current state for audit
            cursor.execute(
                "SELECT enabled, description, metadata FROM feature_flags WHERE flag_key = %s",
                (key,),
            )
            current = cursor.fetchone()
            if not current:
                return None

            # Build update query dynamically
            updates = []
            params = []
            if update.enabled is not None:
                updates.append("enabled = %s")
                params.append(update.enabled)
            if update.description is not None:
                updates.append("description = %s")
                params.append(update.description)
            if update.metadata is not None:
                updates.append("metadata = %s")
                params.append(json.dumps(update.metadata))

            if not updates:
                return self.get_flag(key)

            params.append(key)
            cursor.execute(
                f"""
                UPDATE feature_flags
                SET {", ".join(updates)}
                WHERE flag_key = %s
                RETURNING id, flag_key, enabled, description, metadata, created_at, updated_at
                """,
                params,
            )
            row = cursor.fetchone()

            # Log audit
            self._log_audit(
                cursor,
                "feature_flag",
                key,
                "update",
                old_value={"enabled": current["enabled"], "description": current["description"]},
                new_value={"enabled": row["enabled"], "description": row["description"]},
                actor=actor,
                actor_ip=actor_ip,
            )

            return FeatureFlag(
                id=row["id"],
                flag_key=row["flag_key"],
                enabled=row["enabled"],
                description=row["description"],
                metadata=row["metadata"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def toggle_flag(
        self,
        key: str,
        actor: str = "system",
        actor_ip: Optional[str] = None,
    ) -> Optional[FeatureFlag]:
        """Toggle a feature flag's enabled state."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE feature_flags
                SET enabled = NOT enabled
                WHERE flag_key = %s
                RETURNING id, flag_key, enabled, description, metadata, created_at, updated_at
                """,
                (key,),
            )
            row = cursor.fetchone()
            if not row:
                return None

            # Log audit
            self._log_audit(
                cursor,
                "feature_flag",
                key,
                "toggle",
                old_value={"enabled": not row["enabled"]},
                new_value={"enabled": row["enabled"]},
                actor=actor,
                actor_ip=actor_ip,
            )

            return FeatureFlag(
                id=row["id"],
                flag_key=row["flag_key"],
                enabled=row["enabled"],
                description=row["description"],
                metadata=row["metadata"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def delete_flag(
        self,
        key: str,
        actor: str = "system",
        actor_ip: Optional[str] = None,
    ) -> bool:
        """Delete a feature flag."""
        with self._get_cursor() as cursor:
            # Get current for audit
            cursor.execute(
                "SELECT enabled, description FROM feature_flags WHERE flag_key = %s",
                (key,),
            )
            current = cursor.fetchone()
            if not current:
                return False

            cursor.execute("DELETE FROM feature_flags WHERE flag_key = %s", (key,))

            # Log audit
            self._log_audit(
                cursor,
                "feature_flag",
                key,
                "delete",
                old_value={"enabled": current["enabled"], "description": current["description"]},
                actor=actor,
                actor_ip=actor_ip,
            )

            return True

    def is_flag_enabled(self, key: str) -> bool:
        """Check if a feature flag is enabled."""
        flag = self.get_flag(key)
        return flag.enabled if flag else False

    # =========================================================================
    # Audit Log
    # =========================================================================

    def get_audit_log(
        self,
        entity_type: Optional[str] = None,
        entity_key: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[AuditLogItem], int]:
        """Get audit log entries with optional filters."""
        with self._get_cursor() as cursor:
            # Build query with filters
            where_clauses = []
            params = []

            if entity_type:
                where_clauses.append("entity_type = %s")
                params.append(entity_type)
            if entity_key:
                where_clauses.append("entity_key = %s")
                params.append(entity_key)

            where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

            # Get total count
            cursor.execute(f"SELECT COUNT(*) FROM audit_log {where_sql}", params)
            total = cursor.fetchone()["count"]

            # Get paginated results
            params.extend([limit, offset])
            cursor.execute(
                f"""
                SELECT id, entity_type, entity_key, action, old_value, new_value, actor, actor_ip, performed_at, metadata
                FROM audit_log
                {where_sql}
                ORDER BY performed_at DESC
                LIMIT %s OFFSET %s
                """,
                params,
            )
            rows = cursor.fetchall()

            logs = [
                AuditLogItem(
                    id=row["id"],
                    entity_type=row["entity_type"],
                    entity_key=row["entity_key"],
                    action=row["action"],
                    old_value=row["old_value"],
                    new_value=row["new_value"],
                    actor=row["actor"],
                    actor_ip=row["actor_ip"],
                    performed_at=row["performed_at"],
                    metadata=row["metadata"],
                )
                for row in rows
            ]

            return logs, total

    # =========================================================================
    # Utility
    # =========================================================================

    def get_counts(self) -> tuple[int, int]:
        """Get count of configs and flags."""
        with self._get_cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM app_config")
            config_count = cursor.fetchone()["count"]
            cursor.execute("SELECT COUNT(*) FROM feature_flags")
            flag_count = cursor.fetchone()["count"]
            return config_count, flag_count

    def health_check(self) -> bool:
        """Check if database is accessible."""
        try:
            with self._get_cursor() as cursor:
                cursor.execute("SELECT 1")
                return True
        except Exception:
            return False
