"""API-boundary behaviour for the module:action vocabulary (CAT-195, ADR 0001).

- require_permission("module:action"): route-guard form of authorize();
  malformed guards fail when the route is defined, denials are 403.
- resolve_requested_permission(): client-supplied strings; malformed or
  unknown permissions are 400 with a generic message.
- POST /modules validates declared actions (422 via request validation).
- The access_level enum migration that lets 'admin' be stored.
"""

from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from api.middleware.permissions import (
    require_access,
    require_permission,
    resolve_requested_permission,
)
from api.routes import modules as modules_route
from core.module_registry import SEED_MODULES, ModuleDef, ModuleRegistry, ProtectedModuleError
from core.permissions import ANONYMOUS_USER, ParsedPermission
from models.auth import AccessLevel, CurrentUser, PermissionMatrix

REPO_ROOT = Path(__file__).resolve().parents[2]
PIPELINES = ModuleDef(key="pipelines", display_name="Pipelines", actions=("read", "run", "manage"))


class FakeRepository:
    def __init__(self, modules=None):
        self.modules = list(modules if modules is not None else [*SEED_MODULES, PIPELINES])

    def list_modules(self):
        return list(self.modules)

    def upsert_module(self, module):
        existing = next((m for m in self.modules if m.key == module.key), None)
        if existing is not None and existing.is_protected:
            raise ProtectedModuleError(module.key)
        self.modules = [m for m in self.modules if m.key != module.key] + [module]
        return module


@pytest.fixture
def registry():
    reg = ModuleRegistry(repository=FakeRepository())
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


def _request(user: CurrentUser | None) -> Request:
    request = Request({"type": "http", "method": "GET", "path": "/t", "headers": []})
    if user is not None:
        request.state.user = user
    return request


# ===========================================================================
# require_permission
# ===========================================================================


@patch("api.middleware.permissions.is_auth_enabled", return_value=True)
@patch("api.middleware.permissions._log_permission_denied")
class TestRequirePermission:
    def test_granted_passes(self, _log, _auth, registry):
        user = _user({"catalog": AccessLevel.CONTRIBUTOR})
        assert require_permission("catalog:write")(_request(user)).id == user.id
        _log.assert_not_called()

    def test_denied_is_403_and_audited(self, _log, _auth, registry):
        user = _user({"catalog": AccessLevel.CONTRIBUTOR})
        with pytest.raises(HTTPException) as exc:
            require_permission("catalog:manage")(_request(user))
        assert exc.value.status_code == 403
        assert "catalog:manage" in exc.value.detail
        _log.assert_called_once()
        _user_arg, module, level, _req = _log.call_args.args
        assert module == "catalog"
        assert level is AccessLevel.ADMIN

    def test_custom_action_resolves_from_registry(self, _log, _auth, registry):
        user = _user({"pipelines": AccessLevel.CONTRIBUTOR})
        assert require_permission("pipelines:run")(_request(user)).id == user.id
        with pytest.raises(HTTPException) as exc:
            require_permission("pipelines:manage")(_request(user))
        assert exc.value.status_code == 403

    def test_undeclared_action_is_403(self, _log, _auth, registry):
        user = _user({"catalog": AccessLevel.ADMIN})
        with pytest.raises(HTTPException) as exc:
            require_permission("catalog:run")(_request(user))
        assert exc.value.status_code == 403

    def test_unknown_module_is_403(self, _log, _auth, registry):
        user = _user({"ghost": AccessLevel.ADMIN})
        with pytest.raises(HTTPException) as exc:
            require_permission("ghost:read")(_request(user))
        assert exc.value.status_code == 403

    def test_super_admin_passes(self, _log, _auth, registry):
        user = _user(is_super_admin=True)
        assert require_permission("ghost:read")(_request(user)).id == user.id

    def test_unauthenticated_is_401(self, _log, _auth, registry):
        with pytest.raises(HTTPException) as exc:
            require_permission("catalog:read")(_request(None))
        assert exc.value.status_code == 401

    def test_denial_detail_does_not_leak_grants(self, _log, _auth, registry):
        user = _user({"catalog": AccessLevel.READER, "query": AccessLevel.ADMIN})
        with pytest.raises(HTTPException) as exc:
            require_permission("catalog:write")(_request(user))
        assert "reader" not in exc.value.detail
        assert "query" not in exc.value.detail


class TestRequirePermissionDefinition:
    @pytest.mark.parametrize("permission", ["catalog", "catalog:*", "Catalog:read", ""])
    def test_malformed_guard_fails_at_definition(self, permission):
        with pytest.raises(ValueError):
            require_permission(permission)

    @patch("api.middleware.permissions.is_auth_enabled", return_value=False)
    def test_auth_disabled_returns_anonymous(self, _auth):
        assert require_permission("catalog:manage")(_request(None)).id == ANONYMOUS_USER.id


