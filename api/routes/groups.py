"""Group management routes for Catalyst AI Datalake."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from api.middleware.permissions import require_contributor, require_registered_modules
from config.settings import get_app_db_uri
from models.auth import (
    CurrentUser,
    Group,
    GroupCreate,
    GroupListResponse,
    GroupUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/groups", tags=["Group Management"])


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


def _refuse_managed_removal(group: Group, keep: set[UUID]) -> None:
    """409 managed_membership when a change would drop an IdP-managed row (C7)."""
    managed = [m for m in group.members if m.id not in keep and m.added_via]
    if managed:
        raise HTTPException(status_code=409, detail={
            "code": "managed_membership",
            "message": "This membership is managed by single sign-on; take it over first.",
            "user_ids": [str(m.id) for m in managed]})


@router.get("", response_model=GroupListResponse)
def list_groups(
    current_user: CurrentUser = Depends(require_contributor("user_management")),
):
    """
    List all groups.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()
    groups = auth_repo.get_all_groups()

    return GroupListResponse(
        groups=groups,
        total=len(groups),
    )


@router.get("/{group_id}", response_model=Group)
def get_group(
    group_id: UUID,
    current_user: CurrentUser = Depends(require_contributor("user_management")),
):
    """
    Get a group by ID with members and permissions.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()
    group = auth_repo.get_group(group_id)

    if not group:
        raise HTTPException(status_code=404, detail="Group not found")

    return group


@router.post("", response_model=Group)
def create_group(
    group_data: GroupCreate,
    current_user: CurrentUser = Depends(require_contributor("user_management")),
):
    """
    Create a new group.

    Requires user_management:contributor access.

    Groups can have an optional role assigned via `role_id`. Members of the
    group will inherit permissions from this role in addition to any
    permission overrides specified in the `permissions` field.
    """
    require_registered_modules(group_data.permissions)
    auth_repo = _get_auth_repository()

    # Check if name already exists
    existing_groups = auth_repo.get_all_groups()
    for existing in existing_groups:
        if existing.name.lower() == group_data.name.lower():
            raise HTTPException(
                status_code=400,
                detail="Group with this name already exists",
            )

    # Validate role_id if provided
    if group_data.role_id:
        role = auth_repo.get_role(group_data.role_id)
        if not role:
            raise HTTPException(
                status_code=400,
                detail=f"Role not found: {group_data.role_id}",
            )

    # Validate user IDs
    for user_id in group_data.user_ids:
        user = auth_repo.get_user(user_id)
        if not user:
            raise HTTPException(
                status_code=400,
                detail=f"User not found: {user_id}",
            )

    group = auth_repo.create_group(group_data, actor_id=current_user.id)
    return group


@router.put("/{group_id}", response_model=Group)
def update_group(
    group_id: UUID,
    update: GroupUpdate,
    current_user: CurrentUser = Depends(require_contributor("user_management")),
):
    """
    Update a group.

    Requires user_management:contributor access.

    To assign or change a role, set `role_id` to the desired role's UUID.
    To remove an assigned role, explicitly set `role_id` to `null`.
    """
    require_registered_modules(update.permissions)
    auth_repo = _get_auth_repository()

    # Check group exists
    existing = auth_repo.get_group(group_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Group not found")

    # Check if group is IdP-managed and warn about membership changes
    if existing.is_idp_managed and update.user_ids is not None:
        logger.warning(
            f"Modifying membership of IdP-managed group {group_id}. "
            "Changes may be overwritten on next IdP sync."
        )

    # Check name uniqueness if changing
    if update.name and update.name.lower() != existing.name.lower():
        all_groups = auth_repo.get_all_groups()
        for group in all_groups:
            if group.id != group_id and group.name.lower() == update.name.lower():
                raise HTTPException(
                    status_code=400,
                    detail="Group with this name already exists",
                )

    # Validate role_id if explicitly provided and not None
    # (allow None to remove role assignment)
    if "role_id" in update.model_fields_set and update.role_id is not None:
        role = auth_repo.get_role(update.role_id)
        if not role:
            raise HTTPException(
                status_code=400,
                detail=f"Role not found: {update.role_id}",
            )

    # IdP-managed memberships can't be removed by hand (C7: take over first)
    if update.user_ids is not None:
        _refuse_managed_removal(existing, set(update.user_ids))

    # Validate user IDs
    if update.user_ids:
        for user_id in update.user_ids:
            user = auth_repo.get_user(user_id)
            if not user:
                raise HTTPException(
                    status_code=400,
                    detail=f"User not found: {user_id}",
                )

    group = auth_repo.update_group(group_id, update, actor_id=current_user.id)
    return group


@router.delete("/{group_id}")
def delete_group(
    group_id: UUID,
    current_user: CurrentUser = Depends(require_contributor("user_management")),
):
    """
    Delete a group.

    Requires user_management:contributor access.

    Note: Users in this group will be removed from it.
    """
    auth_repo = _get_auth_repository()

    success = auth_repo.delete_group(group_id, actor_id=current_user.id)

    if not success:
        raise HTTPException(status_code=404, detail="Group not found")

    return {"success": True, "message": "Group deleted"}


@router.post("/{group_id}/members/{user_id}")
def add_member(
    group_id: UUID,
    user_id: UUID,
    current_user: CurrentUser = Depends(require_contributor("user_management")),
):
    """
    Add a user to a group.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()

    # Check group exists
    group = auth_repo.get_group(group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")

    # Check user exists
    user = auth_repo.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Check if already a member
    member_ids = [m.id for m in group.members]
    if user_id in member_ids:
        raise HTTPException(status_code=400, detail="User is already a member")

    # Add to group
    member_ids.append(user_id)
    update = GroupUpdate(user_ids=member_ids)
    auth_repo.update_group(group_id, update, actor_id=current_user.id)

    return {"success": True, "message": f"User added to group '{group.name}'"}


@router.delete("/{group_id}/members/{user_id}")
def remove_member(
    group_id: UUID,
    user_id: UUID,
    current_user: CurrentUser = Depends(require_contributor("user_management")),
):
    """
    Remove a user from a group.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()

    # Check group exists
    group = auth_repo.get_group(group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")

    # Check if member
    member_ids = [m.id for m in group.members]
    if user_id not in member_ids:
        raise HTTPException(status_code=400, detail="User is not a member")

    _refuse_managed_removal(group, set(member_ids) - {user_id})

    # Remove from group
    member_ids.remove(user_id)
    update = GroupUpdate(user_ids=member_ids)
    auth_repo.update_group(group_id, update, actor_id=current_user.id)

    return {"success": True, "message": f"User removed from group '{group.name}'"}
