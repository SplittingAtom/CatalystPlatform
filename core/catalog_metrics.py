"""Catalog observability metrics for Prometheus.

Provides:
- Operation tracking decorator for measuring duration and counting success/error
- Resource gauges for namespaces by domain and tables by tier
- Error tracking with operation and error type labels
- Rate-limited metrics collection to avoid excessive catalog access
"""

import functools
import logging
import threading
import time
from typing import TYPE_CHECKING, Any, Callable, Optional

from prometheus_client import Counter, Gauge, Histogram

if TYPE_CHECKING:
    from core.catalog import Catalog

logger = logging.getLogger(__name__)

# =============================================================================
# Operation Tracking Metrics
# =============================================================================

catalog_operations_total = Counter(
    "catalyst_catalog_operations_total",
    "Total catalog operations",
    ["operation", "status"],  # status: success/error
)

catalog_operation_duration = Histogram(
    "catalyst_catalog_operation_duration_seconds",
    "Catalog operation duration in seconds",
    ["operation"],
    buckets=[0.01, 0.05, 0.1, 0.5, 1.0, 2.5, 5.0, 10.0],
)

# =============================================================================
# Resource Gauges
# =============================================================================

catalog_namespaces_by_domain = Gauge(
    "catalyst_catalog_namespaces_by_domain",
    "Number of namespaces per domain (catalog)",
    ["domain"],
)

catalog_tables_by_tier = Gauge(
    "catalyst_catalog_tables_by_tier",
    "Number of tables per domain and tier",
    ["domain", "tier"],
)

catalog_snapshots_total = Gauge(
    "catalyst_catalog_snapshots_total",
    "Total number of snapshots across all tables",
)

# =============================================================================
# Error Tracking
# =============================================================================

catalog_errors_total = Counter(
    "catalyst_catalog_errors_total",
    "Catalog errors by operation and error type",
    ["operation", "error_type"],
)

# =============================================================================
# Health Check Metrics
# =============================================================================

catalog_health_checks_total = Counter(
    "catalyst_catalog_health_checks_total",
    "Total catalog health checks by type and status",
    ["check_type", "status"],
)

catalog_health_check_duration = Histogram(
    "catalyst_catalog_health_check_duration_seconds",
    "Catalog health check duration in seconds",
    ["check_type"],
    buckets=[0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0],
)

catalog_issues_total = Gauge(
    "catalyst_catalog_issues_total",
    "Total open catalog issues by severity",
    ["severity"],
)

catalog_repairs_total = Counter(
    "catalyst_catalog_repairs_total",
    "Total repair attempts by action, status, and dry_run flag",
    ["action", "status", "dry_run"],
)

catalog_health_status = Gauge(
    "catalyst_catalog_health_status",
    "Overall catalog health status (0=unknown, 1=healthy, 2=warning, 3=error)",
)

# =============================================================================
# Slow Operation Threshold
# =============================================================================

SLOW_OPERATION_THRESHOLD_SECONDS = 5.0


def track_operation(operation_name: Optional[str] = None) -> Callable:
    """Decorator to track catalog operation metrics.

    Wraps catalog methods to:
    - Record duration in histogram
    - Increment success/error counter
    - Log slow operations (>5s)
    - Track error types

    Args:
        operation_name: Optional custom operation name.
                       Defaults to the decorated function's name.

    Returns:
        Decorator function
    """

    def decorator(func: Callable) -> Callable:
        op_name = operation_name or func.__name__

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            start_time = time.perf_counter()
            try:
                result = func(*args, **kwargs)
                duration = time.perf_counter() - start_time

                # Record metrics
                catalog_operations_total.labels(
                    operation=op_name, status="success"
                ).inc()
                catalog_operation_duration.labels(operation=op_name).observe(duration)

                # Log slow operations
                if duration > SLOW_OPERATION_THRESHOLD_SECONDS:
                    logger.warning(
                        f"Slow catalog operation: {op_name} took {duration:.2f}s"
                    )

                return result

            except Exception as e:
                duration = time.perf_counter() - start_time

                # Record error metrics
                catalog_operations_total.labels(
                    operation=op_name, status="error"
                ).inc()
                catalog_operation_duration.labels(operation=op_name).observe(duration)

                # Track error type
                error_type = type(e).__name__
                catalog_errors_total.labels(
                    operation=op_name, error_type=error_type
                ).inc()

                logger.error(
                    f"Catalog operation {op_name} failed after {duration:.2f}s: {e}"
                )
                raise

        return wrapper

    return decorator


