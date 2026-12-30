"""Env-var API routes (WS spec 2e20b90c): wiring, authz enforcement, error
mapping, and the write-only-secret guarantee. Uses a minimal app with the
router + typed-error handler and dependency overrides (no DB / middleware)."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from core.compute.env_errors import (
    DuplicateKeyError,
    EnvNotFoundError,
    EnvVarError,
    ReservedKeyError,
)
from models.env_vars import (
    EffectiveEnvSet,
    EffectiveEnvVar,
    EnvScopeLevel,
    EnvSource,
    EnvTier,
    EnvVar,
    EnvVarType,
)
from services.compute import env_routes


def _env_var(scope_level, key, *, scope_ref=None, type=EnvVarType.PLAIN, value=None):
    now = datetime.now(timezone.utc)
    is_secret = type == EnvVarType.SECRET
    return EnvVar(
        id=uuid4(),
        scope_level=scope_level,
        scope_ref=scope_ref,
        key=key,
        type=type,
        value=None if is_secret else value,
        is_set=True,
        enabled=True,
        description=None,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


class FakeService:
    def __init__(self):
        self.deleted = []

    def list_owned(self, scope_level, scope_ref):
        return [_env_var(scope_level, "API_HOST", scope_ref=scope_ref, value="v")]

    def create(self, payload, *, actor_id, actor_email=None):
        if payload.key.startswith("CATALYST_"):
            raise ReservedKeyError("keys starting with 'CATALYST_' are reserved")
        if payload.key == "DUPE":
            raise DuplicateKeyError("already exists at this level")
        return _env_var(
            payload.scope_level,
            payload.key,
            scope_ref=payload.scope_ref,
            type=payload.type,
            value=payload.value,
        )

    def get(self, env_id):
        raise EnvNotFoundError(f"env var {env_id} not found")

    def update(self, env_id, payload, *, actor_id, actor_email=None):  # pragma: no cover
        return _env_var(EnvScopeLevel.PLATFORM, "K", value="new")

    def delete(self, env_id, *, actor_id=None, actor_email=None):
        self.deleted.append(env_id)

    def build_effective(self, workspace, project_ref):
        return EffectiveEnvSet(
            project=project_ref,
            entries=[
                EffectiveEnvVar(
                    key="OPENAI_API_KEY",
                    type="system-managed",
                    value=None,
                    source=EnvSource(level=EnvTier.SYSTEM, scope_ref=None),
                    system_managed=True,
                )
            ],
        )


class FakeForgejo:
    def __init__(self, allow=False):
        self._allow = allow

    async def is_same_person(self, username, email):
        return True

    async def is_org_owner(self, org, username):
        return self._allow

    async def has_repo_admin(self, owner, repo, username):
        return self._allow


def _app(user, service, forgejo):
    app = FastAPI()
    app.include_router(env_routes.router)

    async def handler(request: Request, exc: EnvVarError):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    app.add_exception_handler(EnvVarError, handler)
    app.dependency_overrides[env_routes.get_current_user] = lambda: user
    app.dependency_overrides[env_routes.get_env_service] = lambda: service
    app.dependency_overrides[env_routes.get_forgejo_authz] = lambda: forgejo
    return app


def _super():
    return SimpleNamespace(id=uuid4(), email="admin@example.com", is_super_admin=True)


def _plain_user():
    return SimpleNamespace(id=uuid4(), email="al-ice@example.com", is_super_admin=False)


@pytest.fixture
def client():
    return TestClient(_app(_super(), FakeService(), FakeForgejo()))


def test_list_requires_and_passes_for_super_admin(client):
    r = client.get("/api/v1/env", params={"scope_level": "workspace", "scope_ref": "acme"})
    assert r.status_code == 200
    assert r.json()[0]["key"] == "API_HOST"


def test_create_plain_returns_201(client):
    r = client.post(
        "/api/v1/env",
        json={"scope_level": "platform", "key": "MY_VAR", "type": "plain", "value": "hello"},
    )
    assert r.status_code == 201
    assert r.json()["value"] == "hello"


def test_create_secret_never_returns_plaintext(client):
    r = client.post(
        "/api/v1/env",
        json={"scope_level": "platform", "key": "TOKEN", "type": "secret", "value": "s3cr3t"},
    )
    assert r.status_code == 201
    body = r.json()
    assert body["type"] == "secret"
    assert body["value"] is None  # write-only
    assert "s3cr3t" not in r.text


def test_reserved_key_rejected_422(client):
    r = client.post(
        "/api/v1/env",
        json={"scope_level": "platform", "key": "CATALYST_X", "type": "plain", "value": "v"},
    )
    assert r.status_code == 422
    assert "reserved" in r.json()["detail"].lower()


def test_duplicate_key_rejected_409(client):
    r = client.post(
        "/api/v1/env",
        json={"scope_level": "platform", "key": "DUPE", "type": "plain", "value": "v"},
    )
    assert r.status_code == 409


def test_delete_missing_is_404(client):
    # FakeService.get raises EnvNotFoundError
    r = client.delete(f"/api/v1/env/{uuid4()}")
    assert r.status_code == 404


def test_effective_returns_system_tier(client):
    r = client.get("/api/v1/env/effective", params={"project": "acme/web"})
    assert r.status_code == 200
    entry = r.json()["entries"][0]
    assert entry["system_managed"] is True and entry["value"] is None


def test_effective_bad_project_ref_422(client):
    r = client.get("/api/v1/env/effective", params={"project": "acme"})
    assert r.status_code == 422


def test_non_admin_denied_403():
    app = _app(_plain_user(), FakeService(), FakeForgejo(allow=False))
    c = TestClient(app)
    r = c.post(
        "/api/v1/env",
        json={"scope_level": "workspace", "scope_ref": "acme", "key": "K", "type": "plain", "value": "v"},
    )
    assert r.status_code == 403


def test_workspace_owner_allowed_via_forgejo():
    app = _app(_plain_user(), FakeService(), FakeForgejo(allow=True))
    c = TestClient(app)
    r = c.post(
        "/api/v1/env",
        json={"scope_level": "workspace", "scope_ref": "acme", "key": "K", "type": "plain", "value": "v"},
    )
    assert r.status_code == 201
