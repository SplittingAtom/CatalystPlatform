"""Prometheus metrics endpoint."""

import logging

from fastapi import APIRouter, Response
from core.metrics_registry import CONTENT_TYPE_LATEST, render_metrics

router = APIRouter(tags=["Metrics"])
logger = logging.getLogger(__name__)


@router.get("/metrics")
async def metrics():
    """Expose Prometheus metrics.

    The catalog gauges (namespaces/tables/snapshots) are refreshed entirely
    off-request by the background daemon in ``core.catalog_metrics``
    (``start_catalog_metrics_daemon``). This handler therefore does NO catalog
    or S3 work on any path — it just serializes the current registry values, so
    every scrape is cheap and no scrape can ever block the event loop (C0-F4 /
    CAT-109). The sweep that once ran here — even the rare rate-limited one —
    now lives on the daemon's own cadence.

    With ``PROMETHEUS_MULTIPROC_DIR`` set (uvicorn ``--workers 2``), the
    registry is a ``MultiProcessCollector`` merge of every worker's mmap files,
    so the pod exposes ONE monotonic counter set instead of alternating between
    two per-worker registries (which inflated Prometheus ``rate()``).
    """
    return Response(
        content=render_metrics(),
        media_type=CONTENT_TYPE_LATEST,
    )
