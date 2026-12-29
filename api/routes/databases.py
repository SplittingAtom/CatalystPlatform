"""Database status and health API routes."""

import logging
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from api.middleware.permissions import require_access, require_super_admin_log_first
from models.auth import AccessLevel

from config.settings import get_settings
from models.databases import (
    BackupCreateResponse,
    BackupInfo,
    BackupListResponse,
    DatabaseInfo,
    DatabaseMetrics,
    DatabaseStatus,
    DatabaseStatusResponse,
    OverallStatus,
    RestoreRequest,
    RestoreResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/databases", tags=["Databases"])

# A backup holds every credential and a restore replaces the platform: super admin,
# as for catalog backups (config_backup.py). The status is only health and sizes.
READ = [Depends(require_access("configurations", AccessLevel.READER, log_first=True))]
ADMIN = [Depends(require_super_admin_log_first)]

# Backup directory - relative to project root
BACKUP_DIR = Path(__file__).parent.parent.parent / "backups"

# Database configurations for backup/restore
DATABASE_CONFIGS = {
    "iceberg_catalog": {
        "name": "Iceberg Catalog",
        "get_config": lambda s: {
            "host": s.catalog.pg_host,
            "port": s.catalog.pg_port,
            "database": s.catalog.pg_database,
            "user": s.catalog.pg_user,
            "password": s.catalog.pg_password,
        },
    },
    "app_db": {
        "name": "Application DB",
        "get_config": lambda s: {
            "host": s.app_db.pg_host,
            "port": s.app_db.pg_port,
            "database": s.app_db.pg_database,
            "user": s.app_db.pg_user,
            "password": s.app_db.pg_password,
        },
    },
}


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
# Backup/Restore Endpoints
# ============================================================================


def _ensure_backup_dir() -> Path:
    """Ensure backup directory exists and return path."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    return BACKUP_DIR


def _parse_backup_filename(filename: str) -> tuple[str, datetime] | None:
    """Parse backup filename to extract database ID and timestamp.

    Expected format: {db_id}_{timestamp}.sql
    Example: iceberg_catalog_20260125_201500.sql
    """
    if not filename.endswith(".sql"):
        return None

    name = filename[:-4]  # Remove .sql

    # Try to find known database IDs
    for db_id in DATABASE_CONFIGS.keys():
        if name.startswith(f"{db_id}_"):
            timestamp_str = name[len(db_id) + 1:]
            try:
                timestamp = datetime.strptime(timestamp_str, "%Y%m%d_%H%M%S")
                return db_id, timestamp.replace(tzinfo=timezone.utc)
            except ValueError:
                continue

    return None


def _get_backup_info(backup_path: Path) -> BackupInfo | None:
    """Get backup info from a backup file."""
    parsed = _parse_backup_filename(backup_path.name)
    if not parsed:
        return None

    db_id, created_at = parsed
    db_config = DATABASE_CONFIGS.get(db_id)
    if not db_config:
        return None

    size_bytes = backup_path.stat().st_size

    return BackupInfo(
        filename=backup_path.name,
        database_id=db_id,
        database_name=db_config["name"],
        created_at=created_at,
        size_bytes=size_bytes,
        size_formatted=_format_bytes(size_bytes),
    )


@router.get("/{db_id}/backups", response_model=BackupListResponse, dependencies=ADMIN)
def list_backups(db_id: str):
    """List available backups for a database.

    Args:
        db_id: Database identifier (iceberg_catalog, app_db)
    """
    if db_id not in DATABASE_CONFIGS:
        raise HTTPException(status_code=404, detail=f"Unknown database: {db_id}")

    backup_dir = _ensure_backup_dir()
    backups: list[BackupInfo] = []

    # Find all backup files for this database
    for backup_file in backup_dir.glob(f"{db_id}_*.sql"):
        info = _get_backup_info(backup_file)
        if info:
            backups.append(info)

    # Sort by creation date, newest first
    backups.sort(key=lambda b: b.created_at, reverse=True)

    return BackupListResponse(
        backups=backups,
        total=len(backups),
        backup_dir=str(backup_dir),
    )


@router.post("/{db_id}/backup", response_model=BackupCreateResponse, dependencies=ADMIN)
def create_backup(db_id: str):
    """Create a backup of a database using pg_dump.

    Args:
        db_id: Database identifier (iceberg_catalog, app_db)
    """
    if db_id not in DATABASE_CONFIGS:
        raise HTTPException(status_code=404, detail=f"Unknown database: {db_id}")

    settings = get_settings()
    db_config = DATABASE_CONFIGS[db_id]
    config = db_config["get_config"](settings)

    if not config["password"]:
        return BackupCreateResponse(
            success=False,
            backup=None,
            error="Database password not configured",
            duration_seconds=0,
        )

    backup_dir = _ensure_backup_dir()
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_filename = f"{db_id}_{timestamp}.sql"
    backup_path = backup_dir / backup_filename

    start_time = time.time()

    try:
        # Build pg_dump command
        env = os.environ.copy()
        env["PGPASSWORD"] = config["password"]

        cmd = [
            "pg_dump",
            "-h", config["host"],
            "-p", str(config["port"]),
            "-U", config["user"],
            "-d", config["database"],
            "-f", str(backup_path),
            "--no-owner",
            "--no-acl",
        ]

        logger.info(f"Creating backup for {db_id}: {backup_filename}")

        result = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=300,  # 5 minute timeout
        )

        duration = time.time() - start_time

        if result.returncode != 0:
            # Clean up failed backup file
            if backup_path.exists():
                backup_path.unlink()

            error_msg = result.stderr.strip() or "pg_dump failed"
            logger.error(f"Backup failed for {db_id}: {error_msg}")

            return BackupCreateResponse(
                success=False,
                backup=None,
                error=error_msg,
                duration_seconds=round(duration, 2),
            )

        # Get backup info
        backup_info = _get_backup_info(backup_path)

        logger.info(f"Backup created successfully: {backup_filename} ({backup_info.size_formatted})")

        return BackupCreateResponse(
            success=True,
            backup=backup_info,
            error=None,
            duration_seconds=round(duration, 2),
        )

    except subprocess.TimeoutExpired:
        duration = time.time() - start_time
        if backup_path.exists():
            backup_path.unlink()

        logger.error(f"Backup timed out for {db_id}")

        return BackupCreateResponse(
            success=False,
            backup=None,
            error="Backup timed out after 5 minutes",
            duration_seconds=round(duration, 2),
        )

    except FileNotFoundError:
        duration = time.time() - start_time
        logger.error("pg_dump not found - ensure PostgreSQL client tools are installed")

        return BackupCreateResponse(
            success=False,
            backup=None,
            error="pg_dump not found - PostgreSQL client tools not installed",
            duration_seconds=round(duration, 2),
        )

    except Exception as e:
        duration = time.time() - start_time
        if backup_path.exists():
            backup_path.unlink()

        logger.error(f"Backup failed for {db_id}: {e}")

        return BackupCreateResponse(
            success=False,
            backup=None,
            error=str(e),
            duration_seconds=round(duration, 2),
        )


@router.post("/{db_id}/restore", response_model=RestoreResponse, dependencies=ADMIN)
def restore_backup(db_id: str, request: RestoreRequest):
    """Restore a database from a backup file using psql.

    WARNING: This will drop and recreate all objects in the database.

    Args:
        db_id: Database identifier (iceberg_catalog, app_db)
        request: Restore request with backup filename
    """
    if db_id not in DATABASE_CONFIGS:
        raise HTTPException(status_code=404, detail=f"Unknown database: {db_id}")

    settings = get_settings()
    db_config = DATABASE_CONFIGS[db_id]
    config = db_config["get_config"](settings)

    if not config["password"]:
        return RestoreResponse(
            success=False,
            message="Restore failed",
            error="Database password not configured",
            duration_seconds=0,
        )

    backup_dir = _ensure_backup_dir()
    backup_path = backup_dir / request.filename

    # Validate backup file exists
    if not backup_path.exists():
        raise HTTPException(status_code=404, detail=f"Backup file not found: {request.filename}")

    # Validate backup belongs to this database
    parsed = _parse_backup_filename(request.filename)
    if not parsed or parsed[0] != db_id:
        raise HTTPException(
            status_code=400,
            detail=f"Backup file {request.filename} does not belong to database {db_id}"
        )

    start_time = time.time()

    try:
        env = os.environ.copy()
        env["PGPASSWORD"] = config["password"]

        # First, drop and recreate public schema to clean slate
        drop_cmd = [
            "psql",
            "-h", config["host"],
            "-p", str(config["port"]),
            "-U", config["user"],
            "-d", config["database"],
            "-c", "DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;",
        ]

        logger.info(f"Cleaning database {db_id} before restore")

        drop_result = subprocess.run(
            drop_cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

        if drop_result.returncode != 0:
            error_msg = drop_result.stderr.strip() or "Failed to clean database"
            logger.error(f"Failed to clean database {db_id}: {error_msg}")

            return RestoreResponse(
                success=False,
                message="Restore failed during cleanup",
                error=error_msg,
                duration_seconds=round(time.time() - start_time, 2),
            )

        # Restore from backup
        restore_cmd = [
            "psql",
            "-h", config["host"],
            "-p", str(config["port"]),
            "-U", config["user"],
            "-d", config["database"],
            "-f", str(backup_path),
        ]

        logger.info(f"Restoring {db_id} from {request.filename}")

        restore_result = subprocess.run(
            restore_cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=600,  # 10 minute timeout for restore
        )

        duration = time.time() - start_time

        if restore_result.returncode != 0:
            error_msg = restore_result.stderr.strip() or "psql restore failed"
            # psql may return non-zero even on partial success, check for fatal errors
            if "FATAL" in error_msg or "could not connect" in error_msg.lower():
                logger.error(f"Restore failed for {db_id}: {error_msg}")
                return RestoreResponse(
                    success=False,
                    message="Restore failed",
                    error=error_msg,
                    duration_seconds=round(duration, 2),
                )

        logger.info(f"Restore completed for {db_id} from {request.filename}")

        return RestoreResponse(
            success=True,
            message=f"Database restored successfully from {request.filename}",
            error=None,
            duration_seconds=round(duration, 2),
        )

    except subprocess.TimeoutExpired:
        duration = time.time() - start_time
        logger.error(f"Restore timed out for {db_id}")

        return RestoreResponse(
            success=False,
            message="Restore timed out",
            error="Restore timed out after 10 minutes",
            duration_seconds=round(duration, 2),
        )

    except FileNotFoundError:
        duration = time.time() - start_time
        logger.error("psql not found - ensure PostgreSQL client tools are installed")

        return RestoreResponse(
            success=False,
            message="Restore failed",
            error="psql not found - PostgreSQL client tools not installed",
            duration_seconds=round(duration, 2),
        )

    except Exception as e:
        duration = time.time() - start_time
        logger.error(f"Restore failed for {db_id}: {e}")

        return RestoreResponse(
            success=False,
            message="Restore failed",
            error=str(e),
            duration_seconds=round(duration, 2),
        )


@router.delete("/{db_id}/backups/{filename}", dependencies=ADMIN)
def delete_backup(db_id: str, filename: str):
    """Delete a backup file.

    Args:
        db_id: Database identifier (iceberg_catalog, app_db)
        filename: Backup filename to delete
    """
    if db_id not in DATABASE_CONFIGS:
        raise HTTPException(status_code=404, detail=f"Unknown database: {db_id}")

    backup_dir = _ensure_backup_dir()
    backup_path = backup_dir / filename

    # Validate backup file exists
    if not backup_path.exists():
        raise HTTPException(status_code=404, detail=f"Backup file not found: {filename}")

    # Validate backup belongs to this database
    parsed = _parse_backup_filename(filename)
    if not parsed or parsed[0] != db_id:
        raise HTTPException(
            status_code=400,
            detail=f"Backup file {filename} does not belong to database {db_id}"
        )

    try:
        backup_path.unlink()
        logger.info(f"Deleted backup: {filename}")
        return {"success": True, "message": f"Backup {filename} deleted"}
    except Exception as e:
        logger.error(f"Failed to delete backup {filename}: {e}")
        raise HTTPException(status_code=500, detail=str(e))
