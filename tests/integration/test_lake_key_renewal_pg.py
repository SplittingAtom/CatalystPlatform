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
              for n in ("add_user_api_keys.sql", "workload_pause.sql", "add_app_lake_keys.sql")]


@pytest.fixture(scope="module")
def database():
    with fresh_database("lake_key_t") as url:
        conn = _connect(url)
        cur = conn.cursor()
        cur.execute("SET search_path TO public")
        for path in MIGRATIONS:
            _run_script(cur, path)
        # From add_runtime_versions.sql, which needs the image-build tables.
        cur.execute("ALTER TABLE compute.compute_workspaces ADD COLUMN IF NOT EXISTS runtime_version_id UUID")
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


# --- application keys limited to declared tables (CAT-384) ---

def _application(world, tables):
    """An application row with ``tables`` declared, created as the provisioner does."""
    slug = uuid4().hex[:10]
    ws = world.repo.create_workspace(
        slug=slug, name=slug, description=None, runtime_id=world.image, package_id=None, template_id=None, cpus=1,
        memory_mb=512, storage_gb=1, namespace="ws-" + slug, ingress_host=None, access_token_enc=None,
        owner_id=world.owner, runtime_type="application", subdomain=slug, lake_tables=tables)
    world.cur.execute("UPDATE compute.compute_workspaces SET status = 'ready' WHERE id = %s", (str(ws.id),))
    return ws


@pytest.mark.parametrize("limits", [{"tables": ["c.n.t"]}, {"deploy_project": "acme/demo"}])
def test_an_application_key_cannot_become_a_personal_key(world, limits):
    secret, key_id = world.keys.create_instance_key(world.owner, "workspace-lake-r", **limits)
    with pytest.raises(ValueError, match="cannot be rotated"):
        world.keys.rotate_key(key_id, world.owner)
    assert world.keys.validate_app_key(secret) is not None
    # Even a personal secret on a limited row is refused.
    personal, other = world.keys.create_instance_key(world.owner, "workspace-lake-p")
    assert world.keys.validate_personal_key(personal) is not None
    world.cur.execute("UPDATE public.user_api_keys SET table_scope = '{c.n.t}' WHERE id = %s", (str(other),))
    assert world.keys.validate_personal_key(personal) is None


def test_application_key_carries_its_tables_and_is_not_a_personal_key(world):
    secret, key_id = world.keys.create_instance_key(world.owner, "workspace-lake-a", tables=["c.n.T"])
    found = world.keys.validate_app_key(secret)
    assert found.tables == {"c.n.t"} and found.user.id == world.owner and not found.user.is_super_admin
    assert world.keys.validate_personal_key(secret) is None
    assert world.keys.validate_app_key(secret[:-1] + ("a" if secret[-1] != "a" else "b")) is None
    personal, _ = world.keys.create_instance_key(world.owner, "workspace-lake-b")
    assert world.keys.validate_app_key(personal) is None
    world.keys.deactivate_key_by_id(key_id)
    assert world.keys.validate_app_key(secret) is None


def test_deploy_key_carries_its_project_and_no_tables(world):
    secret, _ = world.keys.create_instance_key(world.owner, "workspace-lake-a", deploy_project="acme/demo")
    found = world.keys.validate_app_key(secret)
    assert secret.startswith("ak_live_") and found.deploy_project == "acme/demo" and found.tables == frozenset()


@pytest.mark.parametrize("change", [
    "UPDATE public.user_api_keys SET expires_at = NOW() - interval '1 hour'",
    "UPDATE public.user_api_keys SET table_scope = NULL",
    "UPDATE public.user_api_keys SET table_scope = '{}'",
    "UPDATE public.users SET is_active = FALSE",
])
def test_application_key_stops_working(world, change):
    secret, _ = world.keys.create_instance_key(world.owner, "workspace-lake-a", tables=["c.n.t"])
    world.cur.execute(change)
    assert world.keys.validate_app_key(secret) is None


