"""Unit tests for core/permissions.py — GBAC permission resolution."""

from unittest.mock import patch
from uuid import UUID

import pytest

from core.module_registry import SEED_MODULES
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
    Permission,
    PermissionMatrix,
    Role,
)


SEED_KEYS = {m.key for m in SEED_MODULES}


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


def _perm(module: str, access: AccessLevel) -> Permission:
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
        for module in SEED_KEYS:
            assert result.get(module) == AccessLevel.CONTRIBUTOR

    def test_empty_inputs_all_none(self):
        result = calculate_effective_permissions([], [], [])
        for module in SEED_KEYS:
            assert result.get(module) == AccessLevel.NONE

    def test_user_direct_role_permissions_applied(self):
        perms = [_perm("catalog", AccessLevel.READER)]
        result = calculate_effective_permissions(perms, [], [])
        assert result.get("catalog") == AccessLevel.READER
        assert result.get("query") == AccessLevel.NONE

    def test_single_group_role_permissions_applied(self):
        role = _make_role([_perm("query", AccessLevel.CONTRIBUTOR)])
        result = calculate_effective_permissions([], [role], [])
        assert result.get("query") == AccessLevel.CONTRIBUTOR
        assert result.get("catalog") == AccessLevel.NONE

    def test_multiple_group_roles_max_wins(self):
        role_a = _make_role([_perm("catalog", AccessLevel.READER)])
        role_b = _make_role([_perm("catalog", AccessLevel.CONTRIBUTOR)])
        result = calculate_effective_permissions([], [role_a, role_b], [])
        assert result.get("catalog") == AccessLevel.CONTRIBUTOR

    def test_group_override_permissions_applied(self):
        overrides = [[_perm("logs", AccessLevel.READER)]]
        result = calculate_effective_permissions([], [], overrides)
        assert result.get("logs") == AccessLevel.READER

    def test_override_can_elevate_above_group_role(self):
        role = _make_role([_perm("logs", AccessLevel.READER)])
        overrides = [[_perm("logs", AccessLevel.CONTRIBUTOR)]]
        result = calculate_effective_permissions([], [role], overrides)
        assert result.get("logs") == AccessLevel.CONTRIBUTOR

    def test_user_role_plus_group_role_plus_override_max(self):
        user_perms = [_perm("catalog", AccessLevel.READER)]
        role = _make_role([_perm("catalog", AccessLevel.NONE)])
        overrides = [[_perm("catalog", AccessLevel.CONTRIBUTOR)]]
        result = calculate_effective_permissions(user_perms, [role], overrides)
        assert result.get("catalog") == AccessLevel.CONTRIBUTOR

    def test_mixed_access_levels_across_modules(self):
        perms = [
            _perm("catalog", AccessLevel.READER),
            _perm("query", AccessLevel.CONTRIBUTOR),
        ]
        result = calculate_effective_permissions(perms, [], [])
        assert result.get("catalog") == AccessLevel.READER
        assert result.get("query") == AccessLevel.CONTRIBUTOR
        # Unknown/unregistered modules resolve to NONE.
        assert result.get("bi") == AccessLevel.NONE

    def test_none_group_roles_skipped(self):
        result = calculate_effective_permissions([], [None, None], [])
        for module in SEED_KEYS:
            assert result.get(module) == AccessLevel.NONE

    def test_explicit_modules_param_controls_matrix_keys(self):
        result = calculate_effective_permissions([], [], [], modules=["catalog", "demo"])
        assert set(result.modules()) == {"catalog", "demo"}

    def test_grant_on_module_outside_registry_still_honored(self):
        # A permission row for a module not in the provided module list (e.g.
        # registered on another worker) must still grant access.
        perms = [_perm("demo", AccessLevel.READER)]
        result = calculate_effective_permissions(perms, [], [], modules=["catalog"])
        assert result.get("demo") == AccessLevel.READER

    def test_super_admin_with_explicit_modules(self):
        result = calculate_effective_permissions(
            [], [], [], is_super_admin=True, modules=["catalog", "demo"]
        )
        assert result.get("demo") == AccessLevel.CONTRIBUTOR


# ===========================================================================
# TestCalculateEffectivePermissionsLegacy
# ===========================================================================


