"""Application deploy attempts on a real Postgres (CAT-390).

Runs only when ``AUTH_TEST_DATABASE_URL`` is set (see oauth_support.py).
"""

from __future__ import annotations

from uuid import uuid4

import pytest

import core.db_pool as db_pool
from core.compute.repository import ComputeRepository
from tests.integration.oauth_support import DB, ROOT, _connect, _run_script, fresh_database

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

MIGRATION = ROOT / "docker/supabase/migrations/app_deploys.sql"


@pytest.fixture(scope="module")
def database():
    with fresh_database("app_deploys_t") as url:
        conn = _connect(url)
        cur = conn.cursor()
        # The fresh-install chain already created the table (18-compute-schema.sql);
        # the migration must apply on top of it, twice, without error.
        for _ in range(2):
            cur.execute("SET search_path TO public")
            _run_script(cur, MIGRATION)
        _run_script(cur, ROOT / "docker/supabase/migrations/workload_pause.sql")
        conn.close()
        yield url


@pytest.fixture
def world(database, monkeypatch):
    pool = db_pool.ConnectionPoolManager()
    # As APP_DB_SEARCH_PATH does for the compute service.
    pool._build_app_db_uri = lambda: database + "?options=-csearch_path%3Dcompute,public"
    monkeypatch.setattr(db_pool, "_pool_manager", pool)
    conn = _connect(database)
    cur = conn.cursor()
    cur.execute("DELETE FROM compute.compute_workspaces")
    cur.execute("INSERT INTO compute.compute_runtimes (slug, name, image, app_port) VALUES (%s, %s, 'x', 80) "
                "RETURNING id", ("t-" + uuid4().hex[:8], "t-" + uuid4().hex[:8]))
    image = cur.fetchone()[0]

    def runtime():
        slug, owner = uuid4().hex[:10], str(uuid4())
        cur.execute("INSERT INTO public.users (id, email, display_name) VALUES (%s, %s, 'T')",
                    (owner, slug + "@example.com"))
        cur.execute(
            "INSERT INTO compute.compute_workspaces (slug, name, status, type, owner_id, namespace, runtime_id) "
            "VALUES (%s, %s, 'ready', 'application', %s, %s, %s) RETURNING id",
            (slug, slug, owner, "ws-" + slug, image))
        return cur.fetchone()[0]

    yield ComputeRepository(database), runtime, cur
    conn.close()
    pool.close_all()


def test_one_attempt_at_a_time_per_application(world):
    repo, runtime, _ = world
    app, other = runtime(), runtime()
    first = repo.create_app_deploy(app, "deploy", "main", uuid4())
    assert (first["status"], first["step"], first["kind"]) == ("queued", "queued", "deploy")
    assert repo.create_app_deploy(app, "deploy", "main", None) is None
    assert repo.create_app_deploy(other, "rollback", "abc1234", None) is not None
    assert str(repo.latest_app_deploy(app, active_only=True)["id"]) == str(first["id"])

    assert repo.update_app_deploy(first["id"], status="failed", reason="no", log_tail="tail")
    done = repo.get_app_deploy(first["id"])
    assert done["finished_at"] is not None and done["reason"] == "no" and done["log_tail"] == "tail"
    assert repo.latest_app_deploy(app, active_only=True) is None
    assert repo.create_app_deploy(app, "deploy", "main", None) is not None


def test_a_finished_attempt_cannot_be_advanced(world):
    repo, runtime, _ = world
    row = repo.create_app_deploy(runtime(), "deploy", "main", None)
    assert repo.update_app_deploy(row["id"], status="running", step="install")
    assert repo.update_app_deploy(row["id"], status="succeeded", step="done", commit_sha="abc1234")
    assert repo.update_app_deploy(row["id"], step="start") is False
    assert repo.get_app_deploy(row["id"])["step"] == "done"
    with pytest.raises(ValueError):
        repo.update_app_deploy(row["id"], workspace_id="x")


