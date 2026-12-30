"""CAT-399: who sees and manages a model deployment.

Every serving route that reads or changes a deployment, or a record that
mentions one, for every role, shared and private. The table in
services/serving/deployment_access.py is what is pinned here. Everyone in
these tests has WRITE access to the project, which used to be enough.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from services.serving import (access_api, deployment_access as da, deployments_api, keys_api,
                              model_test_api, orchestrator as orch, registrations,
                              registrations_api, registry_api)

BASE = "/workspaces/acme/projects/web/models/churn"
DEP = f"{BASE}/deployment"


def _person(name, n, *, root=False, service=False, email=None):
    return SimpleNamespace(id=UUID(int=n), email=email or f"{name}@example.com",
                           display_name=name.title(), is_super_admin=root,
                           is_service_account=service)


OWNER, ADMIN, MEMBER, STRANGER = (_person(n, i) for i, n in
                                  enumerate(["olga", "ada", "mo", "eve"], 1))
ROOT = _person("root", 5, root=True)
SERVICE = _person("ada", 6, service=True)
NAMESAKE = _person("ada", 7, email="ada@elsewhere.example")
PEOPLE = {p.email: p for p in (OWNER, ADMIN, MEMBER, STRANGER, NAMESAKE)}


class Authz:
    enabled = True

    def __init__(self):
        self.read, self.write = True, True

    async def can_read(self, *_a):
        return self.read

    async def can_deploy(self, _ws, _project, username):
        return self.write

    async def is_org_owner(self, org, username):
        return org == "acme" and username == "ada"

    async def is_same_person(self, username, email):
        return email == f"{username}@example.com"

    async def _get_json(self, path, sudo=None):
        inside = path.rsplit("/", 1)[1] in ("ada", "mo", "olga")
        return (204 if inside else 404), None


class Deployments:
    def __init__(self, access):
        self.row = {"id": "dep-1", "model_id": "m-1", "runtime_id": "rt-1", "runtime_url": "u",
                    "status": "healthy", "status_message": "", "auth_mode": "api_key",
                    "access": access, "owner_id": str(OWNER.id), "created_by": str(OWNER.id),
                    "active_version_id": "v2", "logging_enabled": False, "sampling_pct": 100}
        self.writes, self.audits, self.audit_down = [], [], False
        self.lose_transfer = False
        self.history = [
            {"id": "h2", "status": "succeeded", "version": 2, "version_id": "v2"},
            {"id": "h1", "status": "succeeded", "version": 1, "version_id": "v1"}]

    def get_by_model(self, _id):
        return self.row

    def get(self, _id):
        return self.row

    def list_for_project(self, *_a):
        return [self.row]

    def list_history(self, _id, *_a):
        return self.history

    def history_start(self, **kw):
        self.writes.append("history_start")
        return {"id": "h3", "version": kw["version"]}

    def history_outcome(self, _id):
        return {"status": "succeeded", "message": ""}

    def was_served(self, _id, version_id):
        return any(h["version_id"] == version_id for h in self.history)

    def inflight_runtime_ids(self, _id):
        return ["rt-surge"]

    def leftover_runtime_ids(self, _id):
        return []

    def set_status(self, _id, **kw):
        self.writes.append("set_status")
        return {**self.row, **kw}

    def set_access(self, _id, access):
        self.writes.append("set_access")
        return {**self.row, "access": access}

    def update_settings(self, _id, **kw):
        self.writes.append("update_settings")
        return {**self.row, **{k: v for k, v in kw.items() if v is not None}}

    def soft_delete(self, _id):
        self.writes.append("soft_delete")

    def transfer_owner(self, _id, *, old_owner_id, new_owner_id, access):
        self.writes.append("transfer_owner")
        if self.lose_transfer:
            return None
        assert (old_owner_id, access) == (self.row["owner_id"], self.row["access"])
        return {**self.row, "owner_id": new_owner_id}

    def find_active_person(self, *, user_id=None, email=None):
        for p in PEOPLE.values():
            if p.id == user_id or p.email == email:
                return {"id": p.id, "email": p.email, "display_name": p.display_name}
        return None

    def log_deployment_audit(self, *, action, actor_id, details, workspace_id=None):
        if self.audit_down:
            raise RuntimeError("no database")
        self.audits.append((action, details["outcome"], details["actor_role"], details))


class Keys:
    def __init__(self):
        self.writes = []
        self.rows = {n: {"id": n, "deployment_id": "dep-1", "name": n, "prefix": "csk_",
                         "rps_limit": 5, "created_by": str(who.id), "revoked_at": None}
                     for n, who in (("k-owner", OWNER), ("k-member", MEMBER))}

    def list_keys(self, _id):
        return list(self.rows.values())

    def get(self, key_id):
        return self.rows.get(key_id)

    def create_key(self, **kw):
        self.writes.append("create_key")
        return {**self.rows["k-owner"], "id": "k-new"}

    def revoke(self, key_id):
        self.writes.append(f"revoke {key_id}")
        return self.rows[key_id]


@pytest.fixture
def world(monkeypatch):
    def build(access="workspace"):
        authz, deployments, keys = Authz(), Deployments(access), Keys()
        model = {"id": "m-1", "workspace": "acme", "project": "web", "slug": "churn",
                 "name": "Churn", "description": "", "created_by": str(OWNER.id)}
        versions = [{"id": f"v{n}", "version": n, "validation_status": "valid"}
                    for n in (3, 2, 1)]
        registry = MagicMock()
        registry.get_model.side_effect = lambda ws, p, s: model if s == "churn" else None
        registry.list_models.return_value = [model]
        registry.list_versions.return_value = versions
        registry.get_version_by_id.side_effect = lambda i: next(
            v for v in versions if v["id"] == i)
        orchestrator = MagicMock()
        orchestrator.run_deploy = AsyncMock()
        orchestrator._delete_runtime = AsyncMock(return_value=True)
        orchestrator._assign_runtime = AsyncMock(return_value=True)
        made = {"id": str(UUID(int=50)), "model_id": "m-1", "deployment_id": "dep-1",
                "created_by": str(OWNER.id), "status": "deployed", "version": 2,
                "version_id": "v2", "commit_sha": "c", "path": "p", "ref": "main",
                "status_message": "", "deploy": True, "created_at": None, "updated_at": None}
        regs = MagicMock()
        regs.list_for_model.return_value = [made]
        regs.get.return_value = made
        seen = []
        for mod in (access_api, deployments_api, keys_api, registry_api, registrations_api):
            if hasattr(mod, "publish_serving_event"):
                monkeypatch.setattr(mod, "publish_serving_event",
                                    lambda *a, **k: seen.append(a))
        monkeypatch.setattr(deployments_api, "_compute_credential",
                            AsyncMock(return_value=("Bearer x", None)))
        monkeypatch.setattr(registrations_api.work, "refresh", lambda _s, r: r)
        app = FastAPI()
        for mod in (access_api, deployments_api, keys_api, model_test_api, registrations_api,
                    registry_api):
            app.include_router(mod.router)
        app.state.authz, app.state.deployments, app.state.keys = authz, deployments, keys
        app.state.registry, app.state.orchestrator = registry, orchestrator
        app.state.registrations, app.state.artifacts = regs, MagicMock()
        app.state.config = SimpleNamespace(internal_token="t", allow_public=True,
                                           internal_base="http://router.invalid")
        w = SimpleNamespace(state=app.state, deployments=deployments, keys=keys, authz=authz,
                            registry=registry, orch=orchestrator, events=seen, user=OWNER,
                            regs=regs)
        app.dependency_overrides[get_current_user] = lambda: w.user

        def call(who, method, path, body=None):
            w.user = who
            with TestClient(app) as client:
                r = client.request(method, path, json=body)
                client.portal.call(asyncio.sleep, 0)
                return r
        w.call = call
        w.touched = lambda: (deployments.writes or keys.writes or seen
                             or registry.delete_model.called or regs.create.called
                             or orchestrator.run_deploy.await_count
                             or orchestrator._delete_runtime.await_count
                             or orchestrator._assign_runtime.await_count)
        return w
    return build


VIEW = [("GET", DEP), ("GET", f"{DEP}/history"), ("GET", f"{DEP}/keys"), ("GET", f"{DEP}/access")]
TEST = [("POST", f"{BASE}/test", {"records": [{"a": 1}]})]
ADMINS = [("POST", f"{DEP}/rollback", {}),
          ("POST", f"{DEP}/transfer", {"new_owner_email": "mo@example.com"}),
          ("DELETE", DEP)]
OWNER_ONLY = [
    ("POST", f"{DEP}/promote", {"version": 3}),
    ("PATCH", f"{DEP}/settings", {"logging_enabled": True}),
    ("PUT", f"{DEP}/access", {"access": "private"}),
    ("PUT", f"{DEP}/access", {"access": "workspace"}),
    ("POST", f"{DEP}/auth-mode", {"auth_mode": "public", "confirm_public": True}),
    ("POST", f"{DEP}/keys", {"name": "mine"}),
    ("POST", f"{DEP}/keys/k-owner/rotate"),
    ("DELETE", f"{DEP}/keys/k-owner"),
]
EVERYTHING = VIEW + TEST + ADMINS + OWNER_ONLY
_ids = lambda r: f"{r[0]} {r[1][len(BASE):]}" if isinstance(r, tuple) else None  # noqa: E731
OTHERS = [ADMIN, MEMBER, SERVICE]
OTHER_IDS = ["admin", "member", "service"]


# ── private: does not exist for anyone else (ac-3) ─────────────────────────

@pytest.mark.parametrize("access", ["private", None, "WORKSPACE"])
@pytest.mark.parametrize("route", EVERYTHING, ids=_ids)
@pytest.mark.parametrize("who", OTHERS, ids=OTHER_IDS)
def test_a_private_deployment_answers_like_none_at_all(world, who, route, access):
    w = world(access)
    private = w.call(who, *route)
    assert not w.touched()
    w.deployments.row = None
    none = w.call(who, *route)
    assert (private.status_code, private.json()) == (none.status_code, none.json())
    assert private.status_code == 404


def test_records_that_mention_a_private_deployment_do_not(world):
    w = world("private")
    for who in OTHERS:
        listed = w.call(who, "GET", "/workspaces/acme/projects/web/models").json()["models"]
        detail = w.call(who, "GET", BASE).json()
        regs = w.call(who, "GET", f"{BASE}/registrations").json()
        one = w.call(who, "GET", f"{BASE}/registrations/{UUID(int=50)}")
        assert listed[0].get("deployment") is None and regs == {"registrations": []}
        assert one.status_code == 404
        for text in (str(listed), str(detail), str(regs), one.text):
            assert "dep-1" not in text and "rt-1" not in text and "healthy" not in text
    assert "dep-1" in w.call(OWNER, "GET", BASE).text
    assert "dep-1" in w.call(ROOT, "GET", BASE).text
    assert len(w.call(OWNER, "GET", f"{BASE}/registrations").json()["registrations"]) == 1


def test_running_into_a_private_deployment_says_nothing_about_it(world):
    w = world("private")
    for method, path, body in (("DELETE", BASE, None), ("POST", DEP, {})):
        r = w.call(ADMIN, method, path, body)
        assert r.status_code == 409 and r.json()["detail"] == da.NAME_NOT_AVAILABLE
    assert not w.touched()


# ── shared: members see (ac-2), admins manage (ac-1) ───────────────────────

@pytest.mark.parametrize("who", [OWNER, ROOT, *OTHERS], ids=["owner", "root", *OTHER_IDS])
def test_a_shared_deployment_is_seen_by_everyone_who_reads_the_project(world, who):
    w = world()
    w.authz.write = False
    for route in VIEW:
        assert w.call(who, *route).status_code == 200
    assert "dep-1" in w.call(who, "GET", BASE).text
    assert not w.touched()


@pytest.mark.parametrize("route", EVERYTHING, ids=_ids)
def test_somebody_under_a_members_git_name_reaches_nothing(world, route):
    w = world()
    assert w.call(NAMESAKE, *route).status_code == 403
    assert not w.touched()


@pytest.mark.parametrize("route", EVERYTHING, ids=_ids)
def test_without_access_to_the_project_nothing_is_reached(world, route):
    w = world()
    w.authz.read = w.authz.write = False
    for who in (ADMIN, MEMBER, STRANGER, OWNER):
        assert w.call(who, *route).status_code == 403
    assert not w.touched()


@pytest.mark.parametrize("route", ADMINS + OWNER_ONLY, ids=_ids)
@pytest.mark.parametrize("who", [MEMBER, STRANGER, SERVICE], ids=["member", "reader", "service"])
def test_write_access_to_the_project_no_longer_manages_a_deployment(world, who, route):
    w = world()
    assert w.call(who, *route).status_code == 403
    assert not w.touched()
    assert w.deployments.audits[0][1:3] == ("refused", "member")


@pytest.mark.parametrize("route", OWNER_ONLY, ids=_ids)
def test_an_admin_does_not_deploy_configure_share_or_make_keys(world, route):
    w = world()
    assert w.call(ADMIN, *route).status_code == 403
    assert not w.touched()
    assert w.deployments.audits[0][1:3] == ("refused", "workspace_admin")


@pytest.mark.parametrize("who,role", [
    (ADMIN, "workspace_admin"), (OWNER, "owner"), (ROOT, "super_admin")])
def test_roll_back_transfer_and_delete(world, who, role):
    w = world()
    r = w.call(who, *ADMINS[0])
    assert r.status_code == 202, r.text
    assert w.orch.run_deploy.call_args.kwargs["version"]["version"] == 1

    r = w.call(who, *ADMINS[1])
    assert r.status_code == 200, r.text
    assert r.json()["owner_id"] == str(MEMBER.id) and r.json()["former_owner_keys"] == 1
    w.orch._assign_runtime.assert_awaited_once_with("rt-1", str(MEMBER.id))

    assert w.call(who, *ADMINS[2]).status_code == 202
    assert {c.args for c in w.orch._delete_runtime.await_args_list} == {
        ("rt-1", str(who.id)), ("rt-surge", str(who.id))}
    assert w.deployments.writes[-1] == "soft_delete"

    assert [a[:3] for a in w.deployments.audits] == [
        ("rollback", "started", role), ("rollback", "accepted", role),
        ("rollback", "succeeded", role),
        ("transfer", "started", role), ("transfer", "succeeded", role),
        ("delete", "started", role), ("delete", "succeeded", role)]
    d = w.deployments.audits[4][3]
    assert (d["kind"], d["slug"], d["workspace"], d["project"], d["access"]) == (
        "model", "churn", "acme", "acme/web", "workspace")
    assert (d["owner_id"], d["new_owner_id"], d["actor_id"], d["actor_email"]) == (
        str(OWNER.id), str(MEMBER.id), str(who.id), who.email)


def test_an_admin_rolls_back_only_to_a_version_that_was_served(world):
    w = world()
    assert w.call(ADMIN, "POST", f"{DEP}/rollback", {"version": 3}).status_code == 403
    assert not w.touched()
    assert w.call(ADMIN, "POST", f"{DEP}/rollback", {"version": 1}).status_code == 202


def test_an_admin_without_write_access_still_manages(world):
    """The Owners team normally has it; the role, not the write bit, decides."""
    w = world()
    w.authz.write = False
    assert w.call(ADMIN, *ADMINS[0]).status_code == 202
    assert w.call(OWNER, *ADMINS[0]).status_code == 403


@pytest.mark.parametrize("access", ["workspace", "private"])
def test_the_owner_and_a_super_admin_can_do_everything(world, access):
    for who in (OWNER, ROOT):
        for route in OWNER_ONLY:
            if route[1].endswith("auth-mode"):
                continue  # also needs an admin's confirmation: its own tests
            assert world(access).call(who, *route).status_code < 300, route


def test_a_member_may_revoke_the_key_they_made(world):
    w = world()
    assert w.call(MEMBER, "DELETE", f"{DEP}/keys/k-member").status_code == 200
    assert w.keys.writes == ["revoke k-member"]


def test_nothing_is_done_when_it_cannot_be_audited(world):
    w = world()
    w.deployments.audit_down = True
    for route in ADMINS:
        assert w.call(ADMIN, *route).status_code == 503
    assert not w.touched()


def test_a_container_that_stays_keeps_the_deployment(world):
    w = world()
    w.orch._delete_runtime.return_value = False
    assert w.call(ADMIN, *ADMINS[2]).status_code == 502
    assert "soft_delete" not in w.deployments.writes
    assert w.deployments.audits[-1][1] == "failed"


# ── transfer ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("to", ["eve@example.com", "nobody@example.com", "ada@elsewhere.example"])
def test_the_new_owner_must_be_an_active_member(world, to):
    w = world()
    r = w.call(ADMIN, "POST", f"{DEP}/transfer", {"new_owner_email": to})
    assert r.status_code == 422 and r.json()["detail"] == access_api.NOT_ELIGIBLE
    assert not w.touched()


def test_other_transfer_refusals(world):
    w = world()
    path = f"{DEP}/transfer"
    assert w.call(ADMIN, "POST", path, {"new_owner_id": str(OWNER.id)}).status_code == 409
    assert w.call(ADMIN, "POST", path, {}).status_code == 422
    w.authz.write = False
    assert w.call(ADMIN, *ADMINS[1]).status_code == 422
    assert not w.touched()
    w.authz.write, w.deployments.lose_transfer = True, True
    assert w.call(ADMIN, *ADMINS[1]).status_code == 409
    assert w.orch._assign_runtime.await_count == 0 and w.events == []


# ── deploying through a registration ───────────────────────────────────────

REGISTER = {"path": "models/churn", "deploy": True}


@pytest.mark.parametrize("access,status", [("workspace", 403), ("private", 409)])
@pytest.mark.parametrize("who", [ADMIN, MEMBER], ids=["admin", "member"])
def test_registering_does_not_deploy_to_someone_elses(world, who, access, status):
    w = world(access)
    r = w.call(who, "POST", f"{BASE}/registrations", REGISTER)
    assert r.status_code == status, r.text
    assert not w.touched()


def test_the_background_deploy_checks_again(world):
    for access in ("workspace", "private"):
        w = world(access)
        with pytest.raises(Exception) as e:
            da.require_may_deploy(w.state, w.registry.get_model("acme", "web", "churn"),
                                  w.deployments.row, MEMBER)
        assert e.value.status_code in (403, 409)
    da.require_may_deploy(w.state, {}, w.deployments.row, OWNER)
    da.require_may_deploy(w.state, {}, None, MEMBER)
    assert registrations.require_may_deploy is da.require_may_deploy


# ── the containers behind it ───────────────────────────────────────────────

def _orchestrator(monkeypatch, answer):
    sent, real = [], httpx.AsyncClient

    def handler(request):
        sent.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(orch.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    o = orch.DeployOrchestrator.__new__(orch.DeployOrchestrator)
    o._config = SimpleNamespace(compute_url="http://compute.invalid", internal_token="tok")
    return o, sent


@pytest.mark.parametrize("answer,gone", [
    (httpx.Response(204), True),
    (httpx.Response(404, json={"detail": orch.NO_SUCH_CONTAINER}), True),
    (httpx.Response(404, json={"detail": "Not Found"}), False),  # a compute without the route
    (httpx.Response(403, json={"detail": "invalid internal token"}), False),
    (httpx.Response(500, text="boom"), False),
    (httpx.ConnectError("down"), False)])
def test_a_container_counts_as_removed_only_when_compute_says_so(monkeypatch, answer, gone):
    o, sent = _orchestrator(monkeypatch, answer)
    assert asyncio.run(o._delete_runtime("rt-1", "actor")) is gone
    assert sent[0].headers["x-internal-token"] == "tok"
    assert str(sent[0].url) == (
        "http://compute.invalid/internal/serving/model-runtimes/rt-1?actor_id=actor")


@pytest.mark.parametrize("actor,assigned", [(ADMIN, True), (OWNER, False)])
def test_a_rollback_by_an_admin_leaves_the_container_with_the_owner(monkeypatch, actor, assigned):
    monkeypatch.setattr(orch, "publish_serving_event", lambda *a, **k: None)
    o = orch.DeployOrchestrator.__new__(orch.DeployOrchestrator)
    o._config, o._registry, o._deployments = SimpleNamespace(), MagicMock(), MagicMock()
    row = Deployments("workspace").row
    o._deployments.point_at.return_value = row
    o._deployments.leftover_runtime_ids.return_value = []
    runtime = {"id": "rt-9", "slug": "s", "namespace": "n"}
    o._provision_runtime = AsyncMock(return_value=runtime)
    o._await_ready = AsyncMock(return_value=runtime)
    o._assign_runtime, o._delete_runtime = AsyncMock(), AsyncMock()
    asyncio.run(o.run_deploy(
        model={"workspace": "acme", "project": "web", "slug": "churn"},
        version={"id": "v1", "version": 1}, deployment=row, history={"id": "h"}, jwt="x",
        actor=str(actor.id), action="rollback", previous_runtime_id="rt-1"))
    assert o._assign_runtime.await_args_list == (
        [(("rt-9", str(OWNER.id)),)] if assigned else [])
    o._delete_runtime.assert_awaited_once_with("rt-1", str(actor.id))
