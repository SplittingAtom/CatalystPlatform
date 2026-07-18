"""Workspaces BFF — the only path between the Workspaces app and Forgejo.

Holds the Forgejo admin token, impersonates the Catalyst user per request
via Sudo (pattern validated in spike/FINDINGS.md), bridges Forgejo webhooks
into the events:forge Valkey stream, and serves them back out over SSE.
"""

import logging
from typing import Any

from fastapi import FastAPI

from .cache import ShaCache
from .config import Settings, settings_from_env
from .events import ForgeEventBus
from .forgejo import ForgejoClient
from .routes import projects, sse, webhooks, workspaces

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, stream: Any | None = None) -> FastAPI:
    settings = settings or settings_from_env()

    if stream is None:
        import redis.asyncio as redis
        stream = redis.from_url(settings.valkey_url, decode_responses=True)

    app = FastAPI(title="Catalyst Workspaces BFF", docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.forgejo = ForgejoClient(settings.forgejo_url, settings.forgejo_admin_token)
    app.state.cache = ShaCache(settings.cache_max_entries)
    app.state.events = ForgeEventBus(stream, settings.events_stream, settings.events_maxlen)

    @app.get("/healthz")
    async def healthz():
        cache = app.state.cache
        return {"status": "ok", "cache": {"hits": cache.hits, "misses": cache.misses}}

    app.include_router(workspaces.router)
    app.include_router(projects.router)
    app.include_router(webhooks.router)
    app.include_router(sse.router)

    @app.on_event("shutdown")
    async def shutdown():
        await app.state.forgejo.aclose()
        aclose = getattr(stream, "aclose", None)
        if aclose:
            await aclose()

    return app


def app_factory() -> FastAPI:
    return create_app()
