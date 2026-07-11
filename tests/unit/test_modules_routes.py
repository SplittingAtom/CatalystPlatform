"""Unit tests for api/routes/modules.py — module registry endpoints."""

from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import modules as modules_route
from core.module_registry import (
    SEED_MODULES,
    ModuleDef,
    ModuleRegistry,
    ProtectedModuleError,
)


class FakeRepository:
    def __init__(self):
        self.modules = list(SEED_MODULES)

    def list_modules(self):
        return list(self.modules)

    def upsert_module(self, module):
        # Mirror the SQL upsert: ON CONFLICT ... WHERE NOT modules.is_protected
        existing = next((m for m in self.modules if m.key == module.key), None)
        if existing is not None and existing.is_protected:
            raise ProtectedModuleError(module.key)
        self.modules = [m for m in self.modules if m.key != module.key] + [module]
        return module


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(modules_route.router)
    registry = ModuleRegistry(repository=FakeRepository())
    with (
        # Auth disabled -> anonymous super admin; guard behavior itself is
        # covered in test_permissions_middleware.py.
        patch("api.middleware.permissions.is_auth_enabled", return_value=False),
        patch.object(modules_route, "get_module_registry", return_value=registry),
    ):
        yield TestClient(app)


class TestListModules:
    def test_returns_seeded_modules(self, client):
        from core.module_registry import SEED_MODULES

        resp = client.get("/modules")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == len(SEED_MODULES)
        keys = {m["key"] for m in body["modules"]}
        assert "catalog" in keys and "user_management" in keys
        assert "agents" in keys

    def test_module_shape(self, client):
        resp = client.get("/modules")
        catalog = next(m for m in resp.json()["modules"] if m["key"] == "catalog")
        assert catalog["display_name"] == "Neutron"
        assert catalog["is_protected"] is True
        assert catalog["actions"] == ["read", "write", "manage"]


class TestRegisterModule:
    def test_registers_new_module(self, client):
        resp = client.post(
            "/modules",
            json={"key": "demo", "display_name": "Demo", "description": "A demo"},
        )
        assert resp.status_code == 201
        assert resp.json()["key"] == "demo"
        # Registered module shows up in the list
        keys = {m["key"] for m in client.get("/modules").json()["modules"]}
        assert "demo" in keys

    def test_runtime_registration_is_never_protected(self, client):
        resp = client.post(
            "/modules",
            json={"key": "demo", "display_name": "Demo", "is_protected": True},
        )
        assert resp.status_code == 201
        assert resp.json()["is_protected"] is False

    def test_rejects_invalid_key(self, client):
        resp = client.post(
            "/modules",
            json={"key": "Bad Key!", "display_name": "Bad"},
        )
        assert resp.status_code == 422

    def test_rejects_overwrite_of_protected_module(self, client):
        resp = client.post(
            "/modules",
            json={"key": "catalog", "display_name": "Hijacked"},
        )
        assert resp.status_code == 409

    def test_protection_does_not_depend_on_registry_cache(self):
        # Enforcement lives in the repository upsert, so a stale or empty
        # registry cache cannot let a protected module be overwritten.
        class BlindListRepository(FakeRepository):
            def list_modules(self):
                return []  # cache never learns which modules are protected

        app = FastAPI()
        app.include_router(modules_route.router)
        registry = ModuleRegistry(repository=BlindListRepository())
        with (
            patch("api.middleware.permissions.is_auth_enabled", return_value=False),
            patch.object(modules_route, "get_module_registry", return_value=registry),
        ):
            client = TestClient(app)
            resp = client.post(
                "/modules",
                json={"key": "catalog", "display_name": "Hijacked"},
            )
        assert resp.status_code == 409


class TestRegisterModuleDbOutage:
    def test_database_error_maps_to_503(self):
        # DB unreachable: the protected-module pre-check passes via the seed
        # fallback, then the upsert fails — must surface as 503, not 500.
        import psycopg2

        class DownRepository:
            def list_modules(self):
                raise psycopg2.OperationalError("server closed the connection")

            def upsert_module(self, module):
                raise psycopg2.OperationalError("server closed the connection")

        app = FastAPI()
        app.include_router(modules_route.router)
        registry = ModuleRegistry(repository=DownRepository())
        with (
            patch("api.middleware.permissions.is_auth_enabled", return_value=False),
            patch.object(modules_route, "get_module_registry", return_value=registry),
        ):
            client = TestClient(app, raise_server_exceptions=False)
            resp = client.post(
                "/modules",
                json={"key": "demo", "display_name": "Demo"},
            )
        assert resp.status_code == 503
        assert "unavailable" in resp.json()["detail"].lower()
