"""Unit tests for the module:action permission vocabulary (CAT-195, ADR 0001).

Covers parse_permission, action tiers, registry-resolved bundles,
authorize() for every bundle, fail-closed handling (malformed strings,
unknown modules, undeclared actions), the super-admin bypass, the GBAC
max-merge feeding authorize(), and has_access() parity with authorize().
"""

from datetime import datetime, timezone
from unittest.mock import patch
from uuid import UUID

import pytest

from core.module_registry import DEFAULT_ACTIONS, SEED_MODULES, ModuleDef, ModuleRegistry
from core.permissions import (
    InvalidPermissionError,
    ParsedPermission,
    action_tier,
    authorize,
    bundle_actions,
    calculate_effective_permissions,
    has_access,
    parse_permission,
    resolve_bundle,
)
from models.auth import AccessLevel, CurrentUser, Permission, PermissionMatrix, Role


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

# A runtime-registered module with a non-default action set.
PIPELINES = ModuleDef(
    key="pipelines",
    display_name="Pipelines",
    actions=("read", "run", "publish", "manage"),
)
# A runtime-registered module that declares no "write" and no "manage".
VIEWER_ONLY = ModuleDef(key="viewer_only", display_name="Viewer", actions=("read", "run"))


class FakeRepository:
    def __init__(self, modules):
        self.modules = list(modules)

    def list_modules(self):
        return list(self.modules)

    def upsert_module(self, module):  # pragma: no cover - unused here
        raise NotImplementedError


@pytest.fixture
def registry():
    """Patch the shared registry with seeds + two custom-action modules."""
    reg = ModuleRegistry(repository=FakeRepository([*SEED_MODULES, PIPELINES, VIEWER_ONLY]))
    with patch("core.module_registry.get_module_registry", return_value=reg):
        yield reg


def _user(permissions=None, *, is_super_admin=False) -> CurrentUser:
    return CurrentUser(
        id=UUID("11111111-1111-1111-1111-111111111111"),
        supabase_id=None,
        email="test@example.com",
        display_name="Test",
        role=None,
        groups=[],
        is_super_admin=is_super_admin,
        effective_permissions=PermissionMatrix(permissions or {}),
        is_service_account=False,
    )


def _role(permissions: list[Permission]) -> Role:
    now = datetime.now(timezone.utc)
    return Role(
        id=UUID("22222222-2222-2222-2222-222222222222"),
        name="test-role",
        is_default=False,
        permissions=permissions,
        created_at=now,
        updated_at=now,
    )


LEVELS = [AccessLevel.NONE, AccessLevel.READER, AccessLevel.CONTRIBUTOR, AccessLevel.ADMIN]


# ===========================================================================
# AccessLevel ordering (admin ranks above contributor)
# ===========================================================================


class TestAccessLevelAdmin:
    def test_admin_value(self):
        assert AccessLevel.ADMIN.value == "admin"
        assert AccessLevel("admin") is AccessLevel.ADMIN

    def test_total_order(self):
        assert sorted(reversed(LEVELS)) == LEVELS

    @pytest.mark.parametrize("lower", [AccessLevel.NONE, AccessLevel.READER, AccessLevel.CONTRIBUTOR])
    def test_admin_outranks_every_other_level(self, lower):
        assert AccessLevel.ADMIN > lower
        assert AccessLevel.ADMIN >= lower
        assert lower < AccessLevel.ADMIN
        assert lower <= AccessLevel.ADMIN
        assert not (AccessLevel.ADMIN <= lower)

    def test_existing_order_unchanged(self):
        assert AccessLevel.NONE < AccessLevel.READER < AccessLevel.CONTRIBUTOR
        assert max(AccessLevel.READER, AccessLevel.CONTRIBUTOR) is AccessLevel.CONTRIBUTOR

    def test_max_picks_admin(self):
        assert max(LEVELS) is AccessLevel.ADMIN

    def test_matrix_admin_satisfies_lower_requirements(self):
        matrix = PermissionMatrix({"catalog": AccessLevel.ADMIN})
        for level in LEVELS:
            assert matrix.has_access("catalog", level) is True

    def test_matrix_contributor_does_not_satisfy_admin(self):
        matrix = PermissionMatrix({"catalog": AccessLevel.CONTRIBUTOR})
        assert matrix.has_access("catalog", AccessLevel.ADMIN) is False

    def test_matrix_parses_admin_from_wire(self):
        matrix = PermissionMatrix.model_validate({"catalog": "admin"})
        assert matrix.get("catalog") is AccessLevel.ADMIN
        assert matrix.model_dump(mode="json") == {"catalog": "admin"}


