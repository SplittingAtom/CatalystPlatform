"""Prometheus range-query helper for cluster dashboards.

The dashboard on the Workspaces tab needs sparkline history for cluster
CPU / memory utilization. Catalyst already runs Prometheus in-cluster
(``prometheus.catalyst.svc.cluster.local:9090``). This module is a very
thin wrapper around its ``/api/v1/query_range`` endpoint, tailored to the
two queries we actually need.

Configurable via ``PROMETHEUS_URL`` env var.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Optional

import httpx

logger = logging.getLogger(__name__)


DEFAULT_PROMETHEUS_URL = os.environ.get(
    "PROMETHEUS_URL", "http://prometheus.catalyst.svc.cluster.local:9090"
)

# PromQL fragments.
#
# CPU: percent of cluster CPU used = 100 * (1 - idle fraction) averaged across
# all cores on all nodes. ``avg(rate(... idle ...))`` gives the cluster-wide
# idle fraction directly.
CPU_PERCENT_QUERY = (
    '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[2m])))'
)
# Memory: 100 * used / total where used = total - available.
MEM_PERCENT_QUERY = (
    '100 * (sum(node_memory_MemTotal_bytes) - sum(node_memory_MemAvailable_bytes))'
    ' / sum(node_memory_MemTotal_bytes)'
)


async def fetch_instant(
    query: str, *, url: Optional[str] = None,
) -> list[dict]:
    """Run a PromQL instant query. Returns ``[{"metric": {...labels...},
    "value": float}, ...]`` — one entry per series.

    Returns an empty list on any error, same fail-soft contract as
    ``fetch_range`` — callers render "unavailable" rather than crashing.
    """
    base = url or DEFAULT_PROMETHEUS_URL
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            r = await client.get(f"{base}/api/v1/query", params={"query": query})
    except Exception as e:
        logger.debug("prometheus fetch_instant failed: %s", e)
        return []
    if r.status_code != 200:
        logger.debug("prometheus fetch_instant http %s", r.status_code)
        return []
    try:
        data = r.json()
    except Exception:
        return []
    if data.get("status") != "success":
        return []
    out: list[dict] = []
    for series in data.get("data", {}).get("result", []):
        value = series.get("value") or [None, None]
        try:
            out.append({"metric": series.get("metric", {}),
                        "value": float(value[1])})
        except (TypeError, ValueError):
            continue
    return out


async def fetch_range(
    query: str, *, window_seconds: int = 3600, step_seconds: int = 60,
    url: Optional[str] = None,
) -> list[tuple[float, float]]:
    """Run a PromQL range query. Returns ``[(timestamp, value), ...]``.

    Returns an empty list on any error — sparklines degrade to a flat line
    rather than crashing the panel. A 2-second timeout keeps the dashboard
    responsive even if Prometheus is unreachable.
    """
    base = url or DEFAULT_PROMETHEUS_URL
    end = time.time()
    start = end - window_seconds
    params = {
        "query": query,
        "start": str(start),
        "end": str(end),
        "step": str(step_seconds),
    }
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            r = await client.get(f"{base}/api/v1/query_range", params=params)
    except Exception as e:
        logger.debug("prometheus fetch_range failed: %s", e)
        return []
    if r.status_code != 200:
        logger.debug("prometheus fetch_range http %s", r.status_code)
        return []
    try:
        data = r.json()
    except Exception:
        return []
    if data.get("status") != "success":
        return []
    result = data.get("data", {}).get("result", [])
    if not result:
        return []
    # A scalar-style aggregate returns a single series. Take its values.
    values = result[0].get("values", [])
    out: list[tuple[float, float]] = []
    for t, v in values:
        try:
            out.append((float(t), float(v)))
        except (TypeError, ValueError):
            continue
    return out
