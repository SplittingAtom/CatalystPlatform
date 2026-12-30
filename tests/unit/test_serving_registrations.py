"""Register and deploy a model from a project commit without a long request
(CAT-392): the request returns an id at once, one status moves through
validating, deploying and healthy (or failed with the reason), the version
records its commit, and an interrupted registration does not stay in flight.

The registry, deployments and compute are in-memory fakes; the validation
funnel (registry_api._register_staged_version) and Forgejo's HTTP surface
are real code against a mock transport.
"""

import io
import json
import tarfile
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import _app_key_allows, get_current_user
from core.user_api_keys_repository import AppKeyPrincipal
from services.serving import registrations as work
from services.serving import registrations_api, registry_api
from services.serving.authz import ServingAuthz
from services.serving.orchestrator import QuotaExceededError
from services.serving.registrations_repository import (FINAL, IN_FLIGHT,
                                                       RegistrationInFlightError)
from services.serving.validation import SandboxError, Verdict

BASE = "/workspaces/acme/projects/web/models/churn/registrations"
SHA = "a3f1c9" + "0" * 34
BODY = {"path": "models/churn/model.tar.gz", "ref": "main"}
UNSAFE = ["../../../other/secret/raw/m.json", "models/../../x", "..", "/etc/x",
          "a//b", "a\\..\\b", "%2e%2e/%2e%2e/x", "%252e%252e/x", "a\nb"]


def _model_tar(signed=True) -> bytes:
    mlmodel = {"flavors": {"sklearn": {"pickled_model": "model.pkl"}}}
    if signed:
        mlmodel["signature"] = {
            "inputs": json.dumps([{"name": "age", "type": "double"}]),
            "outputs": json.dumps([{"type": "double"}])}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, content in {"MLmodel": yaml.safe_dump(mlmodel).encode(),
                              "model.pkl": b"x"}.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return buf.getvalue()


class Forge:
    """Forgejo: the commit list resolves a ref, raw serves the file."""

    def __init__(self):
        self.calls, self.file, self.refs = [], _model_tar(), {"main": SHA, "": SHA}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, sudo = request.url.raw_path.decode(), request.headers.get("Sudo")
        self.calls.append((path, sudo))
        if path.startswith("/api/v1/users/"):
            name = path.rsplit("/", 1)[1]
            return httpx.Response(200, json={"login": name, "email": f"{name}@example.com"})
        if sudo != "alice":
            return httpx.Response(404)
        if path == "/api/v1/repos/acme/web":
            return httpx.Response(200, json={"permissions": {"push": True}})
        if request.url.path == "/api/v1/repos/acme/web/commits":
            sha = self.refs.get(request.url.params.get("sha", ""))
            return httpx.Response(200, json=[{"sha": sha}]) if sha else httpx.Response(404)
        if "/raw/" in path and self.file is not None:
            return httpx.Response(200, content=self.file)
        return httpx.Response(404)


class Registrations:
    """RegistrationsRepository in memory, same conditions on every write."""

    def __init__(self, world):
        self.rows, self.world, self.clock = {}, world, 0.0

    def _in_flight(self, model_id):
        return [r for r in self.rows.values()
                if r["model_id"] == model_id and r["status"] in IN_FLIGHT]

    def create(self, **kw):
        if self._in_flight(kw["model_id"]):
            raise RegistrationInFlightError()
        row = {"id": str(uuid4()), "status": "validating", "message": "",
               "failed_step": None, "version_id": None, "version": None,
               "deployment_id": None, "history_id": None, "updated_at": self.clock,
               "finished_at": None, "created_at": len(self.rows), **kw}
        self.rows[row["id"]] = row
        return dict(row)

    def get(self, rid):
        return dict(self.rows[rid]) if rid in self.rows else None

    def in_flight_for_model(self, model_id):
        return next((dict(r) for r in self._in_flight(model_id)), None)

    def list_in_flight(self):
        return [dict(r) for r in self.rows.values() if r["status"] in IN_FLIGHT]

    def list_for_model(self, model_id, limit=20):
        rows = [dict(r) for r in self.rows.values() if r["model_id"] == model_id]
        return sorted(rows, key=lambda r: -r["created_at"])[:limit]

    def heartbeat(self, rid):
        row = self.rows[rid]
        if row["status"] != "validating":
            return False
        row["updated_at"] = self.clock
        return True

    def set_version(self, rid, *, version_id, version):
        self.rows[rid].update(version_id=version_id, version=version)

    def start_deploying(self, rid, *, deployment_id, history_id):
        row = self.rows[rid]
        if row["status"] != "validating":
            return False
        row.update(status="deploying", message="", deployment_id=deployment_id,
                   history_id=history_id)
        return True

    def finish(self, rid, *, expect, status, message=""):
        assert expect in IN_FLIGHT and status in FINAL
        row = self.rows[rid]
        if row["status"] != expect:
            return False
        row.update(status=status, message=message, finished_at=self.clock,
                   failed_step=expect if status == "failed" else None)
        return True

    def fail_if_silent(self, rid, *, seconds, message):
        row = self.rows[rid]
        if row["status"] != "validating" or row["updated_at"] >= self.clock - seconds:
            return False
        row.update(status="failed", message=message, failed_step="validating",
                   finished_at=self.clock)
        return True

    def deploy_outcome(self, history_id):
        h = self.world.history.get(history_id)
        if h is None:
            return None
        return {"status": h["status"], "message": h["message"],
                "deleted": self.world.deployment is None}


