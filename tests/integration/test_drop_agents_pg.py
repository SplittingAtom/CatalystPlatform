"""The agent data and its removal on a real Postgres (CAT-401).

Three states are tested: the new code on a database that still has the agent
rows, tables and columns; drop_agents_and_reactions.sql, with every reason it
refuses for; and the new code afterwards. Runs only when
``AUTH_TEST_DATABASE_URL`` is set (see oauth_support.py).
"""

from __future__ import annotations

from uuid import uuid4

import psycopg2
import pytest

import core.db_pool as db_pool
from core.compute.metrics import observe_workspace_counts
from core.compute.repository import ComputeRepository
from tests.integration.oauth_support import DB, ROOT, _connect, _run_script, fresh_database

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

MIGRATIONS = ROOT / "docker/supabase/migrations"
DROP = MIGRATIONS / "drop_agents_and_reactions.sql"
RETIRE = MIGRATIONS / "retire_agent_pi_container.sql"
# Not part of the fresh-install chain.
NOT_IN_CHAIN = ("add_user_api_keys.sql", "workload_pause.sql", "add_app_lake_keys.sql")

# The objects CAT-401 removes, as an existing database has them. Only what the
# migration looks at: keys, references and the columns its checks read.
BEFORE = """
SET search_path TO compute, public;
ALTER TABLE compute_workspaces
    ADD COLUMN protocol_port INTEGER, ADD COLUMN idle_timeout_minutes INTEGER NOT NULL DEFAULT 30,
    ADD COLUMN token_quota_monthly BIGINT, ADD COLUMN agent_state VARCHAR(16),
    ADD COLUMN agent_exit_code INTEGER, ADD COLUMN agent_output TEXT,
    ADD COLUMN agent_timeout_seconds INTEGER, ADD COLUMN agent_reaction_id VARCHAR(128),
    ADD COLUMN agent_correlation_id VARCHAR(128), ADD COLUMN agent_started_at TIMESTAMPTZ,
    ADD COLUMN agent_finished_at TIMESTAMPTZ,
    ADD COLUMN agent_hibernate_on_completion BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN headless_service_account_id UUID;
CREATE UNIQUE INDEX uq_compute_workspaces_agent_pod ON compute_workspaces(owner_id, name)
    WHERE type = 'agent' AND workspace_ref IS NOT NULL AND status <> 'terminated';
CREATE INDEX idx_compute_workspaces_agent_scope ON compute_workspaces(owner_id, workspace_ref)
    WHERE type = 'agent' AND workspace_ref IS NOT NULL;
CREATE INDEX idx_compute_workspaces_reaction ON compute_workspaces(agent_reaction_id)
    WHERE agent_reaction_id IS NOT NULL;
CREATE INDEX idx_compute_workspaces_agent_state ON compute_workspaces(agent_state)
    WHERE agent_state IN ('pending', 'running');
CREATE TABLE agent_definitions (id UUID PRIMARY KEY);
CREATE TABLE agent_sessions (id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    runtime_id UUID REFERENCES compute_workspaces(id) ON DELETE SET NULL,
    agent_definition_id UUID REFERENCES agent_definitions(id) ON DELETE SET NULL);
CREATE TABLE agent_messages (id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE);
CREATE TABLE approval_requests (session_id UUID NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE);
CREATE TABLE agent_user_settings (default_agent_id UUID REFERENCES agent_definitions(id));
CREATE TABLE agent_workspace_defaults (default_agent_id UUID REFERENCES agent_definitions(id));
CREATE TABLE skills (id UUID PRIMARY KEY);
CREATE TABLE mcp_registrations (id UUID PRIMARY KEY);
CREATE TABLE mcp_connections (registration_id UUID REFERENCES mcp_registrations(id));
CREATE TABLE mcp_oauth_clients (registration_id UUID REFERENCES mcp_registrations(id));
CREATE TABLE mcp_oauth_states (registration_id UUID REFERENCES mcp_registrations(id));
CREATE TABLE tool_rules (id UUID PRIMARY KEY);
CREATE TABLE memory_files (id UUID PRIMARY KEY);
CREATE TABLE agent_service_accounts (workspace_ref VARCHAR(512) PRIMARY KEY,
    service_account_id UUID NOT NULL REFERENCES public.service_accounts(id) ON DELETE CASCADE);
CREATE TABLE agent_runs (id UUID PRIMARY KEY);
CREATE TABLE reactions (id UUID PRIMARY KEY DEFAULT gen_random_uuid(), status VARCHAR(16) NOT NULL);
CREATE FUNCTION set_reactions_updated_at() RETURNS trigger AS $$ BEGIN RETURN NEW; END; $$ LANGUAGE plpgsql;
CREATE TRIGGER trigger_reactions_updated_at BEFORE UPDATE ON reactions
    FOR EACH ROW EXECUTE FUNCTION set_reactions_updated_at();
"""

