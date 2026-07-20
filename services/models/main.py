"""catalyst-models-adapter — the Models service (WS ticket f1e1df9d).

Monorepo peer to services/compute, running from the same image as the API
(scheduler-worker precedent) with this entrypoint:

    uvicorn services.models.main:app

Thin FastAPI adapter over the LiteLLM gateway: catalog + usage now, the
virtual-keys API next (phase 2). Owns the ``models`` schema and every
authorization decision for the feature; the Workspaces BFF proxies to it
without any authz branching. Platform JWT + service-account auth via the
shared AuthMiddleware.
"""

import logging

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware

from api.middleware.auth import AuthMiddleware
from api.middleware.timeout import TimeoutMiddleware
from services.models.catalog import router as catalog_router
from services.models.gateway import GatewayClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


def create_app(gateway: GatewayClient | None = None) -> FastAPI:
    app = FastAPI(
        title="Catalyst Models Service",
        description="Model catalog, usage, and (phase 2) virtual keys for the Model Gateway",
        version="0.1.0",
    )
    app.state.gateway = gateway or GatewayClient()

    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(TimeoutMiddleware)
    app.add_middleware(AuthMiddleware)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "service": "models-adapter"}

    app.include_router(catalog_router)
    return app


app = create_app()
