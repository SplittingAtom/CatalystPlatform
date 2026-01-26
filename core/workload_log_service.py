"""Service for logging workload events.

This service provides a high-level interface for logging workload lifecycle events
with consistent user and module attribution.
"""

import logging
from typing import Any, Optional
from uuid import UUID

from core.workload_log_repository import WorkloadLogRepository
from models.reactor import (
    LogSeverity,
    RequestContext,
    Workload,
    WorkloadLogEntry,
    WorkloadLogEventType,
    WorkloadLogFilter,
    WorkloadLogList,
    WorkloadLogStats,
)

logger = logging.getLogger(__name__)


class WorkloadLogService:
    """Service for logging workload events with context."""

    def __init__(self, repository: WorkloadLogRepository):
        """Initialize the service with a repository.

        Args:
            repository: WorkloadLogRepository instance
        """
        self.repository = repository

    # =========================================================================
    # Generic Log Method
    # =========================================================================

    def log(
        self,
        workload_id: UUID,
        event_type: WorkloadLogEventType,
        message: str,
        *,
        user_id: Optional[UUID] = None,
        service_account_id: Optional[UUID] = None,
        module: str = "unknown",
        severity: LogSeverity = LogSeverity.INFO,
        details: Optional[dict[str, Any]] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        request_id: Optional[UUID] = None,
    ) -> UUID:
        """Log a workload event.

        Args:
            workload_id: UUID of the workload
            event_type: Type of event
            message: Human-readable message
            user_id: UUID of the user (if human user)
            service_account_id: UUID of the service account
            module: Module name
            severity: Log severity level
            details: Additional event details
            ip_address: Client IP address
            user_agent: Client user agent
            request_id: Correlation ID

        Returns:
            UUID of the created log entry
        """
        return self.repository.create_log(
            workload_id=workload_id,
            event_type=event_type,
            message=message,
            module=module,
            severity=severity,
            user_id=user_id,
            service_account_id=service_account_id,
            details=details,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

    def log_with_context(
        self,
        workload_id: UUID,
        event_type: WorkloadLogEventType,
        message: str,
        context: RequestContext,
        *,
        severity: LogSeverity = LogSeverity.INFO,
        details: Optional[dict[str, Any]] = None,
    ) -> UUID:
        """Log a workload event with request context.

        Args:
            workload_id: UUID of the workload
            event_type: Type of event
            message: Human-readable message
            context: Request context with user/module info
            severity: Log severity level
            details: Additional event details

        Returns:
            UUID of the created log entry
        """
        return self.log(
            workload_id=workload_id,
            event_type=event_type,
            message=message,
            user_id=context.user_id,
            service_account_id=context.service_account_id,
            module=context.module,
            severity=severity,
            details=details,
            ip_address=context.ip_address,
            user_agent=context.user_agent,
            request_id=context.request_id,
        )

    # =========================================================================
    # Lifecycle Event Helpers
    # =========================================================================

    def log_created(
        self,
        workload: Workload,
        context: RequestContext,
    ) -> UUID:
        """Log workload creation.

        Args:
            workload: The created workload
            context: Request context

        Returns:
            UUID of the log entry
        """
        return self.log_with_context(
            workload_id=workload.id,
            event_type=WorkloadLogEventType.CREATED,
            message=f"Workload created: {workload.job_type}",
            context=context,
            details={
                "workload_id": workload.workload_id,
                "job_type": workload.job_type,
                "priority": workload.priority,
                "input_type": workload.input.get("type") if workload.input else None,
            },
        )

    def log_dispatched(
        self,
        workload_id: UUID,
        workload_str_id: str,
        reactor_id: str,
        reactor_name: str,
        module: str = "reactors",
    ) -> UUID:
        """Log workload dispatch to reactor.

        Args:
            workload_id: UUID of the workload
            workload_str_id: String ID of the workload
            reactor_id: String ID of the reactor
            reactor_name: Name of the reactor
            module: Module name

        Returns:
            UUID of the log entry
        """
        return self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.DISPATCHED,
            message=f"Dispatched to reactor {reactor_name}",
            module=module,
            details={
                "workload_id": workload_str_id,
                "reactor_id": reactor_id,
                "reactor_name": reactor_name,
            },
        )

    def log_reactor_assigned(
        self,
        workload_id: UUID,
        reactor_id: str,
        reactor_name: str,
        module: str = "reactors",
    ) -> UUID:
        """Log reactor assignment.

        Args:
            workload_id: UUID of the workload
            reactor_id: String ID of the reactor
            reactor_name: Name of the reactor
            module: Module name

        Returns:
            UUID of the log entry
        """
        return self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.REACTOR_ASSIGNED,
            message=f"Assigned to reactor: {reactor_name}",
            module=module,
            details={"reactor_id": reactor_id, "reactor_name": reactor_name},
        )

    def log_reactor_unavailable(
        self,
        workload_id: UUID,
        workload_str_id: str,
        module: str = "reactors",
    ) -> UUID:
        """Log that no reactor was available.

        Args:
            workload_id: UUID of the workload
            workload_str_id: String ID of the workload
            module: Module name

        Returns:
            UUID of the log entry
        """
        return self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.REACTOR_UNAVAILABLE,
            message="No healthy reactor available for dispatch",
            module=module,
            severity=LogSeverity.WARNING,
            details={"workload_id": workload_str_id},
        )

    def log_started(
        self,
        workload_id: UUID,
        reactor_id: str,
        module: str = "reactors",
    ) -> UUID:
        """Log workload execution started.

        Args:
            workload_id: UUID of the workload
            reactor_id: String ID of the reactor
            module: Module name

        Returns:
            UUID of the log entry
        """
        return self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.STARTED,
            message="Workload execution started",
            module=module,
            details={"reactor_id": reactor_id},
        )

    def log_progress(
        self,
        workload_id: UUID,
        progress_percent: int,
        rows_processed: int,
        current_operation: Optional[str] = None,
        module: str = "reactors",
    ) -> UUID:
        """Log workload progress update.

        Args:
            workload_id: UUID of the workload
            progress_percent: Progress percentage (0-100)
            rows_processed: Number of rows processed
            current_operation: Current operation name
            module: Module name

        Returns:
            UUID of the log entry
        """
        return self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.PROGRESS,
            message=f"Progress: {progress_percent}%",
            module=module,
            severity=LogSeverity.DEBUG,
            details={
                "progress_percent": progress_percent,
                "rows_processed": rows_processed,
                "current_operation": current_operation,
            },
        )

    def log_completed(
        self,
        workload_id: UUID,
        duration_ms: Optional[int] = None,
        rows_processed: Optional[int] = None,
        metrics: Optional[dict[str, Any]] = None,
        module: str = "reactors",
    ) -> UUID:
        """Log successful completion.

        Args:
            workload_id: UUID of the workload
            duration_ms: Execution duration in milliseconds
            rows_processed: Total rows processed
            metrics: Execution metrics
            module: Module name

        Returns:
            UUID of the log entry
        """
        return self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.COMPLETED,
            message="Workload completed successfully",
            module=module,
            details={
                "duration_ms": duration_ms,
                "rows_processed": rows_processed,
                "metrics": metrics,
            },
        )

    def log_failed(
        self,
        workload_id: UUID,
        error: str,
        error_code: Optional[str] = None,
        retry_count: int = 0,
        max_retries: int = 3,
        module: str = "reactors",
    ) -> UUID:
        """Log workload failure.

        Args:
            workload_id: UUID of the workload
            error: Error message
            error_code: Error code
            retry_count: Current retry count
            max_retries: Maximum retries allowed
            module: Module name

        Returns:
            UUID of the log entry
        """
        will_retry = retry_count < max_retries
        return self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.FAILED,
            message=f"Workload failed: {error}",
            module=module,
            severity=LogSeverity.ERROR,
            details={
                "error": error,
                "error_code": error_code,
                "retry_count": retry_count,
                "max_retries": max_retries,
                "will_retry": will_retry,
            },
        )

    def log_timeout(
        self,
        workload_id: UUID,
        timeout_seconds: int,
        module: str = "reactors",
    ) -> UUID:
        """Log workload timeout.

        Args:
            workload_id: UUID of the workload
            timeout_seconds: Configured timeout in seconds
            module: Module name

        Returns:
            UUID of the log entry
        """
        return self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.TIMEOUT,
            message=f"Workload timed out after {timeout_seconds}s",
            module=module,
            severity=LogSeverity.ERROR,
            details={"timeout_seconds": timeout_seconds},
        )

    def log_cancelled(
        self,
        workload_id: UUID,
        context: RequestContext,
    ) -> UUID:
        """Log workload cancellation.

        Args:
            workload_id: UUID of the workload
            context: Request context

        Returns:
            UUID of the log entry
        """
        return self.log_with_context(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.CANCELLED,
            message="Workload cancelled by user",
            context=context,
            severity=LogSeverity.WARNING,
        )

    # =========================================================================
    # Retry Event Helpers
    # =========================================================================

    def log_retry_scheduled(
        self,
        workload_id: UUID,
        retry_count: int,
        max_retries: int,
        module: str = "reactors",
    ) -> UUID:
        """Log that a retry has been scheduled.

        Args:
            workload_id: UUID of the workload
            retry_count: Current retry count
            max_retries: Maximum retries allowed
            module: Module name

        Returns:
            UUID of the log entry
        """
        return self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.RETRY_SCHEDULED,
            message=f"Retry {retry_count + 1}/{max_retries} scheduled",
            module=module,
            severity=LogSeverity.WARNING,
            details={
                "retry_count": retry_count,
                "max_retries": max_retries,
                "attempt": retry_count + 1,
            },
        )

    def log_retry_started(
        self,
        workload_id: UUID,
        retry_count: int,
        module: str = "reactors",
    ) -> UUID:
        """Log that a retry attempt has started.

        Args:
            workload_id: UUID of the workload
            retry_count: Current retry count
            module: Module name

        Returns:
            UUID of the log entry
        """
        return self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.RETRY_STARTED,
            message=f"Retry attempt {retry_count} started",
            module=module,
            details={"retry_count": retry_count},
        )

    # =========================================================================
    # Error Event Helpers
    # =========================================================================

    def log_validation_error(
        self,
        workload_id: UUID,
        error: str,
        context: RequestContext,
        details: Optional[dict[str, Any]] = None,
    ) -> UUID:
        """Log validation error.

        Args:
            workload_id: UUID of the workload
            error: Error message
            context: Request context
            details: Additional error details

        Returns:
            UUID of the log entry
        """
        return self.log_with_context(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.VALIDATION_ERROR,
            message=f"Validation failed: {error}",
            context=context,
            severity=LogSeverity.WARNING,
            details={"error": error, **(details or {})},
        )

    def log_dispatch_error(
        self,
        workload_id: UUID,
        error: str,
        reactor_id: Optional[str] = None,
        module: str = "reactors",
    ) -> UUID:
        """Log dispatch error.

        Args:
            workload_id: UUID of the workload
            error: Error message
            reactor_id: Reactor ID if dispatch was attempted
            module: Module name

        Returns:
            UUID of the log entry
        """
        return self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.DISPATCH_ERROR,
            message=f"Dispatch failed: {error}",
            module=module,
            severity=LogSeverity.ERROR,
            details={"error": error, "reactor_id": reactor_id},
        )

    def log_callback_error(
        self,
        workload_id: UUID,
        error: str,
        callback_type: str,
        module: str = "reactors",
    ) -> UUID:
        """Log callback processing error.

        Args:
            workload_id: UUID of the workload
            error: Error message
            callback_type: Type of callback (progress/complete)
            module: Module name

        Returns:
            UUID of the log entry
        """
        return self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.CALLBACK_ERROR,
            message=f"Callback processing failed: {error}",
            module=module,
            severity=LogSeverity.ERROR,
            details={"error": error, "callback_type": callback_type},
        )

    # =========================================================================
    # Query Methods
    # =========================================================================

    def list_logs(
        self,
        filters: WorkloadLogFilter,
        page: int = 1,
        page_size: int = 50,
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> WorkloadLogList:
        """List workload logs with filtering and pagination.

        Args:
            filters: Filter criteria
            page: Page number
            page_size: Items per page
            sort_by: Field to sort by
            sort_order: Sort direction

        Returns:
            Paginated list of logs
        """
        return self.repository.list_logs(
            filters=filters,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    def get_logs_for_workload(
        self,
        workload_id: UUID,
        limit: int = 100,
    ) -> list[WorkloadLogEntry]:
        """Get all logs for a specific workload.

        Args:
            workload_id: UUID of the workload
            limit: Maximum entries to return

        Returns:
            List of log entries
        """
        return self.repository.get_logs_for_workload(workload_id, limit)

    def get_stats(self, filters: WorkloadLogFilter) -> WorkloadLogStats:
        """Get aggregated statistics.

        Args:
            filters: Filter criteria

        Returns:
            Aggregated statistics
        """
        return self.repository.get_stats(filters)

    def cleanup_old_logs(self, retention_days: int = 90) -> dict[str, int]:
        """Clean up old logs based on retention policy.

        Args:
            retention_days: Days to retain logs

        Returns:
            Cleanup statistics
        """
        return self.repository.cleanup_old_logs(retention_days)