# ===========================================================================
# parse_permission — the module:action grammar
# ===========================================================================


class TestParsePermission:
    @pytest.mark.parametrize(
        "permission, module, action",
        [
            ("catalog:read", "catalog", "read"),
            ("user_management:manage", "user_management", "manage"),
            ("demo_v2:run_job", "demo_v2", "run_job"),
            ("ab:x", "ab", "x"),
        ],
    )
    def test_valid(self, permission, module, action):
        parsed = parse_permission(permission)
        assert parsed == ParsedPermission(module=module, action=action)
        assert str(parsed) == permission

    @pytest.mark.parametrize(
        "permission",
        [
            "",
            "catalog",
            "catalog:",
            ":read",
            "catalog:read:extra",
            "catalog::read",
            "Catalog:read",
            "catalog:Read",
            "catalog:*",
            "*:read",
            "catalog: read",
            " catalog:read",
            "catalog:read ",
            "catalog:read\n",
            "cat-alog:read",
            "catalog:re-ad",
            "c:read",  # module keys need 2+ characters
            "catalog:1read",
            "catalog:" + "a" * 33,  # action longer than 32 characters
            "a" * 65 + ":read",  # module longer than 64 characters
        ],
    )
    def test_malformed(self, permission):
        with pytest.raises(InvalidPermissionError):
            parse_permission(permission)

    @pytest.mark.parametrize("value", [None, 42, b"catalog:read", ("catalog", "read")])
    def test_non_string_is_malformed(self, value):
        with pytest.raises(InvalidPermissionError):
            parse_permission(value)

    def test_error_is_value_error(self):
        assert issubclass(InvalidPermissionError, ValueError)

    def test_error_does_not_echo_input(self):
        secret_like = "sk_live_abcdef0123456789"
        with pytest.raises(InvalidPermissionError) as exc:
            parse_permission(secret_like)
        assert secret_like not in str(exc.value)

    def test_parsed_is_immutable(self):
        parsed = parse_permission("catalog:read")
        with pytest.raises(Exception):
            parsed.module = "query"  # type: ignore[misc]


# ===========================================================================
# action_tier and bundles
# ===========================================================================


class TestActionTier:
    def test_read_is_reader_tier(self):
        assert action_tier("read") is AccessLevel.READER

    def test_manage_is_admin_tier(self):
        assert action_tier("manage") is AccessLevel.ADMIN

    @pytest.mark.parametrize("action", ["write", "run", "publish", "delete"])
    def test_other_actions_are_contributor_tier(self, action):
        assert action_tier(action) is AccessLevel.CONTRIBUTOR


class TestBundles:
    @pytest.mark.parametrize(
        "level, expected",
        [
            (AccessLevel.NONE, frozenset()),
            (AccessLevel.READER, frozenset({"read"})),
            (AccessLevel.CONTRIBUTOR, frozenset({"read", "write"})),
            (AccessLevel.ADMIN, frozenset({"read", "write", "manage"})),
        ],
    )
    def test_default_action_bundles(self, level, expected):
        assert bundle_actions(DEFAULT_ACTIONS, level) == expected

    def test_bundles_are_nested(self):
        bundles = [bundle_actions(DEFAULT_ACTIONS, level) for level in LEVELS]
        for lower, higher in zip(bundles, bundles[1:]):
            assert lower <= higher

    def test_custom_action_bundles(self):
        assert bundle_actions(PIPELINES.actions, AccessLevel.READER) == {"read"}
        assert bundle_actions(PIPELINES.actions, AccessLevel.CONTRIBUTOR) == {"read", "run", "publish"}
        assert bundle_actions(PIPELINES.actions, AccessLevel.ADMIN) == set(PIPELINES.actions)

    def test_bundle_never_contains_undeclared_actions(self):
        assert bundle_actions(("read",), AccessLevel.ADMIN) == {"read"}

    def test_bundle_is_frozenset(self):
        assert isinstance(bundle_actions(DEFAULT_ACTIONS, AccessLevel.ADMIN), frozenset)

    def test_resolve_bundle_from_registry(self, registry):
        assert resolve_bundle("catalog", AccessLevel.CONTRIBUTOR) == {"read", "write"}
        assert resolve_bundle("pipelines", AccessLevel.CONTRIBUTOR) == {"read", "run", "publish"}

    def test_resolve_bundle_every_seed_module(self, registry):
        for module in SEED_MODULES:
            assert resolve_bundle(module.key, AccessLevel.ADMIN) == set(module.actions)

    def test_resolve_bundle_unknown_module_is_empty(self, registry):
        assert resolve_bundle("nope", AccessLevel.ADMIN) == frozenset()


