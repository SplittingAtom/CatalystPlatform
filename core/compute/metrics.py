"""Prometheus metrics for the Compute (Workspaces) module.

Defined here (not in ``core/metrics.py``) so the compute module is
self-contained: if you unload the module, you don't leave dead metric
registrations in the global registry.

Usage:

    from core.compute.metrics import observe_workspace_counts, record_build

    observe_workspace_counts(repository)  # poll-style gauge update
    record_build(status="complete")
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from prometheus_client import Counter, Gauge, Histogram

if TYPE_CHECKING:
    from core.compute.k8s_client import K8sClient
    from core.compute.repository import ComputeRepository

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Workspace lifecycle
# ---------------------------------------------------------------------------

WORKSPACES_BY_STATUS = Gauge(
    "catalyst_compute_workspaces",
    "Current workspace count bucketed by status",
    ["status"],
    multiprocess_mode="mostrecent",
)

LAKE_KEY_UNUSABLE = Gauge(
    "catalyst_compute_lake_key_unusable",
    "Running Runtimes whose lake key does not work, by reason",
    ["reason"],  # expired|revoked|missing
    multiprocess_mode="mostrecent",
)

TLS_COPY_EXPIRY = Gauge(
    "catalyst_compute_tls_copy_expiry_timestamp_seconds",
    "When the first of the Runtimes' copies of a wildcard certificate expires",
    ["secret"],
    multiprocess_mode="mostrecent",
)

WORKSPACE_PROVISIONING_SECONDS = Histogram(
    "catalyst_compute_workspace_provisioning_seconds",
    "Time from workspace create to ready (successful transitions only)",
    buckets=[5, 10, 20, 30, 45, 60, 90, 120, 180, 300, 600],
)

WORKSPACE_ACTIONS_TOTAL = Counter(
    "catalyst_compute_workspace_actions_total",
    "Workspace lifecycle actions by outcome",
    ["action", "outcome"],
)


# ---------------------------------------------------------------------------
# Runtime builds
# ---------------------------------------------------------------------------

BUILDS_TOTAL = Counter(
    "catalyst_compute_builds_total",
    "Kaniko build outcomes",
    ["outcome"],  # complete|failed
)

BUILD_DURATION_SECONDS = Histogram(
    "catalyst_compute_build_duration_seconds",
    "Kaniko build duration (submit to terminal state)",
    buckets=[10, 30, 60, 120, 300, 600, 1200, 1800, 3600],
)


# ---------------------------------------------------------------------------
# Quota + capacity
# ---------------------------------------------------------------------------

QUOTA_REJECTIONS_TOTAL = Counter(
    "catalyst_compute_quota_rejections_total",
    "Create-workspace requests rejected because the per-user cap was reached",
)

WORKSPACE_PODS_GAUGE = Gauge(
    "catalyst_compute_workspace_pods",
    "Workspace pods currently running in the cluster (from metrics-server snapshot)",
    multiprocess_mode="mostrecent",
)


# ---------------------------------------------------------------------------
# Agent invocations (v1.4 D18) — operational signals only; token accounting
# stays on the DB path (D19), never here.
# ---------------------------------------------------------------------------

AGENT_INVOCATIONS_TOTAL = Counter(
    "catalyst_agent_invocations_total",
    "Agent invocations by namespace, kind, and outcome",
    ["namespace", "kind", "status"],
)

AGENT_RUN_DURATION_SECONDS = Histogram(
    "catalyst_agent_run_duration_seconds",
    "Agent run duration (invoke/chat) by namespace",
    ["namespace"],
    buckets=[0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800],
)

AGENT_ACTIVE_RUNS = Gauge(
    "catalyst_agent_active_runs",
    "Agent runs currently in flight (queue depth proxy) by namespace",
    ["namespace"],
    multiprocess_mode="mostrecent",
)


# ---------------------------------------------------------------------------
# Helpers — wrap mutating actions in the routes for consistent labeling
# ---------------------------------------------------------------------------


def record_action(action: str, *, success: bool) -> None:
    """Record a workspace lifecycle action outcome.

    ``action`` is one of ``create`` / ``start`` / ``stop`` / ``delete``.
    """
    WORKSPACE_ACTIONS_TOTAL.labels(
        action=action, outcome="success" if success else "failure",
    ).inc()


def record_quota_rejection() -> None:
    QUOTA_REJECTIONS_TOTAL.inc()


def record_build(*, status: str, duration_seconds: float | None = None) -> None:
    """Record a terminal build outcome. ``status`` should be 'complete' or 'failed'."""
    if status not in ("complete", "failed"):
        return
    BUILDS_TOTAL.labels(outcome=status).inc()
    if duration_seconds is not None and duration_seconds >= 0:
        BUILD_DURATION_SECONDS.observe(duration_seconds)


def record_provisioning_duration(seconds: float) -> None:
    if seconds >= 0:
        WORKSPACE_PROVISIONING_SECONDS.observe(seconds)


# ---------------------------------------------------------------------------
# Poll-style gauge refreshers — called from a background loop or on-demand
# ---------------------------------------------------------------------------


# Statuses we surface as gauge labels. Anything not in this list is bucketed
# into ``other`` to keep cardinality bounded.
_TRACKED_STATUSES = {
    "pending",
    # Held-but-idle capacity: operators need to see RAM parked in pauses.
    "paused",
    "provisioning",
    "ready",
    "stopped",
    "starting",
    "stopping",
    "terminating",
    "error",
}


def observe_workspace_counts(repository: "ComputeRepository") -> None:
    """Refresh the per-status workspace gauges from the DB.

    Cheap single COUNT aggregation — safe to call every 30s.
    """
    counts: dict[str, int] = {s: 0 for s in _TRACKED_STATUSES}
    counts["other"] = 0
    try:
        with repository._get_cursor() as cursor:  # noqa: SLF001 (intentional)
            cursor.execute(
                """
                SELECT status::text AS status, COUNT(*) AS c
                FROM compute_workspaces
                WHERE status <> 'terminated'
                GROUP BY status
                """
            )
            rows = cursor.fetchall()
    except Exception as e:
        # Metrics refresh must not take down the caller.
        logger.debug("observe_workspace_counts skipped: %s", e)
        return

    for row in rows:
        status = row["status"]
        n = int(row["c"])
        bucket = status if status in _TRACKED_STATUSES else "other"
        counts[bucket] = counts.get(bucket, 0) + n

    for bucket, n in counts.items():
        WORKSPACES_BY_STATUS.labels(status=bucket).set(n)


def observe_lake_keys(repository: "ComputeRepository") -> None:
    """Refresh the gauge of running Runtimes without a working lake key."""
    try:
        counts = repository.count_unusable_lake_keys()
    except Exception as e:
        logger.warning("observe_lake_keys skipped: %s", e)
        return
    for reason, n in counts.items():
        LAKE_KEY_UNUSABLE.labels(reason=reason).set(n)


async def observe_tls_copies(k8s: "K8sClient") -> None:
    """Refresh the gauge of the earliest certificate copy expiry."""
    from core.compute.config import get_compute_settings
    from core.compute.tls_copies import earliest_expiry

    try:
        expiry = await earliest_expiry(k8s, get_compute_settings())
    except Exception as e:
        logger.warning("observe_tls_copies skipped: %s", type(e).__name__)
        return
    for name, when in expiry.items():
        TLS_COPY_EXPIRY.labels(secret=name).set(when)


def observe_cluster_snapshot(workspace_pods: int) -> None:
    """Update the cluster-side workspace pod gauge."""
    WORKSPACE_PODS_GAUGE.set(max(workspace_pods, 0))


__all__ = [
    "LAKE_KEY_UNUSABLE",
    "observe_lake_keys",
    "TLS_COPY_EXPIRY",
    "observe_tls_copies",
    "BUILDS_TOTAL",
    "BUILD_DURATION_SECONDS",
    "QUOTA_REJECTIONS_TOTAL",
    "WORKSPACES_BY_STATUS",
    "WORKSPACE_ACTIONS_TOTAL",
    "WORKSPACE_PODS_GAUGE",
    "WORKSPACE_PROVISIONING_SECONDS",
    "observe_cluster_snapshot",
    "observe_workspace_counts",
    "record_action",
    "record_build",
    "record_provisioning_duration",
    "record_quota_rejection",
]
