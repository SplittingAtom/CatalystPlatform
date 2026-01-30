"""Repository for catalog health checks, issues, and repair history.

Provides data access layer for:
- Health check runs and results
- Issue tracking with deduplication
- Repair history audit trail
"""

import json
import logging
import threading
from datetime import datetime
from typing import Any, Optional

from config.settings import get_app_db_uri
from core.base_repository import BaseRepository
from models.catalog_health import (
    CatalogIssue,
    CheckResult,
    HealthCheckType,
    HealthRunDetail,
    HealthRunSummary,
    HealthStatus,
    IssueCreate,
    IssueSeverity,
    RepairHistoryItem,
    RepairResult,
    RepairStatus,
    TriggerType,
)

logger = logging.getLogger(__name__)


class CatalogHealthRepository(BaseRepository):
    """Repository for catalog health data operations."""

    def __init__(self, connection_string: Optional[str] = None):
        """Initialize the repository.

        Args:
            connection_string: PostgreSQL connection string.
                If None, will use get_app_db_uri().
        """
        conn_str = connection_string or get_app_db_uri()
        if not conn_str:
            raise ValueError("Application database not configured")
        super().__init__(conn_str, pool_type="app_db")

    # =========================================================================
    # Health Run Operations
    # =========================================================================

    def create_health_run(
        self,
        check_types: list[HealthCheckType],
        include_expensive_checks: bool = False,
        triggered_by: Optional[str] = None,
        trigger_type: TriggerType = TriggerType.MANUAL,
    ) -> int:
        """Create a new health check run record.

        Returns:
            The ID of the created run.
        """
        with self._get_cursor() as cursor:
            # Format check types as PostgreSQL array
            check_types_str = (
                "{" + ",".join(ct.value for ct in check_types) + "}"
                if check_types
                else "{}"
            )

            cursor.execute(
                """
                INSERT INTO catalog_health_runs (
                    check_types, include_expensive_checks, triggered_by, trigger_type
                )
                VALUES (%s::health_check_type[], %s, %s, %s::health_trigger_type)
                RETURNING id
                """,
                (
                    check_types_str,
                    include_expensive_checks,
                    triggered_by,
                    trigger_type.value,
                ),
            )
            result = cursor.fetchone()
            return result["id"]

    def complete_health_run(
        self,
        run_id: int,
        status: HealthStatus,
        total_checks: int,
        passed_checks: int,
        warning_checks: int,
        failed_checks: int,
        duration_ms: int,
        summary: Optional[dict[str, Any]] = None,
        error_message: Optional[str] = None,
    ) -> None:
        """Mark a health run as complete with results."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE catalog_health_runs
                SET completed_at = NOW(),
                    status = %s::health_status,
                    total_checks = %s,
                    passed_checks = %s,
                    warning_checks = %s,
                    failed_checks = %s,
                    duration_ms = %s,
                    summary = %s,
                    error_message = %s
                WHERE id = %s
                """,
                (
                    status.value,
                    total_checks,
                    passed_checks,
                    warning_checks,
                    failed_checks,
                    duration_ms,
                    json.dumps(summary or {}),
                    error_message,
                    run_id,
                ),
            )

    def get_health_run(self, run_id: int) -> Optional[HealthRunDetail]:
        """Get a health run with its results."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, started_at, completed_at, status, triggered_by, trigger_type,
                       check_types, include_expensive_checks, total_checks, passed_checks,
                       warning_checks, failed_checks, duration_ms, summary, error_message
                FROM catalog_health_runs
                WHERE id = %s
                """,
                (run_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None

            # Get results for this run
            cursor.execute(
                """
                SELECT check_type, status, resource_type, resource_identifier,
                       message, details, duration_ms, checked_at
                FROM catalog_health_results
                WHERE run_id = %s
                ORDER BY checked_at ASC
                """,
                (run_id,),
            )
            result_rows = cursor.fetchall()

            results = [
                CheckResult(
                    check_type=HealthCheckType(r["check_type"]),
                    status=HealthStatus(r["status"]),
                    message=r["message"] or "",
                    resource_type=r["resource_type"],
                    resource_identifier=r["resource_identifier"],
                    details=r["details"] or {},
                    duration_ms=r["duration_ms"],
                )
                for r in result_rows
            ]

            return self._row_to_run_detail(row, results)

    def get_recent_runs(
        self,
        limit: int = 20,
        offset: int = 0,
        status: Optional[HealthStatus] = None,
        trigger_type: Optional[TriggerType] = None,
    ) -> tuple[list[HealthRunSummary], int]:
        """Get recent health check runs.

        Returns:
            Tuple of (list of run summaries, total count)
        """
        conditions: list[str] = []
        params: list[Any] = []

        if status:
            conditions.append("status = %s::health_status")
            params.append(status.value)

        if trigger_type:
            conditions.append("trigger_type = %s::health_trigger_type")
            params.append(trigger_type.value)

        where_clause = " AND ".join(conditions) if conditions else "TRUE"

        with self._get_cursor() as cursor:
            # Get total count
            cursor.execute(
                f"SELECT COUNT(*) as count FROM catalog_health_runs WHERE {where_clause}",
                params,
            )
            total_count = cursor.fetchone()["count"]

            # Get runs
            cursor.execute(
                f"""
                SELECT id, started_at, completed_at, status, triggered_by, trigger_type,
                       check_types, include_expensive_checks, total_checks, passed_checks,
                       warning_checks, failed_checks, duration_ms
                FROM catalog_health_runs
                WHERE {where_clause}
                ORDER BY started_at DESC
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            )

            runs = [self._row_to_run_summary(row) for row in cursor.fetchall()]
            return runs, total_count

    def get_last_run(self) -> Optional[HealthRunSummary]:
        """Get the most recent health check run."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, started_at, completed_at, status, triggered_by, trigger_type,
                       check_types, include_expensive_checks, total_checks, passed_checks,
                       warning_checks, failed_checks, duration_ms
                FROM catalog_health_runs
                ORDER BY started_at DESC
                LIMIT 1
                """
            )
            row = cursor.fetchone()
            if row:
                return self._row_to_run_summary(row)
            return None

    # =========================================================================
    # Check Result Operations
    # =========================================================================

    def save_check_result(
        self,
        run_id: int,
        result: CheckResult,
    ) -> int:
        """Save a check result for a health run.

        Returns:
            The ID of the created result record.
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO catalog_health_results (
                    run_id, check_type, status, resource_type, resource_identifier,
                    message, details, duration_ms
                )
                VALUES (%s, %s::health_check_type, %s::health_status, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    run_id,
                    result.check_type.value,
                    result.status.value,
                    result.resource_type,
                    result.resource_identifier,
                    result.message,
                    json.dumps(result.details),
                    result.duration_ms,
                ),
            )
            return cursor.fetchone()["id"]

    def save_check_results_batch(
        self,
        run_id: int,
        results: list[CheckResult],
    ) -> None:
        """Save multiple check results in a batch."""
        if not results:
            return

        with self._get_cursor() as cursor:
            for result in results:
                cursor.execute(
                    """
                    INSERT INTO catalog_health_results (
                        run_id, check_type, status, resource_type, resource_identifier,
                        message, details, duration_ms
                    )
                    VALUES (%s, %s::health_check_type, %s::health_status, %s, %s, %s, %s, %s)
                    """,
                    (
                        run_id,
                        result.check_type.value,
                        result.status.value,
                        result.resource_type,
                        result.resource_identifier,
                        result.message,
                        json.dumps(result.details),
                        result.duration_ms,
                    ),
                )

    # =========================================================================
    # Issue Operations
    # =========================================================================

    def upsert_issue(self, issue: IssueCreate) -> tuple[int, bool]:
        """Create or update an issue (deduplication by issue_key).

        Returns:
            Tuple of (issue_id, is_new) where is_new is True if created, False if updated
        """
        with self._get_cursor() as cursor:
            # Try to update existing issue
            cursor.execute(
                """
                UPDATE catalog_issues
                SET last_detected_at = NOW(),
                    detection_count = detection_count + 1,
                    severity = %s::issue_severity,
                    title = %s,
                    description = %s,
                    suggested_action = %s,
                    metadata = %s,
                    is_resolved = FALSE,
                    resolved_at = NULL,
                    resolved_by = NULL,
                    resolution_notes = NULL
                WHERE issue_key = %s
                RETURNING id
                """,
                (
                    issue.severity.value,
                    issue.title,
                    issue.description,
                    issue.suggested_action,
                    json.dumps(issue.metadata),
                    issue.issue_key,
                ),
            )
            result = cursor.fetchone()

            if result:
                return result["id"], False

            # Insert new issue
            cursor.execute(
                """
                INSERT INTO catalog_issues (
                    check_type, severity, resource_type, resource_identifier,
                    issue_key, title, description, suggested_action, metadata
                )
                VALUES (%s::health_check_type, %s::issue_severity, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    issue.check_type.value,
                    issue.severity.value,
                    issue.resource_type,
                    issue.resource_identifier,
                    issue.issue_key,
                    issue.title,
                    issue.description,
                    issue.suggested_action,
                    json.dumps(issue.metadata),
                ),
            )
            return cursor.fetchone()["id"], True

    def resolve_issue(
        self,
        issue_id: int,
        resolved_by: Optional[str] = None,
        resolution_notes: Optional[str] = None,
    ) -> bool:
        """Mark an issue as resolved.

        Returns:
            True if the issue was found and resolved, False otherwise.
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE catalog_issues
                SET is_resolved = TRUE,
                    resolved_at = NOW(),
                    resolved_by = %s,
                    resolution_notes = %s
                WHERE id = %s AND is_resolved = FALSE
                RETURNING id
                """,
                (resolved_by, resolution_notes, issue_id),
            )
            return cursor.fetchone() is not None

    def get_issue(self, issue_id: int) -> Optional[CatalogIssue]:
        """Get an issue by ID."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, first_detected_at, last_detected_at, resolved_at, check_type,
                       severity, resource_type, resource_identifier, issue_key, title,
                       description, suggested_action, detection_count, is_resolved,
                       resolved_by, resolution_notes, metadata
                FROM catalog_issues
                WHERE id = %s
                """,
                (issue_id,),
            )
            row = cursor.fetchone()
            if row:
                return self._row_to_issue(row)
            return None

    def list_issues(
        self,
        include_resolved: bool = False,
        severity: Optional[IssueSeverity] = None,
        check_type: Optional[HealthCheckType] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[CatalogIssue], int]:
        """List issues with optional filters.

        Returns:
            Tuple of (list of issues, total count)
        """
        conditions: list[str] = []
        params: list[Any] = []

        if not include_resolved:
            conditions.append("is_resolved = FALSE")

        if severity:
            conditions.append("severity = %s::issue_severity")
            params.append(severity.value)

        if check_type:
            conditions.append("check_type = %s::health_check_type")
            params.append(check_type.value)

        where_clause = " AND ".join(conditions) if conditions else "TRUE"

        with self._get_cursor() as cursor:
            # Get total count
            cursor.execute(
                f"SELECT COUNT(*) as count FROM catalog_issues WHERE {where_clause}",
                params,
            )
            total_count = cursor.fetchone()["count"]

            # Get issues
            cursor.execute(
                f"""
                SELECT id, first_detected_at, last_detected_at, resolved_at, check_type,
                       severity, resource_type, resource_identifier, issue_key, title,
                       description, suggested_action, detection_count, is_resolved,
                       resolved_by, resolution_notes, metadata
                FROM catalog_issues
                WHERE {where_clause}
                ORDER BY
                    CASE severity
                        WHEN 'critical' THEN 1
                        WHEN 'error' THEN 2
                        WHEN 'warning' THEN 3
                        WHEN 'info' THEN 4
                    END,
                    last_detected_at DESC
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            )

            issues = [self._row_to_issue(row) for row in cursor.fetchall()]
            return issues, total_count

    def get_issue_counts(self) -> dict[str, int]:
        """Get counts of open issues by severity."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT severity, COUNT(*) as count
                FROM catalog_issues
                WHERE is_resolved = FALSE
                GROUP BY severity
                """
            )
            result = {
                "critical": 0,
                "error": 0,
                "warning": 0,
                "info": 0,
                "total": 0,
            }
            for row in cursor.fetchall():
                result[row["severity"]] = row["count"]
                result["total"] += row["count"]
            return result

    # =========================================================================
    # Repair History Operations
    # =========================================================================

    def log_repair_attempt(
        self,
        result: RepairResult,
        issue_id: Optional[int] = None,
        initiated_by: Optional[str] = None,
    ) -> int:
        """Log a repair attempt.

        Returns:
            The ID of the repair history record.
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO catalog_repair_history (
                    issue_id, initiated_by, dry_run, repair_action, status,
                    resource_type, resource_identifier, before_state, after_state,
                    error_message, duration_ms, completed_at
                )
                VALUES (%s, %s, %s, %s, %s::repair_status, %s, %s, %s, %s, %s, %s, NOW())
                RETURNING id
                """,
                (
                    issue_id,
                    initiated_by,
                    result.dry_run,
                    result.repair_action,
                    result.status.value,
                    result.resource_type,
                    result.resource_identifier,
                    json.dumps(result.before_state) if result.before_state else None,
                    json.dumps(result.after_state) if result.after_state else None,
                    result.error_message,
                    result.duration_ms,
                ),
            )
            return cursor.fetchone()["id"]

    def get_repair_history(
        self,
        issue_id: Optional[int] = None,
        dry_run: Optional[bool] = None,
        status: Optional[RepairStatus] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[RepairHistoryItem], int]:
        """Get repair history with optional filters.

        Returns:
            Tuple of (list of repair history items, total count)
        """
        conditions: list[str] = []
        params: list[Any] = []

        if issue_id is not None:
            conditions.append("issue_id = %s")
            params.append(issue_id)

        if dry_run is not None:
            conditions.append("dry_run = %s")
            params.append(dry_run)

        if status:
            conditions.append("status = %s::repair_status")
            params.append(status.value)

        where_clause = " AND ".join(conditions) if conditions else "TRUE"

        with self._get_cursor() as cursor:
            # Get total count
            cursor.execute(
                f"SELECT COUNT(*) as count FROM catalog_repair_history WHERE {where_clause}",
                params,
            )
            total_count = cursor.fetchone()["count"]

            # Get history
            cursor.execute(
                f"""
                SELECT id, issue_id, initiated_at, completed_at, initiated_by, dry_run,
                       repair_action, status, resource_type, resource_identifier,
                       before_state, after_state, error_message, duration_ms
                FROM catalog_repair_history
                WHERE {where_clause}
                ORDER BY initiated_at DESC
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            )

            items = [self._row_to_repair_history(row) for row in cursor.fetchall()]
            return items, total_count

    # =========================================================================
    # Helper Methods
    # =========================================================================

    def _parse_check_types(self, value) -> list[HealthCheckType]:
        """Parse PostgreSQL array to list of HealthCheckType."""
        if isinstance(value, list):
            return [HealthCheckType(t) for t in value]

        if isinstance(value, str):
            cleaned = value.strip("{}")
            if not cleaned:
                return []
            return [HealthCheckType(t.strip().strip('"')) for t in cleaned.split(",")]

        return []

    def _row_to_run_summary(self, row: dict) -> HealthRunSummary:
        """Convert database row to HealthRunSummary model."""
        return HealthRunSummary(
            id=row["id"],
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            status=HealthStatus(row["status"]) if row["status"] else HealthStatus.UNKNOWN,
            triggered_by=row["triggered_by"],
            trigger_type=TriggerType(row["trigger_type"]),
            check_types=self._parse_check_types(row["check_types"]),
            include_expensive_checks=row["include_expensive_checks"],
            total_checks=row["total_checks"] or 0,
            passed_checks=row["passed_checks"] or 0,
            warning_checks=row["warning_checks"] or 0,
            failed_checks=row["failed_checks"] or 0,
            duration_ms=row["duration_ms"],
        )

    def _row_to_run_detail(
        self, row: dict, results: list[CheckResult]
    ) -> HealthRunDetail:
        """Convert database row to HealthRunDetail model."""
        summary = row["summary"]
        if isinstance(summary, str):
            summary = json.loads(summary)

        return HealthRunDetail(
            id=row["id"],
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            status=HealthStatus(row["status"]) if row["status"] else HealthStatus.UNKNOWN,
            triggered_by=row["triggered_by"],
            trigger_type=TriggerType(row["trigger_type"]),
            check_types=self._parse_check_types(row["check_types"]),
            include_expensive_checks=row["include_expensive_checks"],
            total_checks=row["total_checks"] or 0,
            passed_checks=row["passed_checks"] or 0,
            warning_checks=row["warning_checks"] or 0,
            failed_checks=row["failed_checks"] or 0,
            duration_ms=row["duration_ms"],
            results=results,
            summary=summary or {},
            error_message=row["error_message"],
        )

    def _row_to_issue(self, row: dict) -> CatalogIssue:
        """Convert database row to CatalogIssue model."""
        metadata = row["metadata"]
        if isinstance(metadata, str):
            metadata = json.loads(metadata)

        return CatalogIssue(
            id=row["id"],
            first_detected_at=row["first_detected_at"],
            last_detected_at=row["last_detected_at"],
            resolved_at=row["resolved_at"],
            check_type=HealthCheckType(row["check_type"]),
            severity=IssueSeverity(row["severity"]),
            resource_type=row["resource_type"],
            resource_identifier=row["resource_identifier"],
            issue_key=row["issue_key"],
            title=row["title"],
            description=row["description"],
            suggested_action=row["suggested_action"],
            detection_count=row["detection_count"],
            is_resolved=row["is_resolved"],
            resolved_by=row["resolved_by"],
            resolution_notes=row["resolution_notes"],
            metadata=metadata or {},
        )

    def _row_to_repair_history(self, row: dict) -> RepairHistoryItem:
        """Convert database row to RepairHistoryItem model."""
        before_state = row["before_state"]
        after_state = row["after_state"]

        if isinstance(before_state, str):
            before_state = json.loads(before_state)
        if isinstance(after_state, str):
            after_state = json.loads(after_state)

        return RepairHistoryItem(
            id=row["id"],
            issue_id=row["issue_id"],
            initiated_at=row["initiated_at"],
            completed_at=row["completed_at"],
            initiated_by=row["initiated_by"],
            dry_run=row["dry_run"],
            repair_action=row["repair_action"],
            status=RepairStatus(row["status"]),
            resource_type=row["resource_type"],
            resource_identifier=row["resource_identifier"],
            before_state=before_state,
            after_state=after_state,
            error_message=row["error_message"],
            duration_ms=row["duration_ms"],
        )


# Singleton instance with thread-safe initialization
_global_repository: Optional[CatalogHealthRepository] = None
_repository_lock = threading.Lock()


def get_catalog_health_repository() -> Optional[CatalogHealthRepository]:
    """Get the global catalog health repository instance.

    Thread-safe via double-checked locking pattern.
    Returns None if the application database is not configured.
    """
    global _global_repository
    if _global_repository is None:
        with _repository_lock:
            if _global_repository is None:
                try:
                    db_uri = get_app_db_uri()
                    if db_uri:
                        _global_repository = CatalogHealthRepository(db_uri)
                except Exception as e:
                    logger.warning(f"Failed to initialize catalog health repository: {e}")
    return _global_repository
