"""Unit tests for core/permissions.py — GBAC permission resolution."""

from uuid import UUID

import pytest

from core.permissions import (
    ANONYMOUS_USER,
    calculate_effective_permissions,
    calculate_effective_permissions_legacy,
    can_read,
    can_write,
    get_accessible_modules,
    has_access,
    list_to_permissions,
    permissions_to_list,
)
from models.auth import (
    AccessLevel,
    CurrentUser,
    Module,
    Permission,
    PermissionMatrix,
    Role,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_test_user(
    *,
    is_super_admin: bool = False,
    permissions: PermissionMatrix | None = None,
) -> CurrentUser:
    return CurrentUser(
        id=UUID("11111111-1111-1111-1111-111111111111"),
        supabase_id=None,
        email="test@example.com",
        display_name="Test",
        role=None,
        groups=[],
        is_super_admin=is_super_admin,
        effective_permissions=permissions or PermissionMatrix(),
        is_service_account=False,
    )


def _perm(module: Module, access: AccessLevel) -> Permission:
    return Permission(module=module, access=access)


def _make_role(permissions: list[Permission]) -> Role:
    from datetime import datetime, timezone

    return Role(
        id=UUID("22222222-2222-2222-2222-222222222222"),
        name="test-role",
        is_default=False,
        permissions=permissions,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )


# ===========================================================================
# TestCalculateEffectivePermissions
# ===========================================================================


class TestCalculateEffectivePermissions:
    def test_super_admin_gets_all_contributor(self):
        result = calculate_effective_permissions([], [], [], is_super_admin=True)
        for module in Module:
            assert result.get(module) == AccessLevel.CONTRIBUTOR

    def test_empty_inputs_all_none(self):
        result = calculate_effective_permissions([], [], [])
        for module in Module:
            assert result.get(module) == AccessLevel.NONE

    def test_user_direct_role_permissions_applied(self):
        perms = [_perm(Module.CATALOG, AccessLevel.READER)]
        result = calculate_effective_permissions(perms, [], [])
        assert result.catalog == AccessLevel.READER
        assert result.query == AccessLevel.NONE

    def test_single_group_role_permissions_applied(self):
        role = _make_role([_perm(Module.QUERY, AccessLevel.CONTRIBUTOR)])
        result = calculate_effective_permissions([], [role], [])
        assert result.query == AccessLevel.CONTRIBUTOR
        assert result.catalog == AccessLevel.NONE

    def test_multiple_group_roles_max_wins(self):
        role_a = _make_role([_perm(Module.CATALOG, AccessLevel.READER)])
        role_b = _make_role([_perm(Module.CATALOG, AccessLevel.CONTRIBUTOR)])
        result = calculate_effective_permissions([], [role_a, role_b], [])
        assert result.catalog == AccessLevel.CONTRIBUTOR

    def test_group_override_permissions_applied(self):
        overrides = [[_perm(Module.LOGS, AccessLevel.READER)]]
        result = calculate_effective_permissions([], [], overrides)
        assert result.logs == AccessLevel.READER

    def test_override_can_elevate_above_group_role(self):
        role = _make_role([_perm(Module.LOGS, AccessLevel.READER)])
        overrides = [[_perm(Module.LOGS, AccessLevel.CONTRIBUTOR)]]
        result = calculate_effective_permissions([], [role], overrides)
        assert result.logs == AccessLevel.CONTRIBUTOR

    def test_user_role_plus_group_role_plus_override_max(self):
        user_perms = [_perm(Module.CATALOG, AccessLevel.READER)]
        role = _make_role([_perm(Module.CATALOG, AccessLevel.NONE)])
        overrides = [[_perm(Module.CATALOG, AccessLevel.CONTRIBUTOR)]]
        result = calculate_effective_permissions(user_perms, [role], overrides)
        assert result.catalog == AccessLevel.CONTRIBUTOR

    def test_mixed_access_levels_across_modules(self):
        perms = [
            _perm(Module.CATALOG, AccessLevel.READER),
            _perm(Module.QUERY, AccessLevel.CONTRIBUTOR),
        ]
        result = calculate_effective_permissions(perms, [], [])
        assert result.catalog == AccessLevel.READER
        assert result.query == AccessLevel.CONTRIBUTOR
        assert result.bi == AccessLevel.NONE

    def test_none_group_roles_skipped(self):
        result = calculate_effective_permissions([], [None, None], [])
        for module in Module:
            assert result.get(module) == AccessLevel.NONE


# ===========================================================================
# TestCalculateEffectivePermissionsLegacy
# ===========================================================================


class TestCalculateEffectivePermissionsLegacy:
    def test_legacy_passes_through(self):
        perms = [_perm(Module.CATALOG, AccessLevel.CONTRIBUTOR)]
        group_perms = [[_perm(Module.QUERY, AccessLevel.READER)]]
        result = calculate_effective_permissions_legacy(perms, group_perms)
        assert result.catalog == AccessLevel.CONTRIBUTOR
        assert result.query == AccessLevel.READER

    def test_legacy_super_admin(self):
        result = calculate_effective_permissions_legacy([], [], is_super_admin=True)
        for module in Module:
            assert result.get(module) == AccessLevel.CONTRIBUTOR

    def test_legacy_no_group_roles(self):
        result = calculate_effective_permissions_legacy([], [])
        for module in Module:
            assert result.get(module) == AccessLevel.NONE


# ===========================================================================
# TestHasAccess
# ===========================================================================


class TestHasAccess:
    def test_super_admin_always_true(self):
        user = _make_test_user(is_super_admin=True)
        assert has_access(user, Module.CATALOG, AccessLevel.CONTRIBUTOR) is True

    def test_contributor_has_reader_access(self):
        perms = PermissionMatrix(catalog=AccessLevel.CONTRIBUTOR)
        user = _make_test_user(permissions=perms)
        assert has_access(user, Module.CATALOG, AccessLevel.READER) is True

    def test_reader_lacks_contributor_access(self):
        perms = PermissionMatrix(catalog=AccessLevel.READER)
        user = _make_test_user(permissions=perms)
        assert has_access(user, Module.CATALOG, AccessLevel.CONTRIBUTOR) is False

    def test_none_has_no_access(self):
        user = _make_test_user(permissions=PermissionMatrix())
        assert has_access(user, Module.CATALOG, AccessLevel.READER) is False

    def test_checks_correct_module(self):
        perms = PermissionMatrix(catalog=AccessLevel.CONTRIBUTOR, query=AccessLevel.NONE)
        user = _make_test_user(permissions=perms)
        assert has_access(user, Module.CATALOG, AccessLevel.READER) is True
        assert has_access(user, Module.QUERY, AccessLevel.READER) is False


# ===========================================================================
# TestCanRead / TestCanWrite
# ===========================================================================


class TestCanRead:
    def test_reader_can_read(self):
        perms = PermissionMatrix(catalog=AccessLevel.READER)
        user = _make_test_user(permissions=perms)
        assert can_read(user, Module.CATALOG) is True

    def test_none_cannot_read(self):
        user = _make_test_user(permissions=PermissionMatrix())
        assert can_read(user, Module.CATALOG) is False

    def test_contributor_can_read(self):
        perms = PermissionMatrix(catalog=AccessLevel.CONTRIBUTOR)
        user = _make_test_user(permissions=perms)
        assert can_read(user, Module.CATALOG) is True


class TestCanWrite:
    def test_contributor_can_write(self):
        perms = PermissionMatrix(catalog=AccessLevel.CONTRIBUTOR)
        user = _make_test_user(permissions=perms)
        assert can_write(user, Module.CATALOG) is True

    def test_reader_cannot_write(self):
        perms = PermissionMatrix(catalog=AccessLevel.READER)
        user = _make_test_user(permissions=perms)
        assert can_write(user, Module.CATALOG) is False

    def test_none_cannot_write(self):
        user = _make_test_user(permissions=PermissionMatrix())
        assert can_write(user, Module.CATALOG) is False


# ===========================================================================
# TestGetAccessibleModules
# ===========================================================================


class TestGetAccessibleModules:
    def test_super_admin_gets_all(self):
        user = _make_test_user(is_super_admin=True)
        result = get_accessible_modules(user)
        assert set(result) == set(Module)

    def test_mixed_permissions_correct_subset(self):
        perms = PermissionMatrix(
            catalog=AccessLevel.READER,
            query=AccessLevel.CONTRIBUTOR,
        )
        user = _make_test_user(permissions=perms)
        result = get_accessible_modules(user)
        assert Module.CATALOG in result
        assert Module.QUERY in result
        assert Module.LOGS not in result

    def test_empty_permissions_empty_list(self):
        user = _make_test_user(permissions=PermissionMatrix())
        result = get_accessible_modules(user)
        assert result == []

    def test_contributor_level_filter(self):
        perms = PermissionMatrix(
            catalog=AccessLevel.READER,
            query=AccessLevel.CONTRIBUTOR,
        )
        user = _make_test_user(permissions=perms)
        result = get_accessible_modules(user, AccessLevel.CONTRIBUTOR)
        assert Module.QUERY in result
        assert Module.CATALOG not in result


# ===========================================================================
# TestPermissionsToList / TestListToPermissions
# ===========================================================================


class TestPermissionsToList:
    def test_all_modules_represented(self):
        matrix = PermissionMatrix(catalog=AccessLevel.READER)
        result = permissions_to_list(matrix)
        modules_in_result = {p.module for p in result}
        assert modules_in_result == set(Module)

    def test_values_preserved(self):
        matrix = PermissionMatrix(
            catalog=AccessLevel.CONTRIBUTOR,
            query=AccessLevel.READER,
        )
        result = permissions_to_list(matrix)
        by_module = {p.module: p.access for p in result}
        assert by_module[Module.CATALOG] == AccessLevel.CONTRIBUTOR
        assert by_module[Module.QUERY] == AccessLevel.READER
        assert by_module[Module.LOGS] == AccessLevel.NONE


class TestListToPermissions:
    def test_round_trip(self):
        original = PermissionMatrix(
            catalog=AccessLevel.CONTRIBUTOR,
            logs=AccessLevel.READER,
        )
        perm_list = permissions_to_list(original)
        rebuilt = list_to_permissions(perm_list)
        for module in Module:
            assert rebuilt.get(module) == original.get(module)

    def test_empty_list_all_none(self):
        result = list_to_permissions([])
        for module in Module:
            assert result.get(module) == AccessLevel.NONE


# ===========================================================================
# TestAnonymousUser
# ===========================================================================


class TestAnonymousUser:
    def test_uuid(self):
        assert ANONYMOUS_USER.id == UUID("00000000-0000-0000-0000-000000000000")

    def test_email(self):
        assert ANONYMOUS_USER.email == "anonymous@catalyst.local"

    def test_is_super_admin(self):
        assert ANONYMOUS_USER.is_super_admin is True

    def test_all_contributor_permissions(self):
        for module in Module:
            assert ANONYMOUS_USER.effective_permissions.get(module) == AccessLevel.CONTRIBUTOR

    def test_not_service_account(self):
        assert ANONYMOUS_USER.is_service_account is False
