"""Unit tests for api/middleware/permissions.py — Permission dependencies."""

from unittest.mock import MagicMock, patch
from uuid import UUID

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from api.middleware.permissions import (
    check_access,
    require_access,
    require_auth,
    require_logs_reader,
    require_catalog_contributor,
    require_catalog_reader,
    require_super_admin,
)
from core.permissions import ANONYMOUS_USER
from models.auth import AccessLevel, CurrentUser, Module, PermissionMatrix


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


def _make_request_with_user(user: CurrentUser | None = None) -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/test",
        "headers": [],
    }
    request = Request(scope)
    if user is not None:
        request.state.user = user
    return request


# ===========================================================================
# TestRequireAuth
# ===========================================================================


class TestRequireAuth:
    @patch("api.middleware.permissions.is_auth_enabled", return_value=False)
    def test_auth_disabled_returns_anonymous(self, _mock):
        request = _make_request_with_user()
        result = require_auth(request)
        assert result.id == ANONYMOUS_USER.id

    @patch("api.middleware.permissions.is_auth_enabled", return_value=True)
    def test_auth_enabled_returns_user(self, _mock):
        user = _make_test_user()
        request = _make_request_with_user(user)
        result = require_auth(request)
        assert result.id == user.id

    @patch("api.middleware.permissions.is_auth_enabled", return_value=True)
    def test_auth_enabled_no_user_raises_401(self, _mock):
        request = _make_request_with_user()  # No user on state
        with pytest.raises(HTTPException) as exc_info:
            require_auth(request)
        assert exc_info.value.status_code == 401


# ===========================================================================
# TestRequireAccess
# ===========================================================================


class TestRequireAccess:
    @patch("api.middleware.permissions.is_auth_enabled", return_value=True)
    @patch("api.middleware.permissions._log_permission_denied")
    def test_sufficient_access_passes(self, _log, _auth):
        perms = PermissionMatrix(catalog=AccessLevel.CONTRIBUTOR)
        user = _make_test_user(permissions=perms)
        request = _make_request_with_user(user)
        dep = require_access(Module.CATALOG, AccessLevel.READER)
        result = dep(request)
        assert result.id == user.id

    @patch("api.middleware.permissions.is_auth_enabled", return_value=True)
    @patch("api.middleware.permissions._log_permission_denied")
    def test_insufficient_access_raises_403(self, _log, _auth):
        perms = PermissionMatrix(catalog=AccessLevel.READER)
        user = _make_test_user(permissions=perms)
        request = _make_request_with_user(user)
        dep = require_access(Module.CATALOG, AccessLevel.CONTRIBUTOR)
        with pytest.raises(HTTPException) as exc_info:
            dep(request)
        assert exc_info.value.status_code == 403

    @patch("api.middleware.permissions.is_auth_enabled", return_value=True)
    def test_super_admin_always_passes(self, _auth):
        user = _make_test_user(is_super_admin=True)
        request = _make_request_with_user(user)
        dep = require_access(Module.CATALOG, AccessLevel.CONTRIBUTOR)
        result = dep(request)
        assert result.id == user.id

    @patch("api.middleware.permissions.is_auth_enabled", return_value=False)
    def test_auth_disabled_returns_anonymous(self, _auth):
        request = _make_request_with_user()
        dep = require_access(Module.CATALOG, AccessLevel.CONTRIBUTOR)
        result = dep(request)
        assert result.id == ANONYMOUS_USER.id


# ===========================================================================
# TestModuleShortcuts
# ===========================================================================


class TestModuleShortcuts:
    @patch("api.middleware.permissions.is_auth_enabled", return_value=True)
    def test_require_catalog_reader(self, _auth):
        perms = PermissionMatrix(catalog=AccessLevel.READER)
        user = _make_test_user(permissions=perms)
        request = _make_request_with_user(user)
        result = require_catalog_reader(request)
        assert result.id == user.id

    @patch("api.middleware.permissions.is_auth_enabled", return_value=True)
    @patch("api.middleware.permissions._log_permission_denied")
    def test_require_catalog_contributor_rejects_reader(self, _log, _auth):
        perms = PermissionMatrix(catalog=AccessLevel.READER)
        user = _make_test_user(permissions=perms)
        request = _make_request_with_user(user)
        with pytest.raises(HTTPException) as exc_info:
            require_catalog_contributor(request)
        assert exc_info.value.status_code == 403

    @patch("api.middleware.permissions.is_auth_enabled", return_value=True)
    def test_require_catalog_contributor_accepts_contributor(self, _auth):
        perms = PermissionMatrix(catalog=AccessLevel.CONTRIBUTOR)
        user = _make_test_user(permissions=perms)
        request = _make_request_with_user(user)
        result = require_catalog_contributor(request)
        assert result.id == user.id

    @patch("api.middleware.permissions.is_auth_enabled", return_value=True)
    @patch("api.middleware.permissions._log_permission_denied")
    def test_require_logs_reader_rejects_none(self, _log, _auth):
        user = _make_test_user(permissions=PermissionMatrix())
        request = _make_request_with_user(user)
        with pytest.raises(HTTPException) as exc_info:
            require_logs_reader(request)
        assert exc_info.value.status_code == 403


# ===========================================================================
# TestRequireSuperAdmin
# ===========================================================================


class TestRequireSuperAdmin:
    @patch("api.middleware.permissions.is_auth_enabled", return_value=True)
    def test_super_admin_passes(self, _auth):
        user = _make_test_user(is_super_admin=True)
        request = _make_request_with_user(user)
        result = require_super_admin(request)
        assert result.is_super_admin is True

    @patch("api.middleware.permissions.is_auth_enabled", return_value=True)
    def test_non_admin_raises_403(self, _auth):
        user = _make_test_user(is_super_admin=False)
        request = _make_request_with_user(user)
        with pytest.raises(HTTPException) as exc_info:
            require_super_admin(request)
        assert exc_info.value.status_code == 403

    @patch("api.middleware.permissions.is_auth_enabled", return_value=False)
    def test_auth_disabled_returns_anonymous(self, _auth):
        request = _make_request_with_user()
        result = require_super_admin(request)
        assert result.id == ANONYMOUS_USER.id


# ===========================================================================
# TestCheckAccess
# ===========================================================================


class TestCheckAccess:
    @patch("api.middleware.permissions.is_auth_enabled", return_value=False)
    def test_auth_disabled_always_true(self, _auth):
        user = _make_test_user(permissions=PermissionMatrix())
        assert check_access(user, Module.CATALOG, AccessLevel.CONTRIBUTOR) is True

    @patch("api.middleware.permissions.is_auth_enabled", return_value=True)
    def test_auth_enabled_checks_permissions(self, _auth):
        perms = PermissionMatrix(catalog=AccessLevel.READER)
        user = _make_test_user(permissions=perms)
        assert check_access(user, Module.CATALOG, AccessLevel.READER) is True
        assert check_access(user, Module.CATALOG, AccessLevel.CONTRIBUTOR) is False
