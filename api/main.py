"""FastAPI application for the Catalyst AI Datalake."""

import logging
import os
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

# Configure root logging so that `logger = logging.getLogger(__name__)` calls
# from `api.*` and `core.*` modules emit through a real handler. Without this,
# Python's lastResort handler swallows everything below WARNING and INFO logs
# never reach the pod's stdout.
#
# Uvicorn maintains its own handlers on the `uvicorn*` loggers with
# propagate=False, so this does not double-print uvicorn's access/error logs.
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
# Quiet a few extremely chatty third-party loggers regardless of root level.
for noisy in ("urllib3", "botocore", "s3transfer", "httpx", "httpcore"):
    logging.getLogger(noisy).setLevel(logging.WARNING)


# Load environment variables from .env file
def load_env_file():
    """Load environment variables from .env file.

    Values from .env are applied if:
    - The key is not set in the environment, OR
    - The key is set but empty (to allow .env to provide defaults)
    """
    env_path = Path(__file__).parent.parent / ".env"
    if env_path.exists():
        import os
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, _, value = line.partition("=")
                    key = key.strip()
                    value = value.strip()
                    # Set if not present OR if present but empty
                    if key not in os.environ or not os.environ[key]:
                        os.environ[key] = value

load_env_file()

from api.routes import (
    api_keys,
    arrow_export,
    audit,
    auth,
    auth_introspect,
    catalog_health,
    compute_proxy,
    config,
    config_backup,
    config_v2,
    data,
    data_policies,
    databases,
    directory,
    endpoint_security,
    event_hub,
    feature_datasets,
    features,
    health_monitor,
    fusion,
    gists,
    groups,
    health,
    iceberg_oauth,
    iceberg_rest,
    infrastructure,
    infrastructure_k8s,
    ingestion,
    metrics,
    modules,
    namespaces,
    query,
    query_history,
    reactors,
    roles,
    scheduler,
    service_accounts,
    oauth,
    oauth_admin,
    sso,
    sso_admin,
    storage,
    table_maintenance,
    tables,
    terminal,
    users,
    views,
)
from api.error_handlers import register_error_handlers
from api.middleware.metrics import PrometheusMiddleware
from api.middleware.auth import AuthMiddleware
from api.middleware.permissions import require_access
from models.auth import AccessLevel
from api.middleware.rate_limit import RateLimitMiddleware
from api.middleware.timeout import TimeoutMiddleware
from api.middleware.security_headers import SecurityHeadersMiddleware
from api.middleware.trace_log import TraceLogMiddleware
from core.catalog import Catalog
from core.metrics import init_app_info
from config.settings import get_settings

app = FastAPI(
    title="Catalyst AI Datalake API",
    description="Self-service AI datalake for Apache Iceberg tables on S3",
    version="0.1.0",
)

# Iceberg REST spec error envelope, path-scoped to /v1/* (non-Iceberg routes
# keep FastAPI's default {"detail": ...} shape)
register_error_handlers(app)

# Configure CORS from settings
# CorsConfig.origins_list enforces that wildcard is rejected when credentials are enabled
_settings = get_settings()
_cors_origins = _settings.cors.origins_list

# Add security headers middleware (outermost after CORS, adds headers to all responses)
app.add_middleware(SecurityHeadersMiddleware)

# Add GZip compression for responses >= 1KB
app.add_middleware(GZipMiddleware, minimum_size=1000)

# Add Prometheus metrics middleware
app.add_middleware(PrometheusMiddleware)

# Add rate limiting middleware (applied after auth, so we can rate limit by user)
# Controlled by rate_limiting_enabled feature flag
from config.settings import is_feature_enabled
_rate_limiting_enabled = is_feature_enabled("rate_limiting_enabled")
app.add_middleware(
    RateLimitMiddleware,
    requests_per_minute=60,
    requests_per_hour=1000,
    enabled=_rate_limiting_enabled,
)

# Add timeout middleware (prevents slow requests from blocking workers indefinitely)
app.add_middleware(TimeoutMiddleware)

# Query error envelope {"detail", "error_code"} (CAT-94).
from api.query_errors import QueryHTTPException, query_exception_handler  # noqa: E402

app.add_exception_handler(QueryHTTPException, query_exception_handler)

# Add authentication middleware
app.add_middleware(AuthMiddleware)

# CAT-260: forward /query/* to the DuckDB query workers when the
# duckdb_query_workers_enabled flag is on. Outside Auth (the worker validates
# the caller's own credential), inside CORS (browsers still get CORS headers).
from api.middleware.query_offload import QueryOffloadMiddleware
app.add_middleware(QueryOffloadMiddleware)

