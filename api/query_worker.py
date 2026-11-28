"""DuckDB query worker: the query endpoints only, in their own process (CAT-260).

Runs from the api image as a separate, horizontally scaled Deployment
(``duckdb-query``) so DuckDB query capacity scales independently of the api —
which also serves auth, config, the Iceberg REST catalog, websockets and
in-process schedulers — and so a runaway query can only take down a worker.

The worker enforces exactly what the api does for these routes: the same
AuthMiddleware (it never trusts forwarded identity — every request carries the
caller's own Authorization / X-API-Key and is re-validated here), the same GBAC,
Shield row filters / masking, audit logging and the shared Valkey-backed query
rate limiter, because it mounts the very same ``api.routes.query`` router.

    uvicorn api.query_worker:app --host 0.0.0.0 --port 8000 --workers 1
"""

from __future__ import annotations

import logging
import os

# Same root logging setup as api.main: without it, module loggers' INFO lines
# (budget check, query execution, audit) are swallowed by the lastResort handler.
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
for _noisy in ("botocore", "boto3", "urllib3", "s3transfer", "aiobotocore", "pyiceberg.io"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware

from api.middleware.auth import AuthMiddleware
from api.middleware.metrics import PrometheusMiddleware
from api.middleware.security_headers import SecurityHeadersMiddleware
from api.middleware.timeout import TimeoutMiddleware
from api.middleware.trace_log import TraceLogMiddleware
from api.routes import metrics, query

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Catalyst DuckDB Query Worker",
    description="Query endpoints of the Catalyst API, run as a scalable worker",
    version="0.1.0",
)

# Same order as api.main (last added = outermost).
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(PrometheusMiddleware)
app.add_middleware(TimeoutMiddleware)

# Query error envelope {"detail", "error_code"} (CAT-94).
from api.query_errors import QueryHTTPException, query_exception_handler  # noqa: E402

app.add_exception_handler(QueryHTTPException, query_exception_handler)
app.add_middleware(AuthMiddleware)

# CAT-271: Traefik routes browser /query/* straight here, so CORS must match the
# api exactly (same origins/credentials/headers as api.main).
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from config.settings import get_settings  # noqa: E402

_settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings.cors.origins_list,
    allow_credentials=_settings.cors.allow_credentials,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["Content-Type", "Authorization", "X-API-Key", "X-Session-ID"],
    expose_headers=["X-Request-ID"],
)
app.add_middleware(TraceLogMiddleware)

app.include_router(metrics.router)
app.include_router(query.router)


@app.get("/health", tags=["Health"])
@app.get("/health/simple", tags=["Health"])
async def health() -> dict:
    """Liveness/readiness: the process serves requests (no dependency fan-out)."""
    from dataclasses import asdict

    from core.iceberg_read_cache import global_cache

    cache = global_cache()
    return {
        "status": "healthy",
        "service": "duckdb-query",
        "read_cache": asdict(cache.stats()) if cache is not None else None,
    }


@app.on_event("startup")
async def startup_event() -> None:
    """Warm the catalog and report the DuckDB memory budget; no schedulers."""
    from core.duckdb_budget import log_budget_at_startup

    log_budget_at_startup()
    try:
        query.get_catalog()  # the query router owns its catalog instance
    except Exception as exc:  # noqa: BLE001 — health endpoint reports it
        logger.error("Catalog initialisation failed at startup: %s", exc)
    logger.info("DuckDB query worker ready (query routes only)")
