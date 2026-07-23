"""Pytest fixtures for Catalyst tests."""

import os
import tempfile
from typing import Generator

import pytest
from fastapi.testclient import TestClient

# Set test environment variables before importing app
os.environ["CATALOG_DB_PATH"] = ":memory:"


@pytest.fixture(autouse=True)
def _reset_query_metadata_caches():
    """Reset hot-path metadata caches between tests (T2/CAT-105).

    ``core.query`` memoizes available views and fusion identifiers in
    module-level TTL caches, so state would otherwise bleed across tests.
    """
    import core.query as _query

    _query.invalidate_metadata_caches()
    yield
    _query.invalidate_metadata_caches()


@pytest.fixture(scope="session")
def temp_dir() -> Generator[str, None, None]:
    """Create a temporary directory for test files."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield tmpdir


@pytest.fixture(scope="session")
def test_catalog_path(temp_dir: str) -> str:
    """Path to test catalog database."""
    return os.path.join(temp_dir, "test_catalog.db")


@pytest.fixture
def sample_csv_content() -> str:
    """Sample CSV content for testing."""
    return """name,age,score
alice,25,95.5
bob,30,87.3
charlie,35,92.1
"""


@pytest.fixture
def sample_json_content() -> str:
    """Sample JSON content for testing."""
    return """[
    {"name": "alice", "age": 25, "score": 95.5},
    {"name": "bob", "age": 30, "score": 87.3},
    {"name": "charlie", "age": 35, "score": 92.1}
]"""


@pytest.fixture
def api_client() -> TestClient:
    """Create a test client for the API."""
    from api.main import app
    return TestClient(app)
