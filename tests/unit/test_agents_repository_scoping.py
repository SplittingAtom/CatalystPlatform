"""Static tenancy guard + model checks for the Catalyst Agents repository (518a13c8).

Every read in :mod:`core.compute.agents_repository` must carry a Workspace +
principal predicate; this test executes each method against a recording
cursor and asserts the SQL shape, so a scoping regression fails here before
it can reach the real-Postgres probe in tests/integration.
"""

from __future__ import annotations

import inspect
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from core.compute import agents_repository as ar
from models.agents import (
    AgentSettings, ApprovalMode, ApprovalStatus, DefinitionScope, MessageKind, Principal, RuleEffect, RuleScope,
    Scope, SkillScope,
)


class _Cursor:
    def __init__(self):
        self.calls = []
        self.rowcount = 1

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def fetchone(self):
        return None

    def fetchall(self):
        return []


@pytest.fixture
def repo(monkeypatch):
    r = ar.AgentsRepository("postgresql://unused")
    cur = _Cursor()

    @contextmanager
    def fake_cursor():
        yield cur
    monkeypatch.setattr(r, "_get_cursor", fake_cursor)
    r.cur = cur
    return r


@pytest.fixture
def scope():
    return Scope(workspace_ref="acme", principal=Principal(user_id=uuid4()))


def test_principal_requires_exactly_one_id():
    with pytest.raises(ValueError):
        Principal()
    with pytest.raises(ValueError):
        Principal(user_id=uuid4(), service_account_id=uuid4())
    p = Principal(service_account_id=uuid4())
    assert p.is_user is False and p.id == p.service_account_id


def test_scope_validates_workspace_ref():
    with pytest.raises(ValueError):
        Scope(workspace_ref="Not Valid!", principal=Principal(user_id=uuid4()))


READS = {
    "list_definitions": lambda r, s: r.list_definitions(s),
    "get_definition": lambda r, s: r.get_definition(s, uuid4()),
    "get_session": lambda r, s: r.get_session(s, uuid4()),
    "list_sessions": lambda r, s: r.list_sessions(s),
    "touch_session": lambda r, s: r.touch_session(s, uuid4()),
    "claim_turn": lambda r, s: r.claim_turn(s, uuid4(), uuid4(), stale_after_seconds=10),
    "release_turn": lambda r, s: r.release_turn(s, uuid4(), uuid4()),
    "list_messages": lambda r, s: r.list_messages(s, uuid4()),
    "list_artifacts": lambda r, s: r.list_artifacts(s, uuid4()),
    "last_message": lambda r, s: r.last_message(s, uuid4()),
    "search_messages": lambda r, s: r.search_messages(s, "hello"),
    "list_skills": lambda r, s: r.list_skills(s),
    "get_skill": lambda r, s: r.get_skill(s, uuid4()),
    "deprecate_skill": lambda r, s: r.deprecate_skill(s, uuid4()),
    "list_registrations": lambda r, s: r.list_registrations(s),
    "list_connections": lambda r, s: r.list_connections(s),
    "connection_ciphertext": lambda r, s: r.connection_ciphertext(s, uuid4()),
    "get_registration": lambda r, s: r.get_registration(s, uuid4()),
    "get_connection": lambda r, s: r.get_connection(s, uuid4()),
    "connection_for_registration": lambda r, s: r.connection_for_registration(s, uuid4()),
    "list_connection_secrets": lambda r, s: r.list_connection_secrets(s, [uuid4()]),
    "list_rules": lambda r, s: r.list_rules(s),
    "get_approval": lambda r, s: r.get_approval(s, uuid4(), "req"),
    "list_approvals": lambda r, s: r.list_approvals(s),
    "decide_approval": lambda r, s: r.decide_approval(s, uuid4(), "req", status=ApprovalStatus.ALLOWED, decided_by=None),
    "list_memory_files": lambda r, s: r.list_memory_files(s),
    "get_memory_file": lambda r, s: r.get_memory_file(s, "MEMORY.md"),
    "deprecate_definition": lambda r, s: r.deprecate_definition(s, uuid4()),
}


