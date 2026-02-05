"""Infrastructure Audit Log Repository.

Provides methods for logging infrastructure operations (container/stack control)
to the infra_audit_log table.
"""

import json
import logging
import os
from typing import Any, Optional

from core.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class InfraAuditRepository(BaseRepository):
    """Repository for infrastructure audit logging."""

    def __init__(self, connection_string: Optional[str] = None):
        """Initialize the repository.

        Args:
            connection_string: PostgreSQL connection string for app database.
                If not provided, uses APP_DB_* environment variables.
        """
        if connection_string is None:
            host = os.getenv("APP_DB_HOST", "localhost")
            port = os.getenv("APP_DB_PORT", "5433")
            database = os.getenv("APP_DB_DATABASE", "supabase")
            user = os.getenv("APP_DB_USER", "supabase")
            password = os.getenv("APP_DB_PASSWORD", "supabase_secret")
            connection_string = (
                f"postgresql://{user}:{password}@{host}:{port}/{database}"
            )
        super().__init__(connection_string, pool_type="app_db")

    def log_container_action(
        self,
        action_type: str,
        user_id: Optional[str],
        container_id: Optional[str],
        container_name: Optional[str],
        success: bool,
        error_message: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
    ) -> Optional[int]:
        """Log a container control action.

        Args:
            action_type: Type of action ('container_started', 'container_stopped',
                        'container_restarted')
            user_id: UUID of the user who performed the action
            container_id: Docker container ID (short)
            container_name: Docker container name
            success: Whether the operation succeeded
            error_message: Error message if operation failed
            ip_address: Client IP address
            user_agent: Client user agent string
            details: Additional details as JSON

        Returns:
            ID of the created log entry, or None if logging failed
        """
        try:
            with self._get_cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO infra_audit_log (
                        action_type, user_id, container_id, container_name,
                        success, error_message, ip_address, user_agent, details
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        action_type,
                        user_id,
                        container_id,
                        container_name,
                        success,
                        error_message,
                        ip_address,
                        user_agent,
                        json.dumps(details) if details else None,
                    ),
                )
                result = cursor.fetchone()
                return result["id"] if result else None
        except Exception as e:
            logger.error(f"Failed to log container action: {e}")
            return None

    def log_stack_action(
        self,
        action_type: str,
        user_id: Optional[str],
        stack_name: str,
        success: bool,
        error_message: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
    ) -> Optional[int]:
        """Log a stack control action.

        Args:
            action_type: Type of action ('stack_restarted')
            user_id: UUID of the user who performed the action
            stack_name: Docker Compose stack name
            success: Whether the operation succeeded
            error_message: Error message if operation failed
            ip_address: Client IP address
            user_agent: Client user agent string
            details: Additional details as JSON (e.g., per-container results)

        Returns:
            ID of the created log entry, or None if logging failed
        """
        try:
            with self._get_cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO infra_audit_log (
                        action_type, user_id, stack_name,
                        success, error_message, ip_address, user_agent, details
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        action_type,
                        user_id,
                        stack_name,
                        success,
                        error_message,
                        ip_address,
                        user_agent,
                        json.dumps(details) if details else None,
                    ),
                )
                result = cursor.fetchone()
                return result["id"] if result else None
        except Exception as e:
            logger.error(f"Failed to log stack action: {e}")
            return None

    def get_recent_logs(
        self,
        limit: int = 100,
        action_type: Optional[str] = None,
        user_id: Optional[str] = None,
        container_name: Optional[str] = None,
        stack_name: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Get recent infrastructure audit log entries.

        Args:
            limit: Maximum number of entries to return (max 1000)
            action_type: Filter by action type
            user_id: Filter by user ID
            container_name: Filter by container name (partial match)
            stack_name: Filter by stack name (partial match)

        Returns:
            List of log entries
        """
        limit = min(limit, 1000)

        conditions = []
        params: list[Any] = []

        if action_type:
            conditions.append("action_type = %s")
            params.append(action_type)

        if user_id:
            conditions.append("user_id = %s")
            params.append(user_id)

        if container_name:
            conditions.append("container_name ILIKE %s")
            params.append(f"%{container_name}%")

        if stack_name:
            conditions.append("stack_name ILIKE %s")
            params.append(f"%{stack_name}%")

        where_clause = ""
        if conditions:
            where_clause = "WHERE " + " AND ".join(conditions)

        params.append(limit)

        try:
            with self._get_cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT
                        id, action_type, user_id, container_id, container_name,
                        stack_name, ip_address, user_agent, success, error_message,
                        details, created_at
                    FROM infra_audit_log
                    {where_clause}
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    tuple(params),
                )
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            logger.error(f"Failed to get recent logs: {e}")
            return []


# Global instance (lazy initialization)
_repository: Optional[InfraAuditRepository] = None


def get_infra_audit_repository() -> InfraAuditRepository:
    """Get the global InfraAuditRepository instance."""
    global _repository
    if _repository is None:
        _repository = InfraAuditRepository()
    return _repository
