"""API routes for catalog backup and restore operations.

Provides endpoints for:
- Creating password-protected backups of catalog and storage configuration
- Listing available backups
- Downloading backup files
- Restoring from backup
- Deleting backup files
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from api.middleware import require_super_admin
from config.settings import get_app_db_uri
from core.catalog_backup import CatalogBackupService
from core.storage_repository import StorageRepository
from models.catalog_backup import (
    BackupCreateResponse,
    BackupDeleteResponse,
    BackupListResponse,
    CatalogBackupCreate,
    CatalogBackupInfo,
    RestoreRequest,
    RestoreResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/config/catalog-backup", tags=["Configuration"])


class BackupInfoRequest(BaseModel):
    """Request for backup info with password."""

    password: str


def _get_backup_service() -> CatalogBackupService:
    """Get configured backup service instance."""
    db_uri = get_app_db_uri()
    if not db_uri:
        raise HTTPException(
            status_code=503,
            detail="Database not configured. Cannot access storage configuration.",
        )
    storage_repo = StorageRepository(db_uri)
    return CatalogBackupService(storage_repo, db_uri)


@router.post("/", response_model=BackupCreateResponse)
def create_catalog_backup(
    request: CatalogBackupCreate,
    _admin=Depends(require_super_admin),
) -> BackupCreateResponse:
    """Create a password-protected backup of catalog and storage configuration.

    The backup includes:
    - Catalog configuration snapshot (read-only reference)
    - Storage bucket configurations with encrypted credentials
    - Namespace bucket overrides

    The backup file is encrypted using the provided password with PBKDF2 key derivation.
    """
    try:
        service = _get_backup_service()
        return service.create_backup(request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Backup creation failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Backup creation failed. Check server logs.")


@router.get("/", response_model=BackupListResponse)
def list_catalog_backups(_admin=Depends(require_super_admin)) -> BackupListResponse:
    """List all available catalog backups.

    Returns metadata about each backup file without decrypting.
    To get full details (bucket/override counts), use the info endpoint with password.
    """
    try:
        service = _get_backup_service()
        return service.list_backups()
    except Exception as e:
        logger.error(f"Failed to list backups: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to list backups. Check server logs.")


@router.post("/{filename}/info", response_model=CatalogBackupInfo)
def get_catalog_backup_info(
    filename: str,
    request: BackupInfoRequest,
    _admin=Depends(require_super_admin),
) -> CatalogBackupInfo:
    """Get detailed information about a backup by decrypting it.

    This endpoint decrypts the backup to provide accurate bucket and override counts.
    Requires the password used when creating the backup.
    """
    try:
        service = _get_backup_service()
        return service.get_backup_info(filename, request.password)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Backup not found: {filename}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to get backup info: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to get backup info. Check server logs.")


@router.get("/{filename}")
def download_catalog_backup(
    filename: str,
    _admin=Depends(require_super_admin),
) -> Response:
    """Download a backup file.

    Returns the encrypted backup file for external storage or transfer.
    The file remains encrypted; use restore endpoint to decrypt and apply.
    """
    try:
        service = _get_backup_service()
        content, content_type = service.download_backup(filename)

        return Response(
            content=content,
            media_type=content_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Length": str(len(content)),
            },
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Backup not found: {filename}")
    except Exception as e:
        logger.error(f"Failed to download backup: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to download backup. Check server logs.")


@router.post("/restore", response_model=RestoreResponse)
def restore_catalog_backup(
    request: RestoreRequest,
    _admin=Depends(require_super_admin),
) -> RestoreResponse:
    """Restore catalog configuration from a backup.

    This endpoint:
    1. Decrypts the backup using the provided password
    2. Restores storage buckets (creates new, skips existing with different S3 buckets)
    3. Restores namespace overrides (deletes existing, recreates from backup)

    Note: Catalog configuration (PostgreSQL settings) is environment-based
    and cannot be auto-restored. Update .env file manually if needed.
    """
    try:
        service = _get_backup_service()
        return service.restore_backup(request)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Backup not found: {request.filename}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Restore failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Restore failed. Check server logs.")


@router.delete("/{filename}", response_model=BackupDeleteResponse)
def delete_catalog_backup(
    filename: str,
    _admin=Depends(require_super_admin),
) -> BackupDeleteResponse:
    """Delete a backup file.

    Permanently removes the backup file from the server.
    This action cannot be undone.
    """
    try:
        service = _get_backup_service()
        service.delete_backup(filename)
        return BackupDeleteResponse(
            success=True,
            message=f"Backup deleted: {filename}",
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Backup not found: {filename}")
    except Exception as e:
        logger.error(f"Failed to delete backup: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to delete backup. Check server logs.")