class World:
    """Registry, artifact store, sandbox, deployments and the deploy watcher."""

    def __init__(self):
        self.model, self.versions, self.deployment, self.history = None, [], None, {}
        self.stored, self.events, self.published = [], [], []
        self.verdict = Verdict(ok=True, implementation="sklearn")
        self.deploy_error, self.quota_error = None, None
        self.hold, self.release = threading.Event(), threading.Event()
        self.hold_deploy, self.deploys = False, []
        self.registrations = Registrations(self)
        self.registry = self.deployments = self.orchestrator = self.artifacts = self
        self.validator = self

    def record(self, kind, subject, data, **kw):
        self.events.append(kind)
        self.published.append((kind, subject, data, kw))

    # registry
    def get_model_by_id(self, model_id):
        return self.model if self.model and self.model["id"] == model_id else None

    def get_model(self, workspace, project, slug):
        return self.model if self.model and self.model["slug"] == slug else None

    def create_model(self, **kw):
        self.model = {"id": str(uuid4()), **kw}
        return self.model

    def next_version_number(self, model_id):
        return len(self.versions) + 1

    def create_version(self, **kw):
        self.versions.append({"id": str(uuid4()), **kw})
        return dict(self.versions[-1])

    def get_version_by_id(self, version_id):
        return next((v for v in self.versions if v["id"] == version_id), None)

    def set_validation(self, version_id, *, status, message=""):
        v = self.get_version_by_id(version_id)
        v.update(validation_status=status, validation_message=message)
        return dict(v)

    # artifact store and sandbox
    def put(self, staged, key):
        self.stored.append(key)

    async def run(self, version_id):
        await self._held(self.hold)
        if isinstance(self.verdict, Exception):
            raise self.verdict
        return self.verdict

    async def _held(self, flag):
        import asyncio
        flag.set()
        while self.hold_now and not self.release.is_set():
            await asyncio.sleep(0.01)

    hold_now = False

    # deployments
    def get_by_model(self, model_id):
        return self.deployment

    def get(self, deployment_id):
        return self.deployment

    def create_deployment(self, **kw):
        self.deployment = {"id": str(uuid4()), "status": "deploying",
                           "status_message": "", "runtime_id": None, **kw}
        return dict(self.deployment)

    def set_status(self, deployment_id, *, status, status_message=""):
        self.deployment.update(status=status, status_message=status_message)

    def history_start(self, **kw):
        h = {"id": str(uuid4()), "status": "started", "message": "", **kw}
        self.history[h["id"]] = h
        return dict(h)

    # orchestrator
    def check_quota(self, workspace):
        if self.quota_error:
            raise QuotaExceededError(self.quota_error)

    async def run_deploy(self, *, history, version, action, jwt, **kw):
        import asyncio
        self.deploys.append({"action": action, "version": version["version"],
                             "credential": jwt})
        while self.hold_deploy and not self.release.is_set():
            await asyncio.sleep(0.01)
        row = self.history[str(history["id"])]
        if self.deploy_error:
            row.update(status="aborted" if kw.get("previous_runtime_id") else "failed",
                       message=self.deploy_error)
            self.deployment.update(status="failed", status_message=self.deploy_error)
        else:
            row["status"] = "succeeded"
            self.deployment.update(status="healthy", status_message="",
                                   runtime_id="rt-" + uuid4().hex[:6])


