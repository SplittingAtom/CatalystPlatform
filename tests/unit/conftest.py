"""Fixtures shared by the unit tests."""

import pytest


@pytest.fixture
def catalog_reader(monkeypatch):
    """Route guards see a signed-in caller with catalog reader access."""
    from types import SimpleNamespace

    from api.middleware import permissions
    from models.auth import AccessLevel, PermissionMatrix

    user = SimpleNamespace(
        id="u1",
        is_super_admin=False,
        effective_permissions=PermissionMatrix({"catalog": AccessLevel.READER}),
    )
    monkeypatch.setattr(permissions, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(permissions, "get_current_user", lambda request: user)
