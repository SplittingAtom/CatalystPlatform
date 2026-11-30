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
from api.routes import iceberg_oauth, iceberg_rest
from core.catalog import Catalog
from core.iceberg_rest_adapter import IcebergRestAdapter

# Credentials the conformance OAuth shim accepts (validation is patched in —
# there is no app DB in this fixture; token mint/decode paths stay real).
CONFORMANCE_CLIENT_ID = "conformance-client"
CONFORMANCE_CLIENT_SECRET = "sk_live_conformance"
CONFORMANCE_JWT_SECRET = "conformance-jwt-secret"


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
def warehouse_root(tmp_path_factory) -> str:
    """file:// root of the conformance warehouse (the 'tier bucket')."""
    tmp = tmp_path_factory.mktemp("conformance")
    warehouse = tmp / "warehouse"
    warehouse.mkdir()
    return f"file://{warehouse}"


@pytest.fixture(scope="session")
def sql_catalog(warehouse_root):
    """Real PyIceberg SqlCatalog on sqlite + local file warehouse."""
    from pyiceberg.catalog.sql import SqlCatalog

    db_dir = warehouse_root.removeprefix("file://").rsplit("/", 1)[0]
    return SqlCatalog(
        "catalyst",
        uri=f"sqlite:///{db_dir}/catalog.db",
        warehouse=warehouse_root,
    )


@pytest.fixture(scope="session")
def catalyst_catalog(sql_catalog):
    """The Catalyst Catalog wrapper (native-API surface) over the sqlite catalog."""
    catalog = Catalog()
    catalog._catalog = sql_catalog
    catalog._storage_repo = _NoBuckets()
    catalog._auditor = MagicMock()
    return catalog


@pytest.fixture(scope="session")
def conformance_app(catalyst_catalog, warehouse_root):
    """The real /v1 wire surface wired exactly like production."""
    from unittest.mock import patch

    adapter = IcebergRestAdapter(catalog=catalyst_catalog)
    adapter._storage_repo = _NoBuckets()
    iceberg_rest.set_adapter(adapter)

    # With no buckets configured, location/register validation falls back to
    # settings.s3.warehouse_path — point that at the file:// warehouse so
    # within-tier locations validate exactly as they would against a bucket.
    from tests.unit.iceberg_metadata_helpers import fake_settings

    settings_patch = patch(
        "core.iceberg_rest_adapter.get_settings",
        return_value=fake_settings(warehouse_path=warehouse_root),
    )
    settings_patch.start()

    def _validate_conformance_credentials(client_id, client_secret):
        if client_secret == CONFORMANCE_CLIENT_SECRET:
            return "conformance-service-account"
        return None

    oauth_cred_patch = patch(
        "api.routes.iceberg_oauth.validate_client_credentials",
        side_effect=_validate_conformance_credentials,
    )
    oauth_secret_patch = patch(
        "api.routes.iceberg_oauth._jwt_secret",
        return_value=CONFORMANCE_JWT_SECRET,
    )
    oauth_cred_patch.start()
    oauth_secret_patch.start()

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(iceberg_oauth.router)
    app.include_router(iceberg_rest.router)

    # Conformance targets the catalog protocol, not auth: run unauthenticated
    # regardless of this environment's auth_enabled flag.
    async def _no_auth():
        return None

    app.dependency_overrides[iceberg_rest.verify_iceberg_auth] = _no_auth
    # The per-route catalog permission guards (CAT-217) read the same flag.
    auth_flag_patch = patch(
        "api.routes.iceberg_rest.is_auth_enabled", return_value=False
    )
    auth_flag_patch.start()

    yield app
    auth_flag_patch.stop()
    settings_patch.stop()
    oauth_cred_patch.stop()
    oauth_secret_patch.stop()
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