# Add CORS middleware LAST so it's the outermost layer
# This ensures CORS headers are added to ALL responses, including errors from other middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_settings.cors.allow_credentials,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["Content-Type", "Authorization", "X-API-Key", "X-Session-ID"],
    expose_headers=["X-Request-ID"],
)

# Log the W3C trace id of traced requests (MCP spec M15, CAT-226). Added after
# CORS so it is the outermost layer and sees every status, including 401/403.
app.add_middleware(TraceLogMiddleware)

# Global catalog instance
_catalog: Optional[Catalog] = None


def get_catalog() -> Catalog:
    """Get or create the global catalog instance."""
    global _catalog
    if _catalog is None:
        _catalog = Catalog()
        # Share catalog with route modules
        namespaces.set_catalog(_catalog)
        tables.set_catalog(_catalog)
        ingestion.set_catalog(_catalog)
        query.set_catalog(_catalog)
        arrow_export.set_catalog(_catalog)
        data.set_catalog(_catalog)
        fusion.set_catalog(_catalog)
        features.set_catalog(_catalog)
    return _catalog


# Include routers
app.include_router(health.router)
app.include_router(metrics.router)
app.include_router(auth.router)
app.include_router(auth_introspect.router)  # POST /auth/introspect (CAT-197)
app.include_router(directory.router)  # GET /auth/directory/* for services (CAT-367)
app.include_router(sso.router)  # Entra SSO sign-in (CAT-299)
app.include_router(sso_admin.router)  # Entra SSO admin + self (CAT-298/300/301)
app.include_router(oauth.router)  # MCP sign-in: OAuth 2.1 authorization server (CAT-355)
from core.oauth import log_scrub as _oauth_log_scrub  # noqa: E402

_oauth_log_scrub.install()  # a sign-in token pasted into an address is masked in the access log (CAT-361)
app.include_router(oauth_admin.router)  # MCP sign-in admin: resources, pre-registered clients
app.include_router(users.router)
app.include_router(roles.router)
app.include_router(groups.router)
app.include_router(modules.router)
app.include_router(service_accounts.router)
app.include_router(api_keys.router)
app.include_router(config.router)
app.include_router(config_backup.router)
app.include_router(config_v2.router)
app.include_router(endpoint_security.router)
app.include_router(namespaces.router)
app.include_router(tables.router)
app.include_router(ingestion.router)
app.include_router(query.router)
app.include_router(arrow_export.router)
app.include_router(data.router)
app.include_router(gists.router)
app.include_router(views.router)
app.include_router(storage.router)
app.include_router(databases.router)
app.include_router(scheduler.router)
app.include_router(reactors.router)
app.include_router(audit.router)
app.include_router(catalog_health.router)
app.include_router(table_maintenance.router)
app.include_router(terminal.router)
app.include_router(infrastructure.router)
app.include_router(infrastructure_k8s.router)
app.include_router(query_history.router)
app.include_router(data_policies.router)
app.include_router(fusion.router)
app.include_router(event_hub.router)
app.include_router(features.router)
app.include_router(feature_datasets.router)
# Spec-literal mount (spec 3f95f4fa uses /api/v1/features/* paths)
app.include_router(features.router, prefix="/api/v1", include_in_schema=False)
app.include_router(feature_datasets.router, prefix="/api/v1", include_in_schema=False)
app.include_router(health_monitor.router)
app.include_router(iceberg_oauth.router)
app.include_router(iceberg_rest.router)
# Compute extracted to catalyst-compute (services/compute); legacy paths
# proxied there for the deprecation window.
app.include_router(compute_proxy.router)

# MCP server (agent-native interface). Mounted unconditionally; each
# request is gated by the mcp_enabled feature flag so toggling it takes
# effect without a restart. Tools proxy back through this API with the
# caller's forwarded credentials — auth middleware runs on every proxied
# request (the /mcp mount itself is exempt; see api/middleware/auth.py).
from mcp_server.asgi import FlagGatedMCPApp  # noqa: E402
app.mount("/mcp", FlagGatedMCPApp())


# Catalog endpoints at root level (for UI compatibility)
CATALOG_READ = [Depends(require_access("catalog", AccessLevel.READER, log_first=True))]


@app.get("/catalog/tree", tags=["Catalog"], dependencies=CATALOG_READ)
def get_catalog_tree():
    """Get full catalog hierarchy as a tree."""
    catalog = get_catalog()
    return {"tree": catalog.get_catalog_tree()}