class TestCalculateEffectivePermissionsLegacy:
    def test_legacy_passes_through(self):
        perms = [_perm("catalog", AccessLevel.CONTRIBUTOR)]
        group_perms = [[_perm("query", AccessLevel.READER)]]
        result = calculate_effective_permissions_legacy(perms, group_perms)
        assert result.get("catalog") == AccessLevel.CONTRIBUTOR
        assert result.get("query") == AccessLevel.READER

    def test_legacy_super_admin(self):
        result = calculate_effective_permissions_legacy([], [], is_super_admin=True)
        for module in SEED_KEYS:
            assert result.get(module) == AccessLevel.CONTRIBUTOR

    def test_legacy_no_group_roles(self):
        result = calculate_effective_permissions_legacy([], [])
        for module in SEED_KEYS:
            assert result.get(module) == AccessLevel.NONE


# ===========================================================================
# TestHasAccess
# ===========================================================================


class TestHasAccess:
    def test_super_admin_always_true(self):
        user = _make_test_user(is_super_admin=True)
        assert has_access(user, "catalog", AccessLevel.CONTRIBUTOR) is True

    def test_contributor_has_reader_access(self):
        perms = PermissionMatrix({"catalog": AccessLevel.CONTRIBUTOR})
        user = _make_test_user(permissions=perms)
        assert has_access(user, "catalog", AccessLevel.READER) is True

    def test_reader_lacks_contributor_access(self):
        perms = PermissionMatrix({"catalog": AccessLevel.READER})
        user = _make_test_user(permissions=perms)
        assert has_access(user, "catalog", AccessLevel.CONTRIBUTOR) is False

    def test_none_has_no_access(self):
        user = _make_test_user(permissions=PermissionMatrix())
        assert has_access(user, "catalog", AccessLevel.READER) is False

    def test_checks_correct_module(self):
        perms = PermissionMatrix(
            {"catalog": AccessLevel.CONTRIBUTOR, "query": AccessLevel.NONE}
        )
        user = _make_test_user(permissions=perms)
        assert has_access(user, "catalog", AccessLevel.READER) is True
        assert has_access(user, "query", AccessLevel.READER) is False

    def test_dynamically_registered_module(self):
        # Access checks work for any registered module key, not just the seed set.
        perms = PermissionMatrix({"demo": AccessLevel.READER})
        user = _make_test_user(permissions=perms)
        with patch(
            "core.permissions._registry_module_keys",
            return_value=frozenset(SEED_KEYS | {"demo"}),
        ):
            assert has_access(user, "demo", AccessLevel.READER) is True
            assert has_access(user, "demo", AccessLevel.CONTRIBUTOR) is False


# ===========================================================================
# TestHasAccessRegistryEnforcement
# ===========================================================================


class TestHasAccessRegistryEnforcement:
    """Grants on modules missing from the registry must stay inert."""

    def test_stale_grant_on_unregistered_module_denied(self):
        perms = PermissionMatrix({"demo": AccessLevel.CONTRIBUTOR})
        user = _make_test_user(permissions=perms)
        with patch(
            "core.permissions._registry_module_keys",
            return_value=frozenset(SEED_KEYS),
        ):
            assert has_access(user, "demo", AccessLevel.READER) is False

    def test_registering_module_restores_access(self):
        perms = PermissionMatrix({"demo": AccessLevel.READER})
        user = _make_test_user(permissions=perms)
        with patch(
            "core.permissions._registry_module_keys",
            return_value=frozenset(SEED_KEYS | {"demo"}),
        ):
            assert has_access(user, "demo", AccessLevel.READER) is True
            assert has_access(user, "demo", AccessLevel.CONTRIBUTOR) is False

    def test_super_admin_bypasses_registry_check(self):
        user = _make_test_user(is_super_admin=True)
        with patch(
            "core.permissions._registry_module_keys",
            return_value=frozenset(SEED_KEYS),
        ):
            assert has_access(user, "demo", AccessLevel.CONTRIBUTOR) is True

    def test_registry_outage_falls_back_to_seed_modules(self):
        # A failing repository serves the seed list: seed-module grants keep
        # working, unknown modules fail closed.
        from core.module_registry import ModuleRegistry

        class FailingRepository:
            def list_modules(self):
                raise RuntimeError("db down")

            def upsert_module(self, module):
                raise RuntimeError("db down")

        registry = ModuleRegistry(repository=FailingRepository())
        perms = PermissionMatrix(
            {"catalog": AccessLevel.READER, "demo": AccessLevel.CONTRIBUTOR}
        )
        user = _make_test_user(permissions=perms)
        with patch(
            "core.module_registry.get_module_registry", return_value=registry
        ):
            assert has_access(user, "catalog", AccessLevel.READER) is True
            assert has_access(user, "demo", AccessLevel.READER) is False


# ===========================================================================
# TestCanRead / TestCanWrite
# ===========================================================================


