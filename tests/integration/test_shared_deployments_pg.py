"""Ownership and audit of deployments on a real Postgres (CAT-399).

The compare-and-set statements a change of owner rests on, the whole transfer
with the real provisioner over a fake cluster, what a group grant opens, and
the audit rows. Runs only when ``AUTH_TEST_DATABASE_URL`` is set (see
oauth_support.py).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

import core.db_pool as db_pool
from core.compute import provisioner as prov_module
from core.compute.config import get_compute_settings
from core.compute.provisioner import TransferConflict, TransferFailed, WorkspaceProvisioner
from core.compute.repository import TRANSFER_MESSAGE, ComputeRepository
from models.compute import WorkspaceStatus
from tests.integration.oauth_support import DB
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
        assert db.repo.claim_transfer(ws.id, owner, tier) is False, kwargs
        assert _raw(db, ws) == before
    ws = _app(db)
    row = db.repo.create_app_deploy(ws.id, "deploy", "main", db.olga)
    assert db.repo.claim_transfer(ws.id, db.olga, "workspace") is False
    db.repo.update_app_deploy(row["id"], status="failed")
    assert db.repo.claim_transfer(ws.id, db.olga, "workspace") is True
    assert db.repo.claim_transfer(ws.id, db.olga, "workspace") is False  # only once
    assert db.repo.claim_workspace_start(ws.id, db.olga) is False


def test_a_start_is_claimed_for_one_owner_and_once(db):
    ws = _app(db, status="stopped")
    assert db.repo.claim_workspace_start(ws.id, db.mo) is False
    assert db.repo.claim_workspace_start(ws.id, db.olga) is True
    assert db.repo.claim_workspace_start(ws.id, db.olga) is False
    assert db.repo.claim_transfer(ws.id, db.olga, "workspace") is False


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
        self.running, self.stays, self.breaks, self.calls = True, False, False, []

    async def delete_workspace_workload(self, namespace, slug):
        self.calls.append("delete")
        if self.breaks:
            raise RuntimeError("api server said no")
        self.running = self.stays

    async def read_workspace_deployment(self, namespace, slug):
        return None

    async def read_workspace_pod(self, namespace, slug):
        return object() if self.running else None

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
    return SimpleNamespace(p=p, k8s=k8s, revoked=revoked, fails=fails,
                           run=lambda ws: asyncio.run(p.transfer_workspace(ws, db.mo)))


def test_a_transfer_revokes_everything_and_leaves_it_stopped_with_the_new_owner(db, transfer):
    ws = _app(db)
    keys = _raw(db, ws)[2:]
    db.cur.execute("INSERT INTO public.groups (id, name) VALUES (%s, %s)",
                   (g := str(uuid4()), "g-" + g[:8]))
    db.cur.execute("INSERT INTO compute.compute_workspace_access (workspace_id, group_id, access_level) "
                   "VALUES (%s, %s, 'editor')", (str(ws.id), g))
    after = transfer.run(ws)
    assert transfer.revoked == list(zip(("lake", "model", "serving"), keys))
    assert _raw(db, ws) == (str(db.mo), "stopped", None, None, None)
    assert after.owner_id == db.mo and after.status == WorkspaceStatus.STOPPED
    db.cur.execute("SELECT count(*) FROM compute.compute_workspace_access WHERE workspace_id = %s",
                   (str(ws.id),))
    assert db.cur.fetchone()[0] == 0
    assert db.repo.transferred_to(ws.id) == "mo@example.com"
    assert db.repo.transferred_to(_app(db).id) is None
    assert db.repo.owner_email(ws.id) == "mo@example.com"
    assert db.repo.claim_workspace_start(ws.id, db.olga) is False
    assert db.repo.claim_workspace_start(ws.id, db.mo) is True


@pytest.mark.parametrize("before", ["ready", "stopped", "error"])
def test_a_container_that_cannot_be_removed_keeps_its_owner_and_credentials(db, transfer, before):
    for fault in ("stays", "breaks"):
        ws = _app(db, status=before)
        row = _raw(db, ws)
        transfer.k8s.running, transfer.k8s.stays, transfer.k8s.breaks = True, False, False
        setattr(transfer.k8s, fault, True)
        with pytest.raises(TransferFailed):
            transfer.run(ws)
        assert _raw(db, ws) == row and transfer.revoked == []


@pytest.mark.parametrize("kind", ["lake", "model", "serving"])
def test_a_credential_that_cannot_be_revoked_stops_the_transfer(db, transfer, kind):
    ws = _app(db)
    row = _raw(db, ws)
    transfer.fails.add(kind)
    with pytest.raises(TransferFailed):
        transfer.run(ws)
    # The former owner's, not running, and the ids kept so that a retry revokes them again.
    assert _raw(db, ws) == (str(db.olga), "stopped", *row[2:])
    transfer.fails.clear()
    transfer.run(db.repo.get_workspace(ws.id))
    assert _raw(db, ws)[0] == str(db.mo)


def test_a_transfer_that_lost_its_claim_changes_no_owner(db, transfer, monkeypatch):
    ws = _app(db, tier="private")
    stale = ws.model_copy(update={"access_tier": "workspace"})
    with pytest.raises(TransferConflict):
        transfer.run(stale)
    assert transfer.k8s.calls == [] and _raw(db, ws)[:2] == (str(db.olga), "ready")

    ws = _app(db)
    monkeypatch.setattr(db.repo, "complete_transfer", lambda *a: False)
    with pytest.raises(TransferFailed):
        transfer.run(ws)
    assert _raw(db, ws)[0] == str(db.olga)


def test_the_status_check_leaves_a_transfer_alone_but_not_forever(db, transfer):
    ws = _app(db)
    assert db.repo.claim_transfer(ws.id, db.olga, "workspace")
    now = asyncio.run(transfer.p.refresh_workspace_runtime_status(ws.id))
    assert (now.status, now.status_message) == (WorkspaceStatus.STOPPING, TRANSFER_MESSAGE)
    old = now.model_copy(update={"updated_at": now.updated_at.replace(year=2020)})
    assert not prov_module._younger_than(old.updated_at, 300)
    assert prov_module._younger_than(now.updated_at, 300)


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