@patch("api.middleware.permissions.is_auth_enabled", return_value=True)
@patch("api.middleware.permissions._log_permission_denied")
class TestRequireAccessAdminLevel:
    def test_admin_level_guard(self, _log, _auth, registry):
        dep = require_access("catalog", AccessLevel.ADMIN)
        assert dep(_request(_user({"catalog": AccessLevel.ADMIN}))) is not None
        with pytest.raises(HTTPException) as exc:
            dep(_request(_user({"catalog": AccessLevel.CONTRIBUTOR})))
        assert exc.value.status_code == 403

    def test_admin_grant_passes_existing_guards(self, _log, _auth, registry):
        user = _user({"catalog": AccessLevel.ADMIN})
        for level in (AccessLevel.READER, AccessLevel.CONTRIBUTOR):
            assert require_access("catalog", level)(_request(user)).id == user.id


# ===========================================================================
# resolve_requested_permission — client-supplied strings
# ===========================================================================


class TestResolveRequestedPermission:
    def test_known_permission(self, registry):
        assert resolve_requested_permission("pipelines:run") == ParsedPermission("pipelines", "run")

    @pytest.mark.parametrize("permission", ["catalog", "catalog:*", "CATALOG:read", "", None, 7])
    def test_malformed_is_400(self, registry, permission):
        with pytest.raises(HTTPException) as exc:
            resolve_requested_permission(permission)
        assert exc.value.status_code == 400

    @pytest.mark.parametrize("permission", ["ghost:read", "catalog:run"])
    def test_unknown_is_400(self, registry, permission):
        with pytest.raises(HTTPException) as exc:
            resolve_requested_permission(permission)
        assert exc.value.status_code == 400

    def test_detail_does_not_echo_input(self, registry):
        probe = "<script>alert(1)</script>:read"
        with pytest.raises(HTTPException) as exc:
            resolve_requested_permission(probe)
        assert probe not in exc.value.detail
        assert "script" not in exc.value.detail


# ===========================================================================
# POST /modules — declared actions are validated at the boundary
# ===========================================================================


@pytest.fixture
def modules_client():
    app = FastAPI()
    app.include_router(modules_route.router)
    reg = ModuleRegistry(repository=FakeRepository(list(SEED_MODULES)))
    with (
        patch("api.middleware.permissions.is_auth_enabled", return_value=False),
        patch.object(modules_route, "get_module_registry", return_value=reg),
    ):
        yield TestClient(app)


class TestModuleRegistrationActions:
    def test_custom_actions_accepted(self, modules_client):
        resp = modules_client.post(
            "/modules",
            json={"key": "pipelines", "display_name": "Pipelines", "actions": ["read", "run", "manage"]},
        )
        assert resp.status_code == 201
        assert resp.json()["actions"] == ["read", "run", "manage"]

    def test_default_actions_when_omitted(self, modules_client):
        resp = modules_client.post("/modules", json={"key": "pipelines", "display_name": "Pipelines"})
        assert resp.status_code == 201
        assert resp.json()["actions"] == ["read", "write", "manage"]

    @pytest.mark.parametrize(
        "actions",
        [[], ["read", "read"], ["read", "Write"], ["read", "run:job"], ["read", "*"], ["read", "admin"], ["read", ""]],
    )
    def test_invalid_actions_rejected_422(self, modules_client, actions):
        resp = modules_client.post(
            "/modules", json={"key": "pipelines", "display_name": "Pipelines", "actions": actions}
        )
        assert resp.status_code == 422


# ===========================================================================
# access_level enum migration
# ===========================================================================

ADD_ADMIN = "ALTER TYPE access_level ADD VALUE IF NOT EXISTS 'admin' AFTER 'contributor'"


class TestAccessLevelMigration:
    @pytest.mark.parametrize(
        "relpath",
        [
            "docker/supabase/init/23-access-level-admin.sql",
            "docker/supabase/migrations/add_access_level_admin.sql",
        ],
    )
    def test_adds_admin_after_contributor_idempotently(self, relpath):
        sql = (REPO_ROOT / relpath).read_text()
        assert ADD_ADMIN in sql

    def test_init_slot_is_unique(self):
        init = REPO_ROOT / "docker/supabase/init"
        assert [p.name for p in init.glob("23-*.sql")] == ["23-access-level-admin.sql"]

    def test_python_enum_matches_sql_order(self):
        # SQL enum order after the migration: none, reader, contributor, admin.
        assert [level.value for level in sorted(AccessLevel)] == ["none", "reader", "contributor", "admin"]