@app.get("/catalog/domain/{domain}", tags=["Catalog"], dependencies=CATALOG_READ)
def get_domain_info(domain: str):
    """Get information about a domain."""
    from fastapi import HTTPException
    catalog = get_catalog()
    try:
        info = catalog.get_domain_info(domain)
        if info["database_count"] == 0:
            raise HTTPException(status_code=404, detail=f"Domain not found: {domain}")
        return info
    except HTTPException:
        raise
    except Exception as e:
        import logging as _logging
        _logging.getLogger(__name__).error(f"Failed to get domain info for {domain}: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve domain information")


@app.get("/catalog/database/{domain}/{database}", tags=["Catalog"], dependencies=CATALOG_READ)
def get_database_info(domain: str, database: str, include_snapshots: bool = False):
    """Get information about a database namespace.

    Args:
        domain: The domain name
        database: The database name
        include_snapshots: If True, load full table metadata including snapshots (slower).
                          If False (default), only return table names for fast listing.
    """
    from fastapi import HTTPException
    catalog = get_catalog()
    try:
        info = catalog.get_database_info(domain, database, include_snapshots=include_snapshots)
        return info
    except Exception as e:
        import logging as _logging
        _logging.getLogger(__name__).error(f"Failed to get database info for {domain}.{database}: {e}")
        raise HTTPException(status_code=404, detail=f"Database not found: {domain}.{database}")


@app.get("/catalog/table/{domain}/{database}/{table_name}", tags=["Catalog"], dependencies=CATALOG_READ)
def get_full_table_info(domain: str, database: str, table_name: str):
    """Get comprehensive table metadata."""
    from fastapi import HTTPException
    catalog = get_catalog()
    table_identifier = f"{domain}.{database}.{table_name}"
    try:
        return catalog.get_full_table_metadata(table_identifier)
    except Exception as e:
        import logging as _logging
        _logging.getLogger(__name__).error(f"Failed to get table metadata for {table_identifier}: {e}")
        raise HTTPException(status_code=404, detail=f"Table not found: {table_identifier}")


