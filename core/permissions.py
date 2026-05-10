"""Permission resolution and access control for Catalyst AI Datalake."""

from typing import Optional
from uuid import UUID

from models.auth import (
    AccessLevel,
    CurrentUser,
    Module,
    Permission,
    PermissionMatrix,
    Role,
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
        logs=AccessLevel.CONTRIBUTOR,
        scheduler=AccessLevel.CONTRIBUTOR,
        configurations=AccessLevel.CONTRIBUTOR,
        user_management=AccessLevel.CONTRIBUTOR,
        shield=AccessLevel.CONTRIBUTOR,
        workspaces=AccessLevel.CONTRIBUTOR,
        compute=AccessLevel.CONTRIBUTOR,
    ),
    is_service_account=False,
)


def calculate_effective_permissions(
    user_role_permissions: list[Permission],
    group_roles: list[Optional[Role]],
    group_override_permissions: list[list[Permission]],
    is_super_admin: bool = False,
) -> PermissionMatrix:
    """
    Calculate effective permissions for a user using GBAC model.

    Resolution order (maximum wins):
    1. Super admin -> all CONTRIBUTOR
    2. User's direct role permissions (deprecated, for backward compatibility)
    3. Permissions from group roles (NEW - primary mechanism)
    4. Group-specific permission overrides

    Args:
        user_role_permissions: Permissions from user's direct role (deprecated)
        group_roles: List of Role objects from each group (can contain None)
        group_override_permissions: List of override permission lists from each group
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
            logs=AccessLevel.CONTRIBUTOR,
            scheduler=AccessLevel.CONTRIBUTOR,
            configurations=AccessLevel.CONTRIBUTOR,
            user_management=AccessLevel.CONTRIBUTOR,
            shield=AccessLevel.CONTRIBUTOR,
            workspaces=AccessLevel.CONTRIBUTOR,
            compute=AccessLevel.CONTRIBUTOR,
        )

    # Initialize with no access
    effective: dict[Module, AccessLevel] = {module: AccessLevel.NONE for module in Module}

    # 1. Apply user's direct role permissions (deprecated, backward compat)
    for perm in user_role_permissions:
        if perm.access > effective[perm.module]:
            effective[perm.module] = perm.access

    # 2. Apply group roles (NEW - primary mechanism)
    for group_role in group_roles:
        if group_role:
            for perm in group_role.permissions:
                if perm.access > effective[perm.module]:
                    effective[perm.module] = perm.access

    # 3. Apply group-specific permission overrides
    for group_perms in group_override_permissions:
        for perm in group_perms:
            if perm.access > effective[perm.module]:
                effective[perm.module] = perm.access

    return PermissionMatrix(
        catalog=effective[Module.CATALOG],
        ingestion=effective[Module.INGESTION],
        wrangling=effective[Module.WRANGLING],
        query=effective[Module.QUERY],
        bi=effective[Module.BI],
        logs=effective[Module.LOGS],
        scheduler=effective[Module.SCHEDULER],
        configurations=effective[Module.CONFIGURATIONS],
        user_management=effective[Module.USER_MANAGEMENT],
        shield=effective[Module.SHIELD],
        workspaces=effective[Module.WORKSPACES],
        compute=effective[Module.COMPUTE],
    )


def calculate_effective_permissions_legacy(
    role_permissions: list[Permission],
    group_permissions: list[list[Permission]],
    is_super_admin: bool = False,
) -> PermissionMatrix:
    """
    Legacy wrapper for backward compatibility.

    Use calculate_effective_permissions() for new code.
    """
    return calculate_effective_permissions(
        user_role_permissions=role_permissions,
        group_roles=[],  # No group roles in legacy mode
        group_override_permissions=group_permissions,
        is_super_admin=is_super_admin,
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
