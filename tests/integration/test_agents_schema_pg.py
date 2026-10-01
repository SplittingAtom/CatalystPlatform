"""Catalyst Agents schema on a real Postgres (518a13c8 ac-1/ac-2/ac-3).

Runs only when ``AGENTS_TEST_DATABASE_URL`` points at a database that has the
init chain (or the migration) applied — e.g. the disposable postgres:15-alpine
on compute1. For every table it inserts rows for two principals in two
Workspaces and proves a read as A never returns a B row (cross-tenant probe =
0), plus the GIN tsvector index and the tenancy constraints.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

DB = os.environ.get("AGENTS_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB, reason="AGENTS_TEST_DATABASE_URL not set")

if DB:
    import psycopg2
    from psycopg2.extras import RealDictCursor

    from core.compute.agents_repository import AgentsRepository
    from models.agents import (ApprovalStatus, DefinitionScope, MessageKind, Principal, RuleEffect, RuleScope, Scope,
                               SkillScope, AgentSettings, ApprovalMode)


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


def test_cross_tenant_probe_is_zero_for_every_table(repo, scopes, principals):
    A, B, SA = scopes["A"], scopes["B"], scopes["SA"]
    sid_a, sid_b, sid_sa = uuid4(), uuid4(), uuid4()
    exp = datetime.now(timezone.utc) + timedelta(hours=1)
    for s, sid in ((A, sid_a), (B, sid_b), (SA, sid_sa)):
        tag = s.workspace_ref + "-" + str(s.principal.id)[:8]
        repo.create_definition(s, definition_scope=DefinitionScope.PERSONAL, slug="mine", frontmatter={"name": tag}, system_prompt=tag)
        repo.create_session(s, session_id=sid, runtime_id=None, title=tag)
        repo.append_message(s, session_id=sid, seq=1, role="user", kind=MessageKind.TEXT, content={"text": f"secret {tag} walrus"})
        repo.create_skill(s, skill_scope=SkillScope.PERSONAL, slug="sk", frontmatter={"name": tag}, bundle_ref=None)
        reg = repo.create_registration(s, registration_scope="personal", name="srv", url="https://example.com/mcp")
        repo.upsert_connection(s, registration_id=reg.id, access_token_enc="enc-" + tag)
        repo.create_rule(s, rule_scope=RuleScope.USER, effect=RuleEffect.ALLOW, tool_glob="read-" + tag)
        repo.create_approval(s, session_id=sid, request_id="r1", tool="bash", args_hash_hmac="h", args={"t": tag}, risk={}, expires_at=exp)
        repo.upsert_memory_file(s, path="MEMORY.md", body_ref="agents-memory/" + tag)
    repo.upsert_user_settings(principals["A"].user_id, "ws-a", AgentSettings(default_model="a-model"))
    repo.upsert_user_settings(principals["B"].user_id, "ws-b", AgentSettings(default_model="b-model"))
    repo.upsert_workspace_defaults("ws-a", AgentSettings(approval_mode=ApprovalMode.ASK_ALL), set_by=principals["A"].user_id)
    repo.upsert_workspace_defaults("ws-b", AgentSettings(approval_mode=ApprovalMode.AUTO), set_by=principals["B"].user_id)

    def foreign(rows, attr="user_id"):
        return [r for r in rows if getattr(r, attr, None) not in (None, principals["A"].user_id)]

    # Reads as A (ws-a): B's and the service account's rows never appear.
    assert foreign(repo.list_definitions(A)) == [] and all(d.scope.value != "personal" or d.user_id == principals["A"].user_id for d in repo.list_definitions(A))
    assert [s.id for s in repo.list_sessions(A)] == [sid_a]
    assert repo.get_session(A, sid_b) is None and repo.get_session(A, sid_sa) is None
    assert repo.list_messages(A, sid_b) == [] and [m.session_id for m in repo.list_messages(A, sid_a)] == [sid_a]
    hits = repo.search_messages(A, "walrus")
    assert hits and all(h.session_id == sid_a for h in hits)
    assert foreign(repo.list_skills(A)) == []
    assert all(r.owner_ref in ("ws-a", str(principals["A"].user_id)) for r in repo.list_registrations(A))
    assert foreign(repo.list_connections(A)) == [] and len(repo.list_connections(A)) == 1
    assert foreign([r for r in repo.list_rules(A) if r.scope.value == "user"]) == []
    assert repo.get_approval(A, sid_b, "r1") is None and repo.get_approval(A, sid_a, "r1") is not None
    assert foreign(repo.list_approvals(A)) == []
    assert [m.body_ref for m in repo.list_memory_files(A)] == ["agents-memory/ws-a-" + str(principals["A"].user_id)[:8]]
    assert repo.get_user_settings(principals["A"].user_id, "ws-a").default_model == "a-model"
    assert repo.get_user_settings(principals["A"].user_id, "ws-b") is None
    # A acting inside ws-b sees none of A's ws-a rows either (workspace is part of the key).
    assert repo.list_sessions(scopes["A_in_B"]) == [] and repo.list_memory_files(scopes["A_in_B"]) == []
    # Writes as A cannot touch B's rows.
    with pytest.raises(LookupError):
        repo.append_message(A, session_id=sid_b, seq=2, role="user", kind=MessageKind.TEXT, content={"text": "x"})
    assert repo.decide_approval(A, sid_b, "r1", status=ApprovalStatus.ALLOWED, decided_by=None) is None
    assert repo.decide_approval(A, sid_a, "r1", status=ApprovalStatus.ALLOWED, decided_by=principals["A"].user_id).status == ApprovalStatus.ALLOWED
    # Credentials: view is presence-only, ciphertext only through the injection accessor in scope.
    conn = repo.list_connections(A)[0]
    assert conn.has_access_token and "enc-" not in conn.model_dump_json()
    assert repo.connection_ciphertext(B, conn.id) is None
    assert repo.connection_ciphertext(A, conn.id)["access_token_enc"].startswith("enc-ws-a")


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


def test_expire_sweep_only_touches_past_due(repo, scopes):
    s = scopes["A"]
    sid = uuid4()
    repo.create_session(s, session_id=sid, runtime_id=None)
    past = datetime.now(timezone.utc) - timedelta(minutes=61)
    repo.create_approval(s, session_id=sid, request_id="old", tool="bash", args_hash_hmac="h", args={}, risk={}, expires_at=past)
    repo.create_approval(s, session_id=sid, request_id="new", tool="bash", args_hash_hmac="h", args={}, risk={},
                         expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
    expired = repo.expire_pending_approvals()
    assert [(e.request_id, e.tool) for e in expired] == [("old", "bash")]
    assert repo.get_approval(s, sid, "old").status == ApprovalStatus.EXPIRED
    assert repo.get_approval(s, sid, "new").status == ApprovalStatus.PENDING