@app.on_event("startup")
async def startup_event():
    """Initialize catalog and metrics on startup."""
    import logging
    import os
    from config.settings import is_feature_enabled, get_settings

    # CAT-84: log whether workers x pool x DUCKDB_MEMORY_LIMIT fits the pod.
    from core.duckdb_budget import log_budget_at_startup
    log_budget_at_startup()

    # M3: loud signal (ERROR + gauge) while hash masks use the default salt.
    from core.masking_salt_check import check_masking_salt
    check_masking_salt()

    # L5: warn when GoTrue autoconfirm/open signup weakens CAT-203 linking.
    from config.settings import is_auth_enabled as _auth_on
    if _auth_on():
        from core.identity import get_identity_provider
        from core.identity.posture import log_identity_posture_at_startup
        await log_identity_posture_at_startup(get_identity_provider())

    logger = logging.getLogger(__name__)

    # spec §3.2 (D9): refuse to start when encrypted connector tokens exist
    # but STORAGE_ENCRYPTION_KEY is missing — every scheduled connector run
    # would otherwise fail at decrypt time.
    from config.settings import get_app_db_uri
    from core.ingestion_secrets import verify_startup_key_presence

    verify_startup_key_presence(get_app_db_uri())

    # Entra SSO (CAT-298/302): secret-managed providers + kill-switch session purge.
    # Never raises: password sign-in must keep working whatever SSO's state.
    if _auth_on():
        import asyncio as _asyncio
        from core.sso.bootstrap import run_startup as _sso_startup
        await _asyncio.to_thread(_sso_startup)

    catalog = get_catalog()
    # Default to postgresql - Iceberg catalog always uses PostgreSQL
    catalog_type = os.getenv("CATALOG_DB_BACKEND", "postgresql")
    init_app_info(version="0.1.0", catalog_type=catalog_type)

    # Start health check scheduler if enabled
    try:
        if is_feature_enabled("catalog_health_enabled"):
            from core.catalog_health_scheduler import start_health_scheduler
            start_health_scheduler(hour=2, minute=0)
            logger.info("Catalog health scheduler started")
    except Exception as e:
        logger.warning(f"Failed to start catalog health scheduler: {e}")

    # Start scheduler cron poller if enabled
    try:
        if is_feature_enabled("scheduler_enabled"):
            from core.scheduler.cron_scheduler import start_cron_scheduler
            settings = get_settings()
            start_cron_scheduler(
                check_interval=settings.scheduler.check_interval
            )
            logger.info("Scheduler cron poller started")
    except Exception as e:
        logger.warning(f"Failed to start scheduler cron poller: {e}")

    # Validate JWT secret when authentication is enabled (CR-002)
    try:
        from config.settings import is_auth_enabled, get_auth_config
        if is_auth_enabled():
            auth_config = get_auth_config()
            if not auth_config.supabase_jwt_secret:
                raise RuntimeError(
                    "CRITICAL: Authentication is enabled but SUPABASE_JWT_SECRET "
                    "is not set. Set the environment variable or add it to .env. "
                    "The API cannot start securely without a JWT secret."
                )
            if not auth_config.validate_jwt_secret():
                logger.warning(
                    "SUPABASE_JWT_SECRET is configured but may be weak or a "
                    "placeholder. Review the warnings above before deploying "
                    "to production."
                )
    except RuntimeError:
        raise  # Re-raise the critical JWT error
    except Exception as e:
        logger.warning(f"Could not validate JWT secret configuration: {e}")

    # Warn if dev super admin bypass is enabled
    try:
        from config.settings import is_dev_super_admin_bypass
        if is_dev_super_admin_bypass():
            logger.warning(
                "dev_super_admin_bypass is ENABLED. "
                "All API requests bypass authentication. "
                "This should NEVER be enabled in production."
            )
    except Exception:
        pass  # Non-critical startup check

    # Start health monitor scheduler if enabled
    try:
        if is_feature_enabled("health_monitor_enabled"):
            from core.health_monitor.scheduler import start_health_monitor_scheduler
            start_health_monitor_scheduler()
            logger.info("Health monitor scheduler started")
    except Exception as e:
        logger.warning(f"Failed to start health monitor scheduler: {e}")

    # Start Event Hub trimmer if enabled
    try:
        if is_feature_enabled("event_hub_enabled"):
            from core.event_hub_trimmer import start_event_hub_trimmer
            start_event_hub_trimmer()
            logger.info("Event Hub trimmer started")
    except Exception as e:
        logger.warning(f"Failed to start Event Hub trimmer: {e}")

    # Compute reconciler now runs inside catalyst-compute (services/compute).

    # Start the scheduled storage-breakdown refresh task (1h default). The
    # /storage/breakdown endpoint is served from the in-memory cache this
    # populates, keeping it near-instant for the UI header + breakdown dialog.
    try:
        from api.routes.health import start_breakdown_refresh_task
        start_breakdown_refresh_task()
    except Exception as e:
        logger.warning(f"Failed to start storage breakdown refresh task: {e}")

    # Start the catalog-metrics background daemon (CAT-109 / C0-F4). Refreshes
    # the Prometheus catalog gauges off the request path so /metrics never
    # triggers a catalog+S3 sweep — every scrape stays cheap and the event loop
    # never blocks. Without this, the sync sweep in the old /metrics handler
    # starved /healthz and crashlooped the pod under Prometheus scrape load.
    try:
        from core.catalog_metrics import start_catalog_metrics_daemon
        start_catalog_metrics_daemon()
    except Exception as e:
        logger.warning(f"Failed to start catalog metrics daemon: {e}")

    # Start webhook delivery worker if Event Hub is enabled
    try:
        if is_feature_enabled("event_hub_enabled"):
            from core.webhook_delivery_worker import start_webhook_delivery_worker
            start_webhook_delivery_worker()
            logger.info("Webhook delivery worker started")
    except Exception as e:
        logger.warning(f"Failed to start webhook delivery worker: {e}")

    # Start the event-log drain (events:all -> Iceberg) if enabled
    try:
        if is_feature_enabled("event_hub_enabled") and is_feature_enabled("event_log_enabled"):
            from core.event_log_drain import start_event_log_drain
            start_event_log_drain()
            logger.info("Event-log drain started")
    except Exception as e:
        logger.warning(f"Failed to start event-log drain: {e}")

    # Start Arrow Flight server if enabled
    settings = get_settings()
    if settings.flight.enabled:
        try:
            from api.services.flight_server import start_flight_server
            flight_server = start_flight_server(catalog)
            if flight_server:
                logger.info(
                    f"Arrow Flight server started on "
                    f"{settings.flight.host}:{settings.flight.port}"
                )
        except Exception as e:
            logger.warning(f"Failed to start Arrow Flight server: {e}")

    # Start the MCP session manager (the /mcp mount needs it running;
    # requests are still gated per-call by the mcp_enabled flag)
    try:
        from mcp_server.asgi import start_mcp_session_manager
        await start_mcp_session_manager()
    except Exception as e:
        logger.warning(f"Failed to start MCP session manager: {e}")

    # Announce startup on events:system
    try:
        from core import event_types
        from core.event_publishers import publish_system_event
        publish_system_event(event_types.SYSTEM_STARTED, component="api")
    except Exception as e:
        logger.warning(f"Failed to publish system started event: {e}")


