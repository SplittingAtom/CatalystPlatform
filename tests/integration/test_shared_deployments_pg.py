"""Ownership and audit of deployments on a real Postgres (CAT-399).

The compare-and-set statements a change of owner rests on, the whole transfer
with the real provisioner over a fake cluster, what a group grant opens, and
the audit rows. Runs only when ``AUTH_TEST_DATABASE_URL`` is set (see
oauth_support.py).
"""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

import core.db_pool as db_pool
from core.compute import provisioner as prov_module
from core.compute.config import get_compute_settings
from core.compute.provisioner import TransferFailed, WorkspaceProvisioner
from core.compute.repository import (
    TRANSFER_MESSAGE, BeingTransferred, ComputeRepository, SubdomainTaken)
from core.compute.retained import is_deleted
from models.compute import WorkspaceStatus
from services.compute import app_deploys, runtime_transfer
from tests.integration.oauth_support import DB, ROOT
from tests.integration.test_serving_status_pg import database, world  # noqa: F401

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")


@pytest.fixture
def db(world, database, monkeypatch):  # noqa: F811
    # As the compute service connects (APP_DB_SEARCH_PATH).
    pool = db_pool.ConnectionPoolManager()
    pool._build_app_db_uri = lambda: database + "?options=-csearch_path%3Dcompute,public"
    monkeypatch.setattr(db_pool, "_pool_manager", pool)
    cur = world.cur
    cur.execute("DELETE FROM compute.compute_audit_log")
    people = {"olga": UUID(world.owner)}
    cur.execute("UPDATE public.users SET email = 'olga@example.com' WHERE id = %s", (world.owner,))
    for name, active in (("mo", True), ("gone", False)):
        people[name] = uuid4()
        cur.execute("INSERT INTO public.users (id, email, display_name, is_active) "
                    "VALUES (%s, %s, %s, %s)",
                    (str(people[name]), f"{name}@example.com", name.title(), active))
    yield SimpleNamespace(cur=cur, repo=ComputeRepository(database), world=world, **people)
    pool.close_all()


def _app(db, *, tier="workspace", status="ready", rtype="application", locked=False):
    slug = uuid4().hex[:10]
    db.cur.execute(
        "INSERT INTO compute.compute_workspaces (slug, name, status, type, owner_id, namespace, "
        "runtime_id, access_tier, project_ref, locked, lake_key_id, model_key_id, serving_token_id) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'acme/web',%s,%s,%s,%s) RETURNING id",
        (slug, slug, status, rtype, str(db.olga), "ws-" + slug, db.world.image, tier, locked,
         str(uuid4()), str(uuid4()), str(uuid4())))
    return db.repo.get_workspace(UUID(str(db.cur.fetchone()[0])))


def _raw(db, ws, columns="owner_id, status, lake_key_id, model_key_id, serving_token_id"):
    db.cur.execute(f"SELECT {columns} FROM compute.compute_workspaces WHERE id = %s", (str(ws.id),))
    return tuple(None if v is None else str(v) for v in db.cur.fetchone())


# ── the statements ─────────────────────────────────────────────────────────

def _claim(db, ws, owner=None, tier=None, **over):
    owner, tier = owner or db.olga, tier or "workspace"
    t = {"id": str(uuid4()), "from": str(owner), "to": str(db.mo), "to_name": "Mo",
         "by": str(db.olga), "by_email": "olga@example.com", "role": "owner", **over}
    return t if db.repo.claim_transfer(ws.id, owner, tier, t) else False


