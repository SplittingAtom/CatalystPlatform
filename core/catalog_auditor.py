"""Catalog audit logging for compliance and security.

Provides audit trail for all catalog operations including:
- Namespace creation/deletion
- Table creation/deletion/updates
- Schema evolution (add/drop/rename columns)
- Row-level operations (delete_rows, overwrite_filtered)
- Time travel operations (rollback)

Follows the repository pattern established by BaseRepository.
"""

import json
import logging
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Generator, Optional

from config.settings import get_app_db_uri
from core.base_repository import BaseRepository
from models.audit import (
    AuditLogEntry,
    AuditStatistics,
    AuditStatus,
    CatalogOperationType,
    CatalogResourceType,
)

logger = logging.getLogger(__name__)


class CatalogAuditor(BaseRepository):
    """Log and query catalog operations for audit trail.

    This class is designed to never fail catalog operations even if
    audit logging encounters errors - errors are logged but not raised.
    """

    def __init__(self, connection_string: Optional[str] = None):
        """Initialize the auditor.

        Args:
            connection_string: PostgreSQL connection string.
                If None, will use get_app_db_uri().
        """
        conn_str = connection_string or get_app_db_uri()
        if not conn_str:
            raise ValueError("Application database not configured")
        super().__init__(conn_str, pool_type="app_db")

    def log_operation(
        self,
        operation: CatalogOperationType,
        resource_type: CatalogResourceType,
        resource_id: str,
        user_id: Optional[str] = None,
        user_email: Optional[str] = None,
        status: AuditStatus = AuditStatus.SUCCESS,
        error_message: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        duration_ms: Optional[int] = None,
    ) -> int:
        """Log a catalog operation.

        Args:
            operation: Type of operation performed
            resource_type: Type of resource affected
            resource_id: Full resource identifier (e.g., catalog.namespace.table)
            user_id: User ID performing operation
            user_email: User email for human-readable audit
            status: 'success' or 'error'
            error_message: Error details if status='error'
            metadata: Additional operation-specific data
            ip_address: Client IP address
            user_agent: Client user agent
            duration_ms: Operation duration in milliseconds

        Returns:
            Audit log entry ID, or -1 if logging failed
        """
        try:
            with self._get_cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO catalog_audit_log (
                        timestamp, user_id, user_email, operation, resource_type,
                        resource_identifier, status, error_message, metadata,
                        ip_address, user_agent, duration_ms
                    ) VALUES (
                        NOW(), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    RETURNING id
                    """,
                    (
                        user_id,
                        user_email,
                        operation.value,
                        resource_type.value,
                        resource_id,
                        status.value,
                        error_message,
                        json.dumps(metadata or {}),
                        ip_address,
                        user_agent,
                        duration_ms,
                    ),
                )
                result = cursor.fetchone()
                return result["id"] if result else -1
        except Exception as e:
            # Don't fail the operation if audit logging fails
            logger.error(f"Failed to log audit entry: {e}")
            return -1

    def get_audit_trail(
        self,
        resource_id: Optional[str] = None,
        user_id: Optional[str] = None,
        operation: Optional[CatalogOperationType] = None,
        resource_type: Optional[CatalogResourceType] = None,
        status: Optional[AuditStatus] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[AuditLogEntry], int]:
        """Query audit trail with filters.

        Returns:
            Tuple of (list of audit entries, total count)
        """
        conditions: list[str] = []
        params: list[Any] = []

        if resource_id:
            conditions.append("resource_identifier = %s")
            params.append(resource_id)

        if user_id:
            conditions.append("user_id = %s")
            params.append(user_id)

        if operation:
            conditions.append("operation = %s")
            params.append(operation.value)

        if resource_type:
            conditions.append("resource_type = %s")
            params.append(resource_type.value)

        if status:
            conditions.append("status = %s")
            params.append(status.value)

        if start_time:
            conditions.append("timestamp >= %s")
            params.append(start_time)

        if end_time:
            conditions.append("timestamp <= %s")
            params.append(end_time)

        where_clause = " AND ".join(conditions) if conditions else "TRUE"

        with self._get_cursor() as cursor:
            # Get total count
            cursor.execute(
                f"SELECT COUNT(*) as count FROM catalog_audit_log WHERE {where_clause}",
                params,
            )
            total_count = cursor.fetchone()["count"]

            # Get entries
            cursor.execute(
                f"""
                SELECT id, timestamp, user_id, user_email, operation,
                       resource_type, resource_identifier, status,
                       error_message, metadata, ip_address::text as ip_address,
                       user_agent, duration_ms
                FROM catalog_audit_log
                WHERE {where_clause}
                ORDER BY timestamp DESC
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            )

            entries = [self._row_to_entry(row) for row in cursor.fetchall()]
            return entries, total_count

    def get_resource_history(
        self, resource_id: str, limit: int = 50
    ) -> list[AuditLogEntry]:
        """Get complete history for a specific resource."""
        entries, _ = self.get_audit_trail(resource_id=resource_id, limit=limit)
        return entries

    def get_user_activity(
        self, user_id: str, limit: int = 100
    ) -> list[AuditLogEntry]:
        """Get all operations performed by a user."""
        entries, _ = self.get_audit_trail(user_id=user_id, limit=limit)
        return entries

    def get_recent_errors(self, limit: int = 50) -> list[AuditLogEntry]:
        """Get recent failed operations."""
        entries, _ = self.get_audit_trail(status=AuditStatus.ERROR, limit=limit)
        return entries

    def get_statistics(
        self,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
    ) -> AuditStatistics:
        """Get audit statistics for a time period."""
        conditions: list[str] = []
        params: list[Any] = []

        if start_time:
            conditions.append("timestamp >= %s")
            params.append(start_time)

        if end_time:
            conditions.append("timestamp <= %s")
            params.append(end_time)

        where_clause = " AND ".join(conditions) if conditions else "TRUE"

        with self._get_cursor() as cursor:
            # Get overall stats
            cursor.execute(
                f"""
                SELECT
                    COUNT(*) as total_operations,
                    COUNT(DISTINCT user_id) as unique_users,
                    COUNT(*) FILTER (WHERE status = 'success') as success_count,
                    COUNT(*) FILTER (WHERE status = 'error') as error_count
                FROM catalog_audit_log
                WHERE {where_clause}
                """,
                params,
            )
            stats = cursor.fetchone()

            # Get operations by type
            cursor.execute(
                f"""
                SELECT operation, COUNT(*) as count
                FROM catalog_audit_log
                WHERE {where_clause}
                GROUP BY operation
                ORDER BY count DESC
                """,
                params,
            )
            operations_by_type = [
                {"operation": row["operation"], "count": row["count"]}
                for row in cursor.fetchall()
            ]

            return AuditStatistics(
                total_operations=stats["total_operations"],
                unique_users=stats["unique_users"],
                success_count=stats["success_count"],
                error_count=stats["error_count"],
                operations_by_type=operations_by_type,
                period_start=start_time,
                period_end=end_time,
            )

    def _row_to_entry(self, row: dict) -> AuditLogEntry:
        """Convert database row to AuditLogEntry model."""
        metadata = row["metadata"]
        if isinstance(metadata, str):
            metadata = json.loads(metadata)

        return AuditLogEntry(
            id=row["id"],
            timestamp=row["timestamp"],
            user_id=row["user_id"],
            user_email=row["user_email"],
            operation=CatalogOperationType(row["operation"]),
            resource_type=CatalogResourceType(row["resource_type"]),
            resource_identifier=row["resource_identifier"],
            status=AuditStatus(row["status"]),
            error_message=row["error_message"],
            metadata=metadata or {},
            ip_address=row["ip_address"],
            user_agent=row["user_agent"],
            duration_ms=row["duration_ms"],
        )


