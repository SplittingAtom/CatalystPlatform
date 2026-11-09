"""Unit tests for models/auth.py — Auth Pydantic models."""

from uuid import UUID

import pytest
from pydantic import ValidationError

from models.auth import (
    MAX_PERSONAL_KEYS_PER_USER,
    PASSWORD_MIN_LENGTH,
    PERSONAL_KEY_MAX_EXPIRATION_DAYS,
    AccessLevel,
    ChangePasswordRequest,
    CurrentUser,
    GroupCreate,
    GroupUpdate,
    Permission,
    PermissionMatrix,
    RoleCreate,
    RoleUpdate,
    SetPasswordRequest,
    UserApiKeyCreate,
    UserCreate,
    UserUpdate,
)


# ===========================================================================
# TestAccessLevel
# ===========================================================================


class TestAccessLevel:
    def test_contributor_gt_reader(self):
        assert AccessLevel.CONTRIBUTOR > AccessLevel.READER

    def test_reader_gt_none(self):
        assert AccessLevel.READER > AccessLevel.NONE

    def test_contributor_gt_none(self):
        assert AccessLevel.CONTRIBUTOR > AccessLevel.NONE

    def test_equality(self):
        assert AccessLevel.READER == AccessLevel.READER
        assert AccessLevel.NONE == AccessLevel.NONE

    def test_ge(self):
        assert AccessLevel.CONTRIBUTOR >= AccessLevel.READER
        assert AccessLevel.READER >= AccessLevel.READER

    def test_le(self):
        assert AccessLevel.READER <= AccessLevel.CONTRIBUTOR
        assert AccessLevel.NONE <= AccessLevel.NONE

    def test_lt(self):
        assert AccessLevel.NONE < AccessLevel.READER
        assert AccessLevel.READER < AccessLevel.CONTRIBUTOR

    def test_not_gt_when_equal(self):
        assert not (AccessLevel.READER > AccessLevel.READER)

    def test_not_lt_when_equal(self):
        assert not (AccessLevel.READER < AccessLevel.READER)


# ===========================================================================
# TestPermissionMatrix
# ===========================================================================


class TestPermissionMatrix:
    def test_default_values_are_none(self):
        matrix = PermissionMatrix()
        for module in ("catalog", "query", "anything_else"):
            assert matrix.get(module) == AccessLevel.NONE

    def test_get_returns_correct_level(self):
        matrix = PermissionMatrix({"catalog": AccessLevel.CONTRIBUTOR})
        assert matrix.get("catalog") == AccessLevel.CONTRIBUTOR
        assert matrix.get("query") == AccessLevel.NONE

    def test_has_access_true(self):
        matrix = PermissionMatrix({"catalog": AccessLevel.CONTRIBUTOR})
        assert matrix.has_access("catalog", AccessLevel.READER) is True
        assert matrix.has_access("catalog", AccessLevel.CONTRIBUTOR) is True

    def test_has_access_false(self):
        matrix = PermissionMatrix({"catalog": AccessLevel.READER})
        assert matrix.has_access("catalog", AccessLevel.CONTRIBUTOR) is False

    def test_has_access_none(self):
        matrix = PermissionMatrix()
        assert matrix.has_access("catalog", AccessLevel.READER) is False

    def test_mixed_levels(self):
        matrix = PermissionMatrix(
            {
                "catalog": AccessLevel.CONTRIBUTOR,
                "query": AccessLevel.READER,
                "logs": AccessLevel.NONE,
            }
        )
        assert matrix.get("catalog") == AccessLevel.CONTRIBUTOR
        assert matrix.get("query") == AccessLevel.READER
        assert matrix.get("logs") == AccessLevel.NONE

    def test_serializes_to_flat_object(self):
        matrix = PermissionMatrix({"catalog": AccessLevel.READER})
        assert matrix.model_dump() == {"catalog": AccessLevel.READER}


# ===========================================================================
# TestCurrentUser
# ===========================================================================


class TestCurrentUser:
    def test_minimal_construction(self):
        user = CurrentUser(
            id=UUID("11111111-1111-1111-1111-111111111111"),
            email="test@example.com",
            is_super_admin=False,
            effective_permissions=PermissionMatrix(),
        )
        assert user.email == "test@example.com"
        assert user.is_super_admin is False

    def test_is_service_account_defaults_false(self):
        user = CurrentUser(
            id=UUID("11111111-1111-1111-1111-111111111111"),
            email="test@example.com",
            is_super_admin=False,
            effective_permissions=PermissionMatrix(),
        )
        assert user.is_service_account is False

    def test_optional_fields(self):
        user = CurrentUser(
            id=UUID("11111111-1111-1111-1111-111111111111"),
            email="test@example.com",
            is_super_admin=False,
            effective_permissions=PermissionMatrix(),
        )
        assert user.supabase_id is None
        assert user.display_name is None
        assert user.role is None
        assert user.groups == []


# ===========================================================================
# TestRoleCreate / TestRoleUpdate
# ===========================================================================


class TestRoleCreate:
    def test_valid_creation(self):
        role = RoleCreate(name="Test Role")
        assert role.name == "Test Role"
        assert role.is_default is False
        assert role.permissions == []

    def test_name_too_short(self):
        with pytest.raises(ValidationError):
            RoleCreate(name="a")

    def test_name_too_long(self):
        with pytest.raises(ValidationError):
            RoleCreate(name="x" * 101)

    def test_with_permissions(self):
        perms = [Permission(module="catalog", access=AccessLevel.READER)]
        role = RoleCreate(name="Reader", permissions=perms)
        assert len(role.permissions) == 1