def test_a_transfer_is_claimed_only_from_the_state_the_caller_was_checked_against(db):
    for kwargs, owner, tier in (
            ({}, db.mo, "workspace"), ({}, db.olga, "public"),
            ({"tier": "private"}, db.olga, "workspace"),  # made private meanwhile
            ({"locked": True}, db.olga, "workspace"), ({"status": "starting"}, db.olga, "workspace"),
            ({"status": "stopping"}, db.olga, "workspace"),
            ({"status": "terminated"}, db.olga, "workspace"),
            ({"rtype": "development"}, db.olga, "workspace"),
            ({"rtype": "model"}, db.olga, "workspace")):
        ws = _app(db, **kwargs)
        before = _raw(db, ws)
        assert _claim(db, ws, owner, tier) is False, kwargs
        assert _raw(db, ws) == before
    ws = _app(db)
    row = db.repo.create_app_deploy(ws.id, "deploy", "main", db.olga)
    assert _claim(db, ws) is False
    db.repo.update_app_deploy(row["id"], status="failed")
    assert _claim(db, ws) 
    assert _claim(db, ws) is False  # only once
    assert db.repo.claim_workspace_start(ws.id, db.olga) is False


def test_a_start_is_claimed_for_one_owner_and_once(db):
    ws = _app(db, status="stopped")
    assert db.repo.claim_workspace_start(ws.id, db.mo) is False
    assert db.repo.claim_workspace_start(ws.id, db.olga) is True
    assert db.repo.claim_workspace_start(ws.id, db.olga) is False
    assert _claim(db, ws) is False


def test_a_start_a_stop_and_coming_up_void_a_failed_deletion(db):
    """CAT-416: a recorded deletion would get the volume purged later."""
    def deleted():
        ws = _app(db)
        db.repo.update_workspace_status(ws.id, WorkspaceStatus.ERROR, terminated_at_now=True)
        assert db.repo.get_workspace(ws.id).terminated_at is not None
        return ws
    ws = deleted()
    assert db.repo.claim_workspace_start(ws.id, db.mo) is False
    assert db.repo.get_workspace(ws.id).terminated_at is not None
    assert db.repo.claim_workspace_start(ws.id, db.olga) is True
    assert db.repo.get_workspace(ws.id).terminated_at is None
    ws = deleted()
    db.repo.update_workspace_status(ws.id, WorkspaceStatus.READY, clear_terminated_at=True)
    assert db.repo.get_workspace(ws.id).terminated_at is None


def test_only_model_containers_change_owner_directly(db):
    app, model = _app(db), _app(db, rtype="model")
    assert db.repo.set_model_runtime_owner(app.id, db.mo) is False
    assert db.repo.set_model_runtime_owner(model.id, db.mo) is True
    assert (_raw(db, app)[0], _raw(db, model)[0]) == (str(db.olga), str(db.mo))


# ── the whole transfer ─────────────────────────────────────────────────────

class Cluster:
    def __init__(self):
        self.deployed = self.running = True
        self.stays, self.breaks, self.waits, self.calls = False, False, False, []

    async def delete_workspace_workload(self, namespace, slug):
        self.calls.append("delete")
        if self.breaks:
            raise RuntimeError("api server said no")
        self.deployed, self.running = False, self.stays

    async def read_workspace_deployment(self, namespace, slug):
        return SimpleNamespace(status=SimpleNamespace(ready_replicas=1)) if self.deployed else None

    async def read_workspace_pod(self, namespace, slug):
        if self.waits:
            await asyncio.sleep(3600)
        return object() if self.running else None

    async def read_ssh_nodeport(self, namespace, slug):
        return None

    async def delete_secret(self, namespace, name):
        self.calls.append("secret")


@pytest.fixture
def transfer(db, monkeypatch):
    monkeypatch.setattr(prov_module, "TRANSFER_TEARDOWN_SECONDS", 0.05)
    monkeypatch.setattr(prov_module, "TRANSFER_POLL_SECONDS", 0.01)
    k8s = Cluster()
    p = WorkspaceProvisioner(db.repo, k8s, get_compute_settings())
    revoked, fails = [], set()

    def gone(kind, key):
        assert k8s.running is False, "a credential was revoked under a running container"
        revoked.append((kind, str(key)))
        return kind not in fails

    async def gone_async(kind, key):
        return gone(kind, key)

    monkeypatch.setattr(p, "_revoke_lake_credential", lambda k: gone("lake", k))
    monkeypatch.setattr(p, "_revoke_model_key", lambda k: gone_async("model", k))
    monkeypatch.setattr(p, "_revoke_serving_token", lambda k: gone_async("serving", k))
    monkeypatch.setattr(runtime_transfer.ws_routes, "publish_runtime_event", lambda *a, **k: None)
    monkeypatch.setattr(runtime_transfer, "get_forgejo", lambda: None)

    async def eligible(person, _ref, _forgejo):
        return person
    monkeypatch.setattr(runtime_transfer, "eligible_owner", eligible)

    def run(ws):
        t = _claim(db, ws)
        assert t
        asyncio.run(runtime_transfer.run_transfer(db.repo, p, ws, t))
        return db.repo.get_transfer(ws.id)
    return SimpleNamespace(p=p, k8s=k8s, revoked=revoked, fails=fails, run=run)