@contextmanager
def audit_operation(
    auditor: CatalogAuditor,
    operation: CatalogOperationType,
    resource_type: CatalogResourceType,
    resource_id: str,
    user_id: Optional[str] = None,
    user_email: Optional[str] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> Generator[dict[str, Any], None, None]:
    """Context manager for auditing catalog operations with timing.

    Automatically tracks operation duration and logs success/error status.

    Usage:
        with audit_operation(auditor, op, res_type, res_id) as ctx:
            ctx["metadata"]["extra"] = "value"
            # perform operation
            # ctx["metadata"] will be logged with timing

    Yields:
        Dictionary with 'metadata' key that can be modified during operation
    """
    start_time = time.perf_counter()
    context: dict[str, Any] = {"metadata": metadata.copy() if metadata else {}}
    error_occurred = False
    error_msg: Optional[str] = None

    try:
        yield context
    except Exception as e:
        error_occurred = True
        error_msg = str(e)
        raise
    finally:
        duration_ms = int((time.perf_counter() - start_time) * 1000)
        auditor.log_operation(
            operation=operation,
            resource_type=resource_type,
            resource_id=resource_id,
            user_id=user_id,
            user_email=user_email,
            status=AuditStatus.ERROR if error_occurred else AuditStatus.SUCCESS,
            error_message=error_msg,
            metadata=context["metadata"],
            ip_address=ip_address,
            user_agent=user_agent,
            duration_ms=duration_ms,
        )


# Singleton instance for global access
_global_auditor: Optional[CatalogAuditor] = None


def get_catalog_auditor() -> Optional[CatalogAuditor]:
    """Get the global catalog auditor instance.

    Returns None if the application database is not configured.
    """
    global _global_auditor
    if _global_auditor is None:
        try:
            db_uri = get_app_db_uri()
            if db_uri:
                _global_auditor = CatalogAuditor(db_uri)
        except Exception as e:
            logger.warning(f"Failed to initialize catalog auditor: {e}")
    return _global_auditor