def test_attempts_without_a_heartbeat_are_failed_and_stop_blocking(world):
    repo, runtime, cur = world
    app = runtime()
    row = repo.create_app_deploy(app, "deploy", "main", None)
    repo.update_app_deploy(row["id"], status="running", step="install")
    assert repo.fail_stale_app_deploys(app, 120, "gone") == 0          # heartbeat is fresh
    cur.execute("UPDATE compute.compute_app_deploys SET updated_at = NOW() - INTERVAL '121 seconds' "
                "WHERE id = %s", (str(row["id"]),))
    assert repo.fail_stale_app_deploys(app, 120, "gone") == 1
    stale = repo.get_app_deploy(row["id"])
    assert (stale["status"], stale["step"], stale["reason"]) == ("failed", "install", "gone")
    assert repo.create_app_deploy(app, "deploy", "main", None) is not None


def test_heartbeat_moves_updated_at_and_attempts_go_with_the_runtime(world):
    repo, runtime, cur = world
    app = runtime()
    row = repo.create_app_deploy(app, "deploy", "main", None)
    cur.execute("UPDATE compute.compute_app_deploys SET updated_at = NOW() - INTERVAL '60 seconds' "
                "WHERE id = %s", (str(row["id"]),))
    assert repo.update_app_deploy(row["id"])
    assert repo.fail_stale_app_deploys(app, 30, "gone") == 0
    repo.delete_workspace_row(app)
    assert repo.get_app_deploy(row["id"]) is None


async def test_fixing_an_application_that_never_started_changes_only_its_deploys(world, monkeypatch):
    """CAT-415: address, owner, sharing, declared lake access and credentials
    are the ones it was created with."""
    from services.compute import app_deploys
    from tests.unit.app_deploy_fakes import CRASH_LOOP, FakePod

    monkeypatch.setattr(app_deploys, "START_SETTLE_SECONDS", 0)
    monkeypatch.setattr(app_deploys, "START_POLL_SECONDS", 0)
    repo, make, cur = world
    runtime = make()
    cur.execute(
        "UPDATE compute.compute_workspaces SET status = 'error', type = 'application', "
        "access_tier = 'workspace', subdomain = 'site-web', lake_tables = '{a.b.c}', "
        "lake_key_id = gen_random_uuid() WHERE id = %s", (runtime,))

    def kept():
        cur.execute(
            "SELECT owner_id, access_tier, subdomain, ingress_host, lake_tables, lake_key_id, "
            "model_key_id, serving_token_id, access_token_enc, app_command, namespace, slug "
            "FROM compute.compute_workspaces WHERE id = %s", (runtime,))
        return cur.fetchone()

    before = kept()
    row = repo.create_app_deploy(runtime, "deploy", "main", None)
    pod = FakePod(status=CRASH_LOOP)
    seen = []

    async def refresh(id_):
        seen.append(repo.get_app_deploy(row["id"])["status"])
        raise RuntimeError("the cluster did not answer")

    await app_deploys.run_app_deploy(
        repo, pod, pod.health, repo.get_workspace(runtime), row["id"], "main", refresh=refresh)
    assert repo.get_app_deploy(row["id"])["status"] == "succeeded"
    assert seen == ["running"]  # before the deploy shows as done
    # The first commit never ran, so it is not offered for a rollback.
    assert [d["sha"] for d in repo.get_deploys(runtime)] == ["def5678"]
    assert "create deploy pod" in pod.calls
    assert kept() == before
    assert repo.get_deploys(runtime)[0]["sha"] == "def5678"


def test_commits_that_failed_and_never_started(world):
    repo, runtime, _ = world
    app = runtime()
    for sha, status in (("aaa", "failed"), ("bbb", "failed"), ("bbb", "succeeded"),
                        ("ccc", "succeeded"), (None, "failed")):
        row = repo.create_app_deploy(app, "deploy", "main", None)
        repo.update_app_deploy(row["id"], status=status, **({"commit_sha": sha} if sha else {}))
    assert repo.commits_that_failed(app) == {"aaa"}
    assert repo.commits_that_failed(runtime()) == set()