def _outcomes(db, ws):
    db.cur.execute("SELECT details->>'outcome' FROM compute.compute_audit_log "
                   "WHERE workspace_id = %s ORDER BY id", (str(ws.id),))
    return [r[0] for r in db.cur.fetchall()]


def test_a_transfer_revokes_everything_and_leaves_it_stopped_with_the_new_owner(db, transfer):
    ws = _app(db)
    keys = _raw(db, ws)[2:]
    db.cur.execute("INSERT INTO public.groups (id, name) VALUES (%s, %s)",
                   (g := str(uuid4()), "g-" + g[:8]))
    db.cur.execute("INSERT INTO compute.compute_workspace_access (workspace_id, group_id, access_level) "
                   "VALUES (%s, %s, 'editor')", (str(ws.id), g))
    ended = transfer.run(ws)
    assert ended["status"] == "succeeded" and ended["finished_at"]
    assert _outcomes(db, ws) == ["succeeded"]
    assert transfer.revoked == list(zip(("lake", "model", "serving"), keys))
    assert _raw(db, ws) == (str(db.mo), "stopped", None, None, None)
    db.cur.execute("SELECT count(*) FROM compute.compute_workspace_access WHERE workspace_id = %s",
                   (str(ws.id),))
    assert db.cur.fetchone()[0] == 0
    assert db.repo.transferred_to(ws.id) == "mo@example.com"
    assert db.repo.transferred_to(_app(db).id) is None
    assert db.repo.owner_email(ws.id) == "mo@example.com"
    assert db.repo.claim_workspace_start(ws.id, db.olga) is False
    assert db.repo.claim_workspace_start(ws.id, db.mo) is True


@pytest.mark.parametrize("before", ["ready", "stopped", "error"])
def test_a_container_that_does_not_go_keeps_its_owner_and_is_not_called_ready(db, transfer, before):
    """The lost transfer of 2026-12-30: the Deployment was gone, the pod took
    longer than the time allowed, and the row went back to ``ready``."""
    for fault in ("stays", "breaks"):
        ws = _app(db, status=before)
        row = _raw(db, ws)
        k8s = transfer.k8s
        k8s.deployed = k8s.running = True
        k8s.stays, k8s.breaks = False, False
        setattr(k8s, fault, True)
        ended = transfer.run(ws)
        assert (ended["status"], _outcomes(db, ws)) == ("failed", ["failed"])
        assert _raw(db, ws) == (row[0], "error", *row[2:]) and transfer.revoked == []
        # What the cluster says is what the status becomes.
        now = asyncio.run(transfer.p.refresh_workspace_runtime_status(ws.id))
        assert now.status.value == ("ready" if fault == "breaks" else "stopped")


def test_a_transfer_voids_a_deletion_that_failed_before(db, transfer):
    """Else a transfer that fails leaves "error" with the time of the deletion,
    and the sweep takes the application for deleted and purges its volume."""
    ws = _app(db, status="error")
    db.cur.execute("UPDATE compute.compute_workspaces SET terminated_at = NOW() WHERE id = %s",
                   (str(ws.id),))
    assert is_deleted(db.repo.get_workspace(ws.id))
    transfer.k8s.stays = True
    assert transfer.run(ws)["status"] == "failed"
    assert not is_deleted(db.repo.get_workspace(ws.id))


