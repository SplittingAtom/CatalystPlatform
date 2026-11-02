"""Catalog observability metrics for Prometheus.

Provides:
- Operation tracking decorator for measuring duration and counting success/error
- Resource gauges for namespaces by domain and tables by tier
- Error tracking with operation and error type labels
- Rate-limited metrics collection to avoid excessive catalog access
"""

import asyncio
import fcntl
import functools
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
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
    multiprocess_mode="mostrecent",
)

catalog_tables_by_tier = Gauge(
    "catalyst_catalog_tables_by_tier",
    "Number of tables per domain and tier",
    ["domain", "tier"],
    multiprocess_mode="mostrecent",
)

catalog_snapshots_total = Gauge(
    "catalyst_catalog_snapshots_total",
    "Total number of snapshots across all tables",
    multiprocess_mode="mostrecent",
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
    multiprocess_mode="mostrecent",
)

catalog_repairs_total = Counter(
    "catalyst_catalog_repairs_total",
    "Total repair attempts by action, status, and dry_run flag",
    ["action", "status", "dry_run"],
)

catalog_health_status = Gauge(
    "catalyst_catalog_health_status",
    "Overall catalog health status (0=unknown, 1=healthy, 2=warning, 3=error)",
    multiprocess_mode="mostrecent",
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

    def collect_metrics(self, force: bool = False) -> bool:
        """Collect and update all catalog resource metrics.

        This performs a full catalog sweep (every table's metadata from S3) and
        is intended to run OFF the request path — from the background daemon
        (``start_catalog_metrics_daemon``), which dispatches it into a thread so
        it never blocks the event loop (C0-F4 / CAT-109).

        Rate-limited to avoid excessive catalog access. Thread-safe via locking.
        Pass ``force=True`` from the sole scheduler (the daemon) so the daemon's
        cadence — not the rate-limit floor — drives collection; the rate-limit
        remains a defensive floor for any other caller.
        Returns True if a collection actually ran, False if it was skipped
        (rate-limited).
        """
        current_time = time.monotonic()

        # Thread-safe rate limit check
        with self._collection_lock:
            if (
                not force
                and current_time - self._last_collection_time
                < self.COLLECTION_INTERVAL_SECONDS
            ):
                logger.debug("Skipping metrics collection (rate limited)")
                return False
            self._last_collection_time = current_time

        # Collection happens outside the lock (protected by timestamp)
        try:
            self._collect_namespace_metrics()
            self._collect_table_metrics()
            self._collect_legacy_totals()
        except Exception as e:
            logger.warning(f"Failed to collect catalog metrics: {e}")
        return True

    def _collect_legacy_totals(self) -> None:
        """Refresh the flat catalog total gauges (backwards compatibility).

        Kept here (not in the /metrics route) so ALL catalog gauge work lives on
        the background daemon and no scrape ever touches the catalog (CAT-109).
        """
        from core.metrics import CATALOG_TABLES_TOTAL, CATALOG_NAMESPACES_TOTAL

        catalog = self._get_catalog()
        table_count = 0
        namespace_count = 0
        for namespace in catalog.list_namespaces():
            namespace_count += 1
            table_count += len(catalog.list_tables(namespace))

        CATALOG_TABLES_TOTAL.set(table_count)
        CATALOG_NAMESPACES_TOTAL.set(namespace_count)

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


# =============================================================================
# Background collection daemon (CAT-109)
# =============================================================================
#
# C0-F4 moved the catalog sweep off the event loop but still TRIGGERED it from
# inside a /metrics request (rate-limited to ~1 sweep / 5 min). That left a rare
# scrape that spawns a ~15s executor job. This daemon makes the sweep a true
# background task: it runs on its own cadence, entirely off the request path, so
# /metrics only ever reads the last-collected gauge values and is always cheap.

_daemon_task: Optional["asyncio.Task"] = None

# uvicorn --workers N starts this daemon in EVERY worker, so the full-catalog
# sweep (2,000+ get_table calls) used to run N times per interval. An advisory
# file lock elects one sweeper per pod; standby workers re-try every tick and
# take over automatically if the holder dies (the kernel drops its flock).
SWEEP_LOCK_ENV = "CATALYST_CATALOG_SWEEP_LOCK"
DEFAULT_SWEEP_LOCK_PATH = "/tmp/catalyst-catalog-sweep.lock"


class SweepLeaderLock:
    """Non-blocking, process-scoped ``flock`` on a lock file.

    ``try_acquire`` is idempotent for the holder and never blocks; ``release``
    drops the lock so another process can win it.
    """

    def __init__(self, path: str):
        self._path = path
        self._fd: Optional[int] = None

    def try_acquire(self) -> bool:
        if self._fd is not None:
            return True
        try:
            fd = os.open(self._path, os.O_RDWR | os.O_CREAT, 0o644)
        except OSError as e:
            logger.warning("catalog sweep lock: cannot open %s: %s", self._path, e)
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._fd = fd
        return True

    def release(self) -> None:
        if self._fd is None:
            return
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._fd = None


_sweep_lock = SweepLeaderLock(os.environ.get(SWEEP_LOCK_ENV, DEFAULT_SWEEP_LOCK_PATH))

# Dedicated single-thread executor for the sweep. The sweep holds one thread for
# ~15-30s per run; keeping it OFF the shared default executor prevents it from
# head-of-line-blocking other run_in_executor(None) work (auth-flag miss reads,
# storage-breakdown refresh) during that window (C2-D review, Medium).
_daemon_executor: Optional[ThreadPoolExecutor] = None


def _get_daemon_executor() -> ThreadPoolExecutor:
    global _daemon_executor
    if _daemon_executor is None:
        _daemon_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="catalog-metrics"
        )
    return _daemon_executor


