"""Role management routes for Catalyst Data Platform."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from api.middleware.permissions import require_user_management
from config.settings import get_settings
from models.auth import (
    CurrentUser,
    Role,
    RoleCreate,
    RoleListResponse,
    RoleUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/roles", tags=["Role Management"])


def _get_auth_repository():
    """Get the auth repository instance."""
    settings = get_settings()
    if settings.catalog.db_backend != "postgresql":
        raise HTTPException(
            status_code=500,
            detail="Role management requires PostgreSQL backend",
        )

    from core.auth_repository import AuthRepository

    conn_string = (
        f"postgresql://{settings.catalog.pg_user}:{settings.catalog.pg_password}"
        f"@{settings.catalog.pg_host}:{settings.catalog.pg_port}/{settings.catalog.pg_database}"
    )
    return AuthRepository(conn_string)


@router.get("", response_model=RoleListResponse)
async def list_roles(
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    List all roles.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()
    roles = auth_repo.get_all_roles()

    return RoleListResponse(
        roles=roles,
        total=len(roles),
    )


@router.get("/{role_id}", response_model=Role)
async def get_role(
    role_id: UUID,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Get a role by ID with permissions.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()
    role = auth_repo.get_role(role_id)

    if not role:
        raise HTTPException(status_code=404, detail="Role not found")

    return role


@router.post("", response_model=Role)
async def create_role(
    role_data: RoleCreate,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Create a new role.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()

    # Check if name already exists
    existing_roles = auth_repo.get_all_roles()
    for existing in existing_roles:
        if existing.name.lower() == role_data.name.lower():
            raise HTTPException(
                status_code=400,
                detail="Role with this name already exists",
            )

    role = auth_repo.create_role(role_data, actor_id=current_user.id)
    return role


@router.put("/{role_id}", response_model=Role)
async def update_role(
    role_id: UUID,
    update: RoleUpdate,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Update a role.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()

    # Check role exists
    existing = auth_repo.get_role(role_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Role not found")

    # Check name uniqueness if changing
    if update.name and update.name.lower() != existing.name.lower():
        all_roles = auth_repo.get_all_roles()
        for role in all_roles:
            if role.id != role_id and role.name.lower() == update.name.lower():
                raise HTTPException(
                    status_code=400,
                    detail="Role with this name already exists",
                )

    role = auth_repo.update_role(role_id, update, actor_id=current_user.id)
    return role


@router.delete("/{role_id}")
async def delete_role(
    role_id: UUID,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Delete a role.

    Requires user_management:contributor access.

    Note: Users with this role will have their role_id set to NULL.
    """
    auth_repo = _get_auth_repository()

    success = auth_repo.delete_role(role_id, actor_id=current_user.id)

    if not success:
        raise HTTPException(status_code=404, detail="Role not found")

    return {"success": True, "message": "Role deleted"}


@router.post("/{role_id}/set-default")
async def set_default_role(
    role_id: UUID,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Set a role as the default for new users.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()

    role = auth_repo.get_role(role_id)
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")

    update = RoleUpdate(is_default=True)
    auth_repo.update_role(role_id, update, actor_id=current_user.id)

    return {"success": True, "message": f"Role '{role.name}' set as default"}