class TestRoleUpdate:
    def test_all_optional(self):
        update = RoleUpdate()
        assert update.name is None
        assert update.description is None
        assert update.is_default is None
        assert update.permissions is None

    def test_name_validation(self):
        with pytest.raises(ValidationError):
            RoleUpdate(name="a")


# ===========================================================================
# TestUserCreate / TestUserUpdate
# ===========================================================================


class TestUserCreate:
    def test_valid_creation(self):
        user = UserCreate(email="test@example.com")
        assert user.email == "test@example.com"
        assert user.is_super_admin is False
        assert user.group_ids == []

    def test_invalid_email(self):
        with pytest.raises(ValidationError):
            UserCreate(email="not-an-email")

    def test_with_options(self):
        uid = UUID("22222222-2222-2222-2222-222222222222")
        user = UserCreate(
            email="admin@example.com",
            is_super_admin=True,
            group_ids=[uid],
        )
        assert user.is_super_admin is True
        assert user.group_ids == [uid]


class TestUserUpdate:
    def test_all_optional(self):
        update = UserUpdate()
        assert update.email is None
        assert update.is_super_admin is None
        assert update.group_ids is None

    def test_email_validation(self):
        with pytest.raises(ValidationError):
            UserUpdate(email="bad")


# ===========================================================================
# TestGroupCreate / TestGroupUpdate
# ===========================================================================


class TestGroupCreate:
    def test_valid_creation(self):
        group = GroupCreate(name="Engineers")
        assert group.name == "Engineers"
        assert group.role_id is None
        assert group.permissions == []
        assert group.user_ids == []

    def test_name_too_short(self):
        with pytest.raises(ValidationError):
            GroupCreate(name="a")

    def test_with_role_and_permissions(self):
        uid = UUID("33333333-3333-3333-3333-333333333333")
        perms = [Permission(module="catalog", access=AccessLevel.READER)]
        group = GroupCreate(name="Team", role_id=uid, permissions=perms)
        assert group.role_id == uid
        assert len(group.permissions) == 1


class TestGroupUpdate:
    def test_all_optional(self):
        update = GroupUpdate()
        assert update.name is None
        assert update.role_id is None
        assert update.permissions is None
        assert update.user_ids is None

    def test_name_validation(self):
        with pytest.raises(ValidationError):
            GroupUpdate(name="a")


# ===========================================================================
# TestPersonalApiKeyModels
# ===========================================================================


class TestPersonalApiKeyConstants:
    def test_max_keys_per_user(self):
        assert MAX_PERSONAL_KEYS_PER_USER == 20

    def test_max_expiration_days(self):
        assert PERSONAL_KEY_MAX_EXPIRATION_DAYS == 365


class TestUserApiKeyCreate:
    def test_default_expires_in_days(self):
        key = UserApiKeyCreate(name="My Key")
        assert key.expires_in_days == 7

    @pytest.mark.parametrize("days", [1, 7, 14, 30, 180, 365])
    def test_valid_expires_in_days(self, days):
        key = UserApiKeyCreate(name="My Key", expires_in_days=days)
        assert key.expires_in_days == days

    def test_expires_in_days_none_means_never(self):
        key = UserApiKeyCreate(name="My Key", expires_in_days=None)
        assert key.expires_in_days is None

    def test_expires_in_days_too_high(self):
        with pytest.raises(ValidationError):
            UserApiKeyCreate(name="My Key", expires_in_days=366)

    def test_expires_in_days_too_low(self):
        with pytest.raises(ValidationError):
            UserApiKeyCreate(name="My Key", expires_in_days=0)

    def test_name_validation_min(self):
        with pytest.raises(ValidationError):
            UserApiKeyCreate(name="a")

    def test_name_validation_pattern(self):
        key = UserApiKeyCreate(name="My Key-1_test")
        assert key.name == "My Key-1_test"


# ===========================================================================
# TestPasswordPolicy
# ===========================================================================


class TestPasswordPolicy:
    def test_min_length_constant(self):
        assert PASSWORD_MIN_LENGTH == 12

    def test_set_password_accepts_min_length(self):
        req = SetPasswordRequest(password="a" * PASSWORD_MIN_LENGTH)
        assert req.password == "a" * PASSWORD_MIN_LENGTH

    def test_set_password_rejects_below_min_length(self):
        with pytest.raises(ValidationError):
            SetPasswordRequest(password="a" * (PASSWORD_MIN_LENGTH - 1))

    def test_set_password_rejects_legacy_six_char(self):
        with pytest.raises(ValidationError):
            SetPasswordRequest(password="abc123")

    def test_change_password_accepts_min_length_new_password(self):
        req = ChangePasswordRequest(
            current_password="x",
            new_password="b" * PASSWORD_MIN_LENGTH,
        )
        assert req.new_password == "b" * PASSWORD_MIN_LENGTH

    def test_change_password_rejects_short_new_password(self):
        with pytest.raises(ValidationError):
            ChangePasswordRequest(
                current_password="x",
                new_password="b" * (PASSWORD_MIN_LENGTH - 1),
            )

    def test_change_password_current_password_not_length_checked(self):
        # Grace path: users with legacy short passwords must be able to
        # submit them as current_password when upgrading to a longer one.
        req = ChangePasswordRequest(
            current_password="abc123",
            new_password="c" * PASSWORD_MIN_LENGTH,
        )
        assert req.current_password == "abc123"