def test_declared_tables_are_stored_and_the_unmoved_are_listed(world):
    old, none, some = (_application(world, t) for t in (None, (), ("c.n.t",)))
    assert [world.repo.get_workspace(w.id).lake_tables for w in (old, none, some)] == [None, [], ["c.n.t"]]
    assert [str(a["id"]) for a in world.repo.list_owner_key_applications()] == [str(old.id)]
    # No key is expected where nothing is declared.
    assert world.repo.count_unusable_lake_keys()["missing"] == 2
    world.repo.update_workspace_lake_tables(old.id, ())
    assert world.repo.list_owner_key_applications() == []


def test_a_running_application_keeps_its_limited_key(world):
    ws = _application(world, ("c.n.t",))
    secret, key_id = world.keys.create_instance_key(world.owner, "workspace-lake-a", expires_in_hours=1,
                                                    tables=["c.n.t"])
    world.repo.update_workspace_lake_key(ws.id, key_id)
    assert world.repo.renew_lake_keys() == 1
    assert world.hours_left(key_id) > 100
    assert world.keys.validate_app_key(secret).tables == {"c.n.t"}


# --- a password change (CAT-364) ---

def test_a_password_change_revokes_the_persons_keys_and_keeps_application_keys(world):
    container, container_key = world.runtime(hours_left=100, kind="development")
    app, _ = world.keys.create_instance_key(world.owner, "workspace-lake-app", tables=["a.b.c"])
    deploy, _ = world.keys.create_instance_key(world.owner, "workspace-lake-automl", deploy_project="o/r")
    personal, _ = world.keys.create_instance_key(world.owner, "mine")
    world.cur.execute("UPDATE public.user_api_keys SET description = NULL WHERE name = 'mine'")
    other = uuid4()
    world.cur.execute("INSERT INTO public.users (id, email, is_active) VALUES (%s, 'b@example.com', TRUE)", (str(other),))
    theirs, _ = world.keys.create_instance_key(other, "theirs")
    admin = uuid4()

    assert world.keys.revoke_all_user_keys(world.owner, reason="password_change", changed_by=admin) == 2

    assert world.keys.validate_personal_key(personal) is None
    assert world.keys.validate_personal_key(container) is None
    assert world.keys.validate_app_key(app) is not None and world.keys.validate_app_key(deploy) is not None
    assert world.keys.validate_personal_key(theirs) is not None
    assert world.repo.renew_lake_keys() == 0  # the reconciler does not bring the container's key back
    world.cur.execute("SELECT details FROM public.auth_audit_log WHERE user_id = %s AND "
                      "event_type = 'personal_keys_revoked_password_change'", (str(world.owner),))
    ((details,),) = world.cur.fetchall()
    assert details == {"reason": "password_change", "keys_revoked": 2, "changed_by": str(admin)}
    assert world.keys.revoke_all_user_keys(world.owner, reason="password_change") == 0


def test_secret_names_are_stored_replaced_and_cleared(world):
    """CAT-327. Here because this file has the compute schema on a real Postgres."""
    ws = world.repo.create_workspace(
        slug="s" + uuid4().hex[:8], name="app", description=None, runtime_id=world.image, package_id=None,
        template_id=None, cpus=1, memory_mb=512, storage_gb=1, namespace="ns", ingress_host=None,
        access_token_enc=None, owner_id=world.owner, runtime_type="application", access_tier="private",
        secret_names=["notes-db"])
    assert ws.secret_names == ["notes-db"]
    world.repo.update_workspace_settings(ws.id, secret_names=["a", "b"])
    assert world.repo.get_workspace(ws.id).secret_names == ["a", "b"]
    world.repo.update_workspace_settings(ws.id, cpus=2.0)
    assert world.repo.get_workspace(ws.id).secret_names == ["a", "b"]
    world.repo.update_workspace_settings(ws.id, secret_names=[])
    assert world.repo.get_workspace(ws.id).secret_names == []
