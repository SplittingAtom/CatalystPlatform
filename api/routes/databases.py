"""Database status and health API routes."""

import logging
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException

from api.middleware.auth import get_current_user
from api.middleware.permissions import require_access, require_super_admin_log_first
from core import db_backup_job
from models.auth import AccessLevel, CurrentUser

from config.settings import get_settings
from models.databases import (
    BackupRun,
    BackupStatusResponse,
    DatabaseInfo,
    DatabaseMetrics,
    DatabaseStatus,
    DatabaseStatusResponse,
    OverallStatus,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/databases", tags=["Databases"])

# Backups are for super admins, as for catalog backups (config_backup.py). The status is only health and sizes.
READ = [Depends(require_access("configurations", AccessLevel.READER, log_first=True))]
ADMIN = [Depends(require_super_admin_log_first)]

def _format_bytes(size_bytes: int) -> str:
    """Format bytes to human-readable string."""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.2f} KB"
    elif size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.2f} MB"
    else:
        return f"{size_bytes / (1024 * 1024 * 1024):.2f} GB"


def _get_database_metrics(conn) -> DatabaseMetrics:
    """Collect metrics from a PostgreSQL connection."""
    cursor = conn.cursor()
    metrics = DatabaseMetrics()

    try:
        # Version
        cursor.execute("SELECT version()")
        version_row = cursor.fetchone()
        if version_row:
            metrics.version = version_row[0]

        # Uptime
        cursor.execute(
            "SELECT EXTRACT(EPOCH FROM (now() - pg_postmaster_start_time()))"
        )
        uptime_row = cursor.fetchone()
        if uptime_row and uptime_row[0]:
            metrics.uptime_seconds = float(uptime_row[0])

        # Active connections
        cursor.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE state = 'active'"
        )
        active_row = cursor.fetchone()
        if active_row:
            metrics.active_connections = active_row[0]

        # Max connections
        cursor.execute("SHOW max_connections")
        max_row = cursor.fetchone()
        if max_row:
            metrics.max_connections = int(max_row[0])

        # Database size
        cursor.execute("SELECT pg_database_size(current_database())")
        size_row = cursor.fetchone()
        if size_row and size_row[0]:
            metrics.database_size_bytes = size_row[0]
            metrics.database_size_formatted = _format_bytes(size_row[0])

        # Tables count
        cursor.execute(
            "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'"
        )
        tables_row = cursor.fetchone()
        if tables_row:
            metrics.tables_count = tables_row[0]

    except Exception as e:
        logger.warning(f"Error collecting metrics: {e}")
    finally:
        cursor.close()

    return metrics


def _check_database_health(
    db_id: str,
    name: str,
    role: str,
    host: str,
    port: int,
    database: str,
    user: str,
    password: str,
) -> DatabaseInfo:
    """Check health of a single database."""
    import psycopg2

    info = DatabaseInfo(
        id=db_id,
        name=name,
        role=role,
        host=host,
        port=port,
        database=database,
        status=DatabaseStatus.OFFLINE,
    )

    if not password:
        info.error = "Database password not configured"
        return info

    start_time = time.time()
    conn = None

    try:
        conn = psycopg2.connect(
            host=host,
            port=port,
            database=database,
            user=user,
            password=password,
            connect_timeout=5,
        )

        connection_time = (time.time() - start_time) * 1000
        info.connection_time_ms = round(connection_time, 2)
        info.status = DatabaseStatus.ONLINE
        info.metrics = _get_database_metrics(conn)

    except psycopg2.OperationalError as e:
        info.status = DatabaseStatus.OFFLINE
        info.error = str(e).split("\n")[0]  # First line of error
        logger.warning(f"Database {db_id} connection failed: {e}")

    except Exception as e:
        info.status = DatabaseStatus.OFFLINE
        info.error = str(e)
        logger.error(f"Database {db_id} unexpected error: {e}")

    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass

    return info


@router.get("/status", response_model=DatabaseStatusResponse, dependencies=READ)
def get_database_status():
    """Get status and health metrics for all platform databases.

    Returns status for:
    - Iceberg Catalog DB (port 5432) - Apache Iceberg metadata storage
    - Application DB (port 5433) - Platform/application data (Supabase)
    """
    settings = get_settings()

    databases: list[DatabaseInfo] = []

    # Check Iceberg Catalog Database
    iceberg_info = _check_database_health(
        db_id="iceberg_catalog",
        name="Iceberg Catalog",
        role="Apache Iceberg metadata storage",
        host=settings.catalog.pg_host,
        port=settings.catalog.pg_port,
        database=settings.catalog.pg_database,
        user=settings.catalog.pg_user,
        password=settings.catalog.pg_password,
    )
    databases.append(iceberg_info)

    # Check Application Database (Supabase)
    app_db_info = _check_database_health(
        db_id="app_db",
        name="Application DB",
        role="Platform and application data",
        host=settings.app_db.pg_host,
        port=settings.app_db.pg_port,
        database=settings.app_db.pg_database,
        user=settings.app_db.pg_user,
        password=settings.app_db.pg_password,
    )
    databases.append(app_db_info)

    # Determine overall status
    online_count = sum(1 for db in databases if db.status == DatabaseStatus.ONLINE)
    total_count = len(databases)

    if online_count == total_count:
        overall_status = OverallStatus.HEALTHY
    elif online_count > 0:
        overall_status = OverallStatus.DEGRADED
    else:
        overall_status = OverallStatus.UNHEALTHY

    return DatabaseStatusResponse(
        databases=databases,
        overall_status=overall_status,
        checked_at=datetime.now(timezone.utc),
    )


# ============================================================================
# Backups (CAT-375)
# ============================================================================
# The nightly CronJob db-backup makes and stores the backups (CAT-374). The API
# only starts it and reports its runs: it holds neither the key of the backup
# store nor the passphrase. Restoring is a manual procedure, see
# docs/operations/database-backups.md.


@router.get("/backups", response_model=BackupStatusResponse, dependencies=ADMIN)
async def get_backups():
    """The backup schedule and its recent runs, for all platform databases."""
    try:
        return await db_backup_job.status()
    except db_backup_job.BackupUnavailable as e:
        return BackupStatusResponse(available=False, reason=str(e))


@router.post("/backups", response_model=BackupRun, status_code=202, dependencies=ADMIN)
async def start_backup(user: CurrentUser = Depends(get_current_user)):
    """Start a backup of all platform databases now. It runs on its own: a
    restart of the API does not touch it. 409 while one is running."""
    try:
        run = await db_backup_job.start(str(user.id))
    except db_backup_job.BackupRunning as e:
        raise HTTPException(status_code=409, detail=str(e))
    except db_backup_job.BackupUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    logger.info("database backup %s started by user %s", run.name, user.id)
    return run
