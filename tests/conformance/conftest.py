"""Fixtures for the Iceberg REST conformance suite.

Serves the real /v1 surface (iceberg_rest router + production error
handlers) over actual HTTP via uvicorn, backed by a hermetic catalog:
PyIceberg SqlCatalog on sqlite with a local file:// warehouse. No
PostgreSQL, S3, or Valkey required — storage/auditing integrations are
stubbed to their no-bucket/no-op fallbacks.
"""

import socket
import threading
import time
from unittest.mock import MagicMock

import pytest
import uvicorn
from fastapi import FastAPI

from api.error_handlers import register_error_handlers
from api.routes import iceberg_rest
from core.catalog import Catalog
from core.iceberg_rest_adapter import IcebergRestAdapter


class _NoBuckets:
    """Storage repository stub: no bucket config, fall back to the default catalog."""

    def resolve_bucket(self, *args, **kwargs):
        return None

    def get_bucket_for_tier(self, *args, **kwargs):
        return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def sql_catalog(tmp_path_factory):
    """Real PyIceberg SqlCatalog on sqlite + local file warehouse."""
    from pyiceberg.catalog.sql import SqlCatalog

    tmp = tmp_path_factory.mktemp("conformance")
    warehouse = tmp / "warehouse"
    warehouse.mkdir()
    catalog = SqlCatalog(
        "catalyst",
        uri=f"sqlite:///{tmp}/catalog.db",
        warehouse=f"file://{warehouse}",
    )
    return catalog


@pytest.fixture(scope="session")
def conformance_app(sql_catalog):
    """The real /v1 wire surface wired exactly like production."""
    catalyst_catalog = Catalog()
    catalyst_catalog._catalog = sql_catalog
    catalyst_catalog._storage_repo = _NoBuckets()
    catalyst_catalog._auditor = MagicMock()

    adapter = IcebergRestAdapter(catalog=catalyst_catalog)
    adapter._storage_repo = _NoBuckets()
    iceberg_rest.set_adapter(adapter)

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(iceberg_rest.router)

    # Conformance targets the catalog protocol, not auth: run unauthenticated
    # regardless of this environment's auth_enabled flag.
    async def _no_auth():
        return None

    app.dependency_overrides[iceberg_rest.verify_iceberg_auth] = _no_auth

    yield app
    iceberg_rest.set_adapter(None)


@pytest.fixture(scope="session")
def server_url(conformance_app):
    """Serve the app over real HTTP so a real RestCatalog client can connect."""
    port = _free_port()
    config = uvicorn.Config(
        conformance_app, host="127.0.0.1", port=port, log_level="warning"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.time() + 15
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError("conformance server failed to start within 15s")
        time.sleep(0.05)

    yield f"http://127.0.0.1:{port}"

    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture(scope="session")
def client_catalog(server_url):
    """A real PyIceberg RestCatalog pointed at the app — zero workarounds.

    The prefix comes from GET /v1/config overrides, exactly as a standard
    engine would discover it.
    """
    from pyiceberg.catalog import load_catalog

    return load_catalog("conformance", **{"type": "rest", "uri": server_url})