# ===========================================================================
# authorize() — every bundle
# ===========================================================================


class TestAuthorizeBundles:
    @pytest.mark.parametrize(
        "level, allowed",
        [
            (AccessLevel.NONE, set()),
            (AccessLevel.READER, {"read"}),
            (AccessLevel.CONTRIBUTOR, {"read", "write"}),
            (AccessLevel.ADMIN, {"read", "write", "manage"}),
        ],
    )
    def test_default_actions(self, registry, level, allowed):
        user = _user({"catalog": level})
        for action in DEFAULT_ACTIONS:
            assert authorize(user, f"catalog:{action}") is (action in allowed), action

    @pytest.mark.parametrize(
        "level, allowed",
        [
            (AccessLevel.NONE, set()),
            (AccessLevel.READER, {"read"}),
            (AccessLevel.CONTRIBUTOR, {"read", "run", "publish"}),
            (AccessLevel.ADMIN, {"read", "run", "publish", "manage"}),
        ],
    )
    def test_custom_actions_resolve_from_registry(self, registry, level, allowed):
        user = _user({"pipelines": level})
        for action in PIPELINES.actions:
            assert authorize(user, f"pipelines:{action}") is (action in allowed), action

    def test_grant_is_module_scoped(self, registry):
        user = _user({"catalog": AccessLevel.ADMIN})
        assert authorize(user, "catalog:manage") is True
        assert authorize(user, "query:read") is False

    def test_no_grant_denies(self, registry):
        assert authorize(_user(), "catalog:read") is False

    def test_returns_bool(self, registry):
        assert authorize(_user({"catalog": AccessLevel.READER}), "catalog:read") is True


# ===========================================================================
# authorize() — fail closed
# ===========================================================================


class TestAuthorizeFailClosed:
    def test_undeclared_action_denied_even_for_admin(self, registry):
        user = _user({"catalog": AccessLevel.ADMIN})
        assert authorize(user, "catalog:run") is False
        assert authorize(user, "catalog:delete") is False

    def test_undeclared_canonical_action_denied(self, registry):
        # pipelines declares no "write" — asking for it must deny.
        user = _user({"pipelines": AccessLevel.ADMIN})
        assert authorize(user, "pipelines:write") is False

    def test_unknown_module_denied_despite_stale_grant(self, registry):
        user = _user({"ghost": AccessLevel.ADMIN})
        assert authorize(user, "ghost:read") is False

    @pytest.mark.parametrize("permission", ["catalog", "catalog:", "CATALOG:READ", "catalog:*", "", None])
    def test_malformed_denied(self, registry, permission):
        user = _user({"catalog": AccessLevel.ADMIN})
        assert authorize(user, permission) is False

    def test_malformed_denied_for_super_admin(self, registry):
        user = _user(is_super_admin=True)
        assert authorize(user, "catalog") is False
        assert authorize(user, "catalog:*") is False

    def test_registry_outage_serves_seed_actions(self):
        class FailingRepository:
            def list_modules(self):
                raise RuntimeError("db down")

            def upsert_module(self, module):
                raise RuntimeError("db down")

        reg = ModuleRegistry(repository=FailingRepository())
        user = _user({"catalog": AccessLevel.READER, "pipelines": AccessLevel.ADMIN})
        with patch("core.module_registry.get_module_registry", return_value=reg):
            assert authorize(user, "catalog:read") is True
            assert authorize(user, "pipelines:read") is False

    def test_never_raises(self, registry):
        assert authorize(_user(), object()) is False  # type: ignore[arg-type]


# ===========================================================================
# authorize() — super admin vs admin
# ===========================================================================


class TestAuthorizeSuperAdmin:
    def test_super_admin_bypasses_missing_grant(self, registry):
        assert authorize(_user(is_super_admin=True), "catalog:manage") is True

    def test_super_admin_bypasses_unknown_module(self, registry):
        assert authorize(_user(is_super_admin=True), "ghost:read") is True

    def test_super_admin_bypasses_undeclared_action(self, registry):
        assert authorize(_user(is_super_admin=True), "catalog:run") is True

    def test_admin_level_is_not_super_admin(self, registry):
        # An admin grant on every module still respects the registry and
        # does not reach unregistered modules or undeclared actions.
        everything = {m.key: AccessLevel.ADMIN for m in SEED_MODULES}
        user = _user(everything)
        assert user.is_super_admin is False
        assert authorize(user, "ghost:read") is False
        assert authorize(user, "catalog:run") is False
        assert authorize(user, "catalog:manage") is True


