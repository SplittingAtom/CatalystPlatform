"""Deployment status follows the container, on a real Postgres (CAT-383).

Runs only when ``AUTH_TEST_DATABASE_URL`` is set (see oauth_support.py).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

import core.db_pool as db_pool
from services.serving import orchestrator as orch
from services.serving import reconciler
from services.serving.deployments_repository import DeploymentsRepository
from services.serving.repository import ServingRepository
from tests.integration.oauth_support import DB, ROOT, _connect, _run_script, fresh_database

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

DEADLINE = 300
STALE = DEADLINE + reconciler.INTERRUPTED_GRACE_SECONDS + 5


@pytest.fixture(scope="module")
def database():
    with fresh_database("serving_status_t") as url:
        conn = _connect(url)
        cur = conn.cursor()
        cur.execute("SET search_path TO public")
        _run_script(cur, ROOT / "docker/supabase/migrations/workload_pause.sql")
        cur.execute("SELECT 1 FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                    "WHERE t.typname = 'runtime_type' AND e.enumlabel = 'model'")
        if cur.fetchone() is None:
            cur.execute("ALTER TYPE compute.runtime_type ADD VALUE 'model'")
        conn.close()
        yield url


@pytest.fixture
def world(database, monkeypatch):
    pool = db_pool.ConnectionPoolManager()
    pool._build_app_db_uri = lambda: database
    monkeypatch.setattr(db_pool, "_pool_manager", pool)
    events = []
    for module in (reconciler, orch):
        monkeypatch.setattr(module, "publish_serving_event",
                            lambda kind, subject, data, **kw: events.append((kind, subject, data)))
    conn = _connect(database)
    yield World(database, conn.cursor(), events)
    conn.close()
    pool.close_all()


class World:
    def __init__(self, url, cur, events):
        self.cur, self.events = cur, events
        self.registry, self.repo = ServingRepository(url), DeploymentsRepository(url)
        self.registry.ensure_schema()
        cur.execute("TRUNCATE serving.models CASCADE")
        cur.execute("DELETE FROM compute.compute_workspaces")
        cur.execute("DELETE FROM public.users")
        cur.execute("INSERT INTO compute.compute_runtimes (slug, name, image, app_port) "
                    "VALUES (%s, %s, 'x', 80) RETURNING id", ("t-" + uuid4().hex[:8], "t-" + uuid4().hex[:8]))
        self.image = cur.fetchone()[0]
        self.owner = str(uuid4())
        cur.execute("INSERT INTO public.users (id, email, is_active) VALUES (%s, 'a@example.com', TRUE)",
                    (self.owner,))

    def container(self, status, message=None):
        slug = uuid4().hex[:10]
        self.cur.execute(
            "INSERT INTO compute.compute_workspaces (slug, name, status, status_message, type, owner_id, namespace, "
            "runtime_id) VALUES (%s, %s, %s, %s, 'model', %s, %s, %s) RETURNING id",
            (slug, slug, status, message, self.owner, "ws-" + slug, self.image))
        return str(self.cur.fetchone()[0])

    def set_container(self, runtime_id, status):
        self.cur.execute("UPDATE compute.compute_workspaces SET status = %s WHERE id = %s", (status, runtime_id))

    def model(self):
        model = {"id": str(uuid4()), "workspace": "ws", "project": "p", "slug": "m" + uuid4().hex[:6]}
        self.cur.execute("INSERT INTO serving.models (id, workspace, project, name, slug, created_by) "
                         "VALUES (%s, 'ws', 'p', 'm', %s, 'u')", (model["id"], model["slug"]))
        return model

    def version(self, model, number):
        vid = str(uuid4())
        self.cur.execute("INSERT INTO serving.model_versions (id, model_id, version, artifact_key, source, created_by) "
                         "VALUES (%s, %s, %s, 'k', 'upload', 'u')", (vid, model["id"], number))
        return {"id": vid, "version": number}

    def deployment(self, status, runtime_id=None):
        model = self.model()
        v1 = self.version(model, 1)
        d = self.repo.create_deployment(model_id=model["id"], auth_mode="api_key",
                                        resource_profile="small", created_by="u")
        self.cur.execute("UPDATE serving.deployments SET status = %s, runtime_id = %s, active_version_id = %s, "
                         "runtime_url = %s WHERE id = %s",
                         (status, runtime_id, v1["id"] if runtime_id else None,
                          "http://old" if runtime_id else None, str(d["id"])))
        return model, v1, self.repo.get(str(d["id"]))

    def deploying(self, d, version, *, age, runtime_id=None, action="deploy"):
        h = self.repo.history_start(deployment_id=str(d["id"]), version_id=version["id"],
                                    version=version["version"], action=action, actor="u", runtime_id=runtime_id)
        self.cur.execute("UPDATE serving.deploy_history SET started_at = now() - make_interval(secs => %s) "
                         "WHERE id = %s", (age, str(h["id"])))
        return h

    def check(self):
        return reconciler.reconcile_once(self.repo, promote_deadline_seconds=DEADLINE)

    def now(self, d):
        return self.repo.get(str(d["id"]))

    def history(self, d):
        return [h["status"] for h in self.repo.list_history(str(d["id"]))]


@pytest.mark.parametrize("container,expected", [
    ("stopped", "stopped"), ("stopping", "stopped"), ("paused", "stopped"),
    ("error", "failed"), ("terminating", "failed"), ("terminated", "failed"),
])
def test_status_follows_a_container_that_no_longer_serves(world, container, expected):
    _, _, d = world.deployment("healthy", world.container(container, "OOMKilled"))
    assert world.check() == 1
    row = world.now(d)
    assert row["status"] == expected and row["status_message"]
    # The transition, and the event to start an agent from (CAT-396).
    assert [kind for kind, _, _ in world.events] == [
        "serving.deployment.status_changed", "serving.deployment.unhealthy"]
    for _, subject, data in world.events:
        assert subject == str(d["id"])
        assert (data["previous_status"], data["status"]) == ("healthy", expected)
    assert world.check() == 0 and len(world.events) == 2  # once, not every pass


def test_a_missing_container_is_a_failure(world):
    _, _, d = world.deployment("healthy", str(uuid4()))
    world.check()
    assert world.now(d)["status"] == "failed"
    assert "no longer exists" in world.now(d)["status_message"]


def test_a_container_that_comes_back_is_healthy_again(world):
    rid = world.container("stopped")
    _, _, d = world.deployment("healthy", rid)
    world.check()
    world.set_container(rid, "starting")
    assert world.check() == 0
    world.set_container(rid, "ready")
    assert world.check() == 1
    assert (world.now(d)["status"], world.now(d)["status_message"]) == ("healthy", "")


def test_a_running_model_and_a_failed_first_deploy_are_left_alone(world):
    world.deployment("healthy", world.container("ready"))
    world.deployment("failed")
    assert world.check() == 0 and world.events == []


def test_a_change_made_meanwhile_wins(world):
    _, _, d = world.deployment("healthy", world.container("stopped"))
    row, = world.repo.list_settled_with_runtime()
    world.repo.set_status(str(d["id"]), status="promoting")
    assert reconciler._follow_container(world.repo, row) is False
    assert world.now(d)["status"] == "promoting" and world.events == []


def test_a_deploy_that_may_still_be_watched_is_left_alone(world):
    _, v1, d = world.deployment("deploying")
    world.deploying(d, v1, age=DEADLINE + 60, runtime_id=world.container("ready"))
    assert world.check() == 0
    assert world.now(d)["status"] == "deploying"


def test_interrupted_first_deploy_is_finished_when_its_container_is_ready(world):
    _, v1, d = world.deployment("deploying")
    rid = world.container("ready")
    world.deploying(d, v1, age=STALE, runtime_id=rid)
    assert world.check() == 1
    row = world.now(d)
    assert (row["status"], row["runtime_id"], str(row["active_version_id"])) == ("healthy", rid, v1["id"])
    assert row["runtime_url"].startswith("http://") and world.history(d) == ["succeeded"]
    assert [e[0] for e in world.events] == ["serving.deployment.deployed"]


@pytest.mark.parametrize("container", [None, "provisioning", "error"])
def test_interrupted_first_deploy_fails_otherwise(world, container):
    _, v1, d = world.deployment("deploying")
    world.deploying(d, v1, age=STALE, runtime_id=world.container(container) if container else None)
    world.check()
    assert world.now(d)["status"] == "failed" and world.history(d) == ["failed"]
    assert [e[0] for e in world.events] == ["serving.deployment.failed"]


def test_a_deploy_interrupted_before_its_history_row_fails(world):
    _, _, d = world.deployment("deploying")
    world.cur.execute("UPDATE serving.deployments SET updated_at = now() - interval '1 hour'")
    world.check()
    assert world.now(d)["status"] == "failed"


@pytest.mark.parametrize("old,expected", [("ready", "healthy"), ("stopped", "stopped")])
def test_interrupted_promote_falls_back_to_the_old_container(world, old, expected):
    old_id, new_id = world.container(old), world.container("provisioning")
    model, v1, d = world.deployment("promoting", old_id)
    world.deploying(d, world.version(model, 2), age=STALE, runtime_id=new_id, action="promote")
    world.check()
    row = world.now(d)
    assert (row["status"], row["runtime_id"], str(row["active_version_id"])) == (expected, old_id, v1["id"])
    assert world.history(d) == ["aborted"]
    assert world.repo.leftover_runtime_ids(str(d["id"])) == [new_id]


def test_interrupted_promote_switches_to_a_ready_container(world):
    old_id, new_id = world.container("ready"), world.container("ready")
    model, v1, d = world.deployment("promoting", old_id)
    world.deploying(d, v1, age=9999, runtime_id=old_id)
    v2 = world.version(model, 2)
    world.deploying(d, v2, age=STALE, runtime_id=new_id, action="promote")
    world.check()
    assert (world.now(d)["runtime_id"], str(world.now(d)["active_version_id"])) == (new_id, v2["id"])
    assert world.repo.leftover_runtime_ids(str(d["id"])) == [old_id]


def test_a_deleted_deployment_never_changes_again(world):
    _, v1, d = world.deployment("healthy", world.container("stopped"))
    did = str(d["id"])
    world.repo.soft_delete(did)
    assert world.repo.set_status(did, status="healthy") is None
    assert world.repo.point_at(did, version_id=v1["id"], runtime_id="r", runtime_url="u") is None
    assert world.check() == 0 and world.now(d)["status"] == "stopped"


def test_a_deleted_row_left_as_healthy_is_corrected(world):
    _, _, d = world.deployment("healthy", str(uuid4()))
    world.cur.execute("UPDATE serving.deployments SET deleted_at = now()")
    world.check()
    assert world.now(d)["status"] == "stopped" and world.events == []


class Orchestrator(orch.DeployOrchestrator):
    """The real deploy, with compute's HTTP calls replaced."""

    def __init__(self, world, runtime_id, *, before_ready=lambda: None, ready=True):
        super().__init__(config=SimpleNamespace(), registry=world.registry, deployments=world.repo, dsn="")
        self.new, self.before_ready, self.ready, self.deleted = runtime_id, before_ready, ready, []

    async def _provision_runtime(self, **_):
        return {"id": self.new}

    async def _await_ready(self, runtime_id, jwt):
        self.before_ready()
        if not self.ready:
            raise orch.OrchestrationError("not healthy")
        return {"id": runtime_id, "slug": "s", "namespace": "n"}

    async def _delete_runtime(self, runtime_id, jwt):
        self.deleted.append(runtime_id)


