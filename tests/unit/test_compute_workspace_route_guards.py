"""Unit tests for the module-permission guards in compute_admin and workspaces routes.

Regression coverage for the PermissionMatrix RootModel migration: the guards
must read access levels via the permission helpers, not attribute access on
the matrix (getattr on a RootModel silently returns None for every module).
"""

from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import HTTPException

from api.routes.compute_admin import _require_read, _require_write
from api.routes.workspaces import _require_module_edit, _require_module_read
from core.module_registry import SEED_MODULES
from models.auth import AccessLevel, CurrentUser, PermissionMatrix

SEED_KEYS = frozenset(m.key for m in SEED_MODULES)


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


@pytest.fixture(autouse=True)
def _seed_registry():
    """Pin the module registry to the seed list so tests never touch the DB."""
    with patch(
        "core.permissions._registry_module_keys", return_value=SEED_KEYS
    ):
        yield


# ===========================================================================
# TestComputeAdminGuards
# ===========================================================================


class TestComputeAdminGuards:
    def test_reader_grant_passes_require_read(self):
        user = _make_test_user(
            permissions=PermissionMatrix({"compute": AccessLevel.READER})
        )
        _require_read(user)  # Must not raise

    def test_contributor_grant_passes_require_write(self):
        user = _make_test_user(
            permissions=PermissionMatrix({"compute": AccessLevel.CONTRIBUTOR})
        )
        _require_write(user)  # Must not raise

    def test_reader_grant_fails_require_write(self):
        user = _make_test_user(
            permissions=PermissionMatrix({"compute": AccessLevel.READER})
        )
        with pytest.raises(HTTPException) as exc_info:
            _require_write(user)
        assert exc_info.value.status_code == 403

    def test_no_grant_fails_require_read(self):
        user = _make_test_user(permissions=PermissionMatrix())
        with pytest.raises(HTTPException) as exc_info:
            _require_read(user)
        assert exc_info.value.status_code == 403

    def test_super_admin_passes_both(self):
        user = _make_test_user(is_super_admin=True)
        _require_read(user)
        _require_write(user)

    def test_grant_on_other_module_fails_require_read(self):
        user = _make_test_user(
            permissions=PermissionMatrix({"workspaces": AccessLevel.CONTRIBUTOR})
        )
        with pytest.raises(HTTPException) as exc_info:
            _require_read(user)
        assert exc_info.value.status_code == 403


# ===========================================================================
# TestWorkspacesGuards
# ===========================================================================


class TestWorkspacesGuards:
    def test_reader_grant_passes_module_read(self):
        user = _make_test_user(
            permissions=PermissionMatrix({"workspaces": AccessLevel.READER})
        )
        _require_module_read(user)  # Must not raise

    def test_contributor_grant_passes_module_edit(self):
        user = _make_test_user(
            permissions=PermissionMatrix({"workspaces": AccessLevel.CONTRIBUTOR})
        )
        _require_module_edit(user)  # Must not raise

    def test_reader_grant_fails_module_edit(self):
        user = _make_test_user(
            permissions=PermissionMatrix({"workspaces": AccessLevel.READER})
        )
        with pytest.raises(HTTPException) as exc_info:
            _require_module_edit(user)
        assert exc_info.value.status_code == 403

    def test_no_grant_fails_module_read(self):
        user = _make_test_user(permissions=PermissionMatrix())
        with pytest.raises(HTTPException) as exc_info:
            _require_module_read(user)
        assert exc_info.value.status_code == 403

    def test_super_admin_passes_both(self):
        user = _make_test_user(is_super_admin=True)
        _require_module_read(user)
        _require_module_edit(user)

    def test_grant_on_other_module_fails_module_read(self):
        user = _make_test_user(
            permissions=PermissionMatrix({"compute": AccessLevel.CONTRIBUTOR})
        )
        with pytest.raises(HTTPException) as exc_info:
            _require_module_read(user)
        assert exc_info.value.status_code == 403
