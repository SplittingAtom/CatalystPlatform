"""Unit tests for GET /health/build (CAT-80).

The endpoint backs the header API-Status dialog: build provenance
(version, git SHA, image build time), deployment recency (process start),
and runtime environment (pod name, python, key dependency versions).
"""

import platform
import re
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import health

ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(health.router)
    return TestClient(app)


class TestHealthBuild:
    def test_returns_200_with_core_fields(self, client):
        resp = client.get("/health/build")
        assert resp.status_code == 200
        body = resp.json()

        assert body["service"] == "api"
        assert body["version"]
        assert isinstance(body["git_sha"], str)
        assert ISO_RE.match(body["started_at"])
        assert body["uptime_seconds"] >= 0
        assert body["hostname"]
        assert body["python_version"] == platform.python_version()
        assert isinstance(body["in_cluster"], bool)
        assert body["catalog_backend"]

    def test_reports_key_dependency_versions(self, client):
        body = client.get("/health/build").json()
        deps = body["dependencies"]

        for pkg in ("fastapi", "pyiceberg", "duckdb", "polars", "pyarrow"):
            assert pkg in deps, f"missing dependency version for {pkg}"
            assert deps[pkg], f"empty version for {pkg}"

    def test_git_sha_from_env(self, client):
        with patch.dict("os.environ", {"GIT_SHA": "abc123def456"}):
            body = client.get("/health/build").json()
        assert body["git_sha"] == "abc123def456"

    def test_git_sha_defaults_to_unknown(self, client):
        with patch.dict("os.environ", {}, clear=False):
            import os

            os.environ.pop("GIT_SHA", None)
            body = client.get("/health/build").json()
        assert body["git_sha"] == "unknown"

    def test_image_built_at_reads_stamp_file(self, client, tmp_path):
        stamp = tmp_path / ".build-time"
        stamp.write_text("2026-07-12T16:00:00Z\n")
        with patch.object(health, "_BUILD_TIME_FILE", str(stamp)):
            body = client.get("/health/build").json()
        assert body["image_built_at"] == "2026-07-12T16:00:00Z"

    def test_image_built_at_null_without_stamp(self, client, tmp_path):
        with patch.object(
            health, "_BUILD_TIME_FILE", str(tmp_path / "missing")
        ):
            body = client.get("/health/build").json()
        assert body["image_built_at"] is None

    def test_uptime_increases_from_process_start(self, client):
        body = client.get("/health/build").json()
        assert body["uptime_seconds"] < 24 * 3600  # freshly started test process
