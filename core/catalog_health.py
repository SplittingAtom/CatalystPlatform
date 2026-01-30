"""Catalog health checks and auto-repair system.

Provides comprehensive health monitoring with automated issue detection
and optional repair capabilities for the Iceberg catalog.
"""

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Optional

from config.settings import get_app_db_uri
from core.catalog_health_repository import CatalogHealthRepository
from models.catalog_health import (
    BucketCheckResult,
    CatalogHealthSummary,
    CatalogIssue,
    CheckResult,
    HealthCheckType,
    HealthRunDetail,
    HealthStatus,
    IssueCreate,
    IssueSeverity,
    NamespaceCheckResult,
    RepairAction,
    RepairResult,
    RepairStatus,
    TableCheckResult,
    TriggerType,
)

logger = logging.getLogger(__name__)


class CatalogHealthChecker:
    """Performs catalog health checks and auto-repair operations.

    Health checks include:
    - database_connectivity: Verify catalog database is accessible
    - bucket_connectivity: Test S3 bucket connections
    - namespace_consistency: Verify namespace properties are valid
    - table_accessibility: Check tables can be loaded
    - snapshot_integrity: Verify snapshot manifests are accessible (expensive)
    - orphan_detection: Find orphaned metadata entries (expensive)
    """

    # Default check types (non-expensive)
    DEFAULT_CHECK_TYPES = [
        HealthCheckType.DATABASE_CONNECTIVITY,
        HealthCheckType.BUCKET_CONNECTIVITY,
        HealthCheckType.NAMESPACE_CONSISTENCY,
        HealthCheckType.TABLE_ACCESSIBILITY,
    ]

    # Expensive check types (only run when explicitly requested)
    EXPENSIVE_CHECK_TYPES = [
        HealthCheckType.SNAPSHOT_INTEGRITY,
        HealthCheckType.ORPHAN_DETECTION,
    ]

    def __init__(self, repository: Optional[CatalogHealthRepository] = None):
        """Initialize the health checker.

        Args:
            repository: Health repository for storing results.
                If None, will create one using the default connection.
        """
        self._repository = repository
        self._catalog = None
        self._storage_repo = None

    def _get_repository(self) -> CatalogHealthRepository:
        """Get or create the health repository."""
        if self._repository is None:
            db_uri = get_app_db_uri()
            if not db_uri:
                raise ValueError("Application database not configured")
            self._repository = CatalogHealthRepository(db_uri)
        return self._repository

    def _get_catalog(self):
        """Lazy-load the catalog instance."""
        if self._catalog is None:
            from core.catalog import Catalog
            self._catalog = Catalog()
        return self._catalog

    def _get_storage_repository(self):
        """Lazy-load the storage repository."""
        if self._storage_repo is None:
            from core.storage_repository import StorageRepository
            db_uri = get_app_db_uri()
            if db_uri:
                self._storage_repo = StorageRepository(db_uri)
        return self._storage_repo

    # =========================================================================
    # Main Health Check Runner
    # =========================================================================

    def run_health_checks(
        self,
        check_types: Optional[list[HealthCheckType]] = None,
        include_expensive_checks: bool = False,
        timeout_seconds: int = 300,
        triggered_by: Optional[str] = None,
        trigger_type: TriggerType = TriggerType.MANUAL,
    ) -> HealthRunDetail:
        """Run a complete health check.

        Args:
            check_types: Specific check types to run. If None, runs default checks.
            include_expensive_checks: Whether to include expensive checks.
            timeout_seconds: Maximum time for the health check run.
            triggered_by: Who or what triggered the check.
            trigger_type: How the check was triggered.

        Returns:
            Detailed health run results.
        """
        start_time = time.perf_counter()
        repo = self._get_repository()

        # Determine which checks to run
        if check_types is None:
            check_types = self.DEFAULT_CHECK_TYPES.copy()
            if include_expensive_checks:
                check_types.extend(self.EXPENSIVE_CHECK_TYPES)

        # Create health run record
        run_id = repo.create_health_run(
            check_types=check_types,
            include_expensive_checks=include_expensive_checks,
            triggered_by=triggered_by,
            trigger_type=trigger_type,
        )

        results: list[CheckResult] = []
        issues_created = 0
        issues_updated = 0
        error_message: Optional[str] = None

        try:
            # Run each check type
            for check_type in check_types:
                check_results = self._run_check(check_type)
                results.extend(check_results)

                # Process issues from results
                for result in check_results:
                    if result.status in [HealthStatus.WARNING, HealthStatus.ERROR]:
                        issue_id, is_new = self._create_issue_from_result(result)
                        if is_new:
                            issues_created += 1
                        else:
                            issues_updated += 1

            # Save all results
            repo.save_check_results_batch(run_id, results)

        except Exception as e:
            logger.exception(f"Health check run failed: {e}")
            error_message = str(e)

        # Calculate statistics
        duration_ms = int((time.perf_counter() - start_time) * 1000)
        total_checks = len(results)
        passed_checks = sum(1 for r in results if r.status == HealthStatus.HEALTHY)
        warning_checks = sum(1 for r in results if r.status == HealthStatus.WARNING)
        failed_checks = sum(1 for r in results if r.status == HealthStatus.ERROR)

        # Determine overall status
        if error_message:
            overall_status = HealthStatus.ERROR
        elif failed_checks > 0:
            overall_status = HealthStatus.ERROR
        elif warning_checks > 0:
            overall_status = HealthStatus.WARNING
        elif total_checks > 0:
            overall_status = HealthStatus.HEALTHY
        else:
            overall_status = HealthStatus.UNKNOWN

        # Build summary
        summary = self._build_summary(results)

        # Complete the run
        repo.complete_health_run(
            run_id=run_id,
            status=overall_status,
            total_checks=total_checks,
            passed_checks=passed_checks,
            warning_checks=warning_checks,
            failed_checks=failed_checks,
            duration_ms=duration_ms,
            summary=summary,
            error_message=error_message,
        )

        # Update metrics
        self._update_metrics(overall_status, results)

        return HealthRunDetail(
            id=run_id,
            started_at=datetime.now(timezone.utc),
            completed_at=datetime.now(timezone.utc),
            status=overall_status,
            triggered_by=triggered_by,
            trigger_type=trigger_type,
            check_types=check_types,
            include_expensive_checks=include_expensive_checks,
            total_checks=total_checks,
            passed_checks=passed_checks,
            warning_checks=warning_checks,
            failed_checks=failed_checks,
            duration_ms=duration_ms,
            results=results,
            issues_created=issues_created,
            issues_updated=issues_updated,
            summary=summary,
            error_message=error_message,
        )

    def _run_check(self, check_type: HealthCheckType) -> list[CheckResult]:
        """Run a specific type of health check."""
        if check_type == HealthCheckType.DATABASE_CONNECTIVITY:
            return [self.check_database_connectivity()]
        elif check_type == HealthCheckType.BUCKET_CONNECTIVITY:
            return self.check_bucket_connectivity()
        elif check_type == HealthCheckType.NAMESPACE_CONSISTENCY:
            return self.check_namespace_consistency()
        elif check_type == HealthCheckType.TABLE_ACCESSIBILITY:
            return self.check_table_accessibility()
        elif check_type == HealthCheckType.SNAPSHOT_INTEGRITY:
            return self.check_snapshot_integrity()
        elif check_type == HealthCheckType.ORPHAN_DETECTION:
            return self.check_orphaned_metadata()
        else:
            logger.warning(f"Unknown check type: {check_type}")
            return []

    # =========================================================================
    # Individual Health Checks
    # =========================================================================

    def check_database_connectivity(self) -> CheckResult:
        """Check if the catalog database is accessible."""
        start_time = time.perf_counter()

        try:
            catalog = self._get_catalog()
            # Try to list namespaces to verify connectivity
            namespaces = catalog.list_namespaces()
            duration_ms = int((time.perf_counter() - start_time) * 1000)

            return CheckResult(
                check_type=HealthCheckType.DATABASE_CONNECTIVITY,
                status=HealthStatus.HEALTHY,
                message=f"Database connected. Found {len(namespaces)} namespaces.",
                resource_type="database",
                resource_identifier="catalog_db",
                details={"namespace_count": len(namespaces)},
                duration_ms=duration_ms,
            )
        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            return CheckResult(
                check_type=HealthCheckType.DATABASE_CONNECTIVITY,
                status=HealthStatus.ERROR,
                message=f"Database connection failed: {e}",
                resource_type="database",
                resource_identifier="catalog_db",
                details={"error": str(e)},
                duration_ms=duration_ms,
            )

    def check_bucket_connectivity(self) -> list[BucketCheckResult]:
        """Check connectivity for all configured S3 buckets."""
        results: list[BucketCheckResult] = []
        storage_repo = self._get_storage_repository()

        if not storage_repo:
            return [BucketCheckResult(
                check_type=HealthCheckType.BUCKET_CONNECTIVITY,
                status=HealthStatus.WARNING,
                message="Storage repository not configured",
                resource_type="bucket",
            )]

        try:
            buckets = storage_repo.list_buckets(include_disabled=False)

            for bucket in buckets:
                start_time = time.perf_counter()

                try:
                    test_result = storage_repo.test_bucket_connectivity(bucket.id)
                    duration_ms = int((time.perf_counter() - start_time) * 1000)

                    if test_result.success:
                        status = HealthStatus.HEALTHY
                        message = f"Bucket '{bucket.name}' is accessible"
                    else:
                        status = HealthStatus.ERROR
                        message = test_result.message or "Connectivity test failed"

                    results.append(BucketCheckResult(
                        check_type=HealthCheckType.BUCKET_CONNECTIVITY,
                        status=status,
                        message=message,
                        resource_type="bucket",
                        resource_identifier=bucket.bucket_name,
                        bucket_id=str(bucket.id),
                        bucket_name=bucket.bucket_name,
                        endpoint=bucket.endpoint,
                        can_read=test_result.can_read,
                        can_write=test_result.can_write,
                        latency_ms=test_result.latency_ms,
                        duration_ms=duration_ms,
                    ))
                except Exception as e:
                    duration_ms = int((time.perf_counter() - start_time) * 1000)
                    results.append(BucketCheckResult(
                        check_type=HealthCheckType.BUCKET_CONNECTIVITY,
                        status=HealthStatus.ERROR,
                        message=f"Failed to test bucket '{bucket.name}': {e}",
                        resource_type="bucket",
                        resource_identifier=bucket.bucket_name,
                        bucket_id=str(bucket.id),
                        bucket_name=bucket.bucket_name,
                        endpoint=bucket.endpoint,
                        duration_ms=duration_ms,
                    ))

        except Exception as e:
            results.append(BucketCheckResult(
                check_type=HealthCheckType.BUCKET_CONNECTIVITY,
                status=HealthStatus.ERROR,
                message=f"Failed to list buckets: {e}",
                resource_type="bucket",
            ))

        return results

    def check_namespace_consistency(self) -> list[NamespaceCheckResult]:
        """Check namespace properties for consistency."""
        results: list[NamespaceCheckResult] = []
        catalog = self._get_catalog()

        try:
            namespaces = catalog.list_namespaces()

            for namespace in namespaces:
                start_time = time.perf_counter()

                try:
                    props = catalog.get_namespace_properties(namespace)
                    tables = catalog.list_tables(namespace)
                    duration_ms = int((time.perf_counter() - start_time) * 1000)

                    quality_tier = props.get("quality")
                    has_quality = quality_tier is not None

                    if has_quality:
                        status = HealthStatus.HEALTHY
                        message = f"Namespace '{namespace}' has quality tier '{quality_tier}'"
                    else:
                        status = HealthStatus.WARNING
                        message = f"Namespace '{namespace}' is missing quality tier property"

                    results.append(NamespaceCheckResult(
                        check_type=HealthCheckType.NAMESPACE_CONSISTENCY,
                        status=status,
                        message=message,
                        resource_type="namespace",
                        resource_identifier=namespace,
                        namespace=namespace,
                        has_quality_tier=has_quality,
                        quality_tier=quality_tier,
                        table_count=len(tables),
                        duration_ms=duration_ms,
                    ))

                except Exception as e:
                    duration_ms = int((time.perf_counter() - start_time) * 1000)
                    results.append(NamespaceCheckResult(
                        check_type=HealthCheckType.NAMESPACE_CONSISTENCY,
                        status=HealthStatus.ERROR,
                        message=f"Failed to check namespace '{namespace}': {e}",
                        resource_type="namespace",
                        resource_identifier=namespace,
                        namespace=namespace,
                        duration_ms=duration_ms,
                    ))

        except Exception as e:
            results.append(NamespaceCheckResult(
                check_type=HealthCheckType.NAMESPACE_CONSISTENCY,
                status=HealthStatus.ERROR,
                message=f"Failed to list namespaces: {e}",
                resource_type="namespace",
            ))

        return results

    def check_table_accessibility(self) -> list[TableCheckResult]:
        """Check that all tables can be loaded and have valid snapshots."""
        results: list[TableCheckResult] = []
        catalog = self._get_catalog()

        try:
            namespaces = catalog.list_namespaces()

            for namespace in namespaces:
                try:
                    tables = catalog.list_tables(namespace)

                    for table_name in tables:
                        table_id = f"{namespace}.{table_name}"
                        start_time = time.perf_counter()

                        try:
                            table = catalog.get_table(table_id)
                            snapshot = table.current_snapshot()
                            schema = table.schema()
                            duration_ms = int((time.perf_counter() - start_time) * 1000)

                            has_snapshot = snapshot is not None
                            snapshot_count = len(list(table.snapshots()))

                            if has_snapshot:
                                status = HealthStatus.HEALTHY
                                message = f"Table '{table_id}' is accessible with {snapshot_count} snapshot(s)"
                            else:
                                status = HealthStatus.WARNING
                                message = f"Table '{table_id}' has no current snapshot"

                            results.append(TableCheckResult(
                                check_type=HealthCheckType.TABLE_ACCESSIBILITY,
                                status=status,
                                message=message,
                                resource_type="table",
                                resource_identifier=table_id,
                                table_identifier=table_id,
                                has_current_snapshot=has_snapshot,
                                snapshot_count=snapshot_count,
                                schema_field_count=len(schema.fields),
                                duration_ms=duration_ms,
                            ))

                        except Exception as e:
                            duration_ms = int((time.perf_counter() - start_time) * 1000)
                            results.append(TableCheckResult(
                                check_type=HealthCheckType.TABLE_ACCESSIBILITY,
                                status=HealthStatus.ERROR,
                                message=f"Failed to load table '{table_id}': {e}",
                                resource_type="table",
                                resource_identifier=table_id,
                                table_identifier=table_id,
                                duration_ms=duration_ms,
                            ))

                except Exception as e:
                    logger.warning(f"Failed to list tables in namespace '{namespace}': {e}")

        except Exception as e:
            results.append(TableCheckResult(
                check_type=HealthCheckType.TABLE_ACCESSIBILITY,
                status=HealthStatus.ERROR,
                message=f"Failed to check table accessibility: {e}",
                resource_type="table",
            ))

        return results

    def check_snapshot_integrity(self) -> list[CheckResult]:
        """Check snapshot manifest accessibility (expensive check)."""
        results: list[CheckResult] = []
        catalog = self._get_catalog()

        try:
            namespaces = catalog.list_namespaces()

            for namespace in namespaces:
                try:
                    tables = catalog.list_tables(namespace)

                    for table_name in tables:
                        table_id = f"{namespace}.{table_name}"
                        start_time = time.perf_counter()

                        try:
                            table = catalog.get_table(table_id)
                            snapshot = table.current_snapshot()

                            if snapshot is None:
                                duration_ms = int((time.perf_counter() - start_time) * 1000)
                                results.append(CheckResult(
                                    check_type=HealthCheckType.SNAPSHOT_INTEGRITY,
                                    status=HealthStatus.WARNING,
                                    message=f"Table '{table_id}' has no snapshot to check",
                                    resource_type="table",
                                    resource_identifier=table_id,
                                    duration_ms=duration_ms,
                                ))
                                continue

                            # Try to access manifests
                            manifests = list(snapshot.manifests(table.io))
                            duration_ms = int((time.perf_counter() - start_time) * 1000)

                            results.append(CheckResult(
                                check_type=HealthCheckType.SNAPSHOT_INTEGRITY,
                                status=HealthStatus.HEALTHY,
                                message=f"Table '{table_id}' snapshot has {len(manifests)} accessible manifest(s)",
                                resource_type="table",
                                resource_identifier=table_id,
                                details={
                                    "snapshot_id": snapshot.snapshot_id,
                                    "manifest_count": len(manifests),
                                },
                                duration_ms=duration_ms,
                            ))

                        except Exception as e:
                            duration_ms = int((time.perf_counter() - start_time) * 1000)
                            results.append(CheckResult(
                                check_type=HealthCheckType.SNAPSHOT_INTEGRITY,
                                status=HealthStatus.ERROR,
                                message=f"Snapshot integrity check failed for '{table_id}': {e}",
                                resource_type="table",
                                resource_identifier=table_id,
                                details={"error": str(e)},
                                duration_ms=duration_ms,
                            ))

                except Exception as e:
                    logger.warning(f"Failed to check snapshots in namespace '{namespace}': {e}")

        except Exception as e:
            results.append(CheckResult(
                check_type=HealthCheckType.SNAPSHOT_INTEGRITY,
                status=HealthStatus.ERROR,
                message=f"Failed to check snapshot integrity: {e}",
                resource_type="table",
            ))

        return results

    def check_orphaned_metadata(self) -> list[CheckResult]:
        """Check for orphaned metadata entries (expensive check).

        This is a placeholder for Phase 2 implementation.
        """
        # Placeholder for future implementation
        return [CheckResult(
            check_type=HealthCheckType.ORPHAN_DETECTION,
            status=HealthStatus.HEALTHY,
            message="Orphan detection not yet implemented",
            resource_type="metadata",
            details={"implementation": "phase2"},
        )]

    # =========================================================================
    # Issue Management
    # =========================================================================

    def _create_issue_from_result(self, result: CheckResult) -> tuple[int, bool]:
        """Create or update an issue from a check result.

        Returns:
            Tuple of (issue_id, is_new)
        """
        repo = self._get_repository()

        # Generate issue key for deduplication
        issue_key = self._generate_issue_key(result)

        # Determine severity based on status
        if result.status == HealthStatus.ERROR:
            severity = IssueSeverity.ERROR
        elif result.status == HealthStatus.WARNING:
            severity = IssueSeverity.WARNING
        else:
            severity = IssueSeverity.INFO

        # Generate suggested action
        suggested_action = self._generate_suggested_action(result)

        issue = IssueCreate(
            check_type=result.check_type,
            severity=severity,
            resource_type=result.resource_type,
            resource_identifier=result.resource_identifier,
            issue_key=issue_key,
            title=result.message[:255] if result.message else "Unknown issue",
            description=result.message,
            suggested_action=suggested_action,
            metadata=result.details,
        )

        return repo.upsert_issue(issue)

    def _generate_issue_key(self, result: CheckResult) -> str:
        """Generate a unique key for issue deduplication."""
        parts = [result.check_type.value]
        if result.resource_type:
            parts.append(result.resource_type)
        if result.resource_identifier:
            parts.append(result.resource_identifier)
        return ":".join(parts)

    def _generate_suggested_action(self, result: CheckResult) -> Optional[str]:
        """Generate suggested repair action for an issue."""
        if result.check_type == HealthCheckType.NAMESPACE_CONSISTENCY:
            if "missing quality tier" in (result.message or "").lower():
                return "Run 'refresh_namespace_properties' repair to set quality tier based on namespace name"
        elif result.check_type == HealthCheckType.BUCKET_CONNECTIVITY:
            return "Check bucket credentials and endpoint configuration"
        elif result.check_type == HealthCheckType.TABLE_ACCESSIBILITY:
            if "failed to load" in (result.message or "").lower():
                return "Check if table metadata is corrupted or S3 path is accessible"
        elif result.check_type == HealthCheckType.DATABASE_CONNECTIVITY:
            return "Check database connection settings and PostgreSQL availability"
        return None

    # =========================================================================
    # Auto-Repair
    # =========================================================================

    def repair_issues(
        self,
        issue_ids: Optional[list[int]] = None,
        dry_run: bool = True,
        initiated_by: Optional[str] = None,
    ) -> list[RepairResult]:
        """Attempt to repair catalog issues.

        Args:
            issue_ids: Specific issue IDs to repair. If None, repairs all repairable issues.
            dry_run: If True, simulate repairs without making changes.
            initiated_by: Who initiated the repair.

        Returns:
            List of repair results.
        """
        repo = self._get_repository()
        results: list[RepairResult] = []

        # Get issues to repair
        if issue_ids:
            issues = [repo.get_issue(issue_id) for issue_id in issue_ids]
            issues = [i for i in issues if i is not None and not i.is_resolved]
        else:
            issues, _ = repo.list_issues(include_resolved=False, limit=100)

        for issue in issues:
            result = self._repair_issue(issue, dry_run)
            if result:
                repo.log_repair_attempt(result, issue.id, initiated_by)
                results.append(result)

                # If repair was successful and not a dry run, resolve the issue
                if result.status == RepairStatus.COMPLETED and not dry_run:
                    repo.resolve_issue(
                        issue.id,
                        resolved_by=initiated_by or "auto_repair",
                        resolution_notes=f"Auto-repaired via {result.repair_action}",
                    )

        return results

    def _repair_issue(
        self,
        issue: CatalogIssue,
        dry_run: bool,
    ) -> Optional[RepairResult]:
        """Attempt to repair a single issue."""
        start_time = time.perf_counter()

        # Determine repair action based on issue type
        if issue.check_type == HealthCheckType.NAMESPACE_CONSISTENCY:
            return self._repair_namespace_properties(issue, dry_run, start_time)

        # Issue type not repairable
        return RepairResult(
            issue_id=issue.id,
            repair_action="none",
            status=RepairStatus.SKIPPED,
            resource_type=issue.resource_type,
            resource_identifier=issue.resource_identifier,
            error_message="No automated repair available for this issue type",
            dry_run=dry_run,
            duration_ms=int((time.perf_counter() - start_time) * 1000),
        )

    def _repair_namespace_properties(
        self,
        issue: CatalogIssue,
        dry_run: bool,
        start_time: float,
    ) -> RepairResult:
        """Repair namespace by setting missing quality tier property."""
        namespace = issue.resource_identifier
        if not namespace:
            return RepairResult(
                issue_id=issue.id,
                repair_action=RepairAction.REFRESH_NAMESPACE_PROPERTIES.value,
                status=RepairStatus.FAILED,
                error_message="No namespace identifier in issue",
                dry_run=dry_run,
                duration_ms=int((time.perf_counter() - start_time) * 1000),
            )

        try:
            catalog = self._get_catalog()

            # Get current properties
            current_props = catalog.get_namespace_properties(namespace)
            before_state = {"properties": current_props}

            # Infer quality tier from namespace name
            parts = namespace.split(".")
            ns_name = parts[-1] if parts else namespace

            # Infer tier based on common naming conventions
            if "bronze" in ns_name.lower():
                quality_tier = "bronze"
            elif "silver" in ns_name.lower():
                quality_tier = "silver"
            elif "gold" in ns_name.lower():
                quality_tier = "gold"
            else:
                quality_tier = "bronze"  # Default to bronze

            new_props = {**current_props, "quality": quality_tier}

            if dry_run:
                return RepairResult(
                    issue_id=issue.id,
                    repair_action=RepairAction.REFRESH_NAMESPACE_PROPERTIES.value,
                    status=RepairStatus.COMPLETED,
                    resource_type="namespace",
                    resource_identifier=namespace,
                    before_state=before_state,
                    after_state={"properties": new_props},
                    dry_run=True,
                    duration_ms=int((time.perf_counter() - start_time) * 1000),
                )

            # Actually update the namespace properties
            catalog.catalog.update_namespace_properties(
                namespace,
                updates={"quality": quality_tier},
            )

            after_props = catalog.get_namespace_properties(namespace)
            after_state = {"properties": after_props}

            return RepairResult(
                issue_id=issue.id,
                repair_action=RepairAction.REFRESH_NAMESPACE_PROPERTIES.value,
                status=RepairStatus.COMPLETED,
                resource_type="namespace",
                resource_identifier=namespace,
                before_state=before_state,
                after_state=after_state,
                dry_run=False,
                duration_ms=int((time.perf_counter() - start_time) * 1000),
            )

        except Exception as e:
            return RepairResult(
                issue_id=issue.id,
                repair_action=RepairAction.REFRESH_NAMESPACE_PROPERTIES.value,
                status=RepairStatus.FAILED,
                resource_type="namespace",
                resource_identifier=namespace,
                error_message=str(e),
                dry_run=dry_run,
                duration_ms=int((time.perf_counter() - start_time) * 1000),
            )

    # =========================================================================
    # Health Summary
    # =========================================================================

    def get_health_summary(self) -> CatalogHealthSummary:
        """Get overall catalog health summary."""
        try:
            repo = self._get_repository()

            # Get last run
            last_run = repo.get_last_run()

            # Get issue counts
            issue_counts = repo.get_issue_counts()

            # Try to get next scheduled check time
            next_check = self._get_next_scheduled_check()

            # Determine overall status
            if issue_counts["critical"] > 0:
                status = HealthStatus.ERROR
            elif issue_counts["error"] > 0:
                status = HealthStatus.ERROR
            elif issue_counts["warning"] > 0:
                status = HealthStatus.WARNING
            elif last_run and last_run.status == HealthStatus.HEALTHY:
                status = HealthStatus.HEALTHY
            else:
                status = HealthStatus.UNKNOWN

            return CatalogHealthSummary(
                status=status,
                last_check_at=last_run.completed_at if last_run else None,
                last_check_status=last_run.status if last_run else None,
                next_scheduled_check=next_check,
                open_issues_count=issue_counts["total"],
                critical_issues_count=issue_counts["critical"],
                error_issues_count=issue_counts["error"],
                warning_issues_count=issue_counts["warning"],
                checks_enabled=True,
                scheduler_running=self._is_scheduler_running(),
            )

        except Exception as e:
            logger.warning(f"Failed to get health summary: {e}")
            return CatalogHealthSummary(
                status=HealthStatus.UNKNOWN,
                checks_enabled=False,
            )

    def _get_next_scheduled_check(self) -> Optional[datetime]:
        """Get the next scheduled health check time."""
        try:
            from core.catalog_health_scheduler import get_health_scheduler
            scheduler = get_health_scheduler()
            if scheduler:
                return scheduler.get_next_run_time()
        except Exception:
            pass
        return None

    def _is_scheduler_running(self) -> bool:
        """Check if the health scheduler is running."""
        try:
            from core.catalog_health_scheduler import get_health_scheduler
            scheduler = get_health_scheduler()
            return scheduler.is_running() if scheduler else False
        except Exception:
            return False

    # =========================================================================
    # Helpers
    # =========================================================================

    def _build_summary(self, results: list[CheckResult]) -> dict[str, Any]:
        """Build summary of check results by type."""
        summary: dict[str, Any] = {}

        for result in results:
            check_type = result.check_type.value
            if check_type not in summary:
                summary[check_type] = {
                    "total": 0,
                    "healthy": 0,
                    "warning": 0,
                    "error": 0,
                }

            summary[check_type]["total"] += 1
            if result.status == HealthStatus.HEALTHY:
                summary[check_type]["healthy"] += 1
            elif result.status == HealthStatus.WARNING:
                summary[check_type]["warning"] += 1
            elif result.status == HealthStatus.ERROR:
                summary[check_type]["error"] += 1

        return summary

    def _update_metrics(
        self,
        overall_status: HealthStatus,
        results: list[CheckResult],
    ) -> None:
        """Update Prometheus metrics after a health check run."""
        try:
            from core.catalog_metrics import (
                catalog_health_checks_total,
                catalog_health_check_duration,
                catalog_health_status,
                catalog_issues_total,
            )

            # Update check counters
            for result in results:
                catalog_health_checks_total.labels(
                    check_type=result.check_type.value,
                    status=result.status.value,
                ).inc()

                if result.duration_ms:
                    catalog_health_check_duration.labels(
                        check_type=result.check_type.value,
                    ).observe(result.duration_ms / 1000.0)

            # Update overall health status gauge
            status_map = {
                HealthStatus.UNKNOWN: 0,
                HealthStatus.HEALTHY: 1,
                HealthStatus.WARNING: 2,
                HealthStatus.ERROR: 3,
            }
            catalog_health_status.set(status_map.get(overall_status, 0))

            # Update issue counts
            repo = self._get_repository()
            issue_counts = repo.get_issue_counts()
            for severity, count in issue_counts.items():
                if severity != "total":
                    catalog_issues_total.labels(severity=severity).set(count)

        except ImportError:
            logger.debug("Prometheus metrics not available")
        except Exception as e:
            logger.warning(f"Failed to update metrics: {e}")


# Singleton instance with thread-safe initialization
_global_checker: Optional[CatalogHealthChecker] = None
_checker_lock = threading.Lock()


def get_catalog_health_checker() -> CatalogHealthChecker:
    """Get the global catalog health checker instance.

    Thread-safe via double-checked locking pattern.
    """
    global _global_checker
    if _global_checker is None:
        with _checker_lock:
            if _global_checker is None:
                _global_checker = CatalogHealthChecker()
    return _global_checker
