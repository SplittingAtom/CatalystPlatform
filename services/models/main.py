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
from services.models.callback_api import router as callback_router
from services.models.catalog import router as catalog_router
from services.models.events import ModelsEventBridge
from services.models.gateway import GatewayClient
from services.models.keys import router as keys_router
from services.models.keys_repository import ModelKeysRepository
from services.models.observability import router as observability_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


def create_app(
    gateway: GatewayClient | None = None,
    keys_repo: ModelKeysRepository | None = None,
) -> FastAPI:
    app = FastAPI(
        title="Catalyst Models Service",
        description="Model catalog, usage, and virtual keys for the Model Gateway",
        version="0.1.0",
    )
    app.state.gateway = gateway or GatewayClient()

    if keys_repo is None:
        from config.settings import get_app_db_uri
        dsn = get_app_db_uri()
        if dsn:
            keys_repo = ModelKeysRepository(dsn)
            try:
                keys_repo.ensure_schema()
            except Exception as e:
                logger.error("models: could not ensure virtual-keys schema: %s", e)
        else:
            logger.warning("models: no app DB configured; keys API disabled")
    app.state.keys_repo = keys_repo
    app.state.events = ModelsEventBridge(keys_repo)

    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(TimeoutMiddleware)
    app.add_middleware(AuthMiddleware)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "service": "models-adapter"}

    @app.on_event("startup")
    async def _start_flusher():
        import asyncio

        async def loop():
            while True:
                await asyncio.sleep(20)
                try:
                    app.state.events.flush_rate_limits()
                except Exception as e:
                    logger.warning("rate-limit flush error: %s", e)

        app.state._flush_task = asyncio.create_task(loop())

    app.include_router(catalog_router)
    app.include_router(keys_router)
    app.include_router(callback_router)
    app.include_router(observability_router)
    return app


app = create_app()
