"""Table health analyzer for Iceberg tables.

Analyzes table metadata to generate health metrics and improvement recommendations.
Does NOT perform S3 scanning - metrics are derived from table metadata only.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from pyiceberg.table import Table

from models.table_maintenance import (
    FileMetrics,
    ImprovementTag,
    ImprovementTagType,
    MaintenanceOperationType,
    SnapshotMetrics,
    TableHealthReport,
    TableMetrics,
)

logger = logging.getLogger(__name__)


class TableHealthAnalyzer:
    """Analyzes Iceberg table health and generates improvement tags.

    This analyzer collects metrics from table metadata (no S3 scanning)
    and generates improvement recommendations based on configurable thresholds.
    """

    DEFAULT_THRESHOLDS = {
        "snapshot_count_warning": 50,
        "snapshot_count_critical": 200,
        "snapshot_age_warning_days": 7,
        "snapshot_age_critical_days": 30,
    }

    def __init__(self, thresholds: Optional[dict[str, Any]] = None):
        """Initialize the analyzer.

        Args:
            thresholds: Optional custom thresholds. Merged with defaults.
        """
        self.thresholds = {**self.DEFAULT_THRESHOLDS, **(thresholds or {})}

    def analyze(
        self, table: Table, table_identifier: str
    ) -> TableHealthReport:
        """Analyze table health and generate report.

        Args:
            table: PyIceberg Table object
            table_identifier: Full table identifier (catalog.namespace.table)

        Returns:
            Complete TableHealthReport with metrics, tags, and score
        """
        # Parse identifier
        parts = table_identifier.split(".")
        if len(parts) == 3:
            namespace = f"{parts[0]}.{parts[1]}"
            table_name = parts[2]
        elif len(parts) == 2:
            namespace = parts[0]
            table_name = parts[1]
        else:
            namespace = ""
            table_name = table_identifier

        # Collect metrics
        metrics = self._collect_metrics(table, table_identifier, namespace, table_name)

        # Generate improvement tags
        tags = self._generate_tags(metrics)

        # Calculate health score
        score = self._calculate_health_score(tags)

        return TableHealthReport(
            table_identifier=table_identifier,
            namespace=namespace,
            table_name=table_name,
            metrics=metrics,
            tags=tags,
            health_score=score,
            analyzed_at=datetime.now(timezone.utc),
            thresholds_used=self.thresholds,
        )

    def _collect_metrics(
        self,
        table: Table,
        table_identifier: str,
        namespace: str,
        table_name: str,
    ) -> TableMetrics:
        """Extract metrics from table metadata.

        This does NOT scan S3 - only reads from table metadata.
        """
        # Snapshot metrics
        snapshots = list(table.snapshots())
        current = table.current_snapshot()
        now_ms = datetime.now(timezone.utc).timestamp() * 1000

        snapshot_metrics = SnapshotMetrics(
            count=len(snapshots),
            current_snapshot_id=current.snapshot_id if current else None,
        )

        if snapshots:
            timestamps = [s.timestamp_ms for s in snapshots]
            oldest_ts = min(timestamps)
            newest_ts = max(timestamps)

            snapshot_metrics.oldest_timestamp_ms = oldest_ts
            snapshot_metrics.newest_timestamp_ms = newest_ts
            snapshot_metrics.oldest_age_days = (now_ms - oldest_ts) / (1000 * 60 * 60 * 24)
            snapshot_metrics.newest_age_days = (now_ms - newest_ts) / (1000 * 60 * 60 * 24)

        # File metrics (estimated from metadata if available)
        file_metrics = FileMetrics()
        if current and current.summary:
            summary = current.summary
            # Try to get file counts from snapshot summary
            if hasattr(summary, "additional_properties"):
                props = summary.additional_properties
                if "total-data-files" in props:
                    file_metrics.estimated_data_files = int(props["total-data-files"])
                if "total-files-size" in props:
                    file_metrics.estimated_total_size_bytes = int(props["total-files-size"])
            # Also try direct attributes
            total_files = getattr(summary, "total_data_files", None)
            if total_files is not None:
                file_metrics.estimated_data_files = total_files
            total_size = getattr(summary, "total_files_size", None)
            if total_size is not None:
                file_metrics.estimated_total_size_bytes = total_size

        # Schema and partition info
        schema = table.schema()
        spec = table.spec()

        return TableMetrics(
            table_identifier=table_identifier,
            namespace=namespace,
            table_name=table_name,
            snapshots=snapshot_metrics,
            files=file_metrics,
            schema_field_count=len(schema.fields),
            partition_spec_id=spec.spec_id if spec else None,
            format_version=table.metadata.format_version,
            collected_at=datetime.now(timezone.utc),
        )

    def _generate_tags(self, metrics: TableMetrics) -> list[ImprovementTag]:
        """Generate improvement tags based on metrics and thresholds."""
        tags: list[ImprovementTag] = []
        snapshot_count = metrics.snapshots.count
        oldest_age = metrics.snapshots.oldest_age_days

        # Check snapshot count
        if snapshot_count >= self.thresholds["snapshot_count_critical"]:
            tags.append(
                ImprovementTag(
                    tag_type=ImprovementTagType.SNAPSHOT_COUNT_CRITICAL,
                    severity="critical",
                    message=f"Table has {snapshot_count} snapshots (critical threshold: {self.thresholds['snapshot_count_critical']})",
                    details={
                        "snapshot_count": snapshot_count,
                        "threshold": self.thresholds["snapshot_count_critical"],
                    },
                    actionable=True,
                    operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                )
            )
            tags.append(
                ImprovementTag(
                    tag_type=ImprovementTagType.NEEDS_SNAPSHOT_EXPIRATION,
                    severity="critical",
                    message="Snapshot expiration recommended due to high snapshot count",
                    details={"snapshot_count": snapshot_count},
                    actionable=True,
                    operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                )
            )
        elif snapshot_count >= self.thresholds["snapshot_count_warning"]:
            tags.append(
                ImprovementTag(
                    tag_type=ImprovementTagType.SNAPSHOT_COUNT_WARNING,
                    severity="warning",
                    message=f"Table has {snapshot_count} snapshots (warning threshold: {self.thresholds['snapshot_count_warning']})",
                    details={
                        "snapshot_count": snapshot_count,
                        "threshold": self.thresholds["snapshot_count_warning"],
                    },
                    actionable=True,
                    operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                )
            )

        # Check snapshot age
        if oldest_age is not None:
            if oldest_age >= self.thresholds["snapshot_age_critical_days"]:
                tags.append(
                    ImprovementTag(
                        tag_type=ImprovementTagType.OLD_SNAPSHOTS,
                        severity="warning",
                        message=f"Table has snapshots older than {int(oldest_age)} days",
                        details={
                            "oldest_age_days": round(oldest_age, 1),
                            "threshold_days": self.thresholds["snapshot_age_critical_days"],
                        },
                        actionable=True,
                        operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                    )
                )
                if not any(t.tag_type == ImprovementTagType.NEEDS_SNAPSHOT_EXPIRATION for t in tags):
                    tags.append(
                        ImprovementTag(
                            tag_type=ImprovementTagType.NEEDS_SNAPSHOT_EXPIRATION,
                            severity="warning",
                            message="Snapshot expiration recommended due to old snapshots",
                            details={"oldest_age_days": round(oldest_age, 1)},
                            actionable=True,
                            operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                        )
                    )
            elif oldest_age >= self.thresholds["snapshot_age_warning_days"]:
                tags.append(
                    ImprovementTag(
                        tag_type=ImprovementTagType.OLD_SNAPSHOTS,
                        severity="info",
                        message=f"Table has snapshots older than {int(oldest_age)} days",
                        details={
                            "oldest_age_days": round(oldest_age, 1),
                            "threshold_days": self.thresholds["snapshot_age_warning_days"],
                        },
                        actionable=True,
                        operation_type=MaintenanceOperationType.SNAPSHOT_EXPIRATION,
                    )
                )

        return tags

    def _calculate_health_score(self, tags: list[ImprovementTag]) -> int:
        """Calculate health score (0-100) based on improvement tags.

        Scoring:
        - Start at 100
        - Critical tags: -30 each
        - Warning tags: -15 each
        - Info tags: -5 each
        - Minimum score is 0
        """
        score = 100

        for tag in tags:
            if tag.severity == "critical":
                score -= 30
            elif tag.severity == "warning":
                score -= 15
            elif tag.severity == "info":
                score -= 5

        return max(0, score)

    def get_recommended_operations(
        self, report: TableHealthReport
    ) -> list[MaintenanceOperationType]:
        """Get list of recommended maintenance operations based on health report.

        Args:
            report: TableHealthReport from analyze()

        Returns:
            List of recommended MaintenanceOperationType values
        """
        operations: set[MaintenanceOperationType] = set()

        for tag in report.tags:
            if tag.actionable and tag.operation_type:
                operations.add(tag.operation_type)

        return list(operations)


# Global instance for convenience
_default_analyzer: Optional[TableHealthAnalyzer] = None


def get_table_health_analyzer(
    thresholds: Optional[dict[str, Any]] = None
) -> TableHealthAnalyzer:
    """Get a table health analyzer instance.

    Args:
        thresholds: Optional custom thresholds. If provided, creates a new instance.
            If None, returns the global default instance.

    Returns:
        TableHealthAnalyzer instance
    """
    global _default_analyzer

    if thresholds:
        return TableHealthAnalyzer(thresholds)

    if _default_analyzer is None:
        _default_analyzer = TableHealthAnalyzer()

    return _default_analyzer
