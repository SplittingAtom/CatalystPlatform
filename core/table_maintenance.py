"""Iceberg table maintenance service.

Provides operations for maintaining Iceberg tables:
- Snapshot expiration (available in PyIceberg 0.10.0)
- Health analysis
- Future: Compaction, orphan cleanup, manifest rewrite
"""

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional


from core.table_health_analyzer import TableHealthAnalyzer, get_table_health_analyzer
from core.table_maintenance_repository import (
    TableMaintenanceRepository,
    get_table_maintenance_repository,
)
from models.table_maintenance import (
    CatalogHealthSummary,
    MaintenanceOperationResult,
    MaintenanceOperationType,
    MaintenanceRequest,
    MaintenanceResult,
    MaintenanceStatus,
    MaintenanceTriggerType,
    SnapshotExpirationOptions,
    TableHealthReport,
)

logger = logging.getLogger(__name__)


class TableMaintenanceService:
    """Service for executing table maintenance operations.

    Currently supports:
    - Health analysis (metadata-only)
    - Snapshot expiration (via PyIceberg)

    Future support (when PyIceberg adds these):
    - Compaction (rewrite_data_files)
    - Orphan cleanup (remove_orphan_files)
    - Manifest rewrite (rewrite_manifests)
    """

    def __init__(
        self,
        repository: Optional[TableMaintenanceRepository] = None,
        analyzer: Optional[TableHealthAnalyzer] = None,
    ):
        """Initialize the service.

        Args:
            repository: Optional repository for history tracking.
                Uses global instance if not provided.
            analyzer: Optional health analyzer.
                Uses global instance if not provided.
        """
        self.repository = repository or get_table_maintenance_repository()
        self.analyzer = analyzer or get_table_health_analyzer()
        self._catalog = None

    @property
    def catalog(self):
        """Lazy-load catalog to avoid circular imports."""
        if self._catalog is None:
            from core.catalog import Catalog
            self._catalog = Catalog()
        return self._catalog

    def _parse_table_identifier(
        self, table_identifier: str
    ) -> tuple[str, str]:
        """Parse table identifier into namespace and table name.

        Args:
            table_identifier: Full identifier (catalog.namespace.table or namespace.table)

        Returns:
            Tuple of (namespace, table_name)
        """
        parts = table_identifier.split(".")
        if len(parts) == 3:
            return f"{parts[0]}.{parts[1]}", parts[2]
        elif len(parts) == 2:
            return parts[0], parts[1]
        else:
            raise ValueError(f"Invalid table identifier: {table_identifier}")

    # =========================================================================
    # Health Analysis
    # =========================================================================

    def get_table_health(
        self,
        table_identifier: str,
        thresholds: Optional[dict[str, Any]] = None,
    ) -> TableHealthReport:
        """Get health report for a table.

        Args:
            table_identifier: Full table identifier
            thresholds: Optional custom thresholds for analysis

        Returns:
            TableHealthReport with metrics, tags, and score
        """
        table = self.catalog.get_table(table_identifier)
        analyzer = (
            TableHealthAnalyzer(thresholds) if thresholds else self.analyzer
        )
        return analyzer.analyze(table, table_identifier)

    def get_catalog_health_summary(
        self,
        namespace: Optional[str] = None,
    ) -> CatalogHealthSummary:
        """Get aggregated health summary across tables.

        Args:
            namespace: Optional namespace to filter tables

        Returns:
            CatalogHealthSummary with aggregated stats
        """
        # Get list of tables
        if namespace:
            tables = self.catalog.list_tables(namespace)
        else:
            tables = self.catalog.list_all_tables()

        summaries = []
        healthy_count = 0
        warning_count = 0
        critical_count = 0
        needs_maintenance = 0

        for table_id in tables:
            try:
                report = self.get_table_health(table_id)

                # Categorize by health score
                if report.health_score >= 80:
                    healthy_count += 1
                elif report.health_score >= 50:
                    warning_count += 1
                else:
                    critical_count += 1

                # Check if needs maintenance
                if any(
                    tag.tag_type.value.startswith("needs_")
                    for tag in report.tags
                ):
                    needs_maintenance += 1

                summaries.append(
                    {
                        "table_identifier": table_id,
                        "health_score": report.health_score,
                        "tag_count": len(report.tags),
                        "snapshot_count": report.metrics.snapshots.count,
                    }
                )
            except Exception as e:
                logger.warning(f"Failed to analyze table {table_id}: {e}")
                summaries.append(
                    {
                        "table_identifier": table_id,
                        "health_score": None,
                        "error": str(e),
                    }
                )

        return CatalogHealthSummary(
            total_tables=len(tables),
            healthy_tables=healthy_count,
            warning_tables=warning_count,
            critical_tables=critical_count,
            tables_needing_maintenance=needs_maintenance,
            analyzed_at=datetime.now(timezone.utc),
            table_summaries=summaries,
        )

    # =========================================================================
    # Maintenance Operations
    # =========================================================================

    def run_maintenance(
        self,
        table_identifier: str,
        request: MaintenanceRequest,
        user_id: Optional[str] = None,
    ) -> MaintenanceResult:
        """Run maintenance operations on a table.

        Args:
            table_identifier: Full table identifier
            request: MaintenanceRequest with operations to run
            user_id: Optional user ID for audit

        Returns:
            MaintenanceResult with operation results
        """
        namespace, table_name = self._parse_table_identifier(table_identifier)
        started_at = datetime.now(timezone.utc)

        result = MaintenanceResult(
            table_identifier=table_identifier,
            namespace=namespace,
            table_name=table_name,
            dry_run=request.dry_run,
            started_at=started_at,
            total_operations=len(request.operations),
        )

        # Map trigger type
        trigger = MaintenanceTriggerType.API
        if request.triggered_by:
            try:
                trigger = MaintenanceTriggerType(request.triggered_by)
            except ValueError:
                pass

        for operation_type in request.operations:
            try:
                if operation_type == MaintenanceOperationType.SNAPSHOT_EXPIRATION:
                    op_result = self._expire_snapshots(
                        table_identifier=table_identifier,
                        namespace=namespace,
                        table_name=table_name,
                        options=request.snapshot_expiration
                        or SnapshotExpirationOptions(),
                        dry_run=request.dry_run,
                        trigger=trigger,
                        user_id=user_id,
                    )
                elif operation_type == MaintenanceOperationType.HEALTH_ANALYSIS:
                    op_result = self._run_health_analysis(
                        table_identifier=table_identifier,
                        namespace=namespace,
                        table_name=table_name,
                        dry_run=request.dry_run,
                        trigger=trigger,
                        user_id=user_id,
                    )
                elif operation_type in (
                    MaintenanceOperationType.COMPACTION,
                    MaintenanceOperationType.ORPHAN_CLEANUP,
                    MaintenanceOperationType.MANIFEST_REWRITE,
                ):
                    op_result = MaintenanceOperationResult(
                        operation_type=operation_type,
                        status=MaintenanceStatus.SKIPPED,
                        message=f"{operation_type.value} not yet supported in PyIceberg",
                        dry_run=request.dry_run,
                    )
                    result.skipped_operations += 1
                else:
                    op_result = MaintenanceOperationResult(
                        operation_type=operation_type,
                        status=MaintenanceStatus.SKIPPED,
                        message=f"Unknown operation type: {operation_type}",
                        dry_run=request.dry_run,
                    )
                    result.skipped_operations += 1

                result.operations.append(op_result)

                if op_result.status == MaintenanceStatus.COMPLETED:
                    result.successful_operations += 1
                elif op_result.status == MaintenanceStatus.FAILED:
                    result.failed_operations += 1

            except Exception as e:
                logger.error(f"Error running {operation_type}: {e}")
                result.operations.append(
                    MaintenanceOperationResult(
                        operation_type=operation_type,
                        status=MaintenanceStatus.FAILED,
                        message=f"Operation failed: {str(e)}",
                        dry_run=request.dry_run,
                        error_message=str(e),
                    )
                )
                result.failed_operations += 1

        result.completed_at = datetime.now(timezone.utc)
        return result

    def _expire_snapshots(
        self,
        table_identifier: str,
        namespace: str,
        table_name: str,
        options: SnapshotExpirationOptions,
        dry_run: bool,
        trigger: MaintenanceTriggerType,
        user_id: Optional[str],
    ) -> MaintenanceOperationResult:
        """Expire old snapshots from a table.

        Uses PyIceberg's maintenance.expire_snapshots() API.
        """
        start_time = time.perf_counter()

        # Get table and current state
        table = self.catalog.get_table(table_identifier)
        snapshots = list(table.snapshots())
        current_count = len(snapshots)

        # Collect metrics before
        metrics_before = self.analyzer.analyze(table, table_identifier).metrics

        # Calculate expiration cutoff
        expire_before = datetime.now(timezone.utc) - timedelta(days=options.max_age_days)

        # Feature Store pin-respect (CAT-141 / spec D1): pins belonging to
        # training datasets younger than the protection window must survive.
        # Fail-closed — if the registry can't be consulted, refuse to expire
        # rather than silently destroy reproducibility.
        from core.feature_pin_protection import (
            PinProtectionUnavailable,
            collect_protected_pins,
        )

        try:
            protected_pins = collect_protected_pins(table_identifier)
        except PinProtectionUnavailable as e:
            return MaintenanceOperationResult(
                operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                status=MaintenanceStatus.FAILED,
                message=(
                    "Snapshot expiry refused: feature-registry pin protection "
                    f"could not be consulted ({e})"
                ),
                dry_run=dry_run,
                error_message=str(e),
                duration_ms=int((time.perf_counter() - start_time) * 1000),
            )

        pin_clamped = False
        protected_present = [
            s for s in snapshots
            if s.snapshot_id in protected_pins
            and datetime.fromtimestamp(s.timestamp_ms / 1000, tz=timezone.utc) < expire_before
        ]
        if protected_present:
            # older_than() expires strictly-older snapshots, so clamping the
            # cutoff to the oldest protected snapshot keeps every protected
            # pin alive (and, conservatively, anything newer than it).
            expire_before = min(
                datetime.fromtimestamp(s.timestamp_ms / 1000, tz=timezone.utc)
                for s in protected_present
            )
            pin_clamped = True
            logger.info(
                "Pin-respect clamped snapshot expiry on %s to %s (%d protected pin(s): %s)",
                table_identifier, expire_before.isoformat(), len(protected_present),
                ", ".join(
                    f"{s.snapshot_id}←{'/'.join(protected_pins[s.snapshot_id])}"
                    for s in protected_present
                ),
            )

        # Find snapshots that would be expired
        eligible_for_expiration = [
            s for s in snapshots
            if datetime.fromtimestamp(s.timestamp_ms / 1000, tz=timezone.utc) < expire_before
        ]

        # Ensure we keep minimum
        snapshots_to_expire = max(
            0, len(eligible_for_expiration) - max(0, options.min_to_keep - (current_count - len(eligible_for_expiration)))
        )

        # Actually calculate which ones to keep
        # We want to keep at least min_to_keep snapshots total
        keep_count = max(options.min_to_keep, current_count - len(eligible_for_expiration))
        actual_expire_count = max(0, current_count - keep_count)

        if actual_expire_count <= 0:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            return MaintenanceOperationResult(
                operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                status=MaintenanceStatus.SKIPPED,
                message=f"No eligible snapshots to expire. Current count: {current_count}, min to keep: {options.min_to_keep}",
                dry_run=dry_run,
                metrics_before=metrics_before,
                duration_ms=duration_ms,
            )

        if dry_run:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            return MaintenanceOperationResult(
                operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                status=MaintenanceStatus.COMPLETED,
                message=f"Dry run: Would expire up to {len(eligible_for_expiration)} snapshots older than {options.max_age_days} days",
                dry_run=True,
                metrics_before=metrics_before,
                snapshots_expired=0,
                duration_ms=duration_ms,
                preview={
                    "eligible_for_expiration": len(eligible_for_expiration),
                    "current_snapshot_count": current_count,
                    "min_to_keep": options.min_to_keep,
                    "expire_before": expire_before.isoformat(),
                    "oldest_snapshot_ids": [s.snapshot_id for s in eligible_for_expiration[:5]],
                    "pin_protection": {
                        "clamped": pin_clamped,
                        "protected_snapshot_ids": sorted(protected_pins),
                        "protected_by_datasets": sorted(
                            {name for names in protected_pins.values() for name in names}
                        ),
                    },
                },
            )

        # Create history record
        operation_id = None
        if self.repository:
            operation_id = self.repository.create_operation(
                table_identifier=table_identifier,
                namespace=namespace,
                table_name=table_name,
                operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                triggered_by=trigger,
                triggered_by_user_id=user_id,
                dry_run=dry_run,
                metrics_before=metrics_before.model_dump(mode='json') if metrics_before else None,
            )

        try:
            # Execute expiration using PyIceberg API
            table.maintenance.expire_snapshots().older_than(expire_before).commit()

            # Reload table to get updated state
            table = self.catalog.get_table(table_identifier)
            new_count = len(list(table.snapshots()))
            expired_count = current_count - new_count

            # Collect metrics after
            metrics_after = self.analyzer.analyze(table, table_identifier).metrics

            duration_ms = int((time.perf_counter() - start_time) * 1000)

            # Update history
            if self.repository and operation_id:
                self.repository.complete_operation(
                    operation_id=operation_id,
                    status=MaintenanceStatus.COMPLETED,
                    duration_ms=duration_ms,
                    metrics_after=metrics_after.model_dump(mode='json') if metrics_after else None,
                    snapshots_expired=expired_count,
                )

            return MaintenanceOperationResult(
                operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                status=MaintenanceStatus.COMPLETED,
                message=f"Expired {expired_count} snapshots. New count: {new_count}",
                dry_run=False,
                metrics_before=metrics_before,
                metrics_after=metrics_after,
                snapshots_expired=expired_count,
                duration_ms=duration_ms,
            )

        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)

            if self.repository and operation_id:
                self.repository.fail_operation(
                    operation_id=operation_id,
                    error_message=str(e),
                    duration_ms=duration_ms,
                )

            raise

    def _run_health_analysis(
        self,
        table_identifier: str,
        namespace: str,
        table_name: str,
        dry_run: bool,
        trigger: MaintenanceTriggerType,
        user_id: Optional[str],
    ) -> MaintenanceOperationResult:
        """Run health analysis and record it."""
        start_time = time.perf_counter()

        # Create history record
        operation_id = None
        if self.repository:
            operation_id = self.repository.create_operation(
                table_identifier=table_identifier,
                namespace=namespace,
                table_name=table_name,
                operation_type=MaintenanceOperationType.HEALTH_ANALYSIS,
                triggered_by=trigger,
                triggered_by_user_id=user_id,
                dry_run=dry_run,
            )

        try:
            # Run analysis
            report = self.get_table_health(table_identifier)

            duration_ms = int((time.perf_counter() - start_time) * 1000)

            if self.repository and operation_id:
                self.repository.complete_operation(
                    operation_id=operation_id,
                    status=MaintenanceStatus.COMPLETED,
                    duration_ms=duration_ms,
                    metrics_after=report.metrics.model_dump(mode='json'),
                )

            return MaintenanceOperationResult(
                operation_type=MaintenanceOperationType.HEALTH_ANALYSIS,
                status=MaintenanceStatus.COMPLETED,
                message=f"Analysis complete. Health score: {report.health_score}, Tags: {len(report.tags)}",
                dry_run=dry_run,
                metrics_after=report.metrics,
                duration_ms=duration_ms,
                preview={
                    "health_score": report.health_score,
                    "tags": [t.model_dump(mode='json') for t in report.tags],
                    "recommendations": [
                        t.operation_type.value
                        for t in report.tags
                        if t.operation_type
                    ],
                },
            )

        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)

            if self.repository and operation_id:
                self.repository.fail_operation(
                    operation_id=operation_id,
                    error_message=str(e),
                    duration_ms=duration_ms,
                )

            raise


# Global instance
_global_service: Optional[TableMaintenanceService] = None


def get_table_maintenance_service() -> TableMaintenanceService:
    """Get the global table maintenance service instance."""
    global _global_service
    if _global_service is None:
        _global_service = TableMaintenanceService()
    return _global_service
