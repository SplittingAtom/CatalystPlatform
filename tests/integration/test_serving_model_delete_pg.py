"""Deleting a model on a real Postgres (CAT-411, CAT-405).

Runs only when ``AUTH_TEST_DATABASE_URL`` is set (see oauth_support.py).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import psycopg2
import pytest
from fastapi import HTTPException

from services.serving import registry_api
from services.serving.artifacts import ArtifactDeleteError
from services.serving.repository import ModelInUseError
from tests.integration.oauth_support import DB, _connect
from tests.integration.test_serving_status_pg import World, database, world  # noqa: F401

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

# The serving schema as it was before CAT-411: no ON DELETE on the two
# references to a version.
OLD_CONSTRAINTS = """
ALTER TABLE serving.deployments DROP CONSTRAINT deployments_active_version_id_fkey,
  ADD CONSTRAINT deployments_active_version_id_fkey FOREIGN KEY (active_version_id)
  REFERENCES serving.model_versions(id);
ALTER TABLE serving.deploy_history DROP CONSTRAINT deploy_history_version_id_fkey,
  ADD CONSTRAINT deploy_history_version_id_fkey FOREIGN KEY (version_id)
  REFERENCES serving.model_versions(id);
"""


def _count(world, table, model):
    where = {"models": "id = %s", "model_versions": "model_id = %s", "deployments": "model_id = %s"}.get(table)
    if where is None:  # keys, deploy_history: through the deployment
        world.cur.execute(f"SELECT count(*) FROM serving.{table}")
    else:
        world.cur.execute(f"SELECT count(*) FROM serving.{table} WHERE {where}", (model["id"],))
    return world.cur.fetchone()[0]


def _removed_deployment(world, runtime_id=None):
    """A model that was deployed, promoted once, and whose deployment was
    then removed: the state the live delete failed on."""
    model, v1, d = world.deployment("healthy", runtime_id or world.container("terminated"))
    for version in (v1, world.version(model, 2)):
        h = world.repo.history_start(deployment_id=str(d["id"]), version_id=version["id"],
                                     version=version["version"], action="deploy", actor="u",
                                     runtime_id=d["runtime_id"])
        world.repo.history_finish(str(h["id"]), status="succeeded")
    world.cur.execute("INSERT INTO serving.keys (id, deployment_id, name, prefix, key_hash, created_by) "
                      "VALUES (%s, %s, 'k', 'csk_x', 'h', 'u')", (str(uuid4()), str(d["id"])))
    world.repo.soft_delete(str(d["id"]))
    return model, d


def test_the_old_constraints_block_the_delete_and_startup_replaces_them(world):
    world.cur.execute(OLD_CONSTRAINTS)
    model, _ = _removed_deployment(world)
    with pytest.raises(psycopg2.errors.ForeignKeyViolation) as e:
        world.registry.delete_model(model["id"])
    assert 'violates foreign key constraint "deploy_history_version_id_fkey"' in str(e.value)
    assert _count(world, "models", model) == 1

    world.registry.ensure_schema()  # the upgrade, with the rows in place
    world.registry.ensure_schema()  # and again: nothing to do
    world.cur.execute(
        "SELECT conname, confdeltype FROM pg_constraint WHERE contype = 'f' "
        "AND confrelid = 'serving.model_versions'::regclass ORDER BY conname")
    assert [tuple(r) for r in world.cur.fetchall()] == [
        ("deploy_history_version_id_fkey", "n"), ("deployments_active_version_id_fkey", "n")]
    assert _count(world, "deploy_history", model) == 2  # the upgrade kept the data

    assert world.registry.delete_model(model["id"]) is True
    for table in ("models", "model_versions", "deployments", "deploy_history", "keys"):
        assert _count(world, table, model) == 0, table


def test_a_model_whose_deployment_was_removed_is_deleted_with_its_history(world):
    model, _ = _removed_deployment(world)
    other, _ = _removed_deployment(world)
    calls = []
    assert world.registry.delete_model(model["id"], remove_files=lambda: calls.append(1)) is True
    assert calls == [1]
    assert _count(world, "models", model) == 0 and _count(world, "deployments", model) == 0
    assert _count(world, "models", other) == 1 and _count(world, "deploy_history", other) == 2
    assert world.registry.delete_model(model["id"]) is False  # repeat: already gone


def test_a_model_with_a_deployment_is_refused_and_keeps_its_files(world):
    model, _, d = world.deployment("stopped", world.container("stopped"))
    calls = []
    with pytest.raises(ModelInUseError, match="live deployment"):
        world.registry.delete_model(model["id"], remove_files=lambda: calls.append(1))
    assert calls == [] and world.now(d) is not None


def test_a_container_that_outlived_its_removed_deployment_blocks_the_delete(world):
    runtime_id = world.container("ready")
    model, _ = _removed_deployment(world, runtime_id)
    calls = []
    with pytest.raises(ModelInUseError, match=runtime_id):
        world.registry.delete_model(model["id"], remove_files=lambda: calls.append(1))
    assert calls == [] and _count(world, "models", model) == 1
    world.set_container(runtime_id, "terminated")
    assert world.registry.delete_model(model["id"]) is True


def test_a_container_only_the_deploy_history_knows_blocks_the_delete(world):
    model, d = _removed_deployment(world)
    surge = world.container("ready")
    world.cur.execute("UPDATE serving.deploy_history SET runtime_id = %s WHERE id = "
                      "(SELECT id FROM serving.deploy_history WHERE deployment_id = %s LIMIT 1)",
                      (surge, str(d["id"])))
    with pytest.raises(ModelInUseError, match=surge):
        world.registry.delete_model(model["id"])


def test_when_the_files_cannot_be_removed_the_rows_stay_and_a_repeat_finishes(world):
    model, _ = _removed_deployment(world)

    def refuse():
        raise ArtifactDeleteError("ws/p/m/", {"ws/p/m/v1/model.tar.gz": "MissingContentMD5"})

    with pytest.raises(ArtifactDeleteError):
        world.registry.delete_model(model["id"], remove_files=refuse)
    assert _count(world, "models", model) == 1 and _count(world, "model_versions", model) == 2
    assert _count(world, "deploy_history", model) == 2
    assert world.registry.delete_model(model["id"], remove_files=lambda: None) is True


def test_no_deployment_can_be_added_while_the_delete_runs(world, database):
    """The delete holds the model row; a deployment created meanwhile waits
    and then fails instead of surviving as a row the delete cascades away."""
    model = world.model()
    other = _connect(database)
    other.autocommit = False
    outcome = []

    def create_meanwhile():
        cur = other.cursor()
        cur.execute("SET lock_timeout = '300ms'")
        try:
            cur.execute("INSERT INTO serving.deployments (id, model_id, created_by) VALUES (%s, %s, 'u')",
                        (str(uuid4()), model["id"]))
            outcome.append("created")
        except psycopg2.errors.LockNotAvailable:
            outcome.append("waited")
        other.rollback()

    assert world.registry.delete_model(model["id"], remove_files=create_meanwhile) is True
    other.close()
    assert outcome == ["waited"]


# -- the endpoint ----------------------------------------------------------

class _Files:
    def __init__(self, error=None):
        self.error, self.prefixes = error, []

    def delete_prefix(self, prefix):
        self.prefixes.append(prefix)
        if self.error:
            raise self.error
        return 2


def _delete(world, monkeypatch, model, artifacts):
    async def allowed(*a, **kw):
        return True
    events = []
    monkeypatch.setattr(registry_api, "check_project_access", allowed)
    monkeypatch.setattr(registry_api, "publish_serving_event", lambda kind, *a, **kw: events.append(kind))
    state = SimpleNamespace(registry=world.registry, deployments=world.repo, artifacts=artifacts, authz=None)
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    user = SimpleNamespace(id=uuid4(), email="a@example.com")
    result = asyncio.run(registry_api.delete_model(request, model["workspace"], model["project"],
                                                   model["slug"], user=user))
    return result, events


def test_the_endpoint_removes_files_then_rows_and_reports_it(world, monkeypatch):
    model, _ = _removed_deployment(world)
    files = _Files()
    _, events = _delete(world, monkeypatch, model, files)
    assert files.prefixes == [f"ws/p/{model['slug']}/"]
    assert _count(world, "models", model) == 0 and events == ["serving.model.deleted"]
    with pytest.raises(HTTPException) as e:
        _delete(world, monkeypatch, model, files)
    assert e.value.status_code == 404


def test_the_endpoint_answers_502_and_keeps_the_model_when_files_stay(world, monkeypatch):
    model, _ = _removed_deployment(world)
    files = _Files(ArtifactDeleteError("x/", {"x/v1/model.tar.gz": "MissingContentMD5"}))
    with pytest.raises(HTTPException) as e:
        _delete(world, monkeypatch, model, files)
    assert e.value.status_code == 502 and "Delete the model again" in e.value.detail
    assert _count(world, "models", model) == 1
    files.error = None
    _, events = _delete(world, monkeypatch, model, files)  # the retry
    assert _count(world, "models", model) == 0 and events == ["serving.model.deleted"]


def test_the_endpoint_answers_409_for_a_deployed_model_and_503_without_storage(world, monkeypatch):
    model, _, _ = world.deployment("healthy", world.container("ready"))
    files = _Files()
    with pytest.raises(HTTPException) as e:
        _delete(world, monkeypatch, model, files)
    assert e.value.status_code == 409 and files.prefixes == []
    with pytest.raises(HTTPException) as e:
        _delete(world, monkeypatch, model, None)
    assert e.value.status_code == 503 and _count(world, "models", model) == 1
