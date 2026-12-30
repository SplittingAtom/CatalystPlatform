"""CAT-391: private models.

The router (data plane) decides who may call a deployment. Pinned here: a
private deployment answers only its owner (the test tool used by the owner,
the serving token of a Runtime the owner owns, a deployment key the owner
made) and refuses every other credential, public mode included; a deployment
that is not private behaves exactly as before; and the control plane lets only
the owner change the setting.
"""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from services.serving import access_api, internal_api, keys_api
from services.serving.router import main as router_main
from services.serving.router.state import RouterConfig

OWNER, OTHER = "user-owner", "user-other"
INTERNAL = "internal-token-for-tests"
PATH = "acme/churn/model-a"


def _h(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _snapshot(*, access="private", auth_mode="api_key", owner_id=OWNER, drop=()):
    deployment = {
        "id": "dep-1", "path": PATH, "workspace": "acme", "project": "churn",
        "model": "model-a", "model_id": "m-1", "status": "healthy",
        "auth_mode": auth_mode, "access": access, "owner_id": owner_id,
        "runtime_id": "rt-1", "runtime_url": "http://model.invalid",
        "active_version": 1, "flavor": "sklearn", "signature": None,
        "logging_enabled": False, "sampling_pct": 0,
        "keys": [
            {"id": "k-owner", "prefix": "csk_o", "key_hash": _h("key-owner"),
             "rps_limit": 50, "created_by": OWNER},
            {"id": "k-other", "prefix": "csk_x", "key_hash": _h("key-other"),
             "rps_limit": 50, "created_by": OTHER},
            # As sent by a control plane that does not say who made the key.
            {"id": "k-anon", "prefix": "csk_a", "key_hash": _h("key-anon"),
             "rps_limit": 50},
        ],
    }
    for field in drop:
        deployment.pop(field)
    return {
        "instance_tokens": [
            {"id": "t-owner", "token_hash": _h("tok-owner"), "workspace": "acme",
             "instance_slug": "owner-app", "owner_id": OWNER, "owner_name": ""},
            {"id": "t-other", "token_hash": _h("tok-other"), "workspace": "acme",
             "instance_slug": "other-app", "owner_id": OTHER, "owner_name": ""},
            {"id": "t-anon", "token_hash": _h("tok-anon"), "workspace": "acme",
             "instance_slug": "old-app", "owner_name": ""},
            {"id": "t-far", "token_hash": _h("tok-far"), "workspace": "elsewhere",
             "instance_slug": "far-app", "owner_id": OWNER, "owner_name": ""},
        ],
        "deployments": [deployment],
    }


class _Cache:
    def __init__(self, snapshot):
        self._config = RouterConfig(snapshot)

    async def get(self):
        return self._config


class _Limiter:
    async def allow(self, _key_id, _limit):
        return True


@pytest.fixture
def call(monkeypatch):
    """GET the model's docs: the same authorization as /infer and /v2, with no
    model pod needed. Returns the status code."""
    monkeypatch.setattr(router_main, "INTERNAL_TOKEN", INTERNAL)
    monkeypatch.setattr(router_main.app.state, "limiter", _Limiter())
    client = TestClient(router_main.app)  # no lifespan: no listeners started

    def run(snapshot, headers=None):
        monkeypatch.setattr(router_main.app.state, "cache", _Cache(snapshot))
        return client.get(f"/{PATH}/openapi.json", headers=headers or {})
    return run


def _key(raw):
    return {"X-API-Key": raw}


def _test_tool(user_id=None):
    headers = {"X-Internal-Token": INTERNAL, "X-Serving-Source": "test",
               "X-Serving-User": "someone@example.com"}
    if user_id is not None:
        headers["X-Serving-User-Id"] = user_id
    return headers


# -- ac-2: the owner's application, test tool and key can call it -----------

@pytest.mark.parametrize("headers", [
    _key("tok-owner"),
    {"Authorization": "Bearer tok-owner"},
    _test_tool(OWNER),
    _key("key-owner"),
])
def test_private_model_answers_its_owner(call, headers):
    assert call(_snapshot(), headers).status_code == 200


# -- ac-1: nobody else can ---------------------------------------------------

@pytest.mark.parametrize("headers", [
    _key("tok-other"),                      # someone else's application
    {"Authorization": "Bearer tok-other"},
    _key("tok-anon"),                       # a token with no recorded owner
    _key("key-other"),                      # a key someone else made
    _key("key-anon"),                       # a key with no recorded maker
    _test_tool(OTHER),                      # someone else in the test tool
    _test_tool(),                           # test tool that names nobody
    _test_tool(""),
])
def test_private_model_refuses_everyone_else(call, headers):
    r = call(_snapshot(), headers)
    assert r.status_code == 403, r.text
    assert "private" in r.json()["detail"]


def test_private_model_refuses_no_credential_and_unknown_ones(call):
    assert call(_snapshot()).status_code == 401
    assert call(_snapshot(), _key("not-a-key")).status_code == 401
    assert call(_snapshot(), {"X-Internal-Token": "wrong",
                              "X-Serving-User-Id": OWNER}).status_code == 401


def test_owner_token_from_another_workspace_is_still_refused(call):
    assert call(_snapshot(), _key("tok-far")).status_code == 401


def test_private_wins_over_public_mode(call):
    """Never reachable through the API; the router must not depend on that."""
    snapshot = _snapshot(auth_mode="public")
    assert call(snapshot).status_code == 401
    assert call(snapshot, _key("tok-other")).status_code == 403
    assert call(snapshot, _key("tok-owner")).status_code == 200


@pytest.mark.parametrize("owner_id", ["", None])
def test_private_model_without_an_owner_answers_nobody(call, owner_id):
    snapshot = _snapshot(owner_id=owner_id)
    for headers in (_key("tok-owner"), _key("tok-anon"), _key("key-owner"),
                    _key("key-anon"), _test_tool(OWNER), _test_tool(""),
                    _test_tool()):
        assert call(snapshot, headers).status_code == 403


@pytest.mark.parametrize("access", ["", None, "PRIVATE", "Workspace", "shared", 0])
def test_any_value_but_workspace_is_private(call, access):
    snapshot = _snapshot(access=access)
    assert call(snapshot, _key("tok-other")).status_code == 403
    assert call(snapshot, _key("tok-owner")).status_code == 200


# -- ac-4: deployments that are not private are as before -------------------

@pytest.mark.parametrize("snapshot", [
    _snapshot(access="workspace"),
    # A control plane older than the setting sends neither field.
    _snapshot(drop=("access", "owner_id")),
], ids=["workspace", "old-control-plane"])
def test_workspace_deployment_is_unchanged(call, snapshot):
    for headers in (_key("tok-owner"), _key("tok-other"), _key("tok-anon"),
                    _key("key-owner"), _key("key-other"), _key("key-anon"),
                    _test_tool(), _test_tool(OTHER)):
        assert call(snapshot, headers).status_code == 200, headers
    assert call(snapshot).status_code == 401
    assert call(snapshot, _key("not-a-key")).status_code == 401
    assert call(snapshot, _key("tok-far")).status_code == 401


def test_public_workspace_deployment_still_needs_no_key(call):
    assert call(_snapshot(access="workspace", auth_mode="public")).status_code == 200


# -- control plane: the snapshot the router reads ---------------------------

def _serving_app(deployment, *, user, allow_public=True, project_write=True,
                 routers=(access_api.router, keys_api.router, internal_api.router)):
    class Deployments:
        def __init__(self):
            self.row = deployment
            self.access_writes, self.settings_writes, self.audits = [], [], []

        def get_by_model(self, _model_id):
            return self.row

        def log_deployment_audit(self, *, action, details, **_kw):
            self.audits.append((action, details["outcome"], details["actor_role"]))

        def list_all_for_router(self):
            return [{**self.row, "workspace": "acme", "project": "churn",
                     "slug": "model-a", "active_version": 1, "flavor": "sklearn",
                     "signature": None}]

        def set_access(self, deployment_id, access):
            self.access_writes.append((deployment_id, access))
            if access != "workspace" and self.row["auth_mode"] == "public":
                return None
            self.row = {**self.row, "access": access}
            return self.row

        def update_settings(self, deployment_id, **fields):
            self.settings_writes.append((deployment_id, fields))
            if fields.get("auth_mode") == "public" and self.row["access"] != "workspace":
                return None
            self.row = {**self.row, "auth_mode": fields["auth_mode"]}
            return self.row

    class Keys:
        def active_keys_for_deployments(self, _ids):
            return [{"id": "k1", "deployment_id": "dep-1", "prefix": "csk_o",
                     "key_hash": "h1", "rps_limit": 50, "created_by": OWNER}]

        def active_instance_tokens(self):
            return [{"id": "t1", "token_hash": "h2", "prefix": "sst_1",
                     "workspace": "acme", "instance_slug": "app",
                     "owner_id": OWNER, "owner_name": None}]

    class Authz:
        async def can_read(self, *_a):
            return True

        async def can_deploy(self, *_a):
            return project_write

        async def is_org_owner(self, *_a):
            return True

        async def is_same_person(self, *_a):
            return True

    app = FastAPI()
    for r in routers:
        app.include_router(r)
    app.state.deployments = Deployments()
    app.state.keys = Keys()
    app.state.authz = Authz()
    app.state.registry = SimpleNamespace(
        get_model=lambda *_a: {"id": "m-1", "workspace": "acme",
                               "project": "churn", "slug": "model-a"})
    app.state.config = SimpleNamespace(internal_token=INTERNAL, allow_public=allow_public)
    app.dependency_overrides[get_current_user] = lambda: user
    return app


def _row(**over):
    return {"id": "dep-1", "model_id": "m-1", "runtime_id": "rt", "runtime_url": "u",
            "status": "healthy", "auth_mode": "api_key", "access": "workspace",
            "owner_id": OWNER, "created_by": OWNER, "logging_enabled": True,
            "sampling_pct": 100, **over}


def _user(uid=OWNER, *, super_admin=False):
    return SimpleNamespace(id=uid, email=f"{uid}@example.com", is_super_admin=super_admin)


@pytest.fixture
def events(monkeypatch):
    seen = []
    for module in (access_api, keys_api):
        monkeypatch.setattr(module, "publish_serving_event",
                            lambda *a, **k: seen.append(a))
    return seen


BASE = "/workspaces/acme/projects/churn/models/model-a/deployment"


def test_router_config_carries_access_and_owners():
    app = _serving_app(_row(access="private"), user=_user())
    body = TestClient(app).get("/internal/serving/router-config",
                               headers={"X-Internal-Token": INTERNAL}).json()
    dep = body["deployments"][0]
    assert (dep["access"], dep["owner_id"]) == ("private", OWNER)
    assert dep["keys"][0]["created_by"] == OWNER
    assert body["instance_tokens"][0]["owner_id"] == OWNER


def test_router_config_sends_a_missing_access_as_private():
    app = _serving_app(_row(access=None, owner_id=None), user=_user())
    dep = TestClient(app).get("/internal/serving/router-config",
                              headers={"X-Internal-Token": INTERNAL}).json()["deployments"][0]
    assert (dep["access"], dep["owner_id"]) == ("private", "")


# -- ac-3: changing a model's access after creation --------------------------

def test_owner_makes_model_private_and_opens_it_again(events):
    app = _serving_app(_row(), user=_user())
    client = TestClient(app)
    r = client.put(f"{BASE}/access", json={"access": "private"})
    assert r.status_code == 200, r.text
    assert r.json() == {"access": "private", "owner_id": OWNER,
                        "auth_mode": "api_key", "is_owner": True}
    assert client.get(f"{BASE}/access").json()["access"] == "private"
    assert client.put(f"{BASE}/access", json={"access": "workspace"}).json()["access"] == "workspace"
    assert app.state.deployments.access_writes == [("dep-1", "private"), ("dep-1", "workspace")]
    # Each change publishes an event: that is what refreshes the router.
    assert [e[0] for e in events] == ["serving.deployment.access_changed"] * 2


@pytest.mark.parametrize("start,target,status", [
    ("private", "workspace", 404), ("workspace", "private", 403)])
def test_not_even_a_workspace_admin_can_change_access(events, start, target, status):
    app = _serving_app(_row(access=start), user=_user(OTHER))
    r = TestClient(app).put(f"{BASE}/access", json={"access": target})
    assert r.status_code == status
    assert app.state.deployments.audits[0][:2] == ("access", "refused")
    assert app.state.deployments.access_writes == [] and events == []


def test_owner_without_project_write_cannot_change_access(events):
    app = _serving_app(_row(access="private"), user=_user(), project_write=False)
    r = TestClient(app).put(f"{BASE}/access", json={"access": "workspace"})
    assert r.status_code == 403
    assert app.state.deployments.access_writes == []


def test_super_admin_may_change_access(events):
    app = _serving_app(_row(access="private"), user=_user("root", super_admin=True))
    r = TestClient(app).put(f"{BASE}/access", json={"access": "workspace"})
    assert r.status_code == 200 and r.json()["is_owner"] is False


def test_deployment_without_recorded_owner_is_nobodys(events):
    app = _serving_app(_row(owner_id=None, created_by=""), user=_user(""))
    assert TestClient(app).put(f"{BASE}/access", json={"access": "private"}).status_code == 403


@pytest.mark.parametrize("body", [{"access": "public"}, {"access": ""}, {"access": "Private"}])
def test_unknown_access_is_refused(events, body):
    app = _serving_app(_row(), user=_user())
    assert TestClient(app).put(f"{BASE}/access", json=body).status_code == 400
    assert app.state.deployments.access_writes == []


def test_public_model_cannot_be_made_private(events):
    app = _serving_app(_row(auth_mode="public"), user=_user())
    assert TestClient(app).put(f"{BASE}/access", json={"access": "private"}).status_code == 409
    assert app.state.deployments.access_writes == []


def test_made_public_during_the_change_is_refused_by_the_write(events, monkeypatch):
    app = _serving_app(_row(), user=_user())
    deployments = app.state.deployments
    real = deployments.set_access

    def racing(deployment_id, access):
        deployments.row = {**deployments.row, "auth_mode": "public"}
        return real(deployment_id, access)
    monkeypatch.setattr(deployments, "set_access", racing)
    assert TestClient(app).put(f"{BASE}/access", json={"access": "private"}).status_code == 409
    assert deployments.row["access"] == "workspace" and events == []


def test_private_model_cannot_be_made_public(events):
    app = _serving_app(_row(access="private"), user=_user())
    r = TestClient(app).post(f"{BASE}/auth-mode",
                             json={"auth_mode": "public", "confirm_public": True})
    assert r.status_code == 409
    assert app.state.deployments.settings_writes == [] and events == []


def test_made_private_during_the_switch_to_public_is_refused_by_the_write(events, monkeypatch):
    app = _serving_app(_row(), user=_user())
    deployments = app.state.deployments
    real = deployments.update_settings

    def racing(deployment_id, **fields):
        deployments.row = {**deployments.row, "access": "private"}
        return real(deployment_id, **fields)
    monkeypatch.setattr(deployments, "update_settings", racing)
    r = TestClient(app).post(f"{BASE}/auth-mode",
                             json={"auth_mode": "public", "confirm_public": True})
    assert r.status_code == 409
    assert deployments.row["auth_mode"] == "api_key" and events == []


def test_workspace_model_can_still_be_made_public(events):
    app = _serving_app(_row(), user=_user())
    r = TestClient(app).post(f"{BASE}/auth-mode",
                             json={"auth_mode": "public", "confirm_public": True})
    assert r.status_code == 200 and r.json()["auth_mode"] == "public"
