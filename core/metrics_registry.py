"""Prometheus registry selection for single- vs multi-process serving.

The API runs ``uvicorn --workers 2``. prometheus_client keeps one in-process
registry per worker, so a scrape of the ``api`` Service alternated between two
unrelated counter sets; Prometheus read every drop as a counter reset and
``rate()``/``increase()`` were inflated by orders of magnitude.

Setting ``PROMETHEUS_MULTIPROC_DIR`` (done in the Dockerfile) switches
prometheus_client to shared mmap-backed values. ``/metrics`` must then serve a
``MultiProcessCollector`` that merges every worker's files; gauges declare a
``multiprocess_mode`` so the merge is meaningful (see ``core.metrics``).
"""
import os

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    REGISTRY,
    CollectorRegistry,
    generate_latest,
    multiprocess,
)

MULTIPROC_ENV = "PROMETHEUS_MULTIPROC_DIR"

__all__ = [
    "CONTENT_TYPE_LATEST",
    "MULTIPROC_ENV",
    "build_registry",
    "multiprocess_enabled",
    "render_metrics",
]


def multiprocess_enabled() -> bool:
    """True when prometheus_client is in multiprocess (mmap) mode."""
    return bool(os.environ.get(MULTIPROC_ENV))


def build_registry() -> CollectorRegistry:
    """Registry to serialize for ``/metrics``.

    Multiprocess mode: a fresh registry fed by ``MultiProcessCollector`` (reads
    every live worker's mmap files, so the result is whole-pod and monotonic).
    Otherwise the process-global default registry.
    """
    if not multiprocess_enabled():
        return REGISTRY
    registry = CollectorRegistry()
    multiprocess.MultiProcessCollector(registry)
    return registry


def render_metrics() -> bytes:
    """Serialize the current metrics in Prometheus exposition format."""
    return generate_latest(build_registry())
