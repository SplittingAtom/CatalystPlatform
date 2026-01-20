"""Permission resolution and access control for Catalyst Data Platform."""

from typing import Optional
from uuid import UUID

from models.auth import (
    AccessLevel,
    CurrentUser,
    Module,
    Permission,
    PermissionMatrix,
)


# Anonymous user with full contributor access (used when auth is disabled)
ANONYMOUS_USER = CurrentUser(
    id=UUID("00000000-0000-0000-0000-000000000000"),
    supabase_id=None,
    email="anonymous@catalyst.local",
    display_name="Anonymous",
    role=None,
    groups=[],
    is_super_admin=True,  # Full access when auth is disabled
    effective_permissions=PermissionMatrix(
        catalog=AccessLevel.CONTRIBUTOR,
        ingestion=AccessLevel.CONTRIBUTOR,
        wrangling=AccessLevel.CONTRIBUTOR,
        query=AccessLevel.CONTRIBUTOR,
        bi=AccessLevel.CONTRIBUTOR,
        notebook=AccessLevel.CONTRIBUTOR,
        logs=AccessLevel.CONTRIBUTOR,
        scheduler=AccessLevel.CONTRIBUTOR,
        configurations=AccessLevel.CONTRIBUTOR,
        user_management=AccessLevel.CONTRIBUTOR,
    ),
    is_service_account=False,
)


def calculate_effective_permissions(
    role_permissions: list[Permission],
    group_permissions: list[list[Permission]],
    is_super_admin: bool = False,
) -> PermissionMatrix:
    """
    Calculate effective permissions for a user.

    Resolution order:
    1. Super admin -> all CONTRIBUTOR
    2. Start with role permissions
    3. For each module, take the highest access from role and all groups

    Args:
        role_permissions: Permissions from the user's role
        group_permissions: List of permission lists from each group
        is_super_admin: Whether the user is a super admin

    Returns:
        PermissionMatrix with effective access levels
    """
    if is_super_admin:
        return PermissionMatrix(
            catalog=AccessLevel.CONTRIBUTOR,
            ingestion=AccessLevel.CONTRIBUTOR,
            wrangling=AccessLevel.CONTRIBUTOR,
            query=AccessLevel.CONTRIBUTOR,
            bi=AccessLevel.CONTRIBUTOR,
            notebook=AccessLevel.CONTRIBUTOR,
            logs=AccessLevel.CONTRIBUTOR,
            scheduler=AccessLevel.CONTRIBUTOR,
            configurations=AccessLevel.CONTRIBUTOR,
            user_management=AccessLevel.CONTRIBUTOR,
        )

    # Initialize with no access
    effective: dict[Module, AccessLevel] = {module: AccessLevel.NONE for module in Module}

    # Apply role permissions
    for perm in role_permissions:
        if perm.access > effective[perm.module]:
            effective[perm.module] = perm.access

    # Apply group permissions (take highest)
    for group_perms in group_permissions:
        for perm in group_perms:
            if perm.access > effective[perm.module]:
                effective[perm.module] = perm.access

    return PermissionMatrix(
        catalog=effective[Module.CATALOG],
        ingestion=effective[Module.INGESTION],
        wrangling=effective[Module.WRANGLING],
        query=effective[Module.QUERY],
        bi=effective[Module.BI],
        notebook=effective[Module.NOTEBOOK],
        logs=effective[Module.LOGS],
        scheduler=effective[Module.SCHEDULER],
        configurations=effective[Module.CONFIGURATIONS],
        user_management=effective[Module.USER_MANAGEMENT],
    )


def has_access(user: CurrentUser, module: Module, required: AccessLevel) -> bool:
    """
    Check if user has at least the required access level on a module.

    Args:
        user: Current authenticated user
        module: Module to check access for
        required: Minimum required access level

    Returns:
        True if user has sufficient access, False otherwise
    """
    if user.is_super_admin:
        return True

    return user.effective_permissions.has_access(module, required)


def can_read(user: CurrentUser, module: Module) -> bool:
    """Check if user can read (reader or contributor) a module."""
    return has_access(user, module, AccessLevel.READER)


def can_write(user: CurrentUser, module: Module) -> bool:
    """Check if user can write (contributor only) to a module."""
    return has_access(user, module, AccessLevel.CONTRIBUTOR)


def get_accessible_modules(user: CurrentUser, level: AccessLevel = AccessLevel.READER) -> list[Module]:
    """
    Get list of modules the user can access at the specified level.

    Args:
        user: Current authenticated user
        level: Required access level

    Returns:
        List of accessible modules
    """
    if user.is_super_admin:
        return list(Module)

    accessible = []
    for module in Module:
        if user.effective_permissions.has_access(module, level):
            accessible.append(module)
    return accessible


def permissions_to_list(matrix: PermissionMatrix) -> list[Permission]:
    """Convert a PermissionMatrix to a list of Permission objects."""
    return [
        Permission(module=module, access=matrix.get(module))
        for module in Module
    ]


def list_to_permissions(permissions: list[Permission]) -> PermissionMatrix:
    """Convert a list of Permission objects to a PermissionMatrix."""
    matrix_dict: dict[str, AccessLevel] = {module.value: AccessLevel.NONE for module in Module}
    for perm in permissions:
        matrix_dict[perm.module.value] = perm.access
    return PermissionMatrix(**matrix_dict)