def test_an_error_of_the_cluster_is_tried_again(db, transfer, monkeypatch):
    monkeypatch.setattr(prov_module, "TRANSFER_TEARDOWN_SECONDS", 5)
    real, failures = transfer.k8s.delete_workspace_workload, iter([True, True])

    async def flaky(*a):
        if next(failures, False):
            raise RuntimeError("api server restarting")
        await real(*a)
    transfer.k8s.delete_workspace_workload = flaky
    ws = _app(db)
    assert transfer.run(ws)["status"] == "succeeded"


@pytest.mark.parametrize("kind", ["lake", "model", "serving"])
def test_a_credential_that_cannot_be_revoked_stops_the_transfer(db, transfer, kind):
    ws = _app(db)
    row = _raw(db, ws)
    transfer.fails.add(kind)
    assert transfer.run(ws)["status"] == "failed"
    # The former owner's, not running, and the ids kept so that a retry revokes them again.
    assert _raw(db, ws) == (str(db.olga), "stopped", *row[2:])
    transfer.fails.clear()
    transfer.run(db.repo.get_workspace(ws.id))
    assert _raw(db, ws)[0] == str(db.mo)


def test_a_transfer_that_is_no_longer_its_workers_touches_nothing(db, transfer):
    ws = _app(db)
    old = _claim(db, ws)
    assert db.repo.abandon_transfer(ws.id, old["id"], "stopped", "test")
    db.repo.claim_workspace_start(ws.id, db.olga)
    for transfer_id in (old["id"], str(uuid4())):
        with pytest.raises(TransferFailed):
            asyncio.run(transfer.p.transfer_workspace(ws.id, {**old, "id": transfer_id}))
        assert db.repo.complete_transfer(ws.id, transfer_id, db.olga, db.mo, "x") is False
        assert db.repo.abandon_transfer(ws.id, transfer_id, "error", "x") is False
    assert transfer.k8s.calls == [] and _raw(db, ws)[:2] == (str(db.olga), "starting")


def test_a_worker_replaced_while_it_waits_does_not_take_the_workload_down_again(db, transfer):
    ws = _app(db)
    t = _claim(db, ws)
    calls = []

    async def refused(*_a):
        calls.append(1)
        db.repo.abandon_transfer(ws.id, t["id"], "stopped", "test")
        raise RuntimeError("api server restarting")
    transfer.k8s.delete_workspace_workload = refused
    with pytest.raises(TransferFailed, match="changed during the transfer"):
        asyncio.run(transfer.p.transfer_workspace(ws.id, t))
    assert calls == [1] and transfer.revoked == []


def test_a_status_written_meanwhile_is_kept_when_a_transfer_ends(db, transfer):
    ws = _app(db)
    t = _claim(db, ws)
    db.repo.update_workspace_status(ws.id, WorkspaceStatus.TERMINATED, status_message="gone")
    assert db.repo.complete_transfer(ws.id, t["id"], db.olga, db.mo, "x") is False
    assert db.repo.abandon_transfer(ws.id, t["id"], "stopped", "changed") is True
    assert _raw(db, ws)[:2] == (str(db.olga), "terminated")
    assert db.repo.get_transfer(ws.id)["status"] == "failed"


def test_the_status_check_a_stop_and_a_deletion_leave_a_transfer_alone(db, transfer):
    ws = _app(db)
    t = _claim(db, ws)
    db.cur.execute("SET session_replication_role = replica")  # updated_at as given
    db.cur.execute("UPDATE compute.compute_workspaces SET updated_at = NOW() - INTERVAL '1 day' "
                   "WHERE id = %s", (str(ws.id),))
    db.cur.execute("SET session_replication_role = DEFAULT")
    now = asyncio.run(transfer.p.refresh_workspace_runtime_status(ws.id))
    assert (now.status, now.status_message) == (WorkspaceStatus.STOPPING, TRANSFER_MESSAGE)
    for change in (transfer.p.stop_workspace, transfer.p.delete_workspace):
        with pytest.raises(ValueError, match="owner is being changed"):
            asyncio.run(change(ws.id, db.olga))
    assert db.repo.touch_transfer(ws.id, t["id"]) and transfer.k8s.calls == []


