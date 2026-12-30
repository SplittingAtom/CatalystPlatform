"""CAT-399: who sees and manages an application.

Every route of the compute service that reads or changes one, for every role,
shared and private. The table in services/compute/deployment_access.py is what
is pinned here: a Workspace admin sees, stops, rolls back, transfers and
deletes a shared one; a member sees it; a private one does not exist for
anybody but its owner and super-admins; every change, refused ones included,
is audited.
"""

from __future__ import annotations

import asyncio
import subprocess
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from core.compute.provisioner import TransferFailed
from models.compute import AccessTier, RuntimeType, Workspace, WorkspaceAccessLevel, WorkspaceStatus
from services.compute import (app_deploys, deployment_access as da, favorites, foundry_read,
                              metrics_proxy, model_runtimes_internal, native, pv_files,
                              runtime_access, runtime_settings, runtime_transfer,
                              runtimes as runtimes_module, workspace_membership)
from tests.unit.app_deploy_fakes import FakePod, FakeRepo as DeployRepo

INTERNAL = "internal-token-for-tests"


def _person(name, n, *, root=False, service=False, email=None):
    return SimpleNamespace(
        id=UUID(int=n), email=email or f"{name}@example.com", display_name=name.title(),
        is_super_admin=root, is_service_account=service, supabase_id=UUID(int=n + 100))


OWNER, ADMIN, MEMBER, STRANGER = (_person(n, i) for i, n in
                                  enumerate(["olga", "ada", "mo", "eve"], 1))
ROOT = _person("root", 5, root=True)
# The same names as people with rights, but not those people.
SERVICE = _person("ada", 6, service=True)
NAMESAKE = _person("ada", 7, email="ada@elsewhere.example")


class Forgejo:
    enabled = True

    def __init__(self):
        self.owners, self.members, self.down = {"ada"}, {"mo", "olga"}, False

    def _up(self):
        if self.down:
            raise RuntimeError("forgejo is down")

    async def is_org_owner(self, org, username):
        self._up()
        return org == "acme" and username in self.owners

    async def is_same_person(self, username, email):
        self._up()
        return email == f"{username}@example.com"

    async def _get_json(self, path, sudo=None):
        self._up()
        inside = path in {f"/orgs/acme/members/{u}" for u in self.owners | self.members}
        return (204 if inside else 404), None

    async def list_user_orgs(self, username):
        self._up()
        return [{"username": "acme"}] if username in self.owners | self.members else []


def _app(tier="workspace", *, rtype=RuntimeType.APPLICATION, status=WorkspaceStatus.READY,
         locked=False, name="shop"):
    now = datetime.now(timezone.utc)
    return Workspace(
        id=uuid4(), slug=f"slug-{name}", name=name, description=None, status=status, type=rtype,
        app_command="SECRET=1 python app.py", app_port=8000, app_health_path="/",
        status_message=None, runtime_id=uuid4(), package_id=None, template_id=None,
        cpus=1.0, memory_mb=1024, storage_gb=5, namespace=f"catalyst-ws-{name}",
        ingress_host="h.example", ssh_nodeport=None, locked=locked, owner_id=OWNER.id,
        owner_name="Olga", created_at=now, updated_at=now, ready_at=None,
        last_started_at=None, last_stopped_at=None, terminated_at=None,
        subdomain=name, access_tier=AccessTier(tier), project_ref="acme/web",
        lake_key_id=uuid4())