def _promote(world, d, version, orchestrator):
    h = world.repo.history_start(deployment_id=str(d["id"]), version_id=version["id"],
                                 version=version["version"], action="promote", actor="u")
    model = {"workspace": "ws", "project": "p", "slug": "m"}
    asyncio.run(orchestrator.run_deploy(
        model=model, version=version, deployment=d, history=h, jwt="", actor="u",
        action="promote", previous_runtime_id=d["runtime_id"]))


def test_the_next_promote_removes_what_an_interrupted_one_left(world):
    old_id, stray, new_id = world.container("ready"), world.container("ready"), world.container("ready")
    model, v1, d = world.deployment("healthy", old_id)
    world.deploying(d, v1, age=9999, runtime_id=stray)
    o = Orchestrator(world, new_id)
    _promote(world, d, v1, o)
    assert world.now(d)["runtime_id"] == new_id
    assert sorted(o.deleted) == sorted([old_id, stray])


def test_failing_to_list_leftovers_does_not_remove_the_serving_container(world, monkeypatch):
    old_id, new_id = world.container("ready"), world.container("ready")
    _, v1, d = world.deployment("healthy", old_id)
    monkeypatch.setattr(world.repo, "leftover_runtime_ids", lambda _: 1 / 0)
    o = Orchestrator(world, new_id)
    _promote(world, d, v1, o)
    assert o.deleted == [old_id] and world.now(d)["status"] == "healthy"


