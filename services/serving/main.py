"""catalyst-serving — the Model Serving control plane (spec fb278c86).

Monorepo peer to services/compute and services/models, running from the same
image as the API with this entrypoint:

    uvicorn services.serving.main:app

Owns the ``serving`` schema, the MinIO artifact store (sole writer), every
authorization decision for the feature, deploy orchestration via compute,
and key management. The data plane (catalyst-serving-router) consumes the
/internal/serving surface.
"""

import logging

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware

from api.middleware.auth import AuthMiddleware
from api.middleware.timeout import TimeoutMiddleware
from services.serving.access_api import router as access_router
from services.serving.deployments_list_api import router as deployments_list_router
from services.serving.authz import ServingAuthz
from services.serving.config import ServingConfig, config_from_env
from services.serving.deployments_api import router as deployments_router
from services.serving.deployments_repository import DeploymentsRepository
from services.serving.internal_api import router as internal_router
from services.serving.keys_api import router as keys_router
from services.serving.keys_repository import ServingKeysRepository
from services.serving.model_test_api import router as model_test_router
from services.serving.orchestrator import DeployOrchestrator
from services.serving.registrations_api import router as registrations_router
from services.serving.registrations_repository import RegistrationsRepository
from services.serving.registry_api import router as registry_router
from services.serving.repository import ServingRepository

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


def create_app(config: "ServingConfig | None" = None) -> FastAPI:
    cfg = config or config_from_env()
    app = FastAPI(
        title="Catalyst Serving Service",
        description="Model registry, versions, deployments, and keys for Model Serving",
        version="0.1.0",
    )
    app.state.config = cfg

    from config.settings import get_app_db_uri
    dsn = get_app_db_uri()
    if dsn:
        registry = ServingRepository(dsn)
        try:
            registry.ensure_schema()
        except Exception as e:
            logger.error("serving: could not ensure schema: %s", e)
        app.state.registry = registry
        app.state.registrations = RegistrationsRepository(dsn)
        try:
            app.state.registrations.ensure_schema()
        except Exception as e:
            logger.error("serving: could not ensure registrations schema: %s", e)
        app.state.deployments = DeploymentsRepository(dsn)
        app.state.keys = ServingKeysRepository(dsn)
        app.state.orchestrator = DeployOrchestrator(
            config=cfg, registry=registry,
            deployments=app.state.deployments, dsn=dsn)
    else:
        logger.error("serving: no app DB configured; registry disabled")
        app.state.registry = None
        app.state.registrations = None
        app.state.deployments = None
        app.state.keys = None
        app.state.orchestrator = None

    try:
        from services.serving.artifacts import ArtifactStore
        app.state.artifacts = ArtifactStore(
            endpoint=cfg.s3_endpoint, access_key=cfg.s3_access_key,
            secret_key=cfg.s3_secret_key, region=cfg.s3_region,
            bucket=cfg.artifact_bucket,
        )
    except Exception as e:
        logger.error("serving: artifact store unavailable: %s", e)
        app.state.artifacts = None

    app.state.authz = ServingAuthz(cfg.forgejo_url, cfg.forgejo_admin_token)

    if cfg.validation_enabled:
        from services.serving.validation import SandboxValidator
        app.state.validator = SandboxValidator(
            namespace=cfg.validation_namespace, image=cfg.validation_image,
            own_url=cfg.own_url, internal_token=cfg.internal_token,
            deadline_seconds=cfg.validation_deadline_seconds,
            pull_secret=cfg.registry_pull_secret)
    else:
        logger.warning("serving: sandbox validation DISABLED "
                       "(SERVING_VALIDATION_ENABLED=false)")
        app.state.validator = None

    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(TimeoutMiddleware)
    app.add_middleware(AuthMiddleware)

    try:
        from services.serving.inference_log import InferenceLogStore
        app.state.inference_log_store = InferenceLogStore()
    except Exception as e:
        logger.error("serving: inference log store unavailable: %s", e)
        app.state.inference_log_store = None

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "service": "serving"}

    @app.on_event("startup")
    async def _retention_loop():
        """Daily inference-log retention sweep (D20, Helm-tunable)."""
        import asyncio
        import os

        days = int(os.getenv("SERVING_LOG_RETENTION_DAYS", "90"))
        store = app.state.inference_log_store

        async def loop():
            while True:
                await asyncio.sleep(24 * 3600)
                try:
                    await asyncio.to_thread(store.purge_older_than, days)
                    logger.info("inference-log retention sweep done (<%sd kept)", days)
                except Exception as e:
                    logger.warning("inference-log retention sweep failed: %s", e)

        if store is not None:
            app.state._retention_task = asyncio.create_task(loop())

    @app.on_event("startup")
    async def _status_loop():
        """Keep deployment statuses true to their containers (CAT-383)."""
        import asyncio

        from services.serving.reconciler import run_loop

        if app.state.deployments is not None and cfg.reconcile_interval_seconds > 0:
            app.state._status_task = asyncio.create_task(run_loop(
                app.state.deployments,
                interval_seconds=cfg.reconcile_interval_seconds,
                promote_deadline_seconds=cfg.promote_deadline_seconds))

    @app.on_event("startup")
    async def _registration_loop():
        """End registrations whose task died with a restart (CAT-392)."""
        import asyncio

        from services.serving.registrations import run_loop

        if app.state.registrations is not None and cfg.reconcile_interval_seconds > 0:
            app.state._registration_task = asyncio.create_task(run_loop(
                app.state, interval_seconds=cfg.reconcile_interval_seconds))

    app.include_router(registry_router)
    app.include_router(registrations_router)
    app.include_router(deployments_router)
    app.include_router(keys_router)
    app.include_router(access_router)
    app.include_router(deployments_list_router)
    app.include_router(model_test_router)
    app.include_router(internal_router)
    return app


app = create_app()
