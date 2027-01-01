"""CAT-426: no Runtime address is open unless it is a public application's.

The images of development Runtimes run without a login, so the Ingress must ask
for one. These tests create and resume Runtimes through the real provisioner and
the real Kubernetes client, and read the Ingress that would reach the cluster.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from core.compute.k8s_client import K8sClient
from models.compute import AccessTier, RuntimeType, WorkspaceAccessLevel, WorkspaceCreate
from services.compute import native
from tests.unit import test_agents_removed as platform

ROOT = Path(__file__).resolve().parents[2]
ANNOTATION = "traefik.ingress.kubernetes.io/router.middlewares"
LOGIN = "catalyst-runtime-forward-auth@kubernetescrd"
APP_LOGIN = "catalyst-app-forward-auth@kubernetescrd"
# Every container with an image in this repo, and one a user built.
CONTAINERS = sorted(p.parent.name for p in (ROOT / "docker/compute-runtimes").glob("*/Dockerfile"))


async def _ingress(prov, k8s, monkeypatch):
    """The Ingress made of the last workload the provisioner asked for."""
    client, net = K8sClient(settings=prov._settings), AsyncMock()
    for name in ("_apps", "_core"):
        monkeypatch.setattr(client, name, lambda: AsyncMock())
    monkeypatch.setattr(client, "_net", lambda: net)
    monkeypatch.setattr(client, "load", AsyncMock())
    await client.create_workspace_workload(**k8s.create_workspace_workload.await_args.kwargs)
    return net.create_namespaced_ingress.await_args.kwargs["body"]


def _middlewares(ingress):
    return (ingress.metadata.annotations.get(ANNOTATION) or "").split(",")


@pytest.mark.parametrize("container", [*CONTAINERS, "c57bb426f7"])
async def test_a_development_runtime_asks_for_a_login(monkeypatch, container):
    monkeypatch.setitem(platform.CONTAINERS, "development", container)
    _, k8s, prov = platform._platform(monkeypatch, "development")
    ws = await ws_routes.create_workspace(
        WorkspaceCreate(name="d", type=RuntimeType.DEVELOPMENT, runtime_id=uuid4()), platform.USER, None)
    created = await _ingress(prov, k8s, monkeypatch)
    await prov.stop_workspace(ws.id, platform.USER.id)
    await prov.start_workspace(ws.id, platform.USER.id)
    for ingress in (created, await _ingress(prov, k8s, monkeypatch)):
        assert LOGIN in _middlewares(ingress)
        assert [r.host.split(".")[0] for r in ingress.spec.rules] == [f"ws-{ws.slug}"]


@pytest.mark.parametrize("tier", list(AccessTier))
async def test_only_a_public_application_is_open(monkeypatch, tier):
    _, k8s, prov = platform._platform(monkeypatch, "application")
    monkeypatch.setattr(prov, "_app_middleware", lambda _t, real=prov._app_middleware: real(tier))
    await ws_routes.create_workspace(
        WorkspaceCreate(name="d", type=RuntimeType.APPLICATION, runtime_id=uuid4(),
                        **platform.EXTRA["application"]), platform.USER, None)
    found = _middlewares(await _ingress(prov, k8s, monkeypatch))
    # Not the development check on any of them: it asks about a ws- host.
    assert LOGIN not in found
    assert (APP_LOGIN in found) is (tier is not AccessTier.PUBLIC)


def test_the_login_check_is_defined_and_keeps_the_session_from_the_runtime():
    m = yaml.safe_load((ROOT / "k8s/ingress/runtime-forward-auth.yaml").read_text())
    assert f"{m['metadata']['namespace']}-{m['metadata']['name']}@kubernetescrd" == LOGIN
    assert m["spec"]["forwardAuth"]["address"].endswith("/auth/forward-runtime")
    assert {"Cookie", "Authorization"} <= set(m["spec"]["forwardAuth"]["authResponseHeaders"])


def test_the_address_has_the_form_the_login_check_reads():
    from core.compute import names
    source = (ROOT / "services/workspaces/app/routes/identity.py").read_text()
    pattern = re.search(r'_RUNTIME_HOST = re\.compile\(r"(.+)"\)', source).group(1)
    slug = uuid4().hex[:10]
    assert re.match(pattern, names.workspace_ingress_host(slug, "example.com")).group(1) == slug


# -- who compute lets in -------------------------------------------------------

OWNER = uuid4()


@pytest.mark.parametrize("who,grant,status", [
    ("owner", None, 200), ("root", None, 200), ("shared", WorkspaceAccessLevel.READER, 200),
    ("stranger", None, 404)])
def test_who_may_open_a_runtime(monkeypatch, who, grant, status):
    user = SimpleNamespace(id=OWNER if who == "owner" else uuid4(), is_super_admin=who == "root",
                           email="a@example.com", is_service_account=False)
    ws = SimpleNamespace(id=uuid4(), slug="abc", owner_id=OWNER, type=RuntimeType.DEVELOPMENT)
    repo = MagicMock()
    repo.get_workspace_by_slug = lambda slug: ws if slug == "abc" else None
    repo.resolve_effective_access.return_value = grant
    monkeypatch.setattr(native, "get_repository", lambda: repo)
    monkeypatch.setattr(ws_routes, "get_repository", lambda: repo)
    app = FastAPI()
    app.include_router(native.router)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    client = TestClient(app)
    assert client.get("/dev-runtimes/access", params={"slug": "abc"}).status_code == status
    assert client.get("/dev-runtimes/access", params={"slug": "nope"}).status_code == 404