# ===========================================================================
# authorize() over the GBAC max-merge
# ===========================================================================


class TestAuthorizeMaxMerge:
    def _effective(self, user_perms, group_roles, overrides):
        modules = [m.key for m in (*SEED_MODULES, PIPELINES, VIEWER_ONLY)]
        return calculate_effective_permissions(user_perms, group_roles, overrides, modules=modules)

    def test_group_role_admin_beats_direct_reader(self, registry):
        matrix = self._effective(
            [Permission(module="catalog", access=AccessLevel.READER)],
            [_role([Permission(module="catalog", access=AccessLevel.ADMIN)])],
            [],
        )
        assert matrix.get("catalog") is AccessLevel.ADMIN
        assert authorize(_user(matrix.root), "catalog:manage") is True

    def test_override_admin_beats_group_role_contributor(self, registry):
        matrix = self._effective(
            [],
            [_role([Permission(module="pipelines", access=AccessLevel.CONTRIBUTOR)])],
            [[Permission(module="pipelines", access=AccessLevel.ADMIN)]],
        )
        assert matrix.get("pipelines") is AccessLevel.ADMIN
        assert authorize(_user(matrix.root), "pipelines:manage") is True

    def test_lower_override_does_not_downgrade_admin(self, registry):
        matrix = self._effective(
            [],
            [_role([Permission(module="catalog", access=AccessLevel.ADMIN)])],
            [[Permission(module="catalog", access=AccessLevel.READER)]],
        )
        assert matrix.get("catalog") is AccessLevel.ADMIN

    def test_contributor_everywhere_never_reaches_manage(self, registry):
        matrix = self._effective(
            [Permission(module="catalog", access=AccessLevel.CONTRIBUTOR)],
            [_role([Permission(module="catalog", access=AccessLevel.CONTRIBUTOR)])],
            [[Permission(module="catalog", access=AccessLevel.CONTRIBUTOR)]],
        )
        user = _user(matrix.root)
        assert authorize(user, "catalog:write") is True
        assert authorize(user, "catalog:manage") is False

    def test_super_admin_matrix_unchanged(self):
        # Wire compatibility: the reported super-admin matrix stays contributor.
        matrix = calculate_effective_permissions([], [], [], is_super_admin=True, modules=["catalog"])
        assert matrix.get("catalog") is AccessLevel.CONTRIBUTOR


# ===========================================================================
# has_access() parity with authorize()
# ===========================================================================

CANONICAL_ACTION = {
    AccessLevel.READER: "read",
    AccessLevel.CONTRIBUTOR: "write",
    AccessLevel.ADMIN: "manage",
}


class TestHasAccessParity:
    @pytest.mark.parametrize("granted", LEVELS)
    @pytest.mark.parametrize("required", list(CANONICAL_ACTION))
    def test_matches_authorize_for_every_seed_module(self, registry, granted, required):
        for module in SEED_MODULES:
            if CANONICAL_ACTION[required] not in module.actions:
                continue  # parity holds for the default action set (ADR 0001 §5)
            user = _user({module.key: granted})
            expected = authorize(user, f"{module.key}:{CANONICAL_ACTION[required]}")
            assert has_access(user, module.key, required) is expected
            assert expected is (granted >= required)

    def test_matches_authorize_for_super_admin(self, registry):
        user = _user(is_super_admin=True)
        for required, action in CANONICAL_ACTION.items():
            assert has_access(user, "catalog", required) is authorize(user, f"catalog:{action}") is True

    def test_unknown_module_denied_by_both(self, registry):
        user = _user({"ghost": AccessLevel.ADMIN})
        for required, action in CANONICAL_ACTION.items():
            assert has_access(user, "ghost", required) is False
            assert authorize(user, f"ghost:{action}") is False

    def test_custom_module_level_guard_keeps_working(self, registry):
        # viewer_only declares no "write": a level guard still works (bundle
        # form), while the undeclared action string fails closed.
        user = _user({"viewer_only": AccessLevel.CONTRIBUTOR})
        assert has_access(user, "viewer_only", AccessLevel.CONTRIBUTOR) is True
        assert authorize(user, "viewer_only:run") is True
        assert authorize(user, "viewer_only:write") is False

    def test_admin_level_guard(self, registry):
        assert has_access(_user({"catalog": AccessLevel.ADMIN}), "catalog", AccessLevel.ADMIN) is True
        assert has_access(_user({"catalog": AccessLevel.CONTRIBUTOR}), "catalog", AccessLevel.ADMIN) is False
