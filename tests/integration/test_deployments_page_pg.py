"""The Deployments page's SQL on a real Postgres (CAT-400): the migration, the
origin of deploys, the record of uses and both lists. Runs only when
``AUTH_TEST_DATABASE_URL`` is set (see oauth_support.py).
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from models.compute import AccessTier
from services.serving.repository import ServingRepository
from tests.integration.oauth_support import DB, ROOT, _run_script
from tests.integration.test_serving_status_pg import database, world  # noqa: F401
from tests.integration.test_shared_deployments_pg import _app, db  # noqa: F401

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

SAID = {"client": "Kaiju", "agent": "builder", "conversation": "c-1", "connection": "api_key"}
SCHEMA = """SELECT table_name, column_name, data_type, is_nullable, column_default,
                   character_maximum_length FROM information_schema.columns
            WHERE table_schema = 'compute' AND table_name IN
                ('compute_app_deploys', 'compute_app_use', 'compute_use_tracking')
            ORDER BY 1, 2"""


def _facts(db, ws):
    return db.repo.deployment_facts([ws.id])[str(ws.id)]


def test_the_migration_gives_what_a_fresh_install_has_and_can_be_repeated(db):  # noqa: F811
    db.cur.execute(SCHEMA)
    fresh = db.cur.fetchall()
    db.cur.execute("DROP TABLE compute.compute_app_use, compute.compute_use_tracking")
    db.cur.execute("ALTER TABLE compute.compute_app_deploys DROP COLUMN client, DROP COLUMN agent, "
                   "DROP COLUMN conversation, DROP COLUMN connection")
    for _ in range(2):
        _run_script(db.cur, ROOT / "docker/supabase/migrations/deployments_page.sql")
    db.cur.execute(SCHEMA)
    assert fresh and db.cur.fetchall() == fresh


def test_a_deploy_keeps_its_person_and_origin(db):  # noqa: F811
    ws = _app(db)
    row = db.repo.create_app_deploy(ws.id, "deploy", "main", db.mo,
                                    origin={**SAID, "agent": "a" * 999})
    assert (row["client"], len(row["agent"])) == ("Kaiju", 200)
    listed, = db.repo.list_app_deploys(ws.id)
    assert (listed["requested_by_name"], listed["conversation"]) == ("Mo", "c-1")
    facts = _facts(db, ws)
    assert (facts["deployed_by"], facts["client"], facts["connection"]) == ("Mo", "Kaiju", "api_key")


def test_creation_and_first_commit(db):  # noqa: F811
    ws = _app(db)
    assert db.repo.creation_of(ws.id) is None
    db.repo.note_creation(ws.id, db.mo, SAID)
    made = db.repo.creation_of(ws.id)
    assert (made["requested_by_name"], made["agent"]) == ("Mo", "builder")
    assert (_facts(db, ws)["created_by"], _facts(db, ws)["created"]["client"]) == ("Mo", "Kaiju")
    assert db.repo.record_first_commit(ws.id, "abc1234", "main", "t0") is True
    assert db.repo.record_first_commit(ws.id, "fff0000", "main", "t1") is False
    assert _facts(db, ws)["commit"] == "abc1234"
    # Never on top of a deploy that is running.
    busy = _app(db)
    db.repo.create_app_deploy(busy.id, "deploy", "main", db.mo)
    assert db.repo.record_first_commit(busy.id, "abc1234", "main", "t0") is False


def test_opening_and_becoming_private_are_recorded(db):  # noqa: F811
    ws = _app(db)
    assert (_facts(db, ws)["last_opened_at"], _facts(db, ws)["private_since"]) == (None, None)
    db.repo.update_workspace_access_tier(ws.id, AccessTier.WORKSPACE.value)
    assert _facts(db, ws)["private_since"] is None
    db.repo.update_workspace_access_tier(ws.id, AccessTier.PRIVATE.value)
    db.repo.note_opened(ws.id)
    db.repo.note_opened(ws.id)
    assert _facts(db, ws)["last_opened_at"] and _facts(db, ws)["private_since"]
    db.cur.execute("DELETE FROM compute.compute_workspaces WHERE id = %s", (str(ws.id),))


@pytest.mark.parametrize("table", ["compute.compute_use_tracking", "serving.use_tracking"])
def test_a_gap_restarts_the_record_and_silence_means_unknown(db, table):  # noqa: F811
    note, since = ((db.repo.note_use_tracking, db.repo.use_tracked_since)
                   if table.startswith("compute") else
                   (lambda: db.world.repo.record_use([], []), db.world.repo.use_tracked_since))
    db.cur.execute(f"DELETE FROM {table}")
    assert since() is None
    note()
    db.cur.execute(f"UPDATE {table} SET since = now() - interval '40 days'")
    note()
    kept = since()
    db.cur.execute("SELECT now() - interval '39 days'")
    assert kept < db.cur.fetchone()[0]
    db.cur.execute(f"UPDATE {table} SET seen_at = now() - interval '2 hours'")
    assert since() is None
    note()
    assert since() > kept


def _token(db, instance_id):
    token = str(uuid4())
    db.cur.execute("INSERT INTO serving.instance_tokens (id, token_hash, prefix, workspace, "
                   "instance_slug, instance_id) VALUES (%s, %s, 'p', 'acme', 's', %s)",
                   (token, token, str(instance_id)))
    return token


def test_calls_name_the_application_and_survive_ids_that_are_gone(db):  # noqa: F811
    ServingRepository(None).ensure_schema()   # repeatable
    _, _, d = db.world.deployment("healthy", db.world.container("ready"))
    did, repo = str(d["id"]), db.world.repo
    app, dev, gone = _app(db), _app(db, rtype="development"), _app(db, status="terminated")
    tokens = [_token(db, w.id) for w in (app, dev, gone)]
    repo.record_use([did, str(uuid4())], [(did, t) for t in tokens]
                    + [(did, str(uuid4())), (str(uuid4()), tokens[0])])
    repo.record_use([did], [(did, tokens[0]), (did, _token(db, app.id))])  # a renewed token
    call, = repo.list_calls([did])
    assert (call["runtime_id"], call["access_tier"], call["project_ref"], call["owner_id"]) == (
        str(app.id), "workspace", "acme/web", str(db.olga))
    assert repo.list_calls([]) == []


def test_the_live_list_has_owner_commit_and_last_deploy(db):  # noqa: F811
    model, v1, d = db.world.deployment("healthy", db.world.container("ready"))
    did, repo = str(d["id"]), db.world.repo
    db.cur.execute("UPDATE serving.deployments SET owner_id = %s WHERE id = %s", (str(db.mo), did))
    db.cur.execute("UPDATE serving.model_versions SET source_commit = 'abc1234' WHERE id = %s",
                   (v1["id"],))
    repo.history_start(deployment_id=did, version_id=v1["id"], version=1, action="deploy",
                       actor=str(db.mo), origin=SAID)
    row, = [r for r in repo.list_live() if str(r["id"]) == did]
    assert (row["owner_name"], row["commit"], row["active_version"], row["slug"]) == (
        "Mo", "abc1234", 1, model["slug"])
    assert (row["deployed_by"], row["client"], row["conversation"]) == ("Mo", "Kaiju", "c-1")
    assert row["last_used_at"] is None
    db.cur.execute("INSERT INTO serving.keys (id, deployment_id, name, key_hash, prefix, created_by, "
                   "last_used_at) VALUES (%s, %s, 'k', 'h', 'p', 'u', now() - interval '2 days')",
                   (str(uuid4()), did))
    by_key = [r for r in repo.list_live() if str(r["id"]) == did][0]["last_used_at"]
    repo.record_use([did], [])
    assert [r for r in repo.list_live() if str(r["id"]) == did][0]["last_used_at"] > by_key
    entry = repo.list_history(did)[0]
    assert (entry["actor_name"], entry["commit"], entry["agent"]) == ("Mo", "abc1234", "builder")
    repo.soft_delete(did)
    assert did not in {str(r["id"]) for r in repo.list_live()}

