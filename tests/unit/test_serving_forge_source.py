"""Registering a model from Forgejo stays inside the project and the caller's
own rights (CAT-382)."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from services.serving import registry_api
from services.serving.authz import (ForgePathError, ServingAuthz,
                                    check_project_access, forge_path)

BASE = "/workspaces/acme/projects/web/models/m/versions/from-forge"
REPO = {"kind": "repo", "path": "models/m.json", "ref": "main"}
PACKAGE = {"kind": "package", "package": "m", "package_version": "1.0",
           "package_file": "m.json"}
UNSAFE = ["../../../other/secret/raw/m.json", "../../secret/raw/m.json",
          "models/../../x", "..", ".", "/etc/x",
          "a//b", "a\\..\\b", "%2e%2e/%2e%2e/x", "a/%2E%2e%2Fb", "%252e%252e/x", "a\nb"]


class Forge:
    """Forgejo as measured on 15.0.5: Sudo counts under /api/v1 only."""

    def __init__(self, readers=("alice",)):
        self.readers, self.calls = readers, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, sudo = request.url.raw_path.decode(), request.headers.get("Sudo")
        if path.startswith("/api/v1/users/"):       # whose account is it (CAT-421)
            name = path.rsplit("/", 1)[1]
            return httpx.Response(200, json={"email": f"{name}@example.com"})
        self.calls.append((path, sudo))
        if path.startswith("/api/v1/") and sudo not in self.readers:
            return httpx.Response(403 if "/packages/" in path else 404)
        if path == "/api/v1/repos/acme/web":
            return httpx.Response(200, json={"permissions": {"push": True}})
        if path.startswith("/api/v1/packages/"):
            return httpx.Response(200, json={})
        return httpx.Response(200, content=b"model-bytes")


@pytest.fixture
def forge(monkeypatch):
    handler, real = Forge(), httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(
        transport=httpx.MockTransport(handler), **kw))
    return handler


@pytest.fixture
def client(forge, monkeypatch):
    stored = []

    async def register(state, model, *, staged, **kw):
        with open(staged.path, "rb") as f:
            stored.append(f.read())
        staged.cleanup()
        return {"version": 1, "source": kw["source"]}

    monkeypatch.setattr(registry_api, "_register_staged_version", register)
    app = FastAPI()
    app.include_router(registry_api.router)
    app.state.authz = ServingAuthz("http://forge", "admin-token")
    app.state.config = SimpleNamespace(artifact_max_bytes=1024)
    app.state.registry = SimpleNamespace(get_model=lambda *a: {"id": "1"})
    user = SimpleNamespace(id="u", email="alice@example.com", is_super_admin=False)
    app.dependency_overrides[get_current_user] = lambda: user
    c = TestClient(app)
    c.user, c.stored = user, stored
    return c


@pytest.mark.parametrize("path", UNSAFE)
def test_unsafe_path_never_reaches_forgejo(client, forge, path):
    assert client.post(BASE, json={**REPO, "path": path}).status_code == 422
    assert forge.calls == []


@pytest.mark.parametrize("ref", ["../main", "a..b", "%2e%2e/x", "a/../b"])
def test_unsafe_ref_never_reaches_forgejo(client, forge, ref):
    assert client.post(BASE, json={**REPO, "ref": ref}).status_code == 422
    assert forge.calls == []


@pytest.mark.parametrize("field", ["package", "package_version", "package_file"])
@pytest.mark.parametrize("value", ["../../other/generic/m", "..", "%2e%2e", "a/b"])
def test_unsafe_package_never_reaches_forgejo(client, forge, field, value):
    assert client.post(BASE, json={**PACKAGE, field: value}).status_code == 422
    assert forge.calls == []


def test_repo_file_is_read_as_the_caller(client, forge):
    assert client.post(BASE, json=REPO).status_code == 201
    assert client.stored == [b"model-bytes"]
    assert forge.calls[-1] == ("/api/v1/repos/acme/web/raw/models/m.json?ref=main", "alice")


def test_awkward_but_legal_names_are_encoded(client, forge):
    body = {**REPO, "path": "my models/100% #1?.json", "ref": "feat/a&b"}
    assert client.post(BASE, json=body).status_code == 201
    assert forge.calls[-1][0] == (
        "/api/v1/repos/acme/web/raw/my%20models/100%25%20%231%3F.json?ref=feat%2Fa%26b")


def test_package_access_is_asked_as_the_caller_before_download(client, forge):
    assert client.post(BASE, json=PACKAGE).status_code == 201
    assert forge.calls[-2:] == [
        ("/api/v1/packages/acme/generic/m/1.0", "alice"),
        ("/api/packages/acme/generic/m/1.0/m.json", None)]


@pytest.mark.parametrize("body", [REPO, PACKAGE])
@pytest.mark.parametrize("email", ["root@example.com", ""])
def test_super_admin_does_not_borrow_the_admin_token(client, forge, body, email):
    client.user.is_super_admin, client.user.email = True, email
    assert client.post(BASE, json=body).status_code == 404
    assert client.stored == []
    assert all(sudo for _, sudo in forge.calls)  # nothing went out as the admin


def test_oversized_file_is_still_413(client):
    client.app.state.config.artifact_max_bytes = 4
    assert client.post(BASE, json=REPO).status_code == 413


@pytest.mark.parametrize("name", ["..", ".", "", "a/b", "web?x", "web#x", "%2e%2e"])
def test_project_check_refuses_names_that_are_not_names(forge, name):
    admin = SimpleNamespace(is_super_admin=True, email="root@example.com")
    authz = ServingAuthz("http://forge", "t")
    assert not asyncio.run(check_project_access(authz, admin, name, "web", write=True))
    assert not asyncio.run(check_project_access(authz, admin, "acme", name, write=True))
    assert forge.calls == []


def test_forge_path_refuses_what_it_cannot_scope():
    assert forge_path("api", "a b") == "/api/a%20b"
    with pytest.raises(ForgePathError):
        forge_path("api", "..")