class Repo(DeployRepo):
    def __init__(self, ws):
        super().__init__([{"sha": "def5678", "ref": "main", "at": "t1", "note": ""},
                          {"sha": "abc1234", "ref": "main", "at": "t0", "note": ""}])
        self.workspace, self.grants, self.writes = ws, {}, []
        self.audit_down = False
        self.people = {p.email: p for p in (OWNER, ADMIN, MEMBER, STRANGER)}

    def get_workspace(self, id_):
        return self.workspace if UUID(str(id_)) == self.workspace.id else None

    def list_workspaces_for_user(self, user_id, *, is_super_admin=False, **_kw):
        rows = [self.workspace]
        return [w for w in rows if is_super_admin or w.owner_id == user_id]

    def resolve_effective_access(self, _id, user_id):
        return self.grants.get(user_id)

    def log_deployment_audit(self, *, action, actor_id, details, workspace_id=None):
        if self.audit_down:
            raise RuntimeError("no database")
        self.audits.append((action, details["outcome"], details["actor_role"], details))

    def find_active_person(self, *, user_id=None, email=None):
        for p in self.people.values():
            if p.id == user_id or p.email == email:
                return {"id": p.id, "email": p.email, "display_name": p.display_name}
        return None

    def model_deployment_access(self, *_a):
        return None

    # The transfer record, as ComputeRepository keeps it on the row.
    transfer = None
    claims = True

    def claim_transfer(self, _id, owner_id, tier, transfer):
        assert (owner_id, tier) == (self.workspace.owner_id, self.workspace.access_tier.value)
        if self.claims:
            self.transfer = {**transfer, "status": "running"}
        return self.claims

    def get_transfer(self, _id):
        return self.transfer

    def touch_transfer(self, _id, transfer_id):
        return self.transfer["id"] == transfer_id and self.transfer["status"] == "running"

    def abandon_transfer(self, _id, transfer_id, status, reason):
        if not self.touch_transfer(_id, transfer_id):
            return False
        self.transfer.update(status="failed", reason=reason, left=status)
        return True

    def __getattr__(self, name):  # any write a refused call must not reach
        if name.startswith(("__", "grants", "writes")):
            raise AttributeError(name)

        def write(*a, **k):
            self.writes.append(name)
            return MagicMock()
        return write

    def outcomes(self):
        return [a[:3] for a in self.audits]


@pytest.fixture
def world(monkeypatch):
    def build(ws=None):
        ws = ws or _app()
        repo, forgejo, pod = Repo(ws), Forgejo(), FakePod()
        prov = MagicMock()
        prov.stop_workspace = AsyncMock()
        prov.start_workspace = AsyncMock(return_value=ws)
        prov.delete_workspace = AsyncMock()

        async def transfer(_id, claimed):
            repo.transfer["status"] = "succeeded"
            return ws.model_copy(update={"status": WorkspaceStatus.STOPPED})
        prov.transfer_workspace = AsyncMock(side_effect=transfer)
        prov.refresh_workspace_runtime_status = AsyncMock(side_effect=RuntimeError("no k8s"))
        prov.runtime_health = AsyncMock(return_value={
            "ready": False, "restart_count": 3, "crash_reason": "Out of memory", "replicas": 1})
        pod.logs = "row 1: customer data"
        pod.delete_namespace = AsyncMock()
        pod.workspace_pod_metrics = AsyncMock(
            return_value={ws.slug: {"cpu_millicores": 7.0, "memory_mib": 9.0}})
        for mod in (ws_routes, runtimes_module, metrics_proxy, native, pv_files, favorites):
            monkeypatch.setattr(mod, "get_repository", lambda: repo)
        monkeypatch.setattr(ws_routes, "get_provisioner", lambda: prov)
        for gate in ("_require_module_read", "_require_module_edit"):
            monkeypatch.setattr(ws_routes, gate, lambda _u: None)
        monkeypatch.setattr(ws_routes, "publish_runtime_event", lambda *a, **k: None)
        monkeypatch.setattr("core.compute.k8s_client.get_k8s_client", lambda: pod)
        for mod in (da, runtime_transfer, workspace_membership, foundry_read, runtimes_module):
            if hasattr(mod, "get_forgejo"):
                monkeypatch.setattr(mod, "get_forgejo", lambda: forgejo)
        monkeypatch.setattr(model_runtimes_internal, "get_compute_settings",
                            lambda: SimpleNamespace(serving_internal_token=INTERNAL))
        monkeypatch.setattr(app_deploys, "START_SETTLE_SECONDS", 0)
        monkeypatch.setattr(app_deploys, "START_POLL_SECONDS", 0)
        monkeypatch.setattr(runtimes_module, "_runtime_health", pod.health)

        @asynccontextmanager
        async def lifespan(_app):  # let deploy workers end with the client
            yield
            while app_deploys._TASKS:
                await asyncio.gather(*list(app_deploys._TASKS), return_exceptions=True)

        app = FastAPI(lifespan=lifespan)
        for mod in (foundry_read, runtimes_module, runtime_settings, runtime_access,
                    runtime_transfer, model_runtimes_internal, metrics_proxy, native,
                    pv_files, ws_routes):
            app.include_router(mod.router)
        w = SimpleNamespace(ws=ws, repo=repo, prov=prov, pod=pod, forgejo=forgejo, user=OWNER)
        app.dependency_overrides[get_current_user] = lambda: w.user
        app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None

        def call(who, method, path, body=None):
            w.user = who
            with TestClient(app, raise_server_exceptions=True) as client:
                return client.request(method, path.format(id=ws.id, ns=ws.namespace), json=body)
        w.call = call
        w.touched = lambda: (
            repo.writes or repo.rows or repo.transfer or pod.scripts or pod.delete_namespace.await_count
            or any(m.await_count for m in (prov.stop_workspace, prov.start_workspace,
                                           prov.delete_workspace, prov.transfer_workspace)))
        return w
    return build