class CatalogMetricsCollector:
    """Collector for catalog resource metrics.

    Gathers namespace and table counts by domain/tier on demand.
    Rate-limited to prevent excessive catalog access.
    Thread-safe for use in multi-worker environments.
    """

    # Minimum seconds between full catalog sweeps. The sweep loads every table
    # (metadata from S3) so it is genuinely expensive; keep it well ABOVE the
    # Prometheus scrape interval so the vast majority of scrapes skip it and return
    # instantly (the gauges keep their last values). The sweep never blocks request
    # handling regardless — /metrics runs it in a thread executor (C0-F4).
    COLLECTION_INTERVAL_SECONDS = 300.0

    def __init__(self):
        self._last_collection_time: float = 0.0
        self._catalog: Optional["Catalog"] = None
        self._collection_lock = threading.Lock()

    def _get_catalog(self) -> "Catalog":
        """Lazy-load catalog instance."""
        if self._catalog is None:
            from core.catalog import Catalog

            self._catalog = Catalog()
        return self._catalog

    def collect_metrics(self) -> bool:
        """Collect and update all catalog resource metrics.

        Rate-limited to avoid excessive catalog access. Thread-safe via locking.
        Returns True if a collection actually ran, False if it was skipped
        (rate-limited) — callers use this to skip other expensive work too.
        """
        current_time = time.monotonic()

        # Thread-safe rate limit check
        with self._collection_lock:
            if (
                current_time - self._last_collection_time
                < self.COLLECTION_INTERVAL_SECONDS
            ):
                logger.debug("Skipping metrics collection (rate limited)")
                return False
            self._last_collection_time = current_time

        # Collection happens outside the lock (protected by timestamp)
        try:
            self._collect_namespace_metrics()
            self._collect_table_metrics()
        except Exception as e:
            logger.warning(f"Failed to collect catalog metrics: {e}")
        return True

    def _collect_namespace_metrics(self) -> None:
        """Collect namespace counts by domain."""
        catalog = self._get_catalog()

        # Count namespaces by domain (catalog name)
        domain_counts: dict[str, int] = {}

        for namespace in catalog.list_namespaces():
            parts = namespace.split(".")
            if len(parts) >= 2:
                domain = parts[0]
                domain_counts[domain] = domain_counts.get(domain, 0) + 1

        # Update gauges
        # Clear existing labels first by setting known domains
        for domain, count in domain_counts.items():
            catalog_namespaces_by_domain.labels(domain=domain).set(count)

    def _collect_table_metrics(self) -> None:
        """Collect table counts by domain and tier."""
        catalog = self._get_catalog()

        # Count tables by domain and tier
        tier_counts: dict[tuple[str, str], int] = {}
        total_snapshots = 0

        for namespace in catalog.list_namespaces():
            parts = namespace.split(".")
            if len(parts) >= 2:
                domain = parts[0]

                # Get tier from namespace properties
                props = catalog.get_namespace_properties(namespace)
                tier = props.get("quality", "bronze").lower()

                # Count tables
                tables = catalog.list_tables(namespace)
                key = (domain, tier)
                tier_counts[key] = tier_counts.get(key, 0) + len(tables)

                # Count snapshots (expensive, but useful for observability)
                # Only do this if we have tables and want snapshot counts
                for table_name in tables:
                    try:
                        table_id = f"{namespace}.{table_name}"
                        # Read-only metrics sweep -> use the cache to avoid a fresh
                        # DB + S3 metadata read per table on every scrape (C0-F4).
                        table = catalog.get_table(table_id, use_cache=True)
                        snapshots = list(table.snapshots())
                        total_snapshots += len(snapshots)
                    except Exception as e:
                        # Skip tables that fail to load, but log at debug level
                        logger.debug(f"Failed to get snapshots for {table_id}: {e}")

        # Update gauges
        for (domain, tier), count in tier_counts.items():
            catalog_tables_by_tier.labels(domain=domain, tier=tier).set(count)

        catalog_snapshots_total.set(total_snapshots)


# Global collector instance with thread-safe initialization
_collector: Optional[CatalogMetricsCollector] = None
_collector_lock = threading.Lock()


def get_catalog_metrics_collector() -> CatalogMetricsCollector:
    """Get the global catalog metrics collector instance.

    Thread-safe via double-checked locking pattern.
    """
    global _collector
    if _collector is None:
        with _collector_lock:
            if _collector is None:
                _collector = CatalogMetricsCollector()
    return _collector
