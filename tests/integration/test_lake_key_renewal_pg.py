"""Lake keys of running Runtimes on a real Postgres (CAT-381).

Runs only when ``AUTH_TEST_DATABASE_URL`` is set (see oauth_support.py).
"""

from __future__ import annotations

from uuid import uuid4

import pytest

import core.db_pool as db_pool
from core.compute.repository import ComputeRepository
from core.user_api_keys_repository import UserApiKeysRepository
from tests.integration.oauth_support import DB, ROOT, _connect, _run_script, fresh_database

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

# Not part of the fresh-install chain. The second adds the "paused" status.
MIGRATIONS = [ROOT / "docker/supabase/migrations" / n
              for n in ("add_user_api_keys.sql", "workload_pause.sql")]


@pytest.fixture(scope="module")
def database():
    with fresh_database("lake_key_t") as url:
        conn = _connect(url)
        cur = conn.cursor()
        cur.execute("SET search_path TO public")
        for path in MIGRATIONS:
            _run_script(cur, path)
        conn.close()
        yield url


@pytest.fixture
def world(database, monkeypatch):
    pool = db_pool.ConnectionPoolManager()
    # As APP_DB_SEARCH_PATH does for the compute service.
    pool._build_app_db_uri = lambda: database + "?options=-csearch_path%3Dcompute,public"
    monkeypatch.setattr(db_pool, "_pool_manager", pool)
    conn = _connect(database)
    yield World(database, conn.cursor())
    conn.close()
    pool.close_all()


class World:
    def __init__(self, url, cur):
        self.cur, self.repo, self.keys = cur, ComputeRepository(url), UserApiKeysRepository(url)
        cur.execute("DELETE FROM compute.compute_workspaces")
        cur.execute("DELETE FROM public.users")
        cur.execute("INSERT INTO compute.compute_runtimes (slug, name, image, app_port) VALUES (%s, %s, 'x', 80) "
                    "RETURNING id", ("t-" + uuid4().hex[:8], "t-" + uuid4().hex[:8]))
        self.image = cur.fetchone()[0]
        self.owner = uuid4()
        cur.execute("INSERT INTO public.users (id, email, is_active) VALUES (%s, 'a@example.com', TRUE)",
                    (str(self.owner),))

    def runtime(self, *, hours_left, status="ready", kind="application", key=True):
        """A Runtime whose key has ``hours_left`` (negative: lapsed)."""
        slug, secret, key_id = uuid4().hex[:10], None, None
        if key:
            secret, key_id = self.keys.create_instance_key(self.owner, f"workspace-lake-{slug}")
            self.cur.execute("UPDATE public.user_api_keys SET expires_at = NOW() + make_interval(hours => %s) "
                             "WHERE id = %s", (hours_left, str(key_id)))
        self.cur.execute(
            "INSERT INTO compute.compute_workspaces (slug, name, status, type, owner_id, namespace, lake_key_id, runtime_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (slug, slug, status, kind, str(self.owner), "ws-" + slug, str(key_id) if key_id else None, self.image))
        return secret, key_id

    def hours_left(self, key_id) -> float:
        self.cur.execute("SELECT EXTRACT(EPOCH FROM expires_at - NOW()) / 3600 FROM public.user_api_keys "
                         "WHERE id = %s", (str(key_id),))
        return float(self.cur.fetchone()[0])


@pytest.mark.parametrize("status", ["ready", "paused"])
def test_running_runtime_keeps_a_working_key(world, status):
    secret, key_id = world.runtime(hours_left=1, status=status)
    assert world.repo.renew_lake_keys() == 1
    assert world.hours_left(key_id) == pytest.approx(168, abs=0.1)
    assert world.keys.validate_personal_key(secret) is not None
    assert world.repo.renew_lake_keys() == 0  # once a day, not every sweep


def test_a_lapsed_key_works_again(world):
    secret, _ = world.runtime(hours_left=-500)
    assert world.keys.validate_personal_key(secret) is None
    assert world.repo.count_unusable_lake_keys()["expired"] == 1
    assert world.repo.renew_lake_keys() == 1
    assert world.keys.validate_personal_key(secret) is not None
    assert world.repo.count_unusable_lake_keys()["expired"] == 0


@pytest.mark.parametrize("hours_left", [1, -500])
def test_a_revoked_key_stays_revoked(world, hours_left):
    secret, key_id = world.runtime(hours_left=hours_left)
    world.keys.deactivate_key_by_id(key_id)
    assert world.repo.renew_lake_keys() == 0
    assert world.keys.validate_personal_key(secret) is None
    assert world.repo.count_unusable_lake_keys() == {"expired": 0, "revoked": 1, "missing": 0}


@pytest.mark.parametrize("status", ["stopped", "stopping", "terminating", "terminated", "error"])
def test_a_runtime_that_is_not_running_is_left_alone(world, status):
    world.runtime(hours_left=-1, status=status)
    assert world.repo.renew_lake_keys() == 0
    assert sum(world.repo.count_unusable_lake_keys().values()) == 0


def test_a_persons_own_key_is_never_extended(world):
    _, key_id = world.runtime(hours_left=1)
    world.cur.execute("UPDATE public.user_api_keys SET description = 'mine' WHERE id = %s", (str(key_id),))
    assert world.repo.renew_lake_keys() == 0


def test_an_inactive_owner_gets_nothing_from_a_renewed_key(world):
    secret, _ = world.runtime(hours_left=1)
    world.cur.execute("UPDATE public.users SET is_active = FALSE")
    world.repo.renew_lake_keys()
    assert world.keys.validate_personal_key(secret) is None


def test_missing_key_is_counted_except_where_none_is_expected(world):
    world.runtime(hours_left=0, key=False)
    world.runtime(hours_left=0, key=False, kind="model")
    assert world.repo.count_unusable_lake_keys()["missing"] == 1
