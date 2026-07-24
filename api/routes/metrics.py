"""Prometheus metrics endpoint."""

import logging

from fastapi import APIRouter, Response
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST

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
    """
    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST,
    )