@pytest.fixture
def forge(monkeypatch):
    handler, real = Forge(), httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(
        transport=httpx.MockTransport(handler), **kw))
    return handler


@pytest.fixture
def client(forge, monkeypatch):
    world = World()
    for module in (registry_api, registrations_api, work):
        monkeypatch.setattr(module, "publish_serving_event", world.record)
    monkeypatch.setattr(work, "HEARTBEAT_SECONDS", 0.01)
    app = FastAPI()
    app.include_router(registry_api.router)
    app.include_router(registrations_api.router)
    state = app.state
    state.authz = ServingAuthz("http://forge", "admin-token")
    state.config = SimpleNamespace(artifact_max_bytes=1024 * 1024)
    for name in ("registry", "registrations", "deployments", "orchestrator",
                 "artifacts", "validator"):
        setattr(state, name, getattr(world, name))
    user = SimpleNamespace(id="u-1", email="alice@example.com", is_super_admin=False)
    app.dependency_overrides[get_current_user] = lambda: user
    # ``with``: one event loop for the whole test, so the task outlives the request.
    with TestClient(app, headers={"Authorization": "Bearer caller-jwt"}) as c:
        c.world, c.user, c.forge = world, user, forge
        yield c
        world.release.set()


def _settled(client, rid, until=FINAL):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        got = client.get(f"{BASE}/{rid}").json()
        if got["status"] in until:
            return got
        time.sleep(0.01)
    raise AssertionError(f"registration stayed {got['status']}")


# -- ac-1: an id at once ------------------------------------------------------

def test_registering_returns_an_id_before_the_validation_finishes(client):
    world = client.world
    world.hold_now = True
    started = time.monotonic()
    resp = client.post(BASE, json=BODY)
    assert resp.status_code == 202 and time.monotonic() - started < 2
    body = resp.json()
    assert body["id"] and body["status"] == "validating" and body["in_flight"]
    assert body["commit"] == SHA and body["model"] == "churn"

    assert world.hold.wait(5)                       # the sandbox is running now
    assert client.get(f"{BASE}/{body['id']}").json()["status"] == "validating"
    world.release.set()
    assert _settled(client, body["id"])["status"] == "healthy"


# -- ac-2: one status through validating, deploying, healthy | failed ---------

def test_status_moves_through_validating_deploying_and_healthy(client):
    world = client.world
    world.hold_deploy = True
    rid = client.post(BASE, json=BODY).json()["id"]
    during = _settled(client, rid, until=("deploying",))
    assert during["version"] == 1 and during["deployment"]["status"] == "deploying"
    world.release.set()

    done = _settled(client, rid)
    assert (done["status"], done["message"], done["failed_step"]) == ("healthy", "", None)
    assert done["deployment"]["status"] == "healthy" and not done["in_flight"]
    assert world.deploys == [{"action": "deploy", "version": 1,
                              "credential": "Bearer caller-jwt"}]
    assert world.versions[0]["validation_status"] == "valid"
    assert "serving.deployment.created" in world.events


def test_rejected_model_fails_with_the_validation_message(client):
    client.world.verdict = Verdict(ok=False, message="pandas==1.0.0 (image has pandas==2.2.3)")
    done = _settled(client, client.post(BASE, json=BODY).json()["id"])
    assert done["status"] == "failed" and done["failed_step"] == "validating"
    assert done["message"] == "pandas==1.0.0 (image has pandas==2.2.3)"
    assert done["version"] == 1                     # kept as a record
    assert client.world.versions[0]["validation_status"] == "rejected"
    assert client.world.deploys == [] and client.world.deployment is None


def test_unsigned_model_fails_with_the_static_check_message(client):
    client.forge.file = _model_tar(signed=False)
    done = _settled(client, client.post(BASE, json=BODY).json()["id"])
    assert done["status"] == "failed" and "signature" in done["message"].lower()
    assert client.world.versions == []


def test_sandbox_that_cannot_run_fails_and_never_deploys(client):
    client.world.verdict = SandboxError("could not start the validation sandbox")
    done = _settled(client, client.post(BASE, json=BODY).json()["id"])
    assert done["status"] == "failed" and "validation could not run" in done["message"]
    assert client.world.versions[0]["validation_status"] == "validating"
    assert client.world.deploys == []