VIEW = [("GET", "/workspaces/{id}", None), ("GET", "/runtimes/{id}", None),
        ("GET", "/runtimes/{id}/health", None), ("GET", "/runtimes/{id}/deploys", None),
        ("GET", "/foundry/workspaces/acme/runtimes/{id}", None)]
STOP = [("POST", "/workspaces/{id}/stop", None)]
ROLLBACK = [("POST", "/runtimes/{id}/rollback", {})]
TRANSFER = [("POST", "/runtimes/{id}/transfer", {"new_owner_email": "mo@example.com"})]
DELETE = [("DELETE", "/workspaces/{id}", None)]
# What stays with the owner: running code, reading what it wrote, settings, sharing.
OWNER_ONLY = [
    ("POST", "/runtimes/{id}/deploy", {"ref": "main"}),
    ("POST", "/workspaces/{id}/start", None),
    ("PATCH", "/runtimes/{id}/access", {"access_tier": "private"}),
    ("PATCH", "/runtimes/{id}/access", {"access_tier": "authenticated"}),
    ("PATCH", "/runtimes/{id}/settings", {"app_port": 9000}),
    ("PATCH", "/workspaces/{id}", {"name": "mine now"}),
    ("GET", "/workspaces/{id}/logs", None),
    ("GET", "/runtimes/{id}/logs/stream", None),
    ("GET", "/workspaces/{id}/injected-env", None),
    ("GET", "/workspaces/{id}/open-url", None),
    ("GET", "/workspaces/{id}/files", None),
    ("GET", "/workspaces/{id}/files/read?path=app.py", None),
    ("GET", "/workspaces/{id}/access", None),
    ("PUT", "/workspaces/{id}/access", {"grants": []}),
    ("POST", "/runtimes/{id}/commit", {"message": "x"}),
    ("GET", "/runtimes/{id}/git", None),
    ("POST", "/runtimes/{id}/upgrade", {}),
    ("POST", "/runtimes/{id}/snapshot", {}),
    ("GET", "/runtimes/{id}/snapshots", None),
    ("POST", "/runtimes/{id}/snapshot/s1/revert", {}),
    ("GET", "/runtimes/{id}/ssh", None),
    ("GET", "/runtimes/{id}/output", None),
    ("GET", "/runtimes/{id}/usage", None),
]
EVERYTHING = VIEW + STOP + ROLLBACK + TRANSFER + DELETE + OWNER_ONLY
_ids = lambda r: f"{r[0]} {r[1]}" if isinstance(r, tuple) else None  # noqa: E731


def test_the_routes_named_here_exist(world):
    """A typo above would pass every 404 test. FastAPI's own 404 says 'Not Found'."""
    w = world()
    for method, path, body in EVERYTHING:
        r = w.call(STRANGER, method, path, body)
        assert r.status_code != 405 and r.json().get("detail") != "Not Found", (method, path)


# ── private: does not exist for anyone else (ac-3) ─────────────────────────

@pytest.mark.parametrize("route", EVERYTHING, ids=_ids)
@pytest.mark.parametrize("who", [ADMIN, MEMBER, STRANGER, SERVICE, NAMESAKE],
                         ids=["admin", "member", "stranger", "service", "namesake"])
def test_a_private_application_answers_404_and_nothing_happens(world, who, route):
    w = world(_app("private"))
    r = w.call(who, *route)
    expected = {404} if who in (ADMIN, MEMBER) or "/foundry/" not in route[1] else {403, 404}
    assert r.status_code in expected, r.text
    assert "shop" not in r.text and "olga" not in r.text.lower()
    assert not w.touched()


