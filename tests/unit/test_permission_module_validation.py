"""Unit tests for module-key validation at the permission write boundaries.

Grants may only name modules present in the registry. Without this check an
unknown key sails past Pydantic (which validates only the key shape) and dies
on the fk_*_module constraint as an unhandled 500.
"""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import groups as groups_route
from api.routes import roles as roles_route
from api.routes import service_accounts as sa_route
from core.module_registry import ModuleRegistry
from models.auth import Role


def _make_role(**overrides) -> Role:
    now = datetime.now(timezone.utc)
    defaults = dict(
        id=uuid4(),
        name="test-role",
        is_default=False,
        permissions=[],
        created_at=now,
        updated_at=now,
    )
    return Role(**{**defaults, **overrides})


@pytest.fixture
def env():
    """Client with anonymous super-admin auth, seed-only registry, mock repos."""
    app = FastAPI()
    app.include_router(roles_route.router)
    app.include_router(groups_route.router)
    app.include_router(sa_route.router)

    repo = MagicMock()
    repo.get_all_roles.return_value = []
    repo.create_role.return_value = _make_role()
    repo.update_role.return_value = _make_role()
    repo.get_role.return_value = _make_role()

    with (
        patch("api.middleware.permissions.is_auth_enabled", return_value=False),
        patch(
            "core.module_registry.get_module_registry",
            return_value=ModuleRegistry(repository=None),  # serves seed modules
        ),
        patch.object(roles_route, "_get_auth_repository", return_value=repo),
        patch.object(groups_route, "_get_auth_repository", return_value=repo),
        patch.object(sa_route, "_get_auth_repository", return_value=repo),
    ):
        yield TestClient(app), repo


BAD_PERMS = [{"module": "not_a_module", "access": "reader"}]
GOOD_PERMS = [{"module": "catalog", "access": "reader"}]


class TestRoleWriteBoundaries:
    def test_create_role_unknown_module_returns_422(self, env):
        client, repo = env
        resp = client.post("/roles", json={"name": "analysts", "permissions": BAD_PERMS})
        assert resp.status_code == 422
        assert "not_a_module" in resp.json()["detail"]
        repo.create_role.assert_not_called()

    def test_update_role_unknown_module_returns_422(self, env):
        client, repo = env
        resp = client.put(f"/roles/{uuid4()}", json={"permissions": BAD_PERMS})
        assert resp.status_code == 422
        repo.update_role.assert_not_called()

    def test_create_role_registered_module_passes(self, env):
        client, repo = env
        resp = client.post("/roles", json={"name": "analysts", "permissions": GOOD_PERMS})
        assert resp.status_code == 200
        repo.create_role.assert_called_once()


class TestGroupWriteBoundaries:
    def test_create_group_unknown_module_returns_422(self, env):
        client, repo = env
        resp = client.post("/groups", json={"name": "analysts", "permissions": BAD_PERMS})
        assert resp.status_code == 422
        assert "not_a_module" in resp.json()["detail"]
        repo.create_group.assert_not_called()

    def test_update_group_unknown_module_returns_422(self, env):
        client, repo = env
        resp = client.put(f"/groups/{uuid4()}", json={"permissions": BAD_PERMS})
        assert resp.status_code == 422
        repo.update_group.assert_not_called()


class TestServiceAccountWriteBoundaries:
    def test_create_service_account_unknown_module_returns_422(self, env):
        client, repo = env
        resp = client.post(
            "/service-accounts",
            json={"name": "ingest-bot", "permissions": BAD_PERMS},
        )
        assert resp.status_code == 422
        assert "not_a_module" in resp.json()["detail"]
        repo.create_service_account.assert_not_called()

    def test_update_service_account_unknown_module_returns_422(self, env):
        client, repo = env
        resp = client.put(
            f"/service-accounts/{uuid4()}",
            json={"permissions": BAD_PERMS},
        )
        assert resp.status_code == 422
        repo.update_service_account.assert_not_called()