def test_file_missing_at_the_commit_fails_with_its_path(client):
    client.forge.file = None
    done = _settled(client, client.post(BASE, json=BODY).json()["id"])
    assert done["status"] == "failed"
    assert done["message"] == ("'models/churn/model.tar.gz' was not found at commit "
                               "a3f1c9000000 of acme/web")


def test_failed_deploy_fails_with_the_deploy_message(client):
    client.world.deploy_error = "ImagePullBackOff"
    done = _settled(client, client.post(BASE, json=BODY).json()["id"])
    assert (done["status"], done["failed_step"], done["message"]) == (
        "failed", "deploying", "ImagePullBackOff")
    assert client.world.versions[0]["validation_status"] == "valid"


def test_second_registration_promotes_the_existing_deployment(client):
    world = client.world
    _settled(client, client.post(BASE, json=BODY).json()["id"])
    done = _settled(client, client.post(BASE, json=BODY).json()["id"])
    assert done["status"] == "healthy" and done["version"] == 2
    assert [d["action"] for d in world.deploys] == ["deploy", "promote"]
    assert world.events.count("serving.model.registered") == 1


def test_register_only_ends_registered_without_a_credential(client):
    client.headers.pop("Authorization")
    done = _settled(client, client.post(BASE, json={**BODY, "deploy": False}).json()["id"])
    assert done["status"] == "registered" and done["deployment"] is None
    assert client.world.deploys == []


def test_quota_reached_during_validation_leaves_a_valid_version(client):
    world = client.world
    world.hold_now = True
    rid = client.post(BASE, json=BODY).json()["id"]
    assert world.hold.wait(5)
    world.quota_error = "Model deployment limit reached (5 of 5 for this workspace)."
    world.release.set()
    done = _settled(client, rid)
    assert done["status"] == "failed" and "v1 is registered and valid" in done["message"]
    assert "limit reached" in done["message"]


# -- ac-3: the commit ---------------------------------------------------------

def test_version_records_the_commit_and_is_read_at_it(client):
    done = _settled(client, client.post(BASE, json=BODY).json()["id"])
    version = client.world.versions[0]
    assert done["commit"] == version["source_commit"] == SHA
    assert json.loads(version["source_detail"]) == {
        "path": BODY["path"], "ref": "main", "commit": SHA,
        "filename": "model.tar.gz", "kind": "mlflow"}
    assert version["source"] == "repo"
    # resolved once as the caller, then fetched by sha, not by branch
    assert ("/api/v1/repos/acme/web/commits?sha=main&limit=1&stat=false"
            "&verification=false&files=false", "alice") in client.forge.calls
    raw = [c for c in client.forge.calls if "/raw/" in c[0]]
    assert raw == [(
        f"/api/v1/repos/acme/web/raw/models/churn/model.tar.gz?ref={SHA}", "alice")]


def test_no_ref_means_the_default_branch(client):
    body = client.post(BASE, json={"path": BODY["path"]}).json()
    assert body["commit"] == SHA and body["ref"] == ""
    assert any(p.startswith("/api/v1/repos/acme/web/commits?limit=1")
               for p, _ in client.forge.calls)


# -- refused before any work --------------------------------------------------

@pytest.mark.parametrize("path", UNSAFE)
def test_unsafe_path_never_reaches_forgejo(client, path):
    assert client.post(BASE, json={**BODY, "path": path}).status_code == 422
    assert client.forge.calls == [] and client.world.registrations.rows == {}


@pytest.mark.parametrize("ref", ["../main", "a..b", "%2e%2e/x", "a/../b"])
def test_unsafe_ref_never_reaches_forgejo(client, ref):
    assert client.post(BASE, json={**BODY, "ref": ref}).status_code == 422
    assert client.forge.calls == []


def test_unknown_ref_is_404_and_creates_nothing(client):
    resp = client.post(BASE, json={**BODY, "ref": "nope"})
    assert resp.status_code == 404 and "'nope' was not found" in resp.json()["detail"]
    assert client.world.model is None and client.world.registrations.rows == {}


