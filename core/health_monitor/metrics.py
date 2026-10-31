"""Prometheus metrics for the Health Monitor system."""

import logging

from prometheus_client import Counter, Gauge, Histogram

from core.health_monitor.base_check import CheckOutcome
from models.health_monitor import HealActionStatus

logger = logging.getLogger(__name__)

# Counters
HEALTH_CHECK_TOTAL = Counter(
    "catalyst_health_check_total",
    "Total health check executions",
    ["check_key", "result"],
)

HEALTH_HEAL_TOTAL = Counter(
    "catalyst_health_heal_total",
    "Total self-healing attempts",
    ["check_key", "status"],
)

# Histogram
HEALTH_CHECK_DURATION = Histogram(
    "catalyst_health_check_duration_seconds",
    "Health check execution duration in seconds",
    ["check_key"],
    buckets=[0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0],
)

# Gauge
HEALTH_MONITOR_STATUS = Gauge(
    "catalyst_health_monitor_status",
    "Current monitor status (1=passing, 0=failing, -1=unknown)",
    ["check_key"],
    multiprocess_mode="mostrecent",
)


def record_check_result(check_key: str, outcome: CheckOutcome) -> None:
    """Record metrics for a check execution."""
    result_label = "pass" if outcome.passed else "fail"
    HEALTH_CHECK_TOTAL.labels(check_key=check_key, result=result_label).inc()
    HEALTH_CHECK_DURATION.labels(check_key=check_key).observe(
        outcome.duration_ms / 1000.0
    )
    status_value = 1.0 if outcome.passed else 0.0
    HEALTH_MONITOR_STATUS.labels(check_key=check_key).set(status_value)


def record_heal_attempt(check_key: str, status: HealActionStatus) -> None:
    """Record metrics for a heal attempt."""
    HEALTH_HEAL_TOTAL.labels(check_key=check_key, status=status.value).inc()