SCHEMA = """
    SELECT 'column', table_name || '.' || column_name || ' ' || data_type FROM information_schema.columns
     WHERE table_schema = 'compute'
    UNION ALL SELECT 'index', indexdef FROM pg_indexes WHERE schemaname = 'compute'
    UNION ALL SELECT 'constraint', conrelid::regclass || ' ' || pg_get_constraintdef(oid)
      FROM pg_constraint WHERE connamespace = 'compute'::regnamespace
    UNION ALL SELECT 'function', proname::text FROM pg_proc WHERE pronamespace = 'compute'::regnamespace
    ORDER BY 1, 2
"""


class World:
    def __init__(self, url):
        self.conn = _connect(url)
        self.cur = self.conn.cursor()
        self.cur.execute("SET search_path TO compute, public")
        for name in NOT_IN_CHAIN:
            _run_script(self.cur, MIGRATIONS / name)
            self.cur.execute("SET search_path TO compute, public")
        # What the code reads from add_runtime_versions.sql, written for the public schema.
        self.cur.execute("ALTER TABLE compute_workspaces ADD COLUMN IF NOT EXISTS runtime_version_id UUID; "
                         "ALTER TABLE compute_runtimes ADD COLUMN IF NOT EXISTS active_version_id UUID; "
                         "ALTER TABLE compute_builds ADD COLUMN IF NOT EXISTS version_number INTEGER, "
                         "ADD COLUMN IF NOT EXISTS image_tag VARCHAR(255)")
        self.fresh = self.schema()
        self.cur.execute(BEFORE)
        self.repo = ComputeRepository(url)
        self.owner = uuid4()
        self.cur.execute("INSERT INTO public.users (id, email, is_active) VALUES (%s, 'a@example.com', TRUE)",
                         (str(self.owner),))
        self.pi = self.container("catalyst-agent-pi", "{agent}")
        self.both = self.container("both", "{development,agent}")
        self.agent = self.runtime("old-agent", "agent", self.pi, status="terminated")
        self.app = self.runtime("shop", "application", self.both)

    def one(self, sql, args=()):
        self.cur.execute(sql, args)
        return self.cur.fetchone()[0]

    def schema(self):
        self.cur.execute(SCHEMA)
        return self.cur.fetchall()

    def container(self, slug, types):
        return self.one("INSERT INTO compute_runtimes (slug, name, image, app_port, supported_types) "
                        "VALUES (%s, %s, 'x', 80, %s::runtime_type[]) RETURNING id", (slug, slug, types))

    def runtime(self, slug, kind, container, status="ready"):
        return self.one("INSERT INTO compute_workspaces (slug, name, status, type, owner_id, namespace, runtime_id) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                        (slug, slug, status, kind, str(self.owner), "ws-" + slug, container))

    def account(self, **values):
        account = self.one("INSERT INTO public.service_accounts (name, key_prefix, key_hash, is_active) "
                           "VALUES ('foundry-agent-acme', 'x', 'x', %s) RETURNING id", (values["active"],))
        self.cur.execute("INSERT INTO agent_service_accounts VALUES ('acme', %s)", (account,))

    def drop(self):
        try:
            _run_script(self.cur, DROP)
        finally:
            self.cur.execute("ROLLBACK")  # a no-op after COMMIT
            self.cur.execute("SET search_path TO compute, public")


@pytest.fixture
def world(monkeypatch):
    with fresh_database("drop_agents_t") as url:
        pool = db_pool.ConnectionPoolManager()
        # As APP_DB_SEARCH_PATH does for the compute service.
        pool._build_app_db_uri = lambda: url + "?options=-csearch_path%3Dcompute,public"
        monkeypatch.setattr(db_pool, "_pool_manager", pool)
        world = World(url)
        yield world
        world.conn.close()
        pool.close_all()


def _works(world):
    """What compute does with the table, on whichever schema."""
    repo = world.repo
    listed = repo.list_workspaces_for_user(world.owner, is_super_admin=True, include_terminated=True)
    assert [w.slug for w in listed] == ["shop"]
    assert repo.get_workspace(world.app).slug == "shop"
    assert repo.get_workspace(world.agent) is None
    made = repo.create_workspace(
        slug="fresh", name="fresh", description=None, runtime_id=world.both, package_id=None, template_id=None,
        cpus=1, memory_mb=512, storage_gb=1, namespace="ws-fresh", ingress_host=None, access_token_enc=None,
        owner_id=world.owner, always_on=True)
    assert (made.slug, made.always_on) == ("fresh", True)
    assert {r.slug: [t.value for t in r.supported_types] for r in repo.list_runtimes()
            if r.slug in ("both", "catalyst-agent-pi")} == {"both": ["development"], "catalyst-agent-pi": []}
    repo.count_unusable_lake_keys()
    observe_workspace_counts(repo)


def test_new_code_works_before_the_migration(world):
    _works(world)


def test_new_code_works_after_the_migration(world):
    world.drop()
    _works(world)


def test_a_running_agent_is_not_counted_as_a_runtime_without_a_key(world):
    before = world.repo.count_unusable_lake_keys()["missing"]
    world.runtime("live-agent", "agent", world.pi)
    assert world.repo.count_unusable_lake_keys()["missing"] == before


def test_retiring_the_container_only_changes_its_status(world):
    for _ in range(2):
        _run_script(world.cur, RETIRE)
        world.cur.execute("SELECT slug, status::text FROM compute_runtimes WHERE slug IN ('both', 'catalyst-agent-pi') "
                          "ORDER BY slug")
        assert world.cur.fetchall() == [("both", "ready"), ("catalyst-agent-pi", "disabled")]
    assert world.one("SELECT count(*) FROM compute_workspaces") == 2


def test_the_result_is_the_fresh_install_schema_and_a_second_run_changes_nothing(world):
    session = world.one("INSERT INTO agent_sessions (runtime_id) VALUES (%s) RETURNING id", (world.agent,))
    world.cur.execute("INSERT INTO agent_messages (session_id) VALUES (%s)", (session,))
    world.cur.execute("INSERT INTO reactions (status) VALUES ('disarmed')")
    world.cur.execute("INSERT INTO compute_audit_log (workspace_id, action) VALUES (%s, 'create')", (world.agent,))
    world.account(active=False)
    for _ in range(2):
        world.drop()
        assert world.schema() == world.fresh
        world.cur.execute("SELECT slug FROM compute_workspaces")
        assert world.cur.fetchall() == [("shop",)]
        assert world.one("SELECT count(*) FROM compute_audit_log WHERE workspace_id IS NULL") == 1
    assert world.one("SELECT count(*) FROM public.service_accounts WHERE name = 'foundry-agent-acme'") == 1


def _live_key(w):
    key = w.one("INSERT INTO public.user_api_keys (user_id, name, key_prefix, key_hash, expires_at) "
                "VALUES (%s, 'lake key', 'x', 'x', now() + interval '1 day') RETURNING id", (str(w.owner),))
    w.cur.execute("UPDATE compute_workspaces SET lake_key_id = %s WHERE id = %s", (key, w.agent))


REFUSALS = {
    "are not terminated": lambda w: w.runtime("live-agent", "agent", w.pi, status="stopped"),
    "are locked": lambda w: w.cur.execute("UPDATE compute_workspaces SET locked = TRUE WHERE id = %s", (w.agent,)),
    "compute_app_deploys belong to an agent": lambda w: w.cur.execute(
        "INSERT INTO compute_app_deploys (workspace_id, kind, ref) VALUES (%s, 'deploy', 'main')", (w.agent,)),
    "unknown table(s) reference compute_workspaces: surprise": lambda w: w.cur.execute(
        "CREATE TABLE surprise (w UUID REFERENCES compute_workspaces(id) ON DELETE CASCADE)"),
    "of another type have agent_state set": lambda w: w.cur.execute(
        "UPDATE compute_workspaces SET agent_state = 'completed' WHERE id = %s", (w.app,)),
    "of another type have headless_service_account_id set": lambda w: w.cur.execute(
        "UPDATE compute_workspaces SET headless_service_account_id = %s WHERE id = %s", (str(uuid4()), w.app)),
    "session(s) belong to a Runtime of another type": lambda w: w.cur.execute(
        "INSERT INTO agent_sessions (runtime_id) VALUES (%s)", (w.app,)),
    "are armed": lambda w: w.cur.execute("INSERT INTO reactions (status) VALUES ('armed')"),
    "lake key(s) of agent Runtimes still work": _live_key,
    "service account(s) of headless agents still work": lambda w: w.account(active=True),
    # Not one of the checks: DROP without CASCADE stops at anything that depends on a table.
    "other objects depend on it": lambda w: w.cur.execute("CREATE VIEW v AS SELECT id FROM memory_files"),
}


@pytest.mark.parametrize("reason", REFUSALS)
def test_refuses_and_changes_nothing(world, reason):
    REFUSALS[reason](world)
    schema, rows = world.schema(), world.one("SELECT count(*) FROM compute_workspaces")
    with pytest.raises(psycopg2.Error) as refused:
        world.drop()
    assert reason in str(refused.value)
    assert (world.schema(), world.one("SELECT count(*) FROM compute_workspaces")) == (schema, rows)