async def _metrics_collection_loop() -> None:
    """Refresh catalog gauges every COLLECTION_INTERVAL_SECONDS, off-request.

    The sweep is synchronous (DB + S3 metadata reads) so we dispatch it into a
    dedicated thread; the event loop is never blocked and the shared default
    executor is never occupied by the long sweep. One collection runs immediately
    at startup so the first scrape after boot already has fresh gauges.
    """
    collector = get_catalog_metrics_collector()
    loop = asyncio.get_running_loop()
    executor = _get_daemon_executor()
    interval = CatalogMetricsCollector.COLLECTION_INTERVAL_SECONDS
    while True:
        try:
            if _sweep_lock.try_acquire():
                # force=True: the daemon is the sole scheduler, so its own
                # cadence (not the rate-limit floor) drives collection.
                await loop.run_in_executor(
                    executor, collector.collect_metrics, True
                )
            else:
                logger.debug("catalog metrics daemon: standby (another worker sweeps)")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # a bad tick must never kill the daemon
            logger.warning(f"catalog metrics daemon tick failed: {e}")
        await asyncio.sleep(interval)


def start_catalog_metrics_daemon() -> None:
    """Start the background catalog-metrics collector. Idempotent."""
    global _daemon_task
    if _daemon_task is not None and not _daemon_task.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.warning("catalog metrics daemon: no running loop at startup")
        return
    _daemon_task = loop.create_task(_metrics_collection_loop())
    logger.info(
        "catalog metrics daemon started (interval=%ds)",
        int(CatalogMetricsCollector.COLLECTION_INTERVAL_SECONDS),
    )


async def stop_catalog_metrics_daemon() -> None:
    """Cancel the background catalog-metrics collector on shutdown."""
    global _daemon_task, _daemon_executor
    if _daemon_task is None:
        return
    _daemon_task.cancel()
    try:
        await _daemon_task
    except asyncio.CancelledError:
        pass
    except Exception as e:  # surface a genuine shutdown error for diagnosis
        logger.warning(f"catalog metrics daemon stop error: {e}")
    _sweep_lock.release()
    _daemon_task = None
    if _daemon_executor is not None:
        _daemon_executor.shutdown(wait=False)
        _daemon_executor = None
