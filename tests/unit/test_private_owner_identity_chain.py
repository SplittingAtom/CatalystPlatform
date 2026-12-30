"""CAT-391: the owner of a private model can use the test console, end to end
across the three services, with one person's two ids kept apart.

Live testing found the console refusing an owner on their own private model.
The serving control plane records the owner as the Catalyst user id
(``str(user.id)``, i.e. ``users.id``); the BFF sent the router the sign-in
subject of the session token (``users.supabase_id``). The unit tests of each
side used one made-up string for both, so they agreed by construction.

Nothing here is told what the "right" id is. The id travels through the real
code of each service:

  session token (sub)                       the BFF's CatalystUser
    -> api  GET /auth/me                    real route, real CurrentUser model
    -> BFF  POST /serving-test/.../infer    real route: builds the headers
    -> router authorization                 real router, against the snapshot
                                            the real control plane serves for a
                                            deployment owned by that CurrentUser
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from uuid import UUID

import httpx
import jwt
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import auth as api_auth_routes
from models.auth import CurrentUser, PermissionMatrix
from services.serving import access_api, internal_api
from services.serving.router import main as router_main
from services.serving.router.state import RouterConfig
from services.workspaces.app import http_client as bff_http
from services.workspaces.app.config import Settings as BffSettings
from services.workspaces.app.main import create_app as create_bff
from services.workspaces.app.routes import serving_test as bff_serving_test

JWT_SECRET = "test-jwt-secret-which-is-long-enough-123456"
INTERNAL = "internal-token-for-tests"
PATH = "acme/churn/model-a"


def _person(user_id: str, subject: str, email: str) -> CurrentUser:
    """A signed-in person as the api's auth middleware builds them: ``id`` from
    ``users.id``, ``supabase_id`` from the token's subject."""
    return CurrentUser(id=UUID(user_id), supabase_id=UUID(subject), email=email,
                       is_super_admin=False, effective_permissions=PermissionMatrix())


# The live test account's two ids began like these.
OWNER = _person("6d306325-1111-4111-8111-111111111111",
                "7b216730-2222-4222-8222-222222222222", "owner@example.com")
OTHER = _person("0a0a0a0a-3333-4333-8333-333333333333",
                "0b0b0b0b-4444-4444-8444-444444444444", "other@example.com")
PEOPLE = {str(p.supabase_id): p for p in (OWNER, OTHER)}


def _session_token(person: CurrentUser) -> str:
    return jwt.encode(
        {"sub": str(person.supabase_id), "email": person.email,
         "aud": "authenticated", "exp": int(time.time()) + 3600},
        JWT_SECRET, algorithm="HS256")


def _user_of_token(request: Request) -> CurrentUser:
    """Stands in for the auth middleware only: verify the token, then find the
    user row by subject, as ``get_user_by_supabase_id`` does."""
    header = request.headers.get("Authorization", "")
    try:
        claims = jwt.decode(header.removeprefix("Bearer "), JWT_SECRET,
                            algorithms=["HS256"], audience="authenticated")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="invalid token")
    person = PEOPLE.get(claims.get("sub", ""))
    if person is None:
        raise HTTPException(status_code=401, detail="unknown user")
    return person


@pytest.fixture
def api_app():
    """The api's real GET /auth/me."""
    app = FastAPI()
    app.include_router(api_auth_routes.router)
    app.dependency_overrides[get_current_user] = _user_of_token
    return app


def _control_plane(owner: CurrentUser, *, access: str, viewer: CurrentUser) -> FastAPI:
    """The serving control plane over one deployment that ``owner`` created.
    ``created_by`` is written exactly as ``deployments_api`` writes it."""
    created_by = str(owner.id)          # deployments_api: created_by=str(user.id)
    row = {"id": "dep-1", "model_id": "m-1", "runtime_id": "rt",
           "runtime_url": "http://model.invalid", "status": "healthy",
           "auth_mode": "api_key", "access": access,
           # deployments_repository.create_deployment stores created_by twice.
           "created_by": created_by, "owner_id": created_by,
           "logging_enabled": False, "sampling_pct": 0}

    class Deployments:
        def get_by_model(self, _model_id):
            return row

        def list_all_for_router(self):
            return [{**row, "workspace": "acme", "project": "churn",
                     "slug": "model-a", "active_version": 1, "flavor": "sklearn",
                     "signature": None}]

    class Keys:
        def active_keys_for_deployments(self, _ids):
            return []

        def active_instance_tokens(self):
            return []

    class Authz:
        async def is_same_person(self, *_a):
            return True

        async def can_read(self, *_a):
            return True

        async def can_deploy(self, *_a):
            return True

    app = FastAPI()
    app.include_router(access_api.router)
    app.include_router(internal_api.router)
    app.state.deployments, app.state.keys, app.state.authz = Deployments(), Keys(), Authz()
    app.state.registry = SimpleNamespace(
        get_model=lambda *_a: {"id": "m-1", "workspace": "acme",
                               "project": "churn", "slug": "model-a"})
    app.state.config = SimpleNamespace(internal_token=INTERNAL, allow_public=True)
    app.dependency_overrides[get_current_user] = lambda: viewer
    return app


