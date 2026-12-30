"""User management routes for Catalyst AI Datalake."""

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.middleware.permissions import require_auth, require_contributor
from config.settings import get_app_db_uri
from models.auth import (
    CurrentUser,
    SetPasswordRequest,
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


def _require_super_admin_to_set_super_admin(current_user: CurrentUser, requested: Optional[bool]) -> None:
    """Only a super admin may grant or change super-admin status.

    Super admin bypasses every permission check, so letting a
    user_management contributor set it would be a privilege escalation.
    """
    if requested is not None and not current_user.is_super_admin:
        raise HTTPException(
            status_code=403,
            detail="Only a super admin can change super admin status",
        )


@router.get("", response_model=UserListResponse)
def list_users(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    include_inactive: bool = Query(False),
    current_user: CurrentUser = Depends(require_contributor("user_management")),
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
    current_user: CurrentUser = Depends(require_contributor("user_management")),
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
    current_user: CurrentUser = Depends(require_contributor("user_management")),
):
    """
    Create a new user.

    Requires user_management:contributor access.

    Note: This creates a user in the application database only.
    For full authentication, the user also needs to be created
    in Supabase (or they can self-register if allowed).
    """
    _require_super_admin_to_set_super_admin(current_user, user_data.is_super_admin or None)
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

    # user.created is published by core.auth_events after the audit write commits.
    user = auth_repo.create_user(user_data, actor_id=current_user.id)

    return user


@router.put("/{user_id}", response_model=User)
def update_user(
    user_id: UUID,
    update: UserUpdate,
    current_user: CurrentUser = Depends(require_contributor("user_management")),
):
    """
    Update a user.

    Requires user_management:contributor access.
    """
    _require_super_admin_to_set_super_admin(current_user, update.is_super_admin)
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

    if update.group_ids is not None:
        _refuse_managed_removal(auth_repo, user_id, existing, set(update.group_ids))

    try:
        user = auth_repo.update_user(user_id, update, actor_id=current_user.id)
    except Exception as e:
        if update.is_active is False:
            raise _deactivation_failed(user_id, e)
        raise
    return user


def _refuse_managed_removal(auth_repo, user_id: UUID, existing: User, keep: set[UUID]) -> None:
    """409 managed_membership when an update would drop an IdP-managed row (C7)."""
    removed = {g.id for g in existing.groups} - keep
    managed = [g for g in existing.groups if g.id in removed and g.added_via]
    if managed:
        raise HTTPException(status_code=409, detail={
            "code": "managed_membership",
            "message": "This membership is managed by single sign-on; take it over first.",
            "group_ids": [str(g.id) for g in managed]})


def _deactivation_failed(user_id: UUID, exc: Exception) -> HTTPException:
    """Deactivation and session revocation share one transaction: on failure
    nothing changed, and the caller is told so (fail closed, spec §9)."""
    logger.error("Deactivation of %s failed (sessions not revoked): %s", user_id, type(exc).__name__)
    return HTTPException(status_code=500, detail={
        "code": "deactivation_failed",
        "message": "The user could not be deactivated because their sessions could not be revoked. "
                   "No change was made; please retry."})


@router.put("/{user_id}/password")
async def admin_set_user_password(
    user_id: UUID,
    payload: SetPasswordRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_contributor("user_management")),
):
    """Reset a user's password (admin).

    Proxies to the Supabase GoTrue admin API so the user can immediately
    log in with the new password. Revokes the user's API keys (application
    keys excepted) and ends their connected applications.
    """
    from core.supabase_client import get_supabase_client

    auth_repo = _get_auth_repository()
    target = auth_repo.get_user(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if target.is_idp_managed:
        # C6: Entra-created users have no local password (a mailbox owner must
        # not get round Entra).
        raise HTTPException(status_code=403, detail={
            "code": "sso_only_account",
            "message": "This account signs in with single sign-on and has no Catalyst password."})

    client = get_supabase_client()

    # Backfill the supabase_id link if missing. Users created before the
    # current auth wiring — or created via the Catalyst API without a
    # Supabase counterpart — will only have a public.users row. We first
    # try to find the GoTrue user by email; if they don't exist yet we
    # create them with the supplied password and link the id. Either way
    # the admin gets a single-step "Set Password" that also provisions
    # the auth identity.
    from uuid import UUID as _UUID

    supabase_id = target.supabase_id
    created_auth_user = False

    if not supabase_id:
        found = await client.find_user_by_email(target.email)
        if found and found.get("id"):
            try:
                supabase_id = _UUID(found["id"])
            except Exception:
                supabase_id = None

        if not supabase_id:
            created = await client.create_user(
                email=target.email,
                password=payload.password,
                user_metadata={"display_name": target.display_name or ""},
            )
            if not created or not created.get("id"):
                raise HTTPException(
                    status_code=502,
                    detail=(
                        f"Could not provision a Supabase identity for {target.email}. "
                        "Check the Supabase service key and GoTrue availability."
                    ),
                )
            try:
                supabase_id = _UUID(created["id"])
                created_auth_user = True
            except Exception as e:
                raise HTTPException(
                    status_code=500,
                    detail=f"Supabase returned an invalid user id: {e}",
                )

        try:
            auth_repo.link_supabase_id(target.id, supabase_id)
            logger.info(
                "Linked Supabase id %s to local user %s (%s)%s",
                supabase_id,
                target.id,
                target.email,
                " [created]" if created_auth_user else "",
            )
        except Exception as e:
            logger.warning("Could not persist Supabase link for %s: %s", target.email, e)
            raise HTTPException(
                status_code=500,
                detail="Provisioned Supabase user but failed to link it to the local account.",
            )

    # If we just created the auth user, the password is already set by
    # create_user. Otherwise update it now.
    if not created_auth_user:
        ok, err = await client.update_user_password(supabase_id, payload.password)
        if not ok:
            raise HTTPException(status_code=502, detail=f"Supabase rejected password: {err}")

    # Audit the reset; core.auth_events publishes user.password_reset from it.
    try:
        auth_repo.log_password_reset(target.id, target.email, actor_id=current_user.id)
    except Exception as e:
        logger.warning("Failed to audit password reset for %s: %s", target.id, type(e).__name__)

    # A reset ends what was allowed under the old password: the person's API
    # keys and MCP connections. Last, because it raises when it cannot.
    from api.routes.auth import end_access_after_password_change

    keys_revoked = await end_access_after_password_change(
        target.id, actor_id=current_user.id, request=request)

    return {"success": True, "created_auth_user": created_auth_user, "keys_revoked": keys_revoked}


@router.delete("/{user_id}")
async def delete_user(
    user_id: UUID,
    hard: bool = Query(
        default=False,
        description=(
            "If true, physically remove the user (public.users row + Supabase "
            "identity) instead of the default soft delete (is_active=false)."
        ),
    ),
    current_user: CurrentUser = Depends(require_contributor("user_management")),
):
    """
    Delete a user. Default is a soft delete (is_active=false); pass
    ``?hard=true`` to fully remove the local row and the Supabase identity.

    Requires user_management:contributor access.
    """
    auth_repo = _get_auth_repository()

    # Prevent self-deletion
    if user_id == current_user.id:
        raise HTTPException(
            status_code=400,
            detail="Cannot delete your own account",
        )

    target = auth_repo.get_user(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    if hard and target.supabase_id:
        try:
            from core.supabase_client import get_supabase_client
            client = get_supabase_client()
            await client.delete_user(target.supabase_id)
        except Exception as e:
            logger.warning(
                "Failed to delete Supabase identity for %s: %s", target.email, e
            )

    # user.deleted (hard) / user.deactivated (soft) is published by
    # core.auth_events after the audit write commits.
    try:
        success = auth_repo.delete_user(user_id, actor_id=current_user.id, hard=hard)
    except Exception as e:
        if not hard:
            raise _deactivation_failed(user_id, e)
        raise
    if not success:
        raise HTTPException(status_code=404, detail="User not found")

    return {"success": True, "message": "User removed" if hard else "User deactivated", "hard": hard}


@router.get("/{user_id}/permissions")
def get_user_permissions(
    user_id: UUID,
    current_user: CurrentUser = Depends(require_contributor("user_management")),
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
    current_user: CurrentUser = Depends(require_contributor("user_management")),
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
