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

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware

from api.middleware.auth import AuthMiddleware
from api.middleware.timeout import TimeoutMiddleware
from api.routes import compute_admin, compute_ws, workspaces
from config.settings import is_feature_enabled
from services.compute.native import router as native_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Catalyst Compute Service",
    description="Kubernetes-backed container provisioning for Catalyst Workspaces",
    version="0.1.0",
)

app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(TimeoutMiddleware)
app.add_middleware(AuthMiddleware)

# Legacy route surface (served via the API proxy during deprecation)
app.include_router(workspaces.router)
app.include_router(compute_admin.router)
app.include_router(compute_ws.router)

# Native nouns per the Workspaces terminology
app.include_router(native_router)


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "service": "catalyst-compute"}


@app.on_event("startup")
async def startup():
    try:
        if is_feature_enabled("workspaces_enabled"):
            from api.routes.workspaces import get_repository as _get_compute_repo
            from core.compute.reconciler import start_background_reconciler
            start_background_reconciler(_get_compute_repo())
            logger.info("Compute reconciler started (owned by catalyst-compute)")
    except Exception as e:
        logger.warning(f"Failed to start compute reconciler: {e}")
