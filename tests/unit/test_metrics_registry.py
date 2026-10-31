"""Prometheus registry selection + multiprocess-safe gauges.

The API runs ``uvicorn --workers 2``. Each worker used to keep its own
in-process registry, so scrapes of the ``api`` Service alternated between two
unrelated counter sets and Prometheus read every drop as a counter reset —
``rate()``/``increase()`` were inflated by orders of magnitude. With
``PROMETHEUS_MULTIPROC_DIR`` set, metrics live in shared mmap files and
``/metrics`` must serve a ``MultiProcessCollector`` registry instead.
"""
import importlib

import prometheus_client
from prometheus_client import Gauge, multiprocess

import core.metrics_registry as mr


def test_default_registry_without_env(monkeypatch):
    monkeypatch.delenv(mr.MULTIPROC_ENV, raising=False)
    assert mr.multiprocess_enabled() is False
    assert mr.build_registry() is prometheus_client.REGISTRY


def test_multiprocess_registry_with_env(monkeypatch, tmp_path):
    monkeypatch.setenv(mr.MULTIPROC_ENV, str(tmp_path))
    assert mr.multiprocess_enabled() is True
    registry = mr.build_registry()
    assert registry is not prometheus_client.REGISTRY
    collectors = list(registry._collector_to_names)  # noqa: SLF001 - introspection
    assert any(isinstance(c, multiprocess.MultiProcessCollector) for c in collectors)
    # An empty multiproc dir renders fine (no files yet) — must not raise.
    assert isinstance(mr.render_metrics(), bytes)


GAUGE_MODULES = [
    "core.metrics",
    "core.catalog_metrics",
    "core.scheduler.metrics",
    "core.health_monitor.metrics",
    "core.compute.metrics",
]


def test_every_gauge_declares_a_multiprocess_mode():
    """Default mode 'all' emits one series per pid — useless for dashboards.

    Every Gauge must pick an aggregation that is correct across workers:
    'mostrecent' for observed state, 'livesum' for per-process counts.
    """
    offenders = []
    for mod_name in GAUGE_MODULES:
        mod = importlib.import_module(mod_name)
        for attr, obj in vars(mod).items():
            if isinstance(obj, Gauge) and obj._multiprocess_mode == "all":  # noqa: SLF001
                offenders.append(f"{mod_name}.{attr}")
    assert offenders == [], f"gauges still in per-pid mode: {offenders}"


def test_app_info_is_a_multiprocess_safe_gauge():
    """Info metrics are in-memory only and vanish under MultiProcessCollector."""
    import core.metrics as m

    assert isinstance(m.APP_INFO, Gauge)
    m.init_app_info(version="9.9.9", catalog_type="postgres")
    samples = [
        s for metric in m.APP_INFO.collect() for s in metric.samples
    ]
    assert any(
        s.labels.get("version") == "9.9.9"
        and s.labels.get("catalog_type") == "postgres"
        and s.value == 1.0
        for s in samples
    )
    assert m.APP_INFO._name == "catalyst_app_info"  # noqa: SLF001 - same exposition name as before