def test_a_transfer_cut_off_by_a_restart_of_compute_is_finished_by_another(db, transfer):
    ws = _app(db)
    t = _claim(db, ws)

    async def scenario():
        transfer.k8s.waits = True
        task = app_deploys.spawn(runtime_transfer.run_transfer(db.repo, transfer.p, ws, t))
        while "delete" not in transfer.k8s.calls:
            await asyncio.sleep(0.01)
        assert await runtime_transfer.resume_interrupted(db.repo, transfer.p) == 0  # alive
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        # The container is gone and nothing says that the application runs.
        assert _raw(db, ws)[:2] == (str(db.olga), "stopping") and transfer.revoked == []
        transfer.k8s.waits = False
        assert await runtime_transfer.resume_interrupted(db.repo, transfer.p) == 1
        assert await runtime_transfer.resume_interrupted(db.repo, transfer.p) == 0
        await asyncio.gather(*app_deploys._TASKS)
    asyncio.run(scenario())
    assert _raw(db, ws) == (str(db.mo), "stopped", None, None, None)
    assert _outcomes(db, ws) == ["succeeded"]


def test_a_worker_that_vanished_is_replaced_and_the_new_owner_checked_again(
        db, transfer, monkeypatch):
    ws = _app(db)
    _claim(db, ws)
    db.cur.execute("UPDATE compute.compute_workspaces SET annotations = jsonb_set(annotations, "
                   "'{transfer,beat}', to_jsonb(EXTRACT(EPOCH FROM NOW()) - 61)) WHERE id = %s",
                   (str(ws.id),))

    async def left(*_a):
        return None
    monkeypatch.setattr(runtime_transfer, "eligible_owner", left)

    async def scenario():
        assert await runtime_transfer.resume_interrupted(db.repo, transfer.p) == 1
        await asyncio.gather(*app_deploys._TASKS)
    asyncio.run(scenario())
    assert _raw(db, ws)[:2] == (str(db.olga), "error") and transfer.k8s.calls == []
    assert _outcomes(db, ws) == ["failed"]


# ── the address of a deleted application (CAT-419) ─────────────────────────

@pytest.fixture
def addresses(db, transfer, monkeypatch):
    """A deletion revokes the credentials first, unlike a transfer."""
    async def revoked(_key):
        return True
    monkeypatch.setattr(transfer.p, "_revoke_lake_credential", lambda _key: True)
    monkeypatch.setattr(transfer.p, "_revoke_model_key", revoked)
    monkeypatch.setattr(transfer.p, "_revoke_serving_token", revoked)
    # A live database has it from add_runtime_versions.sql; a fresh install does not.
    db.cur.execute("ALTER TABLE compute.compute_workspaces "
                   "ADD COLUMN IF NOT EXISTS runtime_version_id UUID")
    return transfer


INDEX = "SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_compute_workspaces_subdomain'"
OLD_INDEX = ("CREATE UNIQUE INDEX uq_compute_workspaces_subdomain "
             "ON compute.compute_workspaces(subdomain) WHERE subdomain IS NOT NULL")


def _named(db, sub, **kwargs):
    ws = _app(db, **kwargs)
    db.cur.execute("UPDATE compute.compute_workspaces SET subdomain = %s WHERE id = %s",
                   (sub, str(ws.id)))
    return db.repo.get_workspace(ws.id)


def _create(db, sub):
    slug = uuid4().hex[:10]
    return db.repo.create_workspace(
        slug=slug, name="shop", description=None, runtime_id=db.world.image, package_id=None,
        template_id=None, cpus=1, memory_mb=512, storage_gb=1, namespace="ws-" + slug,
        ingress_host=None, access_token_enc=None, owner_id=db.mo, runtime_type="application",
        subdomain=sub)