class TestCanRead:
    def test_reader_can_read(self):
        perms = PermissionMatrix({"catalog": AccessLevel.READER})
        user = _make_test_user(permissions=perms)
        assert can_read(user, "catalog") is True

    def test_none_cannot_read(self):
        user = _make_test_user(permissions=PermissionMatrix())
        assert can_read(user, "catalog") is False

    def test_contributor_can_read(self):
        perms = PermissionMatrix({"catalog": AccessLevel.CONTRIBUTOR})
        user = _make_test_user(permissions=perms)
        assert can_read(user, "catalog") is True


class TestCanWrite:
    def test_contributor_can_write(self):
        perms = PermissionMatrix({"catalog": AccessLevel.CONTRIBUTOR})
        user = _make_test_user(permissions=perms)
        assert can_write(user, "catalog") is True

    def test_reader_cannot_write(self):
        perms = PermissionMatrix({"catalog": AccessLevel.READER})
        user = _make_test_user(permissions=perms)
        assert can_write(user, "catalog") is False

    def test_none_cannot_write(self):
        user = _make_test_user(permissions=PermissionMatrix())
        assert can_write(user, "catalog") is False


# ===========================================================================
# TestGetAccessibleModules
# ===========================================================================


class TestGetAccessibleModules:
    def test_super_admin_gets_all(self):
        user = _make_test_user(is_super_admin=True)
        result = get_accessible_modules(user)
        assert set(result) == SEED_KEYS

    def test_mixed_permissions_correct_subset(self):
        perms = PermissionMatrix(
            {"catalog": AccessLevel.READER, "query": AccessLevel.CONTRIBUTOR}
        )
        user = _make_test_user(permissions=perms)
        result = get_accessible_modules(user)
        assert "catalog" in result
        assert "query" in result
        assert "logs" not in result

    def test_empty_permissions_empty_list(self):
        user = _make_test_user(permissions=PermissionMatrix())
        result = get_accessible_modules(user)
        assert result == []

    def test_contributor_level_filter(self):
        perms = PermissionMatrix(
            {"catalog": AccessLevel.READER, "query": AccessLevel.CONTRIBUTOR}
        )
        user = _make_test_user(permissions=perms)
        result = get_accessible_modules(user, AccessLevel.CONTRIBUTOR)
        assert "query" in result
        assert "catalog" not in result


# ===========================================================================
# TestPermissionsToList / TestListToPermissions
# ===========================================================================


class TestPermissionsToList:
    def test_all_modules_represented(self):
        matrix = PermissionMatrix({"catalog": AccessLevel.READER})
        result = permissions_to_list(matrix)
        modules_in_result = {p.module for p in result}
        assert modules_in_result == SEED_KEYS

    def test_values_preserved(self):
        matrix = PermissionMatrix(
            {"catalog": AccessLevel.CONTRIBUTOR, "query": AccessLevel.READER}
        )
        result = permissions_to_list(matrix)
        by_module = {p.module: p.access for p in result}
        assert by_module["catalog"] == AccessLevel.CONTRIBUTOR
        assert by_module["query"] == AccessLevel.READER
        assert by_module["logs"] == AccessLevel.NONE


class TestListToPermissions:
    def test_round_trip(self):
        original = PermissionMatrix(
            {"catalog": AccessLevel.CONTRIBUTOR, "logs": AccessLevel.READER}
        )
        perm_list = permissions_to_list(original)
        rebuilt = list_to_permissions(perm_list)
        for module in SEED_KEYS:
            assert rebuilt.get(module) == original.get(module)

    def test_empty_list_all_none(self):
        result = list_to_permissions([])
        for module in SEED_KEYS:
            assert result.get(module) == AccessLevel.NONE


# ===========================================================================
# TestPermissionMatrix (dict-backed model)
# ===========================================================================


class TestPermissionMatrix:
    def test_serializes_to_flat_object(self):
        matrix = PermissionMatrix({"catalog": AccessLevel.READER})
        assert matrix.model_dump() == {"catalog": AccessLevel.READER}

    def test_absent_module_resolves_to_none(self):
        matrix = PermissionMatrix({})
        assert matrix.get("anything") == AccessLevel.NONE

    def test_default_construction_is_empty(self):
        assert PermissionMatrix().modules() == []

    def test_parses_from_wire_shape(self):
        matrix = PermissionMatrix.model_validate({"catalog": "reader", "query": "none"})
        assert matrix.get("catalog") == AccessLevel.READER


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
        for module in SEED_KEYS:
            assert ANONYMOUS_USER.effective_permissions.get(module) == AccessLevel.CONTRIBUTOR

    def test_not_service_account(self):
        assert ANONYMOUS_USER.is_service_account is False