def test_a_deployment_deleted_during_a_deploy_stays_deleted(world):
    new_id = world.container("ready")
    _, v1, d = world.deployment("deploying")
    o = Orchestrator(world, new_id, before_ready=lambda: world.repo.soft_delete(str(d["id"])))
    _promote(world, d, v1, o)
    assert o.deleted == [new_id] and world.now(d)["status"] == "stopped"


@pytest.mark.parametrize("before", ["healthy", "stopped", "failed"])
def test_a_failed_promote_restores_the_status_it_had(world, before):
    _, v1, d = world.deployment(before, world.container("ready"))
    _promote(world, d, v1, Orchestrator(world, world.container("error"), ready=False))
    assert world.now(d)["status"] == before


def test_one_bad_row_does_not_stop_the_rest(world, monkeypatch):
    _, _, a = world.deployment("healthy", world.container("stopped"))
    _, _, b = world.deployment("healthy", world.container("stopped"))
    real = world.repo.transition
    monkeypatch.setattr(world.repo, "transition",
                        lambda row, **kw: 1 / 0 if row["id"] == a["id"] else real(row, **kw))
    assert world.check() == 1 and world.now(b)["status"] == "stopped"


@pytest.mark.parametrize("ready", [True, False])
@pytest.mark.parametrize("previous", [True, False])
def test_a_deployment_made_private_during_a_deploy_ends_it_privately(
        world, monkeypatch, ready, previous):
    """The event carries the access of the moment it is published (CAT-396)."""
    sent = []
    monkeypatch.setattr(orch, "publish_serving_event",
                        lambda kind, *a, **kw: sent.append((kind, kw["deployment"]["access"])))
    old_id, new_id = world.container("ready"), world.container("ready")
    _, v1, d = world.deployment("healthy", old_id if previous else None)
    assert d["access"] == "workspace"
    o = Orchestrator(world, new_id, ready=ready,
                     before_ready=lambda: world.repo.set_access(str(d["id"]), "private"))
    _promote(world, d, v1, o)
    assert sent == [("serving.deployment.deployed" if ready else "serving.deployment.failed",
                     "private")]


def test_the_version_a_container_serves(world):
    """CAT-423: what compute asks for before it starts a stopped model again."""
    rt = world.container("stopped")
    _model, v1, d = world.deployment("stopped", rt)
    assert {k: str(v) for k, v in world.repo.version_served_by(rt).items()} == {"id": v1["id"], "version": "1"}
    assert world.repo.version_served_by(str(uuid4())) is None
    world.repo.soft_delete(str(d["id"]))
    assert world.repo.version_served_by(rt) is None