def test_the_migration_gives_the_index_of_a_fresh_install_and_can_be_repeated(db):
    db.cur.execute("SET search_path TO compute, public")
    db.cur.execute(INDEX)
    fresh = db.cur.fetchall()
    db.cur.execute("DROP INDEX compute.uq_compute_workspaces_subdomain")
    db.cur.execute(OLD_INDEX)
    for _ in range(2):
        db.cur.execute((ROOT / "docker/supabase/migrations/subdomain_reuse.sql").read_text())
    db.cur.execute(INDEX)
    assert len(fresh) == 1 and db.cur.fetchall() == fresh


def test_a_deleted_application_gives_its_address_up_and_keeps_its_row(db, addresses):
    ws = _named(db, "shop")
    with pytest.raises(SubdomainTaken, match="'shop' is in use by another application"):
        _create(db, "shop")
    asyncio.run(addresses.p.delete_workspace(ws.id, db.olga))
    gone = db.repo.get_workspace(ws.id)
    assert (gone.status, gone.subdomain) == (WorkspaceStatus.TERMINATED, "shop")
    new = _create(db, "shop")
    assert db.repo.get_workspace_by_subdomain("shop").id == new.id


def test_a_deletion_that_fails_keeps_the_address(db, addresses):
    ws = _named(db, "shop")
    addresses.k8s.breaks = True
    with pytest.raises(RuntimeError):
        asyncio.run(addresses.p.delete_workspace(ws.id, db.olga))
    with pytest.raises(SubdomainTaken):
        _create(db, "shop")


def test_a_deleted_application_does_not_come_back_on_an_address_given_away(db, addresses):
    ws = _named(db, "shop")
    asyncio.run(addresses.p.delete_workspace(ws.id, db.olga))
    new = _create(db, "shop")
    before = db.repo.get_workspace(ws.id)
    addresses.k8s.calls.clear()
    with pytest.raises(SubdomainTaken):          # a stop takes a row out of "terminated"
        asyncio.run(addresses.p.stop_workspace(ws.id, db.olga))
    with pytest.raises(ValueError, match="terminated"):
        asyncio.run(addresses.p.start_workspace(ws.id, db.olga))
    asyncio.run(addresses.p.delete_workspace(ws.id, db.olga))       # again: nothing left to do
    assert addresses.k8s.calls == [] and db.repo.get_workspace(ws.id) == before
    db.repo.delete_workspace_row(ws.id)                            # purged later
    assert db.repo.get_workspace_by_subdomain("shop").id == new.id


# ── grants, people, audit ──────────────────────────────────────────────────

def test_a_group_grant_opens_a_shared_application_only(db):
    group = str(uuid4())
    db.cur.execute("INSERT INTO public.groups (id, name) VALUES (%s, %s)", (group, "g-" + group[:8]))
    db.cur.execute("INSERT INTO public.user_groups (user_id, group_id) VALUES (%s, %s)",
                   (str(db.mo), group))
    seen = {}
    for name, kwargs in (("shared", {}), ("private", {"tier": "private"}),
                         ("model", {"rtype": "model"}),
                         ("dev", {"rtype": "development", "tier": "private"})):
        ws = _app(db, **kwargs)
        db.cur.execute("INSERT INTO compute.compute_workspace_access (workspace_id, group_id, "
                       "access_level) VALUES (%s, %s, 'admin')", (str(ws.id), group))
        listed = ws.id in {w.id for w in db.repo.list_workspaces_for_user(db.mo)}
        level = db.repo.resolve_effective_access(ws.id, db.mo)
        seen[name] = (listed, getattr(level, "value", level))
        assert db.repo.resolve_effective_access(ws.id, db.olga).value == "admin"
        assert ws.id in {w.id for w in db.repo.list_workspaces_for_user(db.olga)}
    assert seen == {"shared": (True, "admin"), "private": (False, None),
                    "model": (False, None), "dev": (True, "admin")}


