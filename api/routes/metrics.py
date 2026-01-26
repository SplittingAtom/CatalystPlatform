"""Prometheus metrics endpoint."""

import logging

from fastapi import APIRouter, Response
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST

from core.metrics import CATALOG_TABLES_TOTAL, CATALOG_NAMESPACES_TOTAL

router = APIRouter(tags=["Metrics"])
logger = logging.getLogger(__name__)


def _update_catalog_metrics():
    """Update catalog-related metrics before scrape."""
    try:
        from core.catalog import Catalog
        catalog = Catalog()

        table_count = 0
        namespace_count = 0

        for namespace in catalog.list_namespaces():
            namespace_count += 1
            tables = catalog.list_tables(namespace)
            table_count += len(tables)

        CATALOG_TABLES_TOTAL.set(table_count)
        CATALOG_NAMESPACES_TOTAL.set(namespace_count)
    except Exception as e:
        logger.warning(f"Failed to update catalog metrics: {e}")


@router.get("/metrics")
async def metrics():
    """Expose Prometheus metrics."""
    # Update catalog metrics before generating output
    _update_catalog_metrics()

    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST
    )