@pytest.mark.parametrize("email", ["root@example.com", ""])
def test_super_admin_does_not_borrow_the_admin_token(client, email):
    client.user.is_super_admin, client.user.email = True, email
    assert client.post(BASE, json=BODY).status_code == 404
    assert all(sudo for path, sudo in client.forge.calls if "/users/" not in path)
    assert client.world.registrations.rows == {}


def test_a_look_alike_of_a_writer_is_refused(client):
    """alice@elsewhere.example derives the username of alice@example.com (CAT-421)."""
    client.user.email = "alice@elsewhere.example"
    assert client.post(BASE, json=BODY).status_code == 403
    client.user.is_super_admin = True        # the file is still not read as alice
    assert client.post(BASE, json=BODY).status_code == 404
    assert "alice" not in [sudo for _, sudo in client.forge.calls]


def test_caller_without_write_access_is_refused(client):
    client.user.email = "mallory@example.com"
    assert client.post(BASE, json=BODY).status_code == 403
    assert client.get(f"{BASE}/{uuid4()}").status_code == 403


def test_one_registration_in_flight_per_model(client):
    world = client.world
    world.hold_now = True
    first = client.post(BASE, json=BODY).json()["id"]
    again = client.post(BASE, json=BODY)
    assert again.status_code == 409 and first in again.json()["detail"]
    world.release.set()
    _settled(client, first)


def test_deploy_in_flight_or_quota_is_refused_up_front(client):
    world = client.world
    world.quota_error = "limit reached"
    assert client.post(BASE, json=BODY).status_code == 429
    assert world.model is None
    world.quota_error = None
    world.model = {"id": "m-1", "slug": "churn", "workspace": "acme", "project": "web"}
    world.deployment = {"id": "d-1", "status": "promoting"}
    assert client.post(BASE, json=BODY).status_code == 409
    assert world.registrations.rows == {}


def test_bad_profile_slug_and_unknown_id(client):
    assert client.post(BASE, json={**BODY, "resource_profile": "huge"}).status_code == 400
    assert client.post(BASE.replace("churn", "Churn"), json=BODY).status_code == 400
    assert client.get(f"{BASE}/{uuid4()}").status_code == 404      # no such model
    rid = client.post(BASE, json=BODY).json()["id"]
    _settled(client, rid)
    assert client.get(f"{BASE}/{uuid4()}").status_code == 404
    assert client.get(f"{BASE}/not-a-uuid").status_code == 422
    assert [r["id"] for r in client.get(BASE).json()["registrations"]] == [rid]


def test_studio_deploy_key_cannot_use_the_new_routes():
    key = AppKeyPrincipal(SimpleNamespace(id="u"), deploy_project="acme/web")
    assert not _app_key_allows(key, "POST", BASE)
    assert not _app_key_allows(key, "GET", f"{BASE}/{uuid4()}")
    assert _app_key_allows(key, "POST", BASE.replace("registrations", "versions"))


# -- a restart mid-flight -----------------------------------------------------

def _state(world):
    return SimpleNamespace(registrations=world.registrations, registry=world.registry,
                           deployments=world.deployments)


def _orphan(world, **fields):
    """A registration whose task died with its process."""
    world.model = {"id": "m-1", "slug": "churn", "workspace": "acme", "project": "web"}
    row = world.registrations.create(
        model_id="m-1", path=BODY["path"], ref="main", commit_sha=SHA, deploy=True,
        resource_profile="small", created_by="u-1", created_by_email="a@example.com")
    world.registrations.rows[row["id"]].update(fields)
    return row["id"]


def test_interrupted_validation_is_ended_once_its_heartbeat_is_silent():
    world = World()
    version = world.create_version(validation_status="validating", validation_message="")
    rid = _orphan(world, version_id=version["id"], version=1)

    world.registrations.clock = work.SILENT_SECONDS          # not silent for long enough
    assert work.sweep(_state(world)) == 0
    assert world.registrations.get(rid)["status"] == "validating"

    world.registrations.clock = work.SILENT_SECONDS + 1
    assert work.sweep(_state(world)) == 1
    row = world.registrations.get(rid)
    assert (row["status"], row["failed_step"], row["message"]) == (
        "failed", "validating", work.INTERRUPTED)
    assert world.versions[0]["validation_status"] == "rejected"
    assert world.versions[0]["validation_message"] == work.INTERRUPTED
    assert work.sweep(_state(world)) == 0                    # and it stays ended


