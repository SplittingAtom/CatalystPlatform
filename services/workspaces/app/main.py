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
from .identity_db import IdentityDB
from .routes import apps_launcher, clusters, deployments, env, favorites, identity, inspect, instances, metrics, models, projects, pypi, serving, serving_test, session, sse, terminal, webhooks, workspaces
from .routes import settings as settings_routes
from .routes import compute_admin as compute_admin_routes
from .routes import git_admin as git_admin_routes
from .routes import instances_global as instances_global_routes
from .routes import agents as agents_routes
from .routes import reactions_hub as reactions_hub_routes
from .sync import ForgeSync

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, stream: Any | None = None,
               identity_db: Any | None = None) -> FastAPI:
    settings = settings or settings_from_env()

    if stream is None:
        import redis.asyncio as redis
        stream = redis.from_url(settings.valkey_url, decode_responses=True)

    app = FastAPI(title="Catalyst Foundry BFF", docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.valkey = stream  # session revocation denylist (routes/session.py)
    app.state.forgejo = ForgejoClient(
        settings.forgejo_url, settings.forgejo_admin_token,
        admin_user=settings.forgejo_admin_user,
        admin_password=settings.forgejo_admin_password,
    )
    app.state.cache = ShaCache(settings.cache_max_entries)
    app.state.events = ForgeEventBus(stream, settings.events_stream, settings.events_maxlen)
    app.state.identity = identity_db or IdentityDB(settings.app_db_dsn)
    app.state.sync = ForgeSync(
        app.state.forgejo, app.state.identity,
        pat_prefix=settings.managed_pat_prefix,
        pat_max_age_days=settings.managed_pat_max_age_days,
    )

    @app.get("/healthz")
    async def healthz():
        cache = app.state.cache
        return {"status": "ok", "cache": {"hits": cache.hits, "misses": cache.misses}}

    app.include_router(workspaces.router)
    app.include_router(projects.router)
    app.include_router(webhooks.router)
    app.include_router(sse.router)
    app.include_router(identity.router)
    app.include_router(session.router)
    app.include_router(clusters.router)
    app.include_router(instances.router)
    app.include_router(models.router)
    app.include_router(serving.router)
    app.include_router(serving_test.router)
    app.include_router(apps_launcher.router)
    app.include_router(deployments.router)
    app.include_router(settings_routes.router)
    app.include_router(compute_admin_routes.router)
    app.include_router(git_admin_routes.router)
    app.include_router(instances_global_routes.router)
    app.include_router(agents_routes.router)
    app.include_router(reactions_hub_routes.router)
    app.include_router(metrics.router)
    app.include_router(env.router)
    app.include_router(inspect.router)
    app.include_router(terminal.router)
    app.include_router(pypi.router)
    app.include_router(favorites.router)

    @app.on_event("startup")
    async def start_reconcile_loop():
        if not settings.app_db_dsn:
            return
        import asyncio

        async def loop():
            while True:
                await asyncio.sleep(24 * 3600)
                try:
                    stats = await app.state.sync.reconcile()
                    logger.info("nightly identity reconcile: %s", stats)
                except Exception as e:
                    logger.warning("nightly reconcile failed: %s", e)

        app.state._reconcile_task = asyncio.create_task(loop())

    @app.on_event("shutdown")
    async def shutdown():
        from .http_client import aclose as close_http_client
        await app.state.forgejo.aclose()
        await close_http_client()  # shared pooled compute-proxy client (Cycle 1 T4)
        aclose = getattr(stream, "aclose", None)
        if aclose:
            await aclose()

    return app


def app_factory() -> FastAPI:
    return create_app()