@pytest.mark.parametrize("route", VIEW + STOP + DELETE, ids=_ids)
def test_a_group_grant_does_not_open_a_private_application(world, route):
    w = world(_app("private"))
    w.repo.grants[STRANGER.id] = WorkspaceAccessLevel.ADMIN
    assert w.call(STRANGER, *route).status_code in (403, 404)
    assert not w.touched()


def test_lists_and_metrics_do_not_reveal_a_private_application(world):
    for ws in (_app("private"), _app("workspace", rtype=RuntimeType.MODEL)):
        w = world(ws)
        for who in (ADMIN, MEMBER, STRANGER):
            assert w.call(who, "GET", "/runtimes?all=true").json() in ([], {"runtimes": []})
            r = w.call(who, "GET", "/runtimes/{id}/metrics")
            assert r.json() == {"cpu_millicores": 0.0, "memory_mib": 0.0}
            r = w.call(who, "GET", "/runtimes/{id}/metrics/series?query=cpu")
            assert r.status_code == 404
            assert w.call(who, "POST", "/volumes/{ns}/inspect").status_code == 404
            assert w.call(who, "DELETE", "/volumes/{ns}").status_code == 404
        for who in (ADMIN, MEMBER):
            r = w.call(who, "GET", "/foundry/workspaces/acme/runtimes")
            assert r.status_code == 200 and "shop" not in r.text
        assert "shop" in w.call(ROOT, "GET", "/runtimes?all=true").text
        assert "shop" in w.call(OWNER, "GET", "/runtimes?all=true").text


# ── shared: members see (ac-2), admins manage (ac-1) ───────────────────────

@pytest.mark.parametrize("tier", ["workspace", "authenticated", "public"])
@pytest.mark.parametrize("who", [ADMIN, MEMBER], ids=["admin", "member"])
def test_a_shared_application_is_seen_without_its_credentials_or_output(world, who, tier):
    w = world(_app(tier))
    for route in VIEW:
        r = w.call(who, *route)
        assert r.status_code == 200, (route, r.text)
        for hidden in ("SECRET=1", str(w.ws.lake_key_id), "catalyst-ws-shop", "customer data"):
            assert hidden not in r.text, (route, hidden)
    assert "customer data" in w.call(OWNER, "GET", "/runtimes/{id}/health").text
    assert "shop" in w.call(who, "GET", "/runtimes?all=true").text
    assert w.call(who, "GET", "/runtimes/{id}/metrics").json()["memory_mib"] == 9.0
    assert not w.touched()


@pytest.mark.parametrize("route", STOP + ROLLBACK + TRANSFER + DELETE + OWNER_ONLY, ids=_ids)
def test_a_member_cannot_change_a_shared_application(world, route):
    w = world()
    assert w.call(MEMBER, *route).status_code == 403
    assert not w.touched()
    if route[0] != "GET":
        assert w.repo.outcomes()[0][1:] == ("refused", "member")


@pytest.mark.parametrize("route", OWNER_ONLY, ids=_ids)
def test_an_admin_does_not_deploy_start_read_or_share(world, route):
    w = world()
    assert w.call(ADMIN, *route).status_code == 403
    assert not w.touched()


@pytest.mark.parametrize("route", EVERYTHING, ids=_ids)
@pytest.mark.parametrize("who", [STRANGER, SERVICE, NAMESAKE],
                         ids=["stranger", "service", "namesake"])
def test_someone_outside_the_workspace_cannot_reach_a_shared_application(world, who, route):
    if who is NAMESAKE and route in VIEW:
        pytest.skip("Forgejo membership by name decides reads, as for every project route")
    w = world()
    w.forgejo.members.discard("ada")
    r = w.call(who, *route)
    assert r.status_code in (403, 404), r.text
    assert not w.touched()


