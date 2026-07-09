"""Permission resolution and access control for Catalyst AI Datalake.

Modules are dynamic: the set of known modules comes from the module registry
(core/module_registry.py). Permission resolution itself only depends on the
grants present, so a module registered after a user's permissions were stored
simply resolves to NONE until granted. Enforcement (has_access) additionally
requires the module to be in the registry: grants on unregistered modules are
retained in the matrix but stay inert until the module is registered.
"""

from typing import Iterable, Optional
from uuid import UUID

from core.module_registry import SEED_MODULES
from models.auth import (
    AccessLevel,
    CurrentUser,
    Module,
    Permission,
    PermissionMatrix,
    Role,
)


def _registry_module_keys() -> frozenset[str]:
    """Module keys from the shared registry (lazy import — no DB at import time)."""
    from core.module_registry import get_module_registry

    return get_module_registry().module_keys()


# Anonymous user with full contributor access (used when auth is disabled).
# Built from the static seed list so importing this module never touches the
# database; is_super_admin=True is what actually grants access everywhere.
ANONYMOUS_USER = CurrentUser(
    id=UUID("00000000-0000-0000-0000-000000000000"),
    supabase_id=None,
    email="anonymous@catalyst.local",
    display_name="Anonymous",
    role=None,
    groups=[],
    is_super_admin=True,  # Full access when auth is disabled
    effective_permissions=PermissionMatrix(
        {m.key: AccessLevel.CONTRIBUTOR for m in SEED_MODULES}
    ),
    is_service_account=False,
)


def calculate_effective_permissions(
    user_role_permissions: list[Permission],
    group_roles: list[Optional[Role]],
    group_override_permissions: list[list[Permission]],
    is_super_admin: bool = False,
    modules: Optional[Iterable[Module]] = None,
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
        modules: Module keys to include in the matrix; defaults to the
            registry. Grants on modules outside this list are still recorded
            in the matrix, but has_access() keeps them inert until the
            module is registered.

    Returns:
        PermissionMatrix with effective access levels
    """
    module_keys = frozenset(modules) if modules is not None else _registry_module_keys()

    if is_super_admin:
        return PermissionMatrix(
            {module: AccessLevel.CONTRIBUTOR for module in sorted(module_keys)}
        )

    # Initialize every known module with no access; grants below may add
    # modules that are not (yet) in the registry — they are kept in the
    # matrix but stay inert (see has_access) until the module is registered.
    effective: dict[Module, AccessLevel] = {
        module: AccessLevel.NONE for module in module_keys
    }

    def apply(perm: Permission) -> None:
        if perm.access > effective.get(perm.module, AccessLevel.NONE):
            effective[perm.module] = perm.access

    # 1. Apply user's direct role permissions (deprecated, backward compat)
    for perm in user_role_permissions:
        apply(perm)

    # 2. Apply group roles (NEW - primary mechanism)
    for group_role in group_roles:
        if group_role:
            for perm in group_role.permissions:
                apply(perm)

    # 3. Apply group-specific permission overrides
    for group_perms in group_override_permissions:
        for perm in group_perms:
            apply(perm)

    return PermissionMatrix(dict(sorted(effective.items())))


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

    Non-super-admin access requires BOTH a sufficient grant in the user's
    effective permissions AND the module being present in the module
    registry. Grants on unregistered modules are kept in the matrix (see
    calculate_effective_permissions) but stay inert until the module is
    registered. If the registry is unavailable it serves the seed module
    list, so core modules keep working while unknown modules fail closed.

    Args:
        user: Current authenticated user
        module: Module key to check access for
        required: Minimum required access level

    Returns:
        True if user has sufficient access, False otherwise
    """
    if user.is_super_admin:
        return True

    if module not in _registry_module_keys():
        return False

    return user.effective_permissions.has_access(module, required)


def can_read(user: CurrentUser, module: Module) -> bool:
    """Check if user can read (reader or contributor) a module."""
    return has_access(user, module, AccessLevel.READER)


def can_write(user: CurrentUser, module: Module) -> bool:
    """Check if user can write (contributor only) to a module."""
    return has_access(user, module, AccessLevel.CONTRIBUTOR)


def get_accessible_modules(
    user: CurrentUser, level: AccessLevel = AccessLevel.READER
) -> list[Module]:
    """
    Get list of modules the user can access at the specified level.

    Args:
        user: Current authenticated user
        level: Required access level

    Returns:
        List of accessible module keys (sorted)
    """
    module_keys = sorted(_registry_module_keys())

    if user.is_super_admin:
        return module_keys

    return [
        module
        for module in module_keys
        if user.effective_permissions.has_access(module, level)
    ]


def permissions_to_list(matrix: PermissionMatrix) -> list[Permission]:
    """Convert a PermissionMatrix to a list of Permission objects."""
    return [
        Permission(module=module, access=matrix.get(module))
        for module in sorted(_registry_module_keys())
    ]


def list_to_permissions(permissions: list[Permission]) -> PermissionMatrix:
    """Convert a list of Permission objects to a PermissionMatrix."""
    matrix: dict[str, AccessLevel] = {
        module: AccessLevel.NONE for module in _registry_module_keys()
    }
    for perm in permissions:
        matrix[perm.module] = perm.access
    return PermissionMatrix(dict(sorted(matrix.items())))
