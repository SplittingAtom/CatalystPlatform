"""catalyst-compute — the Workspaces compute service.

Extraction phase 2 (WS ticket a952d98f): a separate deployable that OWNS the
``compute`` schema and the k8s workloads. Runs from the same image as the
API (scheduler-worker precedent) with this entrypoint:

    uvicorn services.compute.main:app

The Data Lake API no longer serves compute routes directly — it proxies the
legacy ``/compute/*`` and ``/workspaces/*`` paths here during the
deprecation window (see api/routes/compute_proxy.py). New consumers use the
native nouns: /instances, /containers, /packages, /volumes, /capacity.

Deployment sets APP_DB_SEARCH_PATH=compute,public so the shared repository
code resolves the compute-owned tables in their own schema.
"""

import logging

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from api.middleware.auth import AuthMiddleware
from api.middleware.timeout import TimeoutMiddleware
from api.routes import compute_admin, compute_ws, metrics, workspaces
from config.settings import is_feature_enabled
from core.compute.env_errors import EnvVarError
from services.compute.env_routes import router as env_router
from services.compute.favorites import router as favorites_router
from services.compute.foundry_read import router as foundry_read_router
from services.compute.foundry_write import router as foundry_write_router
from services.compute.agents import router as agents_router
from services.compute.agent_definitions_routes import router as agent_definitions_router
from services.compute.agent_skills_routes import router as agent_skills_router
from services.compute.agent_settings_routes import router as agent_settings_router
from services.compute.agent_mcp_routes import router as agent_mcp_router
from services.compute.agent_memory_routes import router as agent_memory_router
from services.compute.agent_headless import router as agent_headless_router
from services.compute.agents import start_approval_sweeper
from services.compute.metrics_proxy import router as metrics_proxy_router
from services.compute.native import router as native_router
from services.compute.reactions import router as reactions_router
from services.compute.runtimes import alias_router as instances_alias_router
from services.compute.runtimes import router as runtimes_router
from services.compute.model_runtimes_internal import router as model_runtimes_internal_router
from services.compute.runtime_access import router as runtime_access_router
from services.compute.deployments import router as deployments_router
from services.compute.runtime_transfer import router as runtime_transfer_router
from services.compute.runtime_settings import router as runtime_settings_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

from core.oauth import log_scrub as _oauth_log_scrub  # noqa: E402

_oauth_log_scrub.install()  # a sign-in token pasted into an address is masked in the access log (CAT-361)

app = FastAPI(
    title="Catalyst Compute Service",
    description="Kubernetes-backed container provisioning for Catalyst Foundry",
    version="0.1.0",
)

app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(TimeoutMiddleware)
app.add_middleware(AuthMiddleware)

def _deprecated_workspaces(response: Response) -> None:
    """Stamp the Deprecation notice on the legacy /workspaces lifecycle alias.

    The canonical Runtime surface is /runtimes (see services/compute/runtimes.py);
    /workspaces stays mounted one minor release for external/proxy callers.
    """
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = '</runtimes>; rel="successor-version"'


# Legacy lifecycle surface — now a deprecated alias behind /runtimes. Still
# served for the api compute_proxy (old datalake UI) during the window.
app.include_router(workspaces.router, dependencies=[Depends(_deprecated_workspaces)])
app.include_router(compute_admin.router)
app.include_router(compute_ws.router)

# Canonical Foundry Runtime surface + deprecated /instances alias.
app.include_router(runtimes_router)
app.include_router(runtime_settings_router)
app.include_router(runtime_access_router)
app.include_router(runtime_transfer_router)
app.include_router(deployments_router)
app.include_router(model_runtimes_internal_router)
app.include_router(instances_alias_router)

# PV artifact source for Model Serving (spec fb278c86 D7): owner-only,
# argv-only browse + fetch on a running Runtime's volume.
from services.compute.pv_files import router as pv_files_router  # noqa: E402
app.include_router(pv_files_router)

# Named-query metrics proxy (GBAC-scoped Prometheus; the only browser↔Prom path).
app.include_router(metrics_proxy_router)

# Agent invocation choke point (v1.4): the only path to an agent.
app.include_router(agent_definitions_router)
app.include_router(agent_skills_router)


