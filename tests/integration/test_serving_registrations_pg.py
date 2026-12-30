"""Registrations on a real Postgres (CAT-392): the table, its one-in-flight
rule, the conditional writes, and an interrupted registration being ended.

Runs only when ``AUTH_TEST_DATABASE_URL`` is set (see oauth_support.py).
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

import core.db_pool as db_pool
from services.serving import reconciler
from services.serving import registrations as work
from services.serving.deployments_repository import DeploymentsRepository
from services.serving.registrations_repository import (RegistrationInFlightError,
                                                       RegistrationsRepository)
from services.serving.repository import ServingRepository
from tests.integration.oauth_support import DB, _connect, fresh_database

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

SHA = "a3f1c9" + "0" * 34
DEADLINE = 300


@pytest.fixture(scope="module")
def database():
    with fresh_database("serving_reg_t") as url:
        yield url


@pytest.fixture
def world(database, monkeypatch):
    pool = db_pool.ConnectionPoolManager()
    pool._build_app_db_uri = lambda: database
    monkeypatch.setattr(db_pool, "_pool_manager", pool)
    monkeypatch.setattr(reconciler, "publish_serving_event", lambda *a, **kw: None)
    conn = _connect(database)
    w = SimpleNamespace(
        cur=conn.cursor(), registry=ServingRepository(database),
        deployments=DeploymentsRepository(database),
        registrations=RegistrationsRepository(database))
    for _ in range(2):  # every start of the service runs both
        w.registry.ensure_schema()
        w.registrations.ensure_schema()
    w.cur.execute("TRUNCATE serving.models CASCADE")
    w.model = w.registry.create_model(
        workspace="ws", project="p", name="m", slug="m" + uuid4().hex[:6],
        description="", created_by="u", created_by_email="a@example.com")
    yield w
    conn.close()
    pool.close_all()


def _register(w, **kw):
    return w.registrations.create(**{
        "model_id": str(w.model["id"]), "path": "models/m/model.tar.gz", "ref": "main",
        "commit_sha": SHA, "deploy": True, "resource_profile": "small",
        "created_by": "u", "created_by_email": "a@example.com", **kw})


def _version(w, status="validating"):
    return w.registry.create_version(
        model_id=str(w.model["id"]), version=w.registry.next_version_number(str(w.model["id"])),
        flavor="sklearn", artifact_key="k", artifact_size=1, content_sha256="",
        signature=None, source="repo", source_detail="{}", validation_status=status,
        validation_message="", created_by="u", source_commit=SHA)


def _age(w, registration, seconds):
    w.cur.execute("UPDATE serving.registrations SET updated_at = now() - make_interval(secs => %s) "
                  "WHERE id = %s", (seconds, str(registration["id"])))


def _now(w, registration):
    return w.registrations.get(str(registration["id"]))


def test_version_keeps_its_commit_and_older_versions_have_none(world):
    assert _version(world)["source_commit"] == SHA
    world.cur.execute(
        "INSERT INTO serving.model_versions (id, model_id, version, artifact_key, source, created_by) "
        "VALUES (%s, %s, 99, 'k', 'upload', 'u') RETURNING source_commit",
        (str(uuid4()), str(world.model["id"])))
    assert world.cur.fetchone()[0] is None


def test_one_registration_in_flight_per_model(world):
    first = _register(world)
    assert first["status"] == "validating" and first["commit_sha"] == SHA
    with pytest.raises(RegistrationInFlightError):
        _register(world)
    assert str(world.registrations.in_flight_for_model(str(world.model["id"]))["id"]) == str(first["id"])
    assert world.registrations.finish(str(first["id"]), expect="validating",
                                      status="failed", message="bad")
    second = _register(world)                       # a finished one does not block
    assert [str(r["id"]) for r in world.registrations.list_for_model(str(world.model["id"]))] == [
        str(second["id"]), str(first["id"])]
    assert [str(r["id"]) for r in world.registrations.list_in_flight()] == [str(second["id"])]


def test_writes_never_overwrite_a_final_status(world):
    r = _register(world)
    rid = str(r["id"])
    assert world.registrations.finish(rid, expect="validating", status="failed", message="first")
    assert not world.registrations.finish(rid, expect="validating", status="registered")
    assert not world.registrations.heartbeat(rid)
    assert not world.registrations.start_deploying(rid, deployment_id=str(uuid4()),
                                                   history_id=str(uuid4()))
    assert not world.registrations.fail_if_silent(rid, seconds=0, message="late")
    row = _now(world, r)
    assert (row["status"], row["message"], row["failed_step"]) == ("failed", "first", "validating")
    assert row["finished_at"] is not None
    with pytest.raises(ValueError):
        world.registrations.finish(rid, expect="failed", status="healthy")


def test_interrupted_validation_is_ended_and_its_version_rejected(world):
    version = _version(world)
    r = _register(world)
    world.registrations.set_version(str(r["id"]), version_id=str(version["id"]), version=1)

    _age(world, r, work.SILENT_SECONDS - 30)
    assert work.sweep(world) == 0 and _now(world, r)["status"] == "validating"

    _age(world, r, work.SILENT_SECONDS + 30)
    assert world.registrations.heartbeat(str(r["id"]))      # a live task resets the clock
    assert work.sweep(world) == 0

    _age(world, r, work.SILENT_SECONDS + 30)
    assert work.sweep(world) == 1
    row = _now(world, r)
    assert (row["status"], row["failed_step"], row["message"]) == (
        "failed", "validating", work.INTERRUPTED)
    after = world.registry.get_version_by_id(str(version["id"]))
    assert (after["validation_status"], after["validation_message"]) == ("rejected", work.INTERRUPTED)
    _register(world)                                        # and the model is free again


def _deploying(w, *, age=0):
    version = _version(w, "valid")
    d = w.deployments.create_deployment(model_id=str(w.model["id"]), auth_mode="api_key",
                                        resource_profile="small", created_by="u")
    h = w.deployments.history_start(deployment_id=str(d["id"]), version_id=str(version["id"]),
                                    version=version["version"], action="deploy", actor="u")
    w.cur.execute("UPDATE serving.deploy_history SET started_at = now() - make_interval(secs => %s) "
                  "WHERE id = %s", (age, str(h["id"])))
    r = _register(w)
    assert w.registrations.start_deploying(str(r["id"]), deployment_id=str(d["id"]),
                                           history_id=str(h["id"]))
    return r, d, h


@pytest.mark.parametrize("outcome,message,expected", [
    ("succeeded", "", ("healthy", "", None)),
    ("failed", "ImagePullBackOff", ("failed", "ImagePullBackOff", "deploying")),
    ("aborted", "", ("failed", "The deploy failed.", "deploying")),
])
def test_deploying_takes_its_outcome_from_the_deploy_record(world, outcome, message, expected):
    r, _, h = _deploying(world)
    assert work.sweep(world) == 0 and _now(world, r)["status"] == "deploying"
    world.deployments.history_finish(str(h["id"]), status=outcome, message=message)
    assert work.sweep(world) == 1
    row = _now(world, r)
    assert (row["status"], row["message"], row["failed_step"]) == expected


def test_deploy_interrupted_by_a_restart_ends_through_the_status_check(world):
    """No watcher is left: the CAT-383 check ends the deploy, then the
    registration follows it."""
    r, d, _ = _deploying(world, age=DEADLINE + reconciler.INTERRUPTED_GRACE_SECONDS + 5)
    assert work.sweep(world) == 0
    assert reconciler.reconcile_once(world.deployments, promote_deadline_seconds=DEADLINE) == 1
    assert work.sweep(world) == 1
    row = _now(world, r)
    assert (row["status"], row["failed_step"]) == ("failed", "deploying")
    assert row["message"] == "The deploy was interrupted and did not finish."
    assert world.deployments.get(str(d["id"]))["status"] == "failed"


def test_deployment_deleted_mid_deploy_ends_the_registration(world):
    r, d, _ = _deploying(world)
    world.deployments.soft_delete(str(d["id"]))
    assert work.sweep(world) == 1
    assert _now(world, r)["message"] == "The deployment was deleted during the deploy."


def test_deleting_the_model_removes_its_registrations(world):
    """With no deploy history: a model that has any cannot be deleted at all,
    with or without registrations (deploy_history.version_id, as on main)."""
    version = _version(world)
    r = _register(world, deploy=False)
    world.registrations.set_version(str(r["id"]), version_id=str(version["id"]), version=1)
    world.registry.delete_model(str(world.model["id"]))
    assert _now(world, r) is None