def test_a_live_task_keeps_its_registration_from_being_ended():
    world = World()
    rid = _orphan(world)
    world.registrations.clock = work.SILENT_SECONDS + 1
    assert world.registrations.heartbeat(rid)                # the task is alive
    assert work.sweep(_state(world)) == 0


def test_interrupted_registration_does_not_block_the_next(client):
    world = client.world
    _orphan(world)
    world.registrations.clock = work.SILENT_SECONDS + 1
    resp = client.post(BASE, json=BODY)
    assert resp.status_code == 202
    assert _settled(client, resp.json()["id"])["status"] == "healthy"


@pytest.mark.parametrize("history,deleted,expected", [
    ({"status": "succeeded", "message": ""}, False, ("healthy", "")),
    ({"status": "failed", "message": "The deploy was interrupted and did not finish."},
     False, ("failed", "The deploy was interrupted and did not finish.")),
    ({"status": "aborted", "message": ""}, False, ("failed", "The deploy failed.")),
    ({"status": "started", "message": ""}, True,
     ("failed", "The deployment was deleted during the deploy.")),
    (None, False, ("failed", "The deployment no longer exists.")),
    ({"status": "started", "message": ""}, False, ("deploying", "")),
])
def test_interrupted_deploy_follows_the_deploy_record(history, deleted, expected):
    """The deployment status check (CAT-383) ends the deploy record of a deploy
    whose watcher died; the registration takes its outcome from there."""
    world = World()
    world.deployment = None if deleted else {"id": "d-1", "status": "deploying"}
    if history:
        world.history["h-1"] = history
    rid = _orphan(world, status="deploying", deployment_id="d-1", history_id="h-1")
    work.sweep(_state(world))
    row = world.registrations.get(rid)
    assert (row["status"], row["message"]) == expected
    assert row["failed_step"] == ("deploying" if expected[0] == "failed" else None)


def test_task_that_outlives_its_ended_registration_does_not_deploy(client):
    """Judged silent while the sandbox was in fact still running: the late
    verdict must neither revive the row nor start a deploy."""
    world = client.world
    world.hold_now = True
    rid = client.post(BASE, json=BODY).json()["id"]
    assert world.hold.wait(5)
    world.registrations.rows[rid].update(status="failed", message=work.INTERRUPTED,
                                         failed_step="validating")
    world.release.set()
    time.sleep(0.2)
    assert client.get(f"{BASE}/{rid}").json()["status"] == "failed"
    assert world.deploys == [] and world.deployment is None


# -- CAT-393: a registration that asks for an access ---------------------------

PRIVATE = {**BODY, "access": "private"}


def test_private_registration_creates_the_deployment_private(client):
    """Private in the statement that creates the row: there is no moment in
    which the new deployment is open to the Workspace."""
    world = client.world
    world.hold_deploy = True
    rid = client.post(BASE, json=PRIVATE).json()["id"]
    during = _settled(client, rid, until=("deploying",))
    assert during["deployment"]["access"] == "private"
    assert during["deployment"]["created_by"] == "u-1"      # the owner
    world.release.set()
    assert _settled(client, rid)["deployment"]["access"] == "private"


def test_registration_without_access_is_open_to_the_workspace_as_before(client):
    done = _settled(client, client.post(BASE, json=BODY).json()["id"])
    assert done["deployment"]["access"] == "workspace"


def test_private_registration_updates_a_private_deployment(client):
    world = client.world
    _settled(client, client.post(BASE, json=PRIVATE).json()["id"])
    done = _settled(client, client.post(BASE, json=PRIVATE).json()["id"])
    assert done["status"] == "healthy" and done["version"] == 2
    assert [d["action"] for d in world.deploys] == ["deploy", "promote"]
    assert world.deployment["access"] == "private"


@pytest.mark.parametrize("change,asked,said", [
    ({}, "private", "is workspace"),
    ({"auth_mode": "public"}, "private", "is public"),
    ({"access": "private"}, "workspace", "is private"),
])
def test_registration_refuses_a_deployment_with_another_access(client, change, asked, said):
    world = client.world
    _settled(client, client.post(BASE, json=BODY).json()["id"])
    world.deployment.update(change)
    resp = client.post(BASE, json={**BODY, "access": asked})
    assert resp.status_code == 409
    assert said in resp.json()["detail"] and "Nothing was registered" in resp.json()["detail"]
    # Nothing was fetched, stored or deployed for the refused request.
    assert len(world.versions) == 1 and len(world.registrations.rows) == 1
    assert [d["action"] for d in world.deploys] == ["deploy"]


