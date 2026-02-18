"""User management routes for Catalyst Data Platform."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from api.middleware.permissions import require_auth, require_user_management
from config.settings import get_app_db_uri
from models.auth import (
    CurrentUser,
    User,
    UserCreate,
    UserListResponse,
    UserUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/users", tags=["User Management"])


def _get_auth_repository():
    """Get the auth repository instance."""
    from core.auth_repository import AuthRepository

    conn_string = get_app_db_uri()
    if not conn_string:
        raise HTTPException(
            status_code=500,
            detail="Application database not configured",
        )
    return AuthRepository(conn_string)


@router.get("", response_model=UserListResponse)
def list_users(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    include_inactive: bool = Query(False),
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    List all users with pagination.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()
    users, total = auth_repo.get_all_users(
        limit=limit,
        offset=offset,
        include_inactive=include_inactive,
    )

    return UserListResponse(
        users=users,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{user_id}", response_model=User)
def get_user(
    user_id: UUID,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Get a user by ID with full details.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()
    user = auth_repo.get_user(user_id)

    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    return user


@router.post("", response_model=User)
def create_user(
    user_data: UserCreate,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Create a new user.

    Requires user_management:contributor access.

    Note: This creates a user in the application database only.
    For full authentication, the user also needs to be created
    in Supabase (or they can self-register if allowed).
    """
    auth_repo = _get_auth_repository()

    # Check if email already exists
    existing = auth_repo.get_user_by_email(user_data.email)
    if existing:
        raise HTTPException(
            status_code=400,
            detail="User with this email already exists",
        )

    # Validate group IDs
    for group_id in user_data.group_ids:
        group = auth_repo.get_group(group_id)
        if not group:
            raise HTTPException(
                status_code=400,
                detail=f"Group not found: {group_id}",
            )

    # Validate role ID
    if user_data.role_id:
        role = auth_repo.get_role(user_data.role_id)
        if not role:
            raise HTTPException(
                status_code=400,
                detail=f"Role not found: {user_data.role_id}",
            )

    user = auth_repo.create_user(user_data, actor_id=current_user.id)

    try:
        from core.event_publishers import publish_auth_event
        publish_auth_event(
            "user.created",
            user_id=str(current_user.id),
            user_email=current_user.email,
            target_user_id=str(user.id),
            target_email=user.email,
        )
    except Exception as e:
        logger.warning("Failed to publish user.created event: %s", e)

    return user


@router.put("/{user_id}", response_model=User)
def update_user(
    user_id: UUID,
    update: UserUpdate,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Update a user.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()

    # Check user exists
    existing = auth_repo.get_user(user_id)
    if not existing:
        raise HTTPException(status_code=404, detail="User not found")

    # Check email uniqueness if changing
    if update.email and update.email != existing.email:
        email_user = auth_repo.get_user_by_email(update.email)
        if email_user:
            raise HTTPException(
                status_code=400,
                detail="User with this email already exists",
            )

    # Validate group IDs
    if update.group_ids:
        for group_id in update.group_ids:
            group = auth_repo.get_group(group_id)
            if not group:
                raise HTTPException(
                    status_code=400,
                    detail=f"Group not found: {group_id}",
                )

    # Validate role ID
    if update.role_id:
        role = auth_repo.get_role(update.role_id)
        if not role:
            raise HTTPException(
                status_code=400,
                detail=f"Role not found: {update.role_id}",
            )

    # Prevent removing own super admin status
    if (
        user_id == current_user.id
        and update.is_super_admin is False
        and current_user.is_super_admin
    ):
        raise HTTPException(
            status_code=400,
            detail="Cannot remove your own super admin status",
        )

    user = auth_repo.update_user(user_id, update, actor_id=current_user.id)
    return user


@router.delete("/{user_id}")
def delete_user(
    user_id: UUID,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Deactivate a user (soft delete).

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()

    # Prevent self-deletion
    if user_id == current_user.id:
        raise HTTPException(
            status_code=400,
            detail="Cannot deactivate your own account",
        )

    success = auth_repo.delete_user(user_id, actor_id=current_user.id)

    if not success:
        raise HTTPException(status_code=404, detail="User not found")

    try:
        from core.event_publishers import publish_auth_event
        publish_auth_event(
            "user.deleted",
            user_id=str(current_user.id),
            user_email=current_user.email,
            target_user_id=str(user_id),
        )
    except Exception as e:
        logger.warning("Failed to publish user.deleted event: %s", e)

    return {"success": True, "message": "User deactivated"}


@router.get("/{user_id}/permissions")
def get_user_permissions(
    user_id: UUID,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Get detailed permission breakdown for a user.

    Shows role permissions, group permissions, and effective permissions.
    """
    auth_repo = _get_auth_repository()
    user = auth_repo.get_user(user_id)

    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Build permission breakdown
    role_permissions = user.role.permissions if user.role else []
    group_permissions = {}
    for group in user.groups:
        full_group = auth_repo.get_group(group.id)
        if full_group:
            group_permissions[group.name] = full_group.permissions

    return {
        "user_id": user.id,
        "email": user.email,
        "is_super_admin": user.is_super_admin,
        "role": {
            "name": user.role.name if user.role else None,
            "permissions": [p.model_dump() for p in role_permissions],
        },
        "groups": {
            name: [p.model_dump() for p in perms]
            for name, perms in group_permissions.items()
        },
        "effective_permissions": user.effective_permissions.model_dump(),
    }


@router.post("/{user_id}/activate")
def activate_user(
    user_id: UUID,
    current_user: CurrentUser = Depends(require_user_management),
):
    """
    Reactivate a deactivated user.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()

    user = auth_repo.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if user.is_active:
        raise HTTPException(status_code=400, detail="User is already active")

    update = UserUpdate(is_active=True)
    auth_repo.update_user(user_id, update, actor_id=current_user.id)

    return {"success": True, "message": "User activated"}


@router.get("/by-supabase-id/{supabase_id}/groups")
def get_user_groups_by_supabase_id(
    supabase_id: UUID,
    current_user: CurrentUser = Depends(require_auth),
):
    """
    Get a user's groups by their Supabase ID.

    Used internally by the Rust Flight server to resolve group memberships
    for Shield policy evaluation. Users can only look up their own groups
    (the Rust server forwards the user's JWT). Super admins can look up
    any user's groups.
    """
    if (
        str(current_user.supabase_id) != str(supabase_id)
        and not current_user.is_super_admin
    ):
        raise HTTPException(
            status_code=403,
            detail="You can only look up your own groups",
        )

    auth_repo = _get_auth_repository()
    user = auth_repo.get_user_by_supabase_id(supabase_id)

    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    groups = [
        {"id": str(g.id), "name": g.name}
        for g in (user.groups or [])
    ]

    return {
        "user_id": str(user.id),
        "groups": groups,
        "email": user.email,
        "is_super_admin": user.is_super_admin,
    }