@app.on_event("startup")
async def _seed_catalog_skills() -> None:
    """D6 catalog seed (idempotent; best-effort — the service must start without MinIO)."""
    import asyncio as _asyncio
    from services.compute.agent_skills_routes import get_skill_store, seed_catalog_skills
    from services.compute.agents import get_agents_repository
    try:
        counts = await _asyncio.to_thread(seed_catalog_skills, get_agents_repository(), get_skill_store())
        logging.getLogger(__name__).info("catalog skills: %s", counts)
    except Exception as e:
        logging.getLogger(__name__).warning("catalog skill seeding failed: %s", e)
app.include_router(agent_settings_router)
app.include_router(agent_mcp_router)
app.include_router(agent_memory_router)
app.include_router(agent_headless_router)
app.include_router(agents_router)

# Reactions — event→agent wire (spec 0caa3c5e P2). CRUD + arm/disarm + dry-run.
app.include_router(reactions_router)

# Membership-enforced Foundry reads (Foundry MCP F3): /foundry/workspaces[/{ref}/runtimes].
app.include_router(foundry_read_router)
app.include_router(foundry_write_router)

# Per-user stars for Projects and Workloads (spec e9523fa8 D15).
app.include_router(favorites_router)

# Workspace SSH public keys (injected into development Runtimes).
from services.compute.ssh_keys import router as ssh_keys_router  # noqa: E402
app.include_router(ssh_keys_router)

# Non-Runtime native nouns (Container/Packages/Storage/Capacity).
app.include_router(native_router)

# Prometheus scrape endpoint. The reconciler + gauges (catalyst_compute_*) run
# in THIS process now, so expose them here for the 'catalyst-compute' job.
app.include_router(metrics.router)

# Hierarchical env-vars & secrets (WS spec 2e20b90c).
app.include_router(env_router)


@app.exception_handler(EnvVarError)
async def _env_var_error_handler(request: Request, exc: EnvVarError) -> JSONResponse:
    """Map typed env-var errors to their HTTP status (422 reserved/validation,
    409 duplicate, 404 not-found, 403 forbidden, 503 secret-storage-off)."""
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "service": "catalyst-compute"}


@app.on_event("startup")
async def startup():
    start_approval_sweeper()  # D9: pending approvals past their TTL are denied even if the pod is gone
    try:
        if is_feature_enabled("workspaces_enabled"):
            from api.routes.workspaces import get_repository as _get_compute_repo
            from core.compute.reconciler import start_background_reconciler
            start_background_reconciler(_get_compute_repo())
            logger.info("Compute reconciler started (owned by catalyst-compute)")
    except Exception as e:
        logger.warning(f"Failed to start compute reconciler: {e}")

    # Uses of private applications are recorded from now on (CAT-400).
    if is_feature_enabled("workspaces_enabled"):
        from services.compute.deployments import start_use_tracking
        start_use_tracking()

    # Build reconciler: resolves in-flight Container builds server-side.
    # Without it, builds only reconcile when a client polls — a Job that
    # finishes unobserved gets TTL-cleaned and the Container sticks in
    # `building` forever (live specimen: JupyterLab AI fork, 2026-08-10).
    try:
        if is_feature_enabled("workspaces_enabled"):
            from api.routes.compute_admin import get_kaniko_builder
            from core.compute.kaniko_builder import start_build_reconciler
            start_build_reconciler(get_kaniko_builder())
            logger.info("Build reconciler started (owned by catalyst-compute)")
    except Exception as e:
        logger.warning(f"Failed to start build reconciler: {e}")

    # Seed stored Dockerfiles (WS spec bff58c60): builtins from the shipped
    # docker/compute-runtimes sources, imported rows from their source_image.
    # Idempotent — only NULL dockerfile rows are touched.
    try:
        if is_feature_enabled("workspaces_enabled"):
            from api.routes.compute_admin import get_repository as _get_admin_repo
            from core.compute.dockerfile_seed import seed_builtin_dockerfiles
            counts = seed_builtin_dockerfiles(_get_admin_repo())
            logger.info("Dockerfile seed: %s", counts)
    except Exception as e:
        logger.warning(f"Dockerfile seed failed (non-fatal): {e}")

    # Reaction dispatcher (spec 0caa3c5e P2) — consumer-group workers that spawn
    # an Agent Runtime per matching event. Runs on every compute replica; the
    # per-Reaction consumer groups make N replicas spawn one agent per event.
    try:
        if is_feature_enabled("workspaces_enabled"):
            from core.reactions.dispatcher import start_reaction_dispatcher
            start_reaction_dispatcher()
            logger.info("Reaction dispatcher started (owned by catalyst-compute)")
    except Exception as e:
        logger.warning(f"Failed to start reaction dispatcher: {e}")