def test_deployment_opened_during_the_validation_is_not_updated(client):
    world = client.world
    _settled(client, client.post(BASE, json=PRIVATE).json()["id"])
    world.hold_now = True
    world.hold.clear()
    rid = client.post(BASE, json=PRIVATE).json()["id"]
    assert world.hold.wait(5)
    world.deployment["access"] = "workspace"        # shared while validating
    world.release.set()
    done = _settled(client, rid)
    assert done["status"] == "failed" and "v2 is registered and valid" in done["message"]
    assert "is workspace" in done["message"]
    assert [d["action"] for d in world.deploys] == ["deploy"]


def test_access_is_checked_before_anything_else(client):
    assert client.post(BASE, json={**BODY, "access": "public"}).status_code == 400
    assert client.post(BASE, json={**PRIVATE, "deploy": False}).status_code == 400
    assert client.world.model is None and client.forge.calls == [
        ("/api/v1/users/alice", None),
        ("/api/v1/repos/acme/web", "alice")] * 2      # only the access check


def test_an_mcp_sign_in_connection_deploys_with_a_temporary_key(monkeypatch):
    """Its forwarded token lasts five minutes; the deployment must not."""
    import asyncio
    from unittest.mock import MagicMock

    from services.serving import deployments_api as deploy

    store, key_id = MagicMock(), uuid4()
    store.create_instance_key.return_value = ("pk_live_temporary", key_id)
    monkeypatch.setattr("core.user_api_keys_repository.UserApiKeysRepository",
                        lambda uri: store)
    user = SimpleNamespace(id=uuid4(), email="alice@example.com")
    request = SimpleNamespace(
        state=SimpleNamespace(authenticated_via="mcp_internal"),
        headers={"Authorization": "Bearer cmcp_it_short"})

    async def run():
        credential, temporary = await deploy._compute_credential(request, user)
        await deploy._then_revoke(asyncio.sleep(0), temporary)
        return credential

    assert asyncio.run(run()) == "pk_live_temporary"
    assert store.create_instance_key.call_args.args == (user.id,)
    store.deactivate_key_by_id.assert_called_once_with(key_id)


# -- CAT-396: a deploy that ends before it starts is an event too --------------

def _failed(world):
    """The one serving.deployment.failed event, and its Workspace stamp."""
    from core.event_scope import deployment_scope

    found = [p for p in world.published if p[0] == "serving.deployment.failed"]
    assert len(found) == 1
    _, subject, data, kw = found[0]
    return subject, data, deployment_scope(data["workspace"], kw["deployment"])


@pytest.mark.parametrize("access,visibility", [
    (None, "workspace"), ("workspace", "workspace"), ("private", "private")])
def test_failed_validation_of_a_first_deploy_is_published(client, access, visibility):
    world = client.world
    world.verdict = Verdict(ok=False, message="pandas==1.0.0")
    body = {**BODY, "access": access} if access else BODY
    rid = client.post(BASE, json=body).json()["id"]
    _settled(client, rid)
    client.get(f"{BASE}/{rid}"), work.sweep(_state(world))   # a later look adds nothing
    subject, data, scope = _failed(world)
    assert subject == world.model["id"]
    assert data == {"workspace": "acme", "project": "web", "model": "churn", "version": 1,
                    "registration_id": rid, "action": "deploy", "error": "pandas==1.0.0"}
    assert scope == {"workspace": "acme", "visibility": visibility, "owner_id": "u-1"}


@pytest.mark.parametrize("access", ["workspace", "private"])
def test_failed_validation_of_an_update_follows_the_deployment(client, access):
    world = client.world
    _settled(client, client.post(BASE, json={**BODY, "access": access}).json()["id"])
    world.verdict = SandboxError("no sandbox")
    _settled(client, client.post(BASE, json=BODY).json()["id"])
    subject, data, scope = _failed(world)
    assert subject == data["deployment_id"] == world.deployment["id"]
    assert (data["action"], data["version"]) == ("promote", 2)
    assert "no sandbox" in data["error"]
    assert (scope["visibility"], scope["owner_id"]) == (access, "u-1")