@pytest.mark.parametrize("who", [ADMIN, OWNER, ROOT], ids=["admin", "owner", "root"])
def test_stop_roll_back_transfer_and_delete(world, who):
    role = {"ada": "workspace_admin", "olga": "owner", "root": "super_admin"}[
        who.email.split("@")[0]]
    w = world()
    assert w.call(who, *STOP[0]).status_code == 200
    w.prov.stop_workspace.assert_awaited_once_with(w.ws.id, who.id)

    r = w.call(who, *ROLLBACK[0])
    assert r.status_code == 202, r.text
    assert "--disambiguate=abc1234" in w.pod.script("fetch")

    r = w.call(who, *TRANSFER[0])
    assert r.status_code == 202, r.text
    assert (r.json()["status"], r.json()["done"]) == ("running", False)
    runtime_id, claimed = w.prov.transfer_workspace.await_args.args
    assert (runtime_id, claimed["from"], claimed["to"]) == (
        w.ws.id, str(OWNER.id), str(MEMBER.id))
    ended = w.call(who, "GET", r.json()["status_url"]).json()
    assert ended["transferred"] and "Mo has to start it" in ended["next"]

    assert w.call(who, *DELETE[0]).status_code == 204
    w.prov.delete_workspace.assert_awaited_once_with(w.ws.id, who.id)

    assert w.repo.outcomes() == [
        ("stop", "started", role), ("stop", "succeeded", role),
        ("rollback", "started", role), ("rollback", "accepted", role),
        ("rollback", "succeeded", role),
        ("transfer", "started", role), ("transfer", "accepted", role),
        ("transfer", "succeeded", role),
        ("delete", "started", role), ("delete", "succeeded", role)]
    first, moved = w.repo.audits[0][3], w.repo.audits[7][3]
    assert (moved["actor_id"], moved["actor_email"]) == (str(who.id), who.email)
    assert (first["name"], first["workspace"], first["project"], first["access"]) == (
        "shop", "acme", "acme/web", "workspace")
    assert (first["owner_id"], first["actor_id"], first["actor_email"]) == (
        str(OWNER.id), str(who.id), who.email)
    assert (moved["previous_owner_id"], moved["new_owner_id"]) == (
        str(OWNER.id), str(MEMBER.id))


def test_an_admin_rolls_back_only_to_what_was_deployed_here(world):
    w = world()
    r = w.call(ADMIN, "POST", "/runtimes/{id}/rollback", {"sha": "bad0bad"})
    assert r.status_code in (400, 404, 409) and not w.touched()


def test_nothing_is_done_when_it_cannot_be_audited(world):
    w = world()
    w.repo.audit_down = True
    for route in STOP + ROLLBACK + TRANSFER + DELETE:
        assert w.call(ADMIN, *route).status_code == 503, route
    assert not w.touched()


def test_a_failure_is_audited_as_one(world):
    w = world()
    w.prov.stop_workspace.side_effect = ValueError("busy")
    assert w.call(ADMIN, *STOP[0]).status_code == 400
    assert w.repo.outcomes()[-1][1] == "failed" and w.repo.audits[-1][3]["reason"] == "busy"


def test_everything_closes_when_forgejo_is_down(world):
    w = world()
    w.forgejo.down = True
    for route in VIEW[:4] + STOP + ROLLBACK + TRANSFER + DELETE:
        assert w.call(ADMIN, *route).status_code == 404
    assert not w.touched()
    assert w.call(OWNER, *STOP[0]).status_code == 200


def test_group_grants_keep_working_on_a_shared_application(world):
    w = world()
    w.repo.grants[STRANGER.id] = WorkspaceAccessLevel.EDITOR
    assert w.call(STRANGER, *VIEW[0]).status_code == 200
    assert w.call(STRANGER, *STOP[0]).status_code == 200
    assert w.call(STRANGER, *DELETE[0]).status_code == 403
    assert w.call(STRANGER, *TRANSFER[0]).status_code == 403
    assert w.call(STRANGER, "POST", "/runtimes/{id}/deploy", {"ref": "main"}).status_code == 403


def test_a_start_is_bound_to_the_owner_the_caller_was_checked_against(world):
    w = world(_app(status=WorkspaceStatus.STOPPED))
    w.call(OWNER, "POST", "/workspaces/{id}/start")
    assert w.prov.start_workspace.await_args.kwargs == {"expected_owner_id": OWNER.id}


# ── transfer: to whom, and what refuses it ─────────────────────────────────

@pytest.mark.parametrize("to", ["eve@example.com", "nobody@example.com", "ada@elsewhere.example"])
def test_the_new_owner_must_be_an_active_member_and_the_answer_does_not_say_why(world, to):
    w = world()
    w.repo.people[NAMESAKE.email] = NAMESAKE
    r = w.call(ADMIN, "POST", "/runtimes/{id}/transfer", {"new_owner_email": to})
    assert r.status_code == 422
    assert r.json()["detail"] == workspace_membership.NOT_ELIGIBLE
    assert not w.touched() and w.repo.outcomes()[-1][1] == "failed"


