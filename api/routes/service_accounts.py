"""Service account management routes for Catalyst Data Platform."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from api.middleware.permissions import require_user_management
from config.settings import get_settings
from models.auth import (
    CurrentUser,
    ServiceAccount,
    ServiceAccountCreate,
    ServiceAccountListResponse,
    ServiceAccountUpdate,
    ServiceAccountWithKey,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/service-accounts", tags=["Service Account Management"])


def _get_auth_repository():
    """Get the auth repository instance."""
    settings = get_settings()
    if settings.catalog.db_backend != "postgresql":
        raise HTTPException(
            status_code=500,
            detail="Service account management requires PostgreSQL backend",
        )

    from core.auth_repository import AuthRepository

    conn_string = (
        f"postgresql://{settings.catalog.pg_user}:{settings.catalog.pg_password}"
        f"@{settings.catalog.pg_host}:{settings.catalog.pg_port}/{settings.catalog.pg_database}"
    )
    return AuthRepository(conn_string)


@router.get("", response_model=ServiceAccountListResponse)
async def list_service_accounts(
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    List all service accounts.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()
    accounts = auth_repo.get_all_service_accounts()

    return ServiceAccountListResponse(
        accounts=accounts,
        total=len(accounts),
    )


@router.get("/{account_id}", response_model=ServiceAccount)
async def get_service_account(
    account_id: UUID,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Get a service account by ID.

    Requires user_management:contributor access.

    Note: The API key is never returned after creation.
    """
    auth_repo = _get_auth_repository()
    account = auth_repo.get_service_account(account_id)

    if not account:
        raise HTTPException(status_code=404, detail="Service account not found")

    return account


@router.post("", response_model=ServiceAccountWithKey)
async def create_service_account(
    account_data: ServiceAccountCreate,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Create a new service account.

    Requires user_management:contributor access.

    IMPORTANT: The API key is only returned ONCE in this response.
    Store it securely - it cannot be retrieved again.
    """
    auth_repo = _get_auth_repository()

    # Check if name already exists
    existing = auth_repo.get_all_service_accounts()
    for account in existing:
        if account.name.lower() == account_data.name.lower():
            raise HTTPException(
                status_code=400,
                detail="Service account with this name already exists",
            )

    # Validate role ID
    if account_data.role_id:
        role = auth_repo.get_role(account_data.role_id)
        if not role:
            raise HTTPException(
                status_code=400,
                detail=f"Role not found: {account_data.role_id}",
            )

    account = auth_repo.create_service_account(
        account_data,
        created_by=current_user.id,
    )

    return account


@router.put("/{account_id}", response_model=ServiceAccount)
async def update_service_account(
    account_id: UUID,
    update: ServiceAccountUpdate,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Update a service account.

    Requires user_management:contributor access.

    Note: To change the API key, use the rotate endpoint.
    """
    auth_repo = _get_auth_repository()

    # Check account exists
    existing = auth_repo.get_service_account(account_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Service account not found")

    # Check name uniqueness if changing
    if update.name and update.name.lower() != existing.name.lower():
        all_accounts = auth_repo.get_all_service_accounts()
        for account in all_accounts:
            if account.id != account_id and account.name.lower() == update.name.lower():
                raise HTTPException(
                    status_code=400,
                    detail="Service account with this name already exists",
                )

    # Validate role ID
    if update.role_id:
        role = auth_repo.get_role(update.role_id)
        if not role:
            raise HTTPException(
                status_code=400,
                detail=f"Role not found: {update.role_id}",
            )

    # Update in database (we need to add this method)
    # For now, we'll use a workaround with direct update
    with auth_repo._get_cursor() as cursor:
        updates = []
        params = []

        if update.name is not None:
            updates.append("name = %s")
            params.append(update.name)
        if update.description is not None:
            updates.append("description = %s")
            params.append(update.description)
        if update.role_id is not None:
            updates.append("role_id = %s")
            params.append(str(update.role_id))
        if update.is_active is not None:
            updates.append("is_active = %s")
            params.append(update.is_active)
        if update.expires_at is not None:
            updates.append("expires_at = %s")
            params.append(update.expires_at)

        if updates:
            params.append(str(account_id))
            cursor.execute(
                f"UPDATE service_accounts SET {', '.join(updates)} WHERE id = %s",
                params,
            )

        # Update permissions
        if update.permissions is not None:
            cursor.execute(
                "DELETE FROM service_account_permissions WHERE service_account_id = %s",
                (str(account_id),),
            )
            for perm in update.permissions:
                cursor.execute(
                    """
                    INSERT INTO service_account_permissions (service_account_id, module, access)
                    VALUES (%s, %s, %s)
                    """,
                    (str(account_id), perm.module.value, perm.access.value),
                )

    return auth_repo.get_service_account(account_id)


@router.post("/{account_id}/rotate", response_model=ServiceAccountWithKey)
async def rotate_api_key(
    account_id: UUID,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Rotate a service account's API key.

    Requires user_management:contributor access.

    IMPORTANT: The new API key is only returned ONCE in this response.
    The old key is immediately invalidated.
    """
    auth_repo = _get_auth_repository()

    result = auth_repo.rotate_service_account_key(
        account_id,
        actor_id=current_user.id,
    )

    if not result:
        raise HTTPException(status_code=404, detail="Service account not found")

    return result


@router.delete("/{account_id}")
async def delete_service_account(
    account_id: UUID,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Delete (revoke) a service account.

    Requires user_management:contributor access.

    The API key will immediately stop working.
    """
    auth_repo = _get_auth_repository()

    success = auth_repo.delete_service_account(
        account_id,
        actor_id=current_user.id,
    )

    if not success:
        raise HTTPException(status_code=404, detail="Service account not found")

    return {"success": True, "message": "Service account revoked"}


@router.post("/{account_id}/deactivate")
async def deactivate_service_account(
    account_id: UUID,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Deactivate a service account without deleting it.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()

    account = auth_repo.get_service_account(account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Service account not found")

    if not account.is_active:
        raise HTTPException(status_code=400, detail="Service account is already inactive")

    with auth_repo._get_cursor() as cursor:
        cursor.execute(
            "UPDATE service_accounts SET is_active = FALSE WHERE id = %s",
            (str(account_id),),
        )

    return {"success": True, "message": "Service account deactivated"}


@router.post("/{account_id}/activate")
async def activate_service_account(
    account_id: UUID,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Reactivate a deactivated service account.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()

    account = auth_repo.get_service_account(account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Service account not found")

    if account.is_active:
        raise HTTPException(status_code=400, detail="Service account is already active")

    with auth_repo._get_cursor() as cursor:
        cursor.execute(
            "UPDATE service_accounts SET is_active = TRUE WHERE id = %s",
            (str(account_id),),
        )

    return {"success": True, "message": "Service account activated"}
