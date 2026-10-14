"""Permission resolution and access control for Catalyst AI Datalake.

Modules are dynamic: the set of known modules comes from the module registry
(core/module_registry.py). Permission resolution itself only depends on the
grants present, so a module registered after a user's permissions were stored
simply resolves to NONE until granted. Enforcement (has_access, authorize)
additionally requires the module to be in the registry: grants on
unregistered modules are retained in the matrix but stay inert until the
module is registered.

Vocabulary (docs/adr/0001-permission-vocabulary.md): a permission is the
string ``module:action``. Each registry entry declares its actions; access
levels are named bundles of them (reader = {read}, contributor = every
non-manage action, admin = all). ``authorize(user, "catalog:write")`` is the
vocabulary-level check; ``has_access(user, module, level)`` is its bundle
form. Both go through ``_holds_level``, the single gate that owns the
super-admin bypass and registry membership. Everything fails closed.
"""

import logging
import re
from dataclasses import dataclass
from typing import Iterable, Optional
from uuid import UUID

from core.module_registry import ACTION_PATTERN, SEED_MODULES, ModuleDef
from models.auth import (
    AccessLevel,
    CurrentUser,
    Module,
    Permission,
    PermissionMatrix,
    Role,
    MODULE_KEY_PATTERN,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# module:action grammar and action tiers (ADR 0001)
# ---------------------------------------------------------------------------

PERMISSION_SEPARATOR = ":"
READ_ACTION = "read"
MANAGE_ACTION = "manage"

_PERMISSION_RE = re.compile(
    "(?P<module>" + MODULE_KEY_PATTERN.strip("^$") + ")"
    + re.escape(PERMISSION_SEPARATOR)
    + "(?P<action>" + ACTION_PATTERN.strip("^$") + ")"
)


class InvalidPermissionError(ValueError):
    """A permission string does not match the ``module:action`` grammar.

    The message never echoes the offending input: permission strings can
    arrive from clients, and reflecting them invites log/response injection.
    """


@dataclass(frozen=True)
class ParsedPermission:
    """A well-formed ``module:action`` permission."""

    module: Module
    action: str

    def __str__(self) -> str:
        return f"{self.module}{PERMISSION_SEPARATOR}{self.action}"


def parse_permission(permission: str) -> ParsedPermission:
    """Parse a ``module:action`` string, or raise InvalidPermissionError.

    Exact, case-sensitive match of the whole string: no whitespace, no
    wildcards, exactly one separator.
    """
    if not isinstance(permission, str):
        raise InvalidPermissionError("permission must be a 'module:action' string")
    match = _PERMISSION_RE.fullmatch(permission)
    if match is None:
        raise InvalidPermissionError("malformed permission: expected 'module:action'")
    return ParsedPermission(module=match["module"], action=match["action"])


def action_tier(action: str) -> AccessLevel:
    """The lowest access level whose bundle includes ``action``.

    read -> reader, manage -> admin, any other declared action -> contributor.
    Only the exact name ``manage`` is admin-tier: a component that declares a
    destructive custom action (``purge``, ``grant``) makes it available to
    contributors. Guard such operations with ``manage`` until per-action
    tiers exist (ADR 0001, Consequences).
    """
    if action == READ_ACTION:
        return AccessLevel.READER
    if action == MANAGE_ACTION:
        return AccessLevel.ADMIN
    return AccessLevel.CONTRIBUTOR


def bundle_actions(actions: Iterable[str], level: AccessLevel) -> frozenset[str]:
    """The actions of ``actions`` included in the ``level`` bundle.

    Every action's tier is at least READER, so the NONE bundle is empty.
    """
    return frozenset(a for a in actions if action_tier(a) <= level)


def resolve_bundle(module: Module, level: AccessLevel) -> frozenset[str]:
    """The ``level`` bundle for a registered module (empty if unknown)."""
    module_def = _registry_module(module)
    if module_def is None:
        return frozenset()
    return bundle_actions(module_def.actions, level)


def _registry_module_keys() -> frozenset[str]:
    """Module keys from the shared registry (lazy import — no DB at import time)."""
    from core.module_registry import get_module_registry

    return get_module_registry().module_keys()


def _registry_module(module: Module) -> Optional[ModuleDef]:
    """A module's registry entry, or None (lazy import — no DB at import time)."""
    from core.module_registry import get_module_registry

    return get_module_registry().get_module(module)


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


def authorize(user: CurrentUser, permission: str) -> bool:
    """Check whether ``user`` holds the ``module:action`` permission.

    Fails closed: a malformed string (even for a super admin), an unknown
    module, or an action the module does not declare all deny. A super
    admin bypasses every other check. Never raises.

    Args:
        user: Current authenticated user
        permission: A ``module:action`` string, e.g. ``"catalog:write"``

    Returns:
        True if the user holds the permission, False otherwise
    """
    try:
        parsed = parse_permission(permission)
    except InvalidPermissionError:
        logger.warning("authorize() denied a malformed permission string")
        return False

    if user.is_super_admin:
        return True

    module_def = _registry_module(parsed.module)
    if module_def is None or parsed.action not in module_def.actions:
        return False

    return _holds_level(user, parsed.module, action_tier(parsed.action))


def has_access(user: CurrentUser, module: Module, required: AccessLevel) -> bool:
    """
    Check if user has at least the required access level on a module.

    This is the bundle form of authorize(): "does the user hold the
    ``required`` bundle on ``module``". For a module with the default
    actions it equals ``authorize(user, f"{module}:read|write|manage")`` for
    READER/CONTRIBUTOR/ADMIN. It checks the level, not a canonical action
    string, so guards on runtime-registered modules that declare custom
    actions (or the NONE level) behave exactly as before (ADR 0001 §5).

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
    return _holds_level(user, module, required)


def _holds_level(user: CurrentUser, module: Module, required: AccessLevel) -> bool:
    """The single access gate shared by authorize() and has_access().

    Super admin bypasses everything; otherwise the module must be
    registered and the user's effective level on it must reach ``required``.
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