def _router_snapshot(owner: CurrentUser, access: str) -> dict:
    """What the router loads: the control plane's own answer."""
    plane = _control_plane(owner, access=access, viewer=owner)
    client = TestClient(plane)
    # The control plane itself takes this CurrentUser for the owner.
    view = client.get("/workspaces/acme/projects/churn/models/model-a/deployment/access")
    assert view.status_code == 200 and view.json()["is_owner"] is True
    snapshot = client.get("/internal/serving/router-config",
                          headers={"X-Internal-Token": INTERNAL})
    assert snapshot.status_code == 200, snapshot.text
    return snapshot.json()


class _Cache:
    def __init__(self, snapshot):
        self._config = RouterConfig(snapshot)

    async def get(self):
        return self._config


class _Limiter:
    async def allow(self, _key_id, _limit):
        return True


@pytest.fixture
def console(api_app, monkeypatch):
    """Use the test console as ``person`` on a deployment ``owner`` created.
    Returns (headers the BFF sent the router, the router's answer to them)."""
    monkeypatch.setattr(bff_serving_test, "SERVING_INTERNAL_TOKEN", INTERNAL)
    monkeypatch.setattr(router_main, "INTERNAL_TOKEN", INTERNAL)
    monkeypatch.setattr(router_main.app.state, "limiter", _Limiter())
    sent = {}
    api_down = {"value": False}

    async def outbound(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/me":
            if api_down["value"]:
                raise httpx.ConnectError("api down", request=request)
            async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=api_app),
                    base_url="http://api") as api:
                answer = await api.get("/auth/me", headers={
                    "Authorization": request.headers.get("authorization", "")})
            return httpx.Response(answer.status_code, content=answer.content,
                                  headers={"content-type": "application/json"})
        if request.url.path.endswith("/infer"):
            sent["headers"] = dict(request.headers)
            return httpx.Response(200, json={"relayed": True})
        return httpx.Response(404, json={"detail": "unhandled"})

    monkeypatch.setattr(bff_http, "_client",
                        httpx.AsyncClient(transport=httpx.MockTransport(outbound)))
    bff = create_bff(settings=BffSettings(supabase_jwt_secret=JWT_SECRET),
                     stream=object(), identity_db=object())

    def run(person, *, owner=OWNER, access="private", extra_headers=None, down=False):
        sent.clear()
        api_down["value"] = down
        r = TestClient(bff).post(
            f"/serving-test/{PATH}/infer", json={"inputs": [[1]]},
            headers={"Authorization": f"Bearer {_session_token(person)}",
                     **(extra_headers or {})})
        assert r.status_code == 200, r.text
        relayed = sent["headers"]
        # Replay exactly what the BFF sent against the router's authorization
        # (the model's docs route: same check as /infer, no model pod needed).
        monkeypatch.setattr(router_main.app.state, "cache",
                            _Cache(_router_snapshot(owner, access)))
        keep = ("x-internal-token", "x-serving-source", "x-serving-user",
                "x-serving-user-id")
        verdict = TestClient(router_main.app).get(
            f"/{PATH}/openapi.json",
            headers={k: v for k, v in relayed.items() if k in keep})
        return relayed, verdict
    return run


def test_the_two_ids_of_one_person_differ():
    """The premise. If these were equal the tests below would prove nothing."""
    assert str(OWNER.id) != str(OWNER.supabase_id)


def test_owner_can_test_their_own_private_model(console):
    relayed, verdict = console(OWNER)
    assert verdict.status_code == 200, verdict.text
    # The id the BFF states is the id the control plane recorded as the owner.
    snapshot = _router_snapshot(OWNER, "private")
    assert relayed["x-serving-user-id"] == snapshot["deployments"][0]["owner_id"]
    assert relayed["x-serving-user-id"] != str(OWNER.supabase_id)


def test_someone_else_cannot_test_a_private_model(console):
    relayed, verdict = console(OTHER)
    assert verdict.status_code == 403, verdict.text
    assert "private" in verdict.json()["detail"]
    assert relayed["x-serving-user-id"] == str(OTHER.id)


@pytest.mark.parametrize("claimed", [str(OWNER.id), str(OWNER.supabase_id)])
def test_someone_else_claiming_the_owners_id_is_still_refused(console, claimed):
    relayed, verdict = console(OTHER, extra_headers={
        "X-Serving-User-Id": claimed, "X-Serving-User": OWNER.email})
    assert verdict.status_code == 403
    assert claimed not in relayed.values()


def test_owner_is_refused_when_the_api_cannot_say_who_they_are(console):
    """Fail closed: no fallback to the subject, the email or 'signed in'."""
    relayed, verdict = console(OWNER, down=True)
    assert "x-serving-user-id" not in relayed
    assert verdict.status_code == 403


def test_a_subject_equal_to_the_owners_user_id_is_not_the_owner(console):
    """The comparison the defect made, turned around: a person whose sign-in
    subject happens to equal the owner's user id must not pass."""
    lookalike = _person("0c0c0c0c-5555-4555-8555-555555555555",
                        str(OWNER.id), "lookalike@example.com")
    PEOPLE[str(lookalike.supabase_id)] = lookalike
    try:
        relayed, verdict = console(lookalike)
    finally:
        PEOPLE.pop(str(lookalike.supabase_id))
    assert relayed["x-serving-user-id"] == str(lookalike.id)
    assert verdict.status_code == 403


def test_workspace_model_still_answers_everyone_in_the_console(console):
    for person in (OWNER, OTHER):
        _, verdict = console(person, access="workspace")
        assert verdict.status_code == 200
    _, verdict = console(OTHER, access="workspace", down=True)
    assert verdict.status_code == 200
