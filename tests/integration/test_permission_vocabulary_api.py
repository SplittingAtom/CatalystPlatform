"""module:action vocabulary end to end through FastAPI routes (CAT-195).

Grants are resolved with the real GBAC max-merge (calculate_effective_permissions)
from a direct role, group roles and group overrides; the registry is a real
ModuleRegistry over an in-memory repository that also holds a
runtime-registered module with a custom action set. Routes are guarded with
both the existing require_access(module, level) and the new
require_permission("module:action").
"""

from datetime import datetime, timezone
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from api.middleware.permissions import require_access, require_permission
from core.module_registry import SEED_MODULES, ModuleDef, ModuleRegistry
from core.permissions import calculate_effective_permissions
from models.auth import AccessLevel, CurrentUser, Permission, Role

PIPELINES = ModuleDef(
    key="pipelines", display_name="Pipelines", actions=("read", "run", "publish", "manage")
)


class _Repo:
    def __init__(self, modules):
        self.modules = list(modules)

    def list_modules(self):
        return list(self.modules)

    def upsert_module(self, module):
        self.modules = [m for m in self.modules if m.key != module.key] + [module]
        return module


def _role(perms: dict[str, AccessLevel]) -> Role:
    now = datetime.now(timezone.utc)
    return Role(
        id=UUID("22222222-2222-2222-2222-222222222222"),
        name="role",
        is_default=False,
        permissions=[Permission(module=m, access=a) for m, a in perms.items()],
        created_at=now,
        updated_at=now,
    )


def _principal(direct=None, group_roles=(), overrides=(), *, super_admin=False) -> CurrentUser:
    modules = [m.key for m in (*SEED_MODULES, PIPELINES)]
    matrix = calculate_effective_permissions(
        [Permission(module=m, access=a) for m, a in (direct or {}).items()],
        [_role(r) for r in group_roles],
        [[Permission(module=m, access=a) for m, a in o.items()] for o in overrides],
        is_super_admin=super_admin,
        modules=modules,
    )
    return CurrentUser(
        id=UUID("11111111-1111-1111-1111-111111111111"),
        supabase_id=None,
        email="it@example.com",
        display_name="IT",
        role=None,
        groups=[],
        is_super_admin=super_admin,
        effective_permissions=matrix,
        is_service_account=False,
    )


def _app(user: CurrentUser) -> FastAPI:
    app = FastAPI()

    @app.middleware("http")
    async def _inject_user(request: Request, call_next):
        request.state.user = user
        return await call_next(request)

    @app.get("/catalog/legacy-read")
    def legacy_read(_u=Depends(require_access("catalog", AccessLevel.READER))):
        return {"ok": True}

    @app.get("/catalog/legacy-write")
    def legacy_write(_u=Depends(require_access("catalog", AccessLevel.CONTRIBUTOR))):
        return {"ok": True}

    @app.get("/catalog/write")
    def write(_u=Depends(require_permission("catalog:write"))):
        return {"ok": True}

    @app.get("/catalog/manage")
    def manage(_u=Depends(require_permission("catalog:manage"))):
        return {"ok": True}

    @app.get("/pipelines/run")
    def run(_u=Depends(require_permission("pipelines:run"))):
        return {"ok": True}

    @app.get("/pipelines/manage")
    def pipelines_manage(_u=Depends(require_permission("pipelines:manage"))):
        return {"ok": True}

    @app.get("/catalog/typo")
    def typo(_u=Depends(require_permission("catalog:wirte"))):
        return {"ok": True}

    return app


@pytest.fixture(autouse=True)
def _env():
    registry = ModuleRegistry(repository=_Repo([*SEED_MODULES, PIPELINES]))
    with (
        patch("core.module_registry.get_module_registry", return_value=registry),
        patch("api.middleware.permissions.is_auth_enabled", return_value=True),
        patch("api.middleware.permissions._log_permission_denied"),
    ):
        yield


ROUTES = [
    "/catalog/legacy-read",
    "/catalog/legacy-write",
    "/catalog/write",
    "/catalog/manage",
    "/pipelines/run",
    "/pipelines/manage",
    "/catalog/typo",
]


def _statuses(user: CurrentUser) -> dict[str, int]:
    client = TestClient(_app(user))
    return {route: client.get(route).status_code for route in ROUTES}


class TestBundlesThroughRoutes:
    def test_reader_via_group_role(self):
        user = _principal(group_roles=[{"catalog": AccessLevel.READER}])
        assert _statuses(user) == {
            "/catalog/legacy-read": 200,
            "/catalog/legacy-write": 403,
            "/catalog/write": 403,
            "/catalog/manage": 403,
            "/pipelines/run": 403,
            "/pipelines/manage": 403,
            "/catalog/typo": 403,
        }

    def test_contributor_via_override(self):
        user = _principal(
            group_roles=[{"catalog": AccessLevel.READER}],
            overrides=[{"catalog": AccessLevel.CONTRIBUTOR, "pipelines": AccessLevel.CONTRIBUTOR}],
        )
        assert _statuses(user) == {
            "/catalog/legacy-read": 200,
            "/catalog/legacy-write": 200,
            "/catalog/write": 200,
            "/catalog/manage": 403,
            "/pipelines/run": 200,
            "/pipelines/manage": 403,
            "/catalog/typo": 403,
        }

    def test_admin_via_max_merge(self):
        user = _principal(
            direct={"catalog": AccessLevel.READER},
            group_roles=[{"catalog": AccessLevel.ADMIN}, {"pipelines": AccessLevel.READER}],
            overrides=[{"pipelines": AccessLevel.ADMIN}],
        )
        assert _statuses(user) == {
            "/catalog/legacy-read": 200,
            "/catalog/legacy-write": 200,
            "/catalog/write": 200,
            "/catalog/manage": 200,
            "/pipelines/run": 200,
            "/pipelines/manage": 200,
            # Undeclared action: admin is not a bypass.
            "/catalog/typo": 403,
        }

    def test_super_admin_bypasses_everything(self):
        user = _principal(super_admin=True)
        assert set(_statuses(user).values()) == {200}

    def test_no_grants_denied_everywhere(self):
        assert set(_statuses(_principal()).values()) == {403}