def test_missing_file_quota_and_a_crash_are_published(client, monkeypatch):
    world = client.world
    client.forge.file = None
    _settled(client, client.post(BASE, json=BODY).json()["id"])
    assert "was not found at commit" in _failed(world)[1]["error"]
    assert "version" not in _failed(world)[1]

    client.forge.file = _model_tar()
    monkeypatch.setattr(world, "history_start", lambda **kw: 1 / 0)
    world.published.clear()
    _settled(client, client.post(BASE, json=BODY).json()["id"])
    assert "could not be started" in _failed(world)[1]["error"]

    world.deployment, world.quota_error = None, None
    world.published.clear()
    world.hold_now = True
    world.hold.clear()
    rid = client.post(BASE, json=BODY).json()["id"]
    assert world.hold.wait(5)
    world.quota_error = "limit reached"
    world.release.set()
    _settled(client, rid)
    assert "limit reached" in _failed(world)[1]["error"]


def test_somebody_elses_deployment_is_not_told_about_the_attempt(client):
    """It appeared during the validation. Only the requester hears of the
    failure, and the event does not name the deployment."""
    world = client.world
    world.hold_now = True
    rid = client.post(BASE, json=BODY).json()["id"]
    assert world.hold.wait(5)
    world.deployment = {"id": "d-9", "status": "healthy", "access": "workspace",
                        "owner_id": "u-2", "created_by": "u-2", "runtime_id": "rt"}
    world.log_deployment_audit = lambda **kw: None
    world.release.set()
    assert _settled(client, rid)["status"] == "failed"
    subject, data, scope = _failed(world)
    assert "d-9" not in (subject, *map(str, data.values())) and "deployment_id" not in data
    assert (scope["visibility"], scope["owner_id"]) == ("private", "u-1")


def test_unknown_deployment_makes_the_failure_private(client, monkeypatch):
    world = client.world
    world.verdict = Verdict(ok=False, message="bad")
    world.hold_now = True
    rid = client.post(BASE, json=BODY).json()["id"]
    assert world.hold.wait(5)
    real, calls = world.get_by_model, []

    def broken(model_id):
        calls.append(model_id)
        if len(calls) == 1:                    # the publisher's look
            raise RuntimeError("db down")
        return real(model_id)

    monkeypatch.setattr(world, "get_by_model", broken)
    world.release.set()
    deadline = time.monotonic() + 5
    while "serving.deployment.failed" not in world.events and time.monotonic() < deadline:
        time.sleep(0.01)
    assert _failed(world)[2]["visibility"] == "private"


def test_no_event_for_a_registration_that_was_not_to_deploy(client):
    client.world.verdict = Verdict(ok=False, message="bad")
    done = _settled(client, client.post(BASE, json={**BODY, "deploy": False}).json()["id"])
    assert done["status"] == "failed"
    assert "serving.deployment.failed" not in client.world.events


@pytest.mark.parametrize("deployment,visibility", [
    # Not created yet, and which access was asked for died with the process.
    (None, "private"),
    ({"id": "d-1", "status": "healthy", "access": "workspace", "owner_id": "u-1"}, "workspace"),
    ({"id": "d-1", "status": "healthy", "access": "private", "owner_id": "u-1"}, "private"),
    ({"id": "d-1", "status": "healthy", "access": "workspace", "owner_id": "u-2"}, "private"),
])
def test_interrupted_validation_is_published_once(monkeypatch, deployment, visibility):
    world = World()
    monkeypatch.setattr(work, "publish_serving_event", world.record)
    world.deployment = deployment
    _orphan(world)
    world.registrations.clock = work.SILENT_SECONDS + 1
    assert work.sweep(_state(world)) == 1 and work.sweep(_state(world)) == 0
    _, data, scope = _failed(world)
    assert data["error"] == work.INTERRUPTED
    assert (scope["visibility"], scope["owner_id"]) == (visibility, "u-1")


def test_a_failing_publisher_does_not_disturb_the_registration(client, monkeypatch):
    monkeypatch.setattr(work, "publish_serving_event", lambda *a, **kw: 1 / 0)
    client.world.verdict = Verdict(ok=False, message="bad")
    done = _settled(client, client.post(BASE, json=BODY).json()["id"])
    assert (done["status"], done["message"]) == ("failed", "bad")