@pytest.mark.parametrize("name", sorted(READS))
def test_every_scoped_read_carries_the_tenant_predicate(repo, scope, name):
    READS[name](repo, scope)
    sql, params = repo.cur.calls[-1]
    assert ar._TENANT in sql, f"{name}: missing tenant predicate"
    assert scope.workspace_ref in params and str(scope.principal.id) in params, f"{name}: tenant params not bound"


def test_all_public_read_methods_are_covered():
    public = {n for n, f in inspect.getmembers(ar.AgentsRepository, inspect.isfunction)
              if not n.startswith("_") and n not in ("health_check",)}
    writes = {"create_definition", "create_session", "append_message", "create_skill", "create_registration",
              "upsert_connection", "get_user_settings", "upsert_user_settings", "get_workspace_defaults",
              "upsert_workspace_defaults", "create_rule", "create_approval", "expire_pending_approvals",
              "upsert_memory_file",
              # family-keyed lookups: (scope, owner_ref, slug[, version]) of a definition the
              # caller already resolved through the tenant-scoped get_definition
              "latest_definition", "get_definition_version", "latest_skill", "set_skill_bundle", "delete_skill_row",
              # 570fa7aa MCP: scoped writes (tested in test_agents_repository_mcp.py) + registration-keyed OAuth rows
              "delete_registration", "set_registration_tools", "update_connection", "delete_connection",
              "get_oauth_client", "upsert_oauth_client", "create_oauth_state", "pop_oauth_state", "purge_oauth_states",
              # 8ab9f985 headless: workspace-keyed service-account rows + published-only definition lookup (no human principal)
              "get_agent_service_account", "get_agent_service_account_by_id", "create_agent_service_account", "get_published_definition"}
    assert public - writes == set(READS), "new repository method without a tenancy guard test"


@pytest.fixture
def row_models_as_dicts(monkeypatch):
    """Writes RETURNING * build row models; the recording cursor has no rows."""
    for name in ("AgentDefinition", "AgentSession", "AgentMessage", "Skill", "McpRegistration", "ToolRule",
                 "ApprovalRequest", "MemoryFile"):
        monkeypatch.setattr(ar, name, dict)


def test_writes_stamp_workspace_and_principal(repo, scope, row_models_as_dicts):
    repo.cur.fetchone = lambda: {}
    repo.create_session(scope, session_id=uuid4(), runtime_id=None)
    repo.create_skill(scope, skill_scope=SkillScope.PERSONAL, slug="s", frontmatter={}, bundle_ref=None)
    repo.create_registration(scope, registration_scope="personal", name="srv", url="https://x/mcp")
    repo.create_approval(scope, session_id=uuid4(), request_id="r", tool="bash", args_hash_hmac="h", args={}, risk={},
                         expires_at=datetime.now(timezone.utc))
    repo.upsert_memory_file(scope, path="MEMORY.md", body_ref="agents-memory/x")
    repo.create_rule(scope, rule_scope=RuleScope.USER, effect=RuleEffect.ALLOW, tool_glob="read")
    for sql, params in repo.cur.calls:
        assert sql.startswith("INSERT") and scope.workspace_ref in params and str(scope.principal.user_id) in params


def test_append_message_is_guarded_by_session_visibility(repo, scope):
    with pytest.raises(LookupError):
        repo.append_message(scope, session_id=uuid4(), seq=1, role="user", kind=MessageKind.TEXT, content={"text": "hi"})
    sql, params = repo.cur.calls[-1]
    assert "WHERE EXISTS (SELECT 1 FROM agent_sessions WHERE id = %s AND " + ar._TENANT in sql


