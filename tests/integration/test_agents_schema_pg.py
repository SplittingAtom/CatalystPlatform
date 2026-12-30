"""Catalyst Agents schema on a real Postgres (518a13c8 ac-1/ac-2/ac-3).

Runs only when ``AGENTS_TEST_DATABASE_URL`` points at a database that has the
init chain (or the migration) applied, for example a disposable postgres:15-alpine.
The tables of the removed conversational agents are still part of the schema
(CAT-401 drops them); the reads tested are the headless path's.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

DB = os.environ.get("AGENTS_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB, reason="AGENTS_TEST_DATABASE_URL not set")

if DB:
    import psycopg2
    from psycopg2.extras import RealDictCursor

    from core.compute.agents_repository import AgentsRepository
    from models.agents import Principal, Scope


def _conn():
    c = psycopg2.connect(DB)
    c.autocommit = True
    return c


@pytest.fixture(scope="module")
def principals():
    with _conn() as c, c.cursor() as cur:
        cur.execute("SET search_path TO compute, public")
        ua, ub, sa = uuid4(), uuid4(), uuid4()
        cur.execute("INSERT INTO public.users (id, email) VALUES (%s, %s), (%s, %s)",
                    (str(ua), f"agent-a-{ua.hex[:8]}@test.local", str(ub), f"agent-b-{ub.hex[:8]}@test.local"))
        cur.execute("INSERT INTO public.service_accounts (id, name, key_prefix, key_hash) VALUES (%s, %s, %s, %s)",
                    (str(sa), f"sa-{sa}", "sk_test", "h"))
    yield {"A": Principal(user_id=ua), "B": Principal(user_id=ub), "SA": Principal(service_account_id=sa)}
    with _conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM public.users WHERE id IN (%s, %s)", (str(ua), str(ub)))
        cur.execute("DELETE FROM public.service_accounts WHERE id = %s", (str(sa),))


@pytest.fixture(scope="module")
def repo():
    r = AgentsRepository(DB, use_pool=False)
    return r


@pytest.fixture(scope="module")
def scopes(principals):
    return {"A": Scope(workspace_ref="ws-a", principal=principals["A"]),
            "B": Scope(workspace_ref="ws-b", principal=principals["B"]),
            "A_in_B": Scope(workspace_ref="ws-b", principal=principals["A"]),
            "SA": Scope(workspace_ref="ws-a", principal=principals["SA"])}


def test_schema_present_and_tsv_gin_index():
    with _conn() as c, c.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT count(*) AS n FROM information_schema.tables WHERE table_schema='compute' AND table_name IN "
                    "('agent_definitions','agent_sessions','agent_messages','skills','mcp_registrations','mcp_connections',"
                    "'agent_user_settings','agent_workspace_defaults','tool_rules','approval_requests','memory_files')")
        assert cur.fetchone()["n"] == 11
        cur.execute("SELECT indexdef FROM pg_indexes WHERE schemaname='compute' AND tablename='agent_messages' AND indexname='idx_agent_messages_tsv'")
        assert "gin" in cur.fetchone()["indexdef"].lower()


def test_rules_of_another_tenant_never_reach_a_policy(repo, scopes, principals):
    with _conn() as c, c.cursor() as cur:
        cur.execute("SET search_path TO compute, public")
        for ws, who, glob in (("ws-a", "A", "a"), ("ws-b", "B", "b"), ("ws-a", "SA", "sa"), ("ws-b", "A", "a-in-b")):
            p = principals[who]
            cur.execute("INSERT INTO tool_rules (scope, effect, scope_ref, tool_glob, workspace_ref, user_id, service_account_id) "
                        "VALUES ('user', 'allow', %s, %s, %s, %s, %s)",
                        (str(p.id), f"read-{glob}", ws, *(str(i) if i else None for i in (p.user_id, p.service_account_id))))
    own = lambda s: [r.tool_glob for r in repo.list_rules(scopes[s]) if r.scope.value == "user"]
    assert (own("A"), own("B"), own("SA"), own("A_in_B")) == (["read-a"], ["read-b"], ["read-sa"], ["read-a-in-b"])


def test_only_live_published_definitions_are_read(repo, principals):
    user, ids = str(principals["A"].user_id), {}
    with _conn() as c, c.cursor() as cur:
        cur.execute("SET search_path TO compute, public")
        for name, scope, deprecated in (("live", "workspace", False), ("gone", "workspace", True), ("mine", "personal", False)):
            cur.execute("INSERT INTO agent_definitions (scope, owner_ref, workspace_ref, user_id, slug, version, frontmatter, "
                        "system_prompt, deprecated_at) VALUES (%s, %s, 'ws-a', %s, %s, 1, '{}', 'x', "
                        "CASE WHEN %s THEN NOW() END) RETURNING id",
                        (scope, user if scope == "personal" else "ws-a", user, f"d-{name}-{user[:8]}", deprecated))
            ids[name] = cur.fetchone()[0]
    assert repo.get_published_definition(ids["live"]).workspace_ref == "ws-a"
    assert repo.get_published_definition(ids["gone"]) is None and repo.get_published_definition(ids["mine"]) is None


def test_the_saved_default_model_is_the_finest_level_set(repo, principals):
    a, b = principals["A"].user_id, principals["B"].user_id

    def save(sql, *params):
        with _conn() as c, c.cursor() as cur:
            cur.execute("SET search_path TO compute, public")
            cur.execute(sql, params)

    assert repo.stored_default_model(a, "ws-model") is None
    save("INSERT INTO agent_workspace_defaults (workspace_ref, default_model) VALUES ('ws-model', 'm-workspace')")
    assert repo.stored_default_model(a, "ws-model") == "m-workspace"
    save("INSERT INTO agent_user_settings (user_id, workspace_ref, default_model) VALUES (%s, '', 'm-user')", str(a))
    assert repo.stored_default_model(a, "ws-model") == "m-user"
    save("INSERT INTO agent_user_settings (user_id, workspace_ref, default_model) VALUES (%s, 'ws-model', 'm-both')", str(a))
    assert repo.stored_default_model(a, "ws-model") == "m-both"
    assert repo.stored_default_model(a, "ws-other") == "m-user" and repo.stored_default_model(b, "ws-model") == "m-workspace"
    save("DELETE FROM agent_workspace_defaults WHERE workspace_ref = 'ws-model'")


def test_a_workspace_service_account_is_sealed_once(repo, principals):
    sa, ws = principals["SA"].service_account_id, f"ws-{uuid4().hex[:8]}"
    first = repo.create_agent_service_account(workspace_ref=ws, service_account_id=sa, api_key_enc="gcm1:x", created_by=None)
    assert first.service_account_id == sa
    assert repo.create_agent_service_account(workspace_ref=ws, service_account_id=sa, api_key_enc="gcm1:y", created_by=None) is None
    assert repo.get_agent_service_account(ws).api_key_enc == "gcm1:x"
    assert repo.get_agent_service_account_by_id(sa).workspace_ref == ws


def _rejected(sql, params=None):
    """Each probe on its own autocommit connection so a failure cannot poison the next."""
    c = psycopg2.connect(DB)
    c.autocommit = True
    try:
        with c.cursor() as cur:
            cur.execute("SET search_path TO compute, public")
            with pytest.raises(psycopg2.errors.CheckViolation):
                cur.execute(sql, params)
    finally:
        c.close()


def test_tenancy_constraints_reject_rows_without_principal():
    _rejected("INSERT INTO agent_sessions (id, workspace_ref) VALUES (%s, 'ws-x')", (str(uuid4()),))
    _rejected("INSERT INTO tool_rules (scope, effect, tool_glob, workspace_ref) VALUES ('platform', 'deny', 'x', 'ws-x')")
    _rejected("INSERT INTO mcp_registrations (scope, owner_ref, workspace_ref, user_id, name, url) "
              "VALUES ('personal', 'u', 'ws', NULL, 'n', 'http://insecure')")