def test_transfer_refusals(world):
    w = world()
    path = "/runtimes/{id}/transfer"
    assert w.call(ADMIN, "POST", path, {"new_owner_id": str(OWNER.id)}).status_code == 409
    for bad in ({}, {"new_owner_id": str(MEMBER.id), "new_owner_email": "mo@example.com"},
                {"new_owner_email": "mo@example.com", "access_tier": "public"}):
        assert w.call(ADMIN, "POST", path, bad).status_code == 422
    assert not w.touched()
    w.repo.claims = False
    assert w.call(ADMIN, *TRANSFER[0]).status_code == 409
    assert not w.touched()
    w.repo.claims = True
    w.prov.transfer_workspace.side_effect = TransferFailed("the pod stayed", WorkspaceStatus.ERROR)
    ended = w.call(ADMIN, "GET", w.call(ADMIN, *TRANSFER[0]).json()["status_url"]).json()
    assert (ended["status"], ended["done"], ended["transferred"]) == ("failed", True, False)
    assert "not transferred: the pod stayed" in ended["reason"]
    assert w.repo.transfer["left"] == "error"
    assert w.repo.outcomes()[-1] == ("transfer", "failed", "workspace_admin")
    w.prov.transfer_workspace.side_effect = RuntimeError("db password is hunter2")
    ended = w.call(ADMIN, "GET", w.call(ADMIN, *TRANSFER[0]).json()["status_url"]).json()
    assert ended["status"] == "failed" and "hunter2" not in str(ended)
    locked = world(_app(locked=True))
    assert locked.call(ADMIN, *TRANSFER[0]).status_code == 409 and not locked.touched()


def test_only_an_application_is_transferred_here(world):
    for rtype in (RuntimeType.MODEL, RuntimeType.DEVELOPMENT, RuntimeType.AGENT):
        w = world(_app(rtype=rtype))
        assert w.call(OWNER, *TRANSFER[0]).status_code == 409
        assert w.call(ADMIN, *TRANSFER[0]).status_code == 404
        assert not w.touched()


def test_the_owner_and_a_super_admin_transfer_a_private_one(world):
    for who in (OWNER, ROOT):
        w = world(_app("private"))
        assert w.call(who, *TRANSFER[0]).status_code == 202


def test_who_may_follow_a_transfer(world):
    """Whoever asked for it, to its end, though the application is private and
    someone else's by then; nobody else learns that there is one."""
    w = world(_app("private"))
    url = w.call(OWNER, *TRANSFER[0]).json()["status_url"]
    w.ws.owner_id = MEMBER.id
    assert w.call(OWNER, "GET", url).json()["transferred"] is True
    assert w.call(MEMBER, "GET", url).status_code == 200
    for who in (ADMIN, STRANGER):
        assert w.call(who, "GET", url).json() == {"detail": da.NOT_FOUND}
    other = f"/runtimes/{{id}}/transfers/{uuid4()}"
    assert w.call(MEMBER, "GET", other).status_code == 404
    assert w.call(OWNER, "GET", other).json() == {"detail": da.NOT_FOUND}


def test_the_health_of_a_deleted_application_is_404(world):
    w = world(_app(status=WorkspaceStatus.TERMINATED))
    for who in (OWNER, ROOT):
        assert w.call(who, "GET", "/runtimes/{id}/health").status_code == 404
    w.prov.runtime_health.assert_not_awaited()


# ── model containers ───────────────────────────────────────────────────────

def test_serving_removes_and_reassigns_model_containers_only(world):
    path = f"/internal/serving/model-runtimes/{{id}}?actor_id={ADMIN.id}"
    good = {"X-Internal-Token": INTERNAL}

    def send(w, method, path, headers, body=None):
        app = FastAPI()
        app.include_router(model_runtimes_internal.router)
        return TestClient(app).request(method, path.format(id=w.ws.id), headers=headers, json=body)

    w = world(_app(rtype=RuntimeType.MODEL))
    for headers in ({}, {"X-Internal-Token": "wrong"}):
        assert send(w, "DELETE", path, headers).status_code == 403
        assert send(w, "PUT", "/internal/serving/model-runtimes/{id}/owner", headers,
                    {"owner_id": str(MEMBER.id)}).status_code == 403
    assert not w.touched()
    assert send(w, "PUT", "/internal/serving/model-runtimes/{id}/owner", good,
                {"owner_id": str(MEMBER.id)}).status_code == 204
    assert w.repo.writes == ["set_model_runtime_owner"]
    assert send(w, "DELETE", path, good).status_code == 204
    w.prov.delete_workspace.assert_awaited_once_with(w.ws.id, ADMIN.id)
    w.pod.delete_namespace.assert_awaited_once_with(w.ws.namespace)
    assert w.repo.writes[-1] == "delete_workspace_row"

    other = world(_app())
    assert send(other, "DELETE", path, good).status_code == 404 and not other.touched()