def test_only_an_active_person_is_found(db):
    find = db.repo.find_active_person
    assert find(email="MO@example.com")["id"] == str(db.mo) or find(email="mo@example.com")
    assert str(find(user_id=db.mo)["id"]) == str(db.mo)
    assert find(email="gone@example.com") is None and find(user_id=db.gone) is None
    assert find(user_id=uuid4()) is None and find() is None


def test_audit_rows_from_both_services(db):
    ws = _app(db)
    details = {"kind": "application", "outcome": "succeeded", "owner_id": str(db.olga)}
    db.repo.log_deployment_audit(action="stop", actor_id=db.mo, details=details, workspace_id=ws.id)
    # serving; a container that is gone and an actor without a users row
    db.world.repo.log_deployment_audit(action="delete", actor_id=uuid4(), details=details,
                                       workspace_id=str(uuid4()))
    db.world.repo.log_deployment_audit(action="delete", actor_id="", details=details)
    db.cur.execute("SELECT action, actor_id, workspace_id, details, created_at IS NOT NULL "
                   "FROM compute.compute_audit_log ORDER BY id")
    rows = [tuple(r) for r in db.cur.fetchall()]
    assert [r[0] for r in rows] == ["deployment.stop", "deployment.delete", "deployment.delete"]
    assert (str(rows[0][1]), str(rows[0][2])) == (str(db.mo), str(ws.id))
    assert rows[1][1:3] == (None, None) and rows[2][1:3] == (None, None)
    got = rows[0][3] if isinstance(rows[0][3], dict) else json.loads(rows[0][3])
    assert got == details and all(r[4] for r in rows)


def test_a_model_deployment_changes_owner_by_compare_and_set(db):
    model, version, d = db.world.deployment("healthy", db.world.container("ready"))
    repo, id_ = db.world.repo, str(d["id"])
    move = lambda **kw: repo.transfer_owner(id_, **{  # noqa: E731
        "old_owner_id": "u", "new_owner_id": str(db.mo), "access": "workspace", **kw})
    assert move(old_owner_id="someone") is None and move(access="private") is None
    repo.set_status(id_, status="promoting")
    assert move() is None
    repo.set_status(id_, status="healthy")
    assert move()["owner_id"] == str(db.mo) and move() is None
    found = db.repo.model_deployment_access("ws", "p", model["slug"])
    assert found == {"access": "workspace", "owner_id": str(db.mo)}
    assert db.repo.model_deployment_access("ws", "p", "other") is None

    assert repo.was_served(id_, version["id"]) is False
    h = repo.history_start(deployment_id=id_, version_id=version["id"], version=1,
                           action="deploy", actor="u")
    repo.history_finish(str(h["id"]), status="succeeded")
    assert repo.was_served(id_, version["id"]) is True
    assert repo.history_outcome(str(h["id"]))["status"] == "succeeded"
    repo.soft_delete(id_)
    assert db.repo.model_deployment_access("ws", "p", model["slug"]) is None


# ── a deploy and a change of owner (CAT-423) ───────────────────────────────

def test_no_deploy_is_opened_during_a_transfer(db):
    ws = _app(db)
    t = _claim(db, ws)
    with pytest.raises(BeingTransferred):
        db.repo.create_app_deploy(ws.id, "rollback", "abc1234", db.olga)
    assert db.repo.latest_app_deploy(ws.id) is None
    assert db.repo.abandon_transfer(ws.id, t["id"], "stopped", "no")
    assert db.repo.create_app_deploy(ws.id, "deploy", "main", db.olga) is not None


def test_a_deploy_and_a_transfer_at_the_same_moment_never_both_win(db):
    def deploy(ws):
        try:
            return db.repo.create_app_deploy(ws.id, "deploy", "main", db.olga) is not None
        except BeingTransferred:
            return False

    with ThreadPoolExecutor(2) as pool:
        for _ in range(40):
            ws, gate = _app(db), Barrier(2)
            a = pool.submit(lambda: (gate.wait(), deploy(ws))[1])
            b = pool.submit(lambda: (gate.wait(), bool(_claim(db, ws)))[1])
            assert a.result() != b.result()