@app.on_event("shutdown")
async def shutdown_event():
    """Cleanup resources on shutdown."""
    import logging
    from core.db_pool import close_pool_manager
    from core.valkey_client import close_valkey_client
    from api.routes.query import shutdown_executor

    logger = logging.getLogger(__name__)
    logger.info("Shutting down API server...")

    # Announce shutdown on events:system (before workers stop)
    try:
        from core import event_types
        from core.event_publishers import publish_system_event
        publish_system_event(event_types.SYSTEM_STOPPED, component="api")
    except Exception as e:
        logger.warning(f"Failed to publish system stopped event: {e}")

    # Stop Arrow Flight server
    try:
        from api.services.flight_server import stop_flight_server
        logger.info("Stopping Arrow Flight server...")
        stop_flight_server()
    except Exception as e:
        logger.warning(f"Error stopping Flight server: {e}")

    # Stop health check scheduler
    try:
        from core.catalog_health_scheduler import stop_health_scheduler
        logger.info("Stopping catalog health scheduler...")
        stop_health_scheduler()
    except Exception as e:
        logger.warning(f"Error stopping health scheduler: {e}")

    # Stop health monitor scheduler
    try:
        from core.health_monitor.scheduler import stop_health_monitor_scheduler
        logger.info("Stopping health monitor scheduler...")
        stop_health_monitor_scheduler()
    except Exception as e:
        logger.warning(f"Error stopping health monitor scheduler: {e}")

    # Stop scheduler cron poller
    try:
        from core.scheduler.cron_scheduler import stop_cron_scheduler
        logger.info("Stopping scheduler cron poller...")
        stop_cron_scheduler()
    except Exception as e:
        logger.warning(f"Error stopping scheduler cron poller: {e}")

    # Stop webhook delivery worker
    try:
        from core.webhook_delivery_worker import stop_webhook_delivery_worker
        logger.info("Stopping webhook delivery worker...")
        stop_webhook_delivery_worker()
    except Exception as e:
        logger.warning(f"Error stopping webhook delivery worker: {e}")

    # Stop the MCP session manager
    try:
        from mcp_server.asgi import stop_mcp_session_manager
        logger.info("Stopping MCP session manager...")
        await stop_mcp_session_manager()
    except Exception as e:
        logger.warning(f"Error stopping MCP session manager: {e}")

    # Stop the event-log drain
    try:
        from core.event_log_drain import stop_event_log_drain
        logger.info("Stopping event-log drain...")
        stop_event_log_drain()
    except Exception as e:
        logger.warning(f"Error stopping event-log drain: {e}")

    # Stop Event Hub trimmer and close hub
    try:
        from core.event_hub_trimmer import stop_event_hub_trimmer
        logger.info("Stopping Event Hub trimmer...")
        stop_event_hub_trimmer()
    except Exception as e:
        logger.warning(f"Error stopping Event Hub trimmer: {e}")

    try:
        from core.event_hub import close_event_hub
        logger.info("Closing Event Hub...")
        close_event_hub()
    except Exception as e:
        logger.warning(f"Error closing Event Hub: {e}")

    # Stop Compute reconciler (best effort; if it wasn't started, this no-ops).
    try:
        from core.compute.reconciler import stop_background_reconciler
        await stop_background_reconciler()
    except Exception as e:
        logger.warning(f"Error stopping compute reconciler: {e}")

    # Stop the catalog-metrics background daemon (CAT-109).
    try:
        from core.catalog_metrics import stop_catalog_metrics_daemon
        await stop_catalog_metrics_daemon()
    except Exception as e:
        logger.warning(f"Error stopping catalog metrics daemon: {e}")

    # Stop the storage-breakdown refresh task.
    try:
        from api.routes.health import stop_breakdown_refresh_task
        await stop_breakdown_refresh_task()
    except Exception as e:
        logger.warning(f"Error stopping storage breakdown task: {e}")

    # Stop the catalog-metrics background daemon (CAT-109 / C0-F4).
    try:
        from core.catalog_metrics import stop_catalog_metrics_daemon
        await stop_catalog_metrics_daemon()
    except Exception as e:
        logger.warning(f"Error stopping catalog metrics daemon: {e}")

    # Close query thread pool executor
    logger.info("Closing query thread pool executor...")
    shutdown_executor()

    # Close database connection pools
    logger.info("Closing database connection pools...")
    close_pool_manager()

    # Close Valkey connection
    logger.info("Closing Valkey connection...")
    close_valkey_client()

    logger.info("Shutdown complete")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