def test_gallery_and_platform_rows_carry_no_tenant(repo, scope, row_models_as_dicts):
    repo.cur.fetchone = lambda: {}
    repo.create_definition(scope, definition_scope=DefinitionScope.GALLERY, slug="lake-analyst", frontmatter={}, system_prompt="x")
    _, params = repo.cur.calls[-1]
    assert params[:5] == ("gallery", None, None, None, None)
    repo.create_rule(None, rule_scope=RuleScope.PLATFORM, effect=RuleEffect.DENY, tool_glob="bash")
    _, params = repo.cur.calls[-1]
    assert params[:5] == ("platform", None, None, None, None)
    with pytest.raises(ValueError):
        repo.create_rule(None, rule_scope=RuleScope.WORKSPACE, effect=RuleEffect.ASK, tool_glob="write")


def test_connection_view_never_exposes_ciphertext():
    now = datetime.now(timezone.utc)
    row = {"id": uuid4(), "registration_id": uuid4(), "workspace_ref": "acme", "user_id": uuid4(), "service_account_id": None,
           "issuer": None, "access_token_enc": "CIPHER", "refresh_token_enc": None, "api_key_enc": None, "scopes": [],
           "expires_at": None, "status": "connected", "consented_tools_hash": None, "created_at": now, "updated_at": now}
    view = ar._connection_view(row)
    assert view.has_access_token is True and view.has_refresh_token is False
    assert "CIPHER" not in view.model_dump_json()


def test_settings_params_serialize(monkeypatch):
    s = AgentSettings(default_model="catalyst/code", approval_mode=ApprovalMode.ASK_ALL, enabled_skills=[uuid4()], ui_prefs={"a": 1})
    p = ar._settings_params(s)
    assert p[1] == "catalyst/code" and p[2] == "ask-all" and isinstance(p[3], list) and p[3] and isinstance(p[3][0], str)


# ---------------------------------------------------------------- settings array columns (6c6717c5)
# psycopg2 adapts a Python list of str to text[]; enabled_skills / enabled_connections are uuid[]
# in Postgres, so the upserts must cast or the write 500s ("column is of type uuid[] but expression is of type text[]").

def _settings_with_ids():
    return AgentSettings(enabled_skills=[uuid4()], enabled_connections=[uuid4()])


def test_upsert_user_settings_casts_uuid_arrays(repo):
    repo.cur.fetchone = lambda: dict(default_agent_id=None, default_model=None, approval_mode=None,
                                     enabled_skills=[], enabled_connections=[], ui_prefs={})
    repo.upsert_user_settings(uuid4(), "acme", _settings_with_ids())
    sql, params = repo.cur.calls[-1]
    assert sql.count("%s::uuid[]") == 3  # enabled_skills, disabled_skills, enabled_connections
    assert all(isinstance(x, str) for x in params[5]) and all(isinstance(x, str) for x in params[7])


def test_upsert_workspace_defaults_casts_uuid_arrays(repo):
    repo.cur.fetchone = lambda: dict(default_agent_id=None, default_model=None, approval_mode=None,
                                     enabled_skills=[], enabled_connections=[], ui_prefs={})
    repo.upsert_workspace_defaults("acme", _settings_with_ids(), set_by=uuid4())
    sql, _ = repo.cur.calls[-1]
    assert sql.count("%s::uuid[]") == 3


def test_settings_reads_return_uuid_arrays_as_lists(repo):
    # psycopg2 has no uuid[] typecaster registered: without a cast the column comes back as the raw
    # string '{…}' and AgentSettings(**row) fails validation. The repository casts to text[] on read.
    repo.get_user_settings(uuid4(), "acme")
    sql, _ = repo.cur.calls[-1]
    assert "enabled_skills::text[] AS enabled_skills" in sql
    assert "enabled_connections::text[] AS enabled_connections" in sql
    repo.get_workspace_defaults("acme")
    assert "enabled_skills::text[] AS enabled_skills" in repo.cur.calls[-1][0]