def test_the_internal_surface_is_closed_without_a_configured_token(monkeypatch):
    monkeypatch.setattr(model_runtimes_internal, "get_compute_settings",
                        lambda: SimpleNamespace(serving_internal_token=""))
    with pytest.raises(HTTPException) as e:
        model_runtimes_internal.require_serving("")
    assert e.value.status_code == 503


@pytest.mark.parametrize("who,access,status", [
    (OWNER, "private", None), (ROOT, "private", None), (MEMBER, "workspace", None),
    (MEMBER, "private", 404), (ADMIN, "private", 404), (MEMBER, None, 404)])
def test_model_metrics_follow_the_deployments_access(world, who, access, status):
    w = world()
    w.repo.list_workspaces_for_user = lambda *a, **k: [w.ws]
    w.repo.model_deployment_access = lambda *a: {"access": access, "owner_id": OWNER.id}
    if status is None:
        metrics_proxy._model_scope_or_403("acme", "web", "churn", who)
    else:
        with pytest.raises(HTTPException) as e:
            metrics_proxy._model_scope_or_403("acme", "web", "churn", who)
        assert e.value.status_code == status


# ── a rollback cannot be redirected ────────────────────────────────────────

def test_a_branch_named_like_the_recorded_commit_does_not_redirect_a_rollback(tmp_path):
    def git(*a):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=tmp_path,
            check=True, capture_output=True, text=True).stdout.strip()

    def resolve(sha):
        return subprocess.run(["sh", "-c", app_deploys._recorded_commit(sha)], cwd=tmp_path,
                              capture_output=True, text=True).stdout.split()

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "deployed")
    good = git("rev-parse", "HEAD")
    git("commit", "-q", "--allow-empty", "-m", "never deployed")
    short, bad = good[:7], git("rev-parse", "HEAD")
    git("branch", short)
    git("tag", short)
    assert git("rev-parse", "--verify", f"refs/heads/{short}") == bad
    assert resolve(short) == [good]
    assert resolve("0" * 7) == []


# ── the clone on the volume after a transfer ───────────────────────────────

@pytest.mark.parametrize("token,credential", [("newtoken", "oauth2:newtoken@"), (None, "")])
def test_the_clone_gets_the_new_owners_credential_or_none(monkeypatch, tmp_path, token, credential):
    from core.compute.config import get_compute_settings
    from core.compute.provisioner import WorkspaceProvisioner

    repo = MagicMock()
    repo.transferred_to.return_value = "mo@example.com"
    mint = AsyncMock(return_value=token)
    monkeypatch.setattr("services.compute.clone_token._mint_for", mint)
    p = WorkspaceProvisioner(repo, MagicMock(), get_compute_settings())
    spec = asyncio.run(p._git_rekey_container(_app(), "application"))
    mint.assert_awaited_once_with("mo", "mo@example.com")

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    # Where the former owner's code could have pointed it.
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin",
                    "https://oauth2:oldtoken@evil.example/x.git"], check=True)
    script = spec.command[-1].replace("/home/workspace", str(tmp_path)).replace(
        "chown 1000:1000 .git/config", "true")
    subprocess.run(["sh", "-c", script], check=True,
                   env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"})
    config = (tmp_path / ".git/config").read_text()
    host = get_compute_settings().forgejo_public_host
    assert f"url = https://{credential}{host}/acme/web.git" in config
    assert "oldtoken" not in config and "evil.example" not in config

    repo.transferred_to.return_value = None
    assert asyncio.run(p._git_rekey_container(_app(), "application")) is None
    assert asyncio.run(p._git_rekey_container(_app(), "development")) is None
