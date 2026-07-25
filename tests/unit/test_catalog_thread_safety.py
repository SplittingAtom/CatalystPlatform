"""Concurrency tests for the Catalog plain-dict caches.

A single Catalog instance is shared across the query ThreadPoolExecutor
workers. Before the lock guards these tests exercise, the plain-dict
``_listing_cache`` and ``_bucket_catalogs`` caches had check-then-act races
that surfaced as ``KeyError`` / "dict changed size during iteration" under
concurrency. These tests hammer the caches from many threads and assert no
exception plus consistent results. All catalog backends are mocked/stubbed so
nothing touches real S3/DB.
"""

import threading
from unittest.mock import MagicMock, patch

import pytest


def _make_catalog():
    """Create a Catalog with mocked settings and an injected mock backend."""
    with patch("core.catalog.get_settings") as mock_settings:
        settings = MagicMock()
        settings.catalog.name = "test"
        settings.catalog.database_uri = "sqlite://"
        settings.s3.warehouse_path = "s3://test"
        settings.s3.endpoint = "http://localhost:9000"
        settings.s3.access_key = "test"
        settings.s3.secret_key = "test"
        settings.s3.region = "us-east-1"
        mock_settings.return_value = settings
        from core.catalog import Catalog

        cat = Catalog()

    mock_iceberg = MagicMock()
    mock_iceberg.list_namespaces.side_effect = lambda *a, **k: (
        [("baseball",)] if not a else [("baseball", "mlb")]
    )
    mock_iceberg.list_tables.return_value = [
        ("baseball", "mlb", "batting"),
        ("baseball", "mlb", "pitching"),
    ]
    cat._catalog = mock_iceberg
    return cat, mock_iceberg


def _run_threads(target, n_threads=8):
    """Run ``target`` on ``n_threads`` threads, collecting any exceptions."""
    errors: list[BaseException] = []
    errors_lock = threading.Lock()
    barrier = threading.Barrier(n_threads)

    def wrapped():
        try:
            barrier.wait()  # maximize contention: release all at once
            target()
        except BaseException as e:  # noqa: BLE001 - record anything, test asserts none
            with errors_lock:
                errors.append(e)

    threads = [threading.Thread(target=wrapped) for _ in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return errors


class TestListingCacheConcurrency:
    def test_concurrent_get_set_invalidate_no_error(self):
        """Interleaved get/set/invalidate across threads must not raise."""
        cat, _ = _make_catalog()

        def worker():
            for i in range(2000):
                key = f"tables:ns{i % 16}"
                cat._cache_set(key, [i])
                cat._cache_get(key)
                if i % 50 == 0:
                    cat._cache_invalidate("tables:")

        errors = _run_threads(worker, n_threads=8)
        assert errors == [], f"Concurrency errors: {errors!r}"

    def test_concurrent_list_calls_consistent(self):
        """Concurrent list_tables/list_namespaces stay correct under contention."""
        cat, _ = _make_catalog()
        results: list[list[str]] = []
        results_lock = threading.Lock()

        def worker():
            local = []
            for i in range(1000):
                local.append(cat.list_tables("baseball.mlb"))
                cat.list_namespaces()
                if i % 100 == 0:
                    cat._cache_invalidate()
            with results_lock:
                results.extend(local)

        errors = _run_threads(worker, n_threads=8)
        assert errors == [], f"Concurrency errors: {errors!r}"
        # Every list_tables result must be the correct, complete listing.
        assert results, "no results collected"
        for r in results:
            assert r == ["batting", "pitching"]


class TestBucketCatalogConcurrency:
    def test_concurrent_get_catalog_for_bucket_single_instance(self):
        """Many threads requesting the same bucket get one shared catalog."""
        cat, _ = _make_catalog()

        from uuid import uuid4

        from models.storage import BucketResolution

        bucket = BucketResolution(
            bucket_id=uuid4(),
            bucket_name="catalystbronze",
            endpoint="http://minio:9000",
            warehouse_prefix="warehouse",
            warehouse_path="s3://catalystbronze/warehouse",
            region="us-east-1",
            resolution_method="explicit",
            access_key_id="ak",
            secret_access_key="sk",
        )

        sentinel = MagicMock(name="bucket_catalog")
        seen: list[object] = []
        seen_lock = threading.Lock()

        with patch("core.catalog.load_catalog", return_value=sentinel):
            def worker():
                local = [cat._get_catalog_for_bucket(bucket) for _ in range(500)]
                with seen_lock:
                    seen.extend(local)

            errors = _run_threads(worker, n_threads=8)

        assert errors == [], f"Concurrency errors: {errors!r}"
        # Exactly one instance is published and returned to every caller.
        assert seen, "no results collected"
        assert all(obj is sentinel for obj in seen)
        assert len(cat._bucket_catalogs) == 1
