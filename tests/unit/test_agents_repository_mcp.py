"""MCP connections repository (570fa7aa, D7): tenant-scoped reads/writes, credential
write-only views, OAuth client + state rows. Executes against a recording cursor and
asserts SQL shape; the real-Postgres probe lives in tests/integration."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from core.compute import agents_repository as ar
from models.agents import McpConnection, Principal, Scope


class _Cursor:
    def __init__(self):
        self.calls = []
        self.rowcount = 1
        self.row = None

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def fetchone(self):
        return self.row

    def fetchall(self):
        return [self.row] if self.row else []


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


def _conn_row(**over):
    now = datetime.now(timezone.utc)
    base = {"id": uuid4(), "registration_id": uuid4(), "workspace_ref": "acme", "user_id": uuid4(), "service_account_id": None,
            "issuer": None, "access_token_enc": "CIPHER-A", "refresh_token_enc": "CIPHER-R", "api_key_enc": None, "scopes": ["read"],
            "expires_at": None, "status": "connected", "consented_tools_hash": None, "exposed_tools": ["echo_read"],
            "consented_snapshot": [{"name": "echo_read"}], "created_at": now, "updated_at": now}
    return {**base, **over}


def test_get_registration_is_visible_for_workspace_scope_or_own_personal(repo, scope):
    repo.get_registration(scope, uuid4())
    sql, params = repo.cur.calls[-1]
    assert "scope = 'workspace' AND workspace_ref = %s" in sql and ar._TENANT in sql
    assert scope.workspace_ref in params and str(scope.principal.id) in params


def test_connection_reads_carry_tenant_predicate(repo, scope):
    for call in (lambda: repo.get_connection(scope, uuid4()),
                 lambda: repo.connection_for_registration(scope, uuid4()),
                 lambda: repo.list_connection_secrets(scope, [uuid4()])):
        call()
        sql, params = repo.cur.calls[-1]
        assert ar._TENANT in sql and scope.workspace_ref in params


def test_update_connection_allows_only_known_columns_and_casts_arrays(repo, scope):
    repo.cur.row = _conn_row()
    view = repo.update_connection(scope, uuid4(), status="needs_reconsent", exposed_tools=["a"], consented_tools_hash="h",
                                  consented_snapshot=[{"name": "a"}])
    sql, params = repo.cur.calls[-1]
    assert "exposed_tools = %s::text[]" in sql and "consented_snapshot = %s" in sql and ar._TENANT in sql
    assert isinstance(view, McpConnection) and "CIPHER" not in view.model_dump_json()
    with pytest.raises(ValueError):
        repo.update_connection(scope, uuid4(), bogus=1)
    with pytest.raises(ValueError):
        repo.update_connection(scope, uuid4())


def test_connection_view_carries_exposure_and_consent_but_never_ciphertext():
    view = ar._connection_view(_conn_row())
    assert view.exposed_tools == ["echo_read"] and view.consented_snapshot == [{"name": "echo_read"}]
    assert view.has_access_token and view.has_refresh_token and not view.has_api_key
    assert "CIPHER" not in view.model_dump_json()


def test_list_connection_secrets_returns_ciphertext_rows_only_for_requested_ids(repo, scope):
    repo.cur.row = _conn_row()
    ids = [uuid4(), uuid4()]
    rows = repo.list_connection_secrets(scope, ids)
    sql, params = repo.cur.calls[-1]
    assert "id = ANY(%s::uuid[])" in sql and [str(i) for i in ids] in params
    assert rows and rows[0].access_token_enc == "CIPHER-A" and rows[0].registration_id


def test_delete_registration_and_connection_are_scoped(repo, scope):
    repo.delete_registration(scope, uuid4())
    sql, params = repo.cur.calls[-1]
    assert sql.startswith("DELETE FROM mcp_registrations") and ar._TENANT in sql and scope.workspace_ref in params
    repo.delete_connection(scope, uuid4())
    sql, _ = repo.cur.calls[-1]
    assert sql.startswith("DELETE FROM mcp_connections") and ar._TENANT in sql


def test_set_registration_tools_pins_hash_and_snapshot(repo, scope):
    repo.set_registration_tools(scope, uuid4(), tools_hash="abc", snapshot=[{"name": "t"}])
    sql, params = repo.cur.calls[-1]
    assert "tools_hash = %s" in sql and "tools_snapshot = %s" in sql and "abc" in params


def test_oauth_client_upsert_and_lookup_are_keyed_by_registration_and_issuer(repo):
    rid = uuid4()
    repo.cur.row = {"id": uuid4(), "registration_id": rid, "issuer": "https://as", "client_id": "cid", "client_secret_enc": "S",
                    "auth_method": "client_secret_post", "metadata": {}, "created_at": datetime.now(timezone.utc)}
    client = repo.upsert_oauth_client(rid, issuer="https://as", client_id="cid", client_secret_enc="S", auth_method="client_secret_post", metadata={})
    sql, params = repo.cur.calls[-1]
    assert "ON CONFLICT (registration_id, issuer)" in sql and str(rid) in params
    assert client.client_id == "cid" and client.client_secret_enc == "S"
    repo.get_oauth_client(rid, "https://as")
    sql, params = repo.cur.calls[-1]
    assert "registration_id = %s AND issuer = %s" in sql


def test_oauth_state_create_pop_is_single_use_and_user_bound(repo, scope):
    expires = datetime.now(timezone.utc) + timedelta(minutes=10)
    repo.create_oauth_state(scope, state="st", registration_id=uuid4(), code_verifier_enc="V", resource="https://s/mcp",
                            scope_requested="read", issuer="https://as", token_endpoint="https://as/token", redirect_uri="https://f/cb",
                            expires_at=expires)
    sql, params = repo.cur.calls[-1]
    assert sql.startswith("INSERT INTO mcp_oauth_states") and "st" in params and str(scope.principal.id) in params
    repo.cur.row = {"state": "st", "registration_id": uuid4(), "workspace_ref": "acme", "user_id": scope.principal.id,
                    "code_verifier_enc": "V", "resource": "https://s/mcp", "scope_requested": "read", "issuer": "https://as",
                    "token_endpoint": "https://as/token", "redirect_uri": "https://f/cb",
                    "created_at": datetime.now(timezone.utc), "expires_at": expires}
    row = repo.pop_oauth_state("st", scope.principal.id)
    sql, params = repo.cur.calls[-1]
    assert sql.startswith("DELETE FROM mcp_oauth_states") and "RETURNING" in sql and "expires_at > NOW()" in sql
    assert row is not None and row.code_verifier_enc == "V"


def test_memory_upsert_is_compare_and_swap_on_version(repo, scope):
    from core.compute.agents_repository import VersionConflict
    repo.cur.row = None
    with pytest.raises(VersionConflict):
        repo.upsert_memory_file(scope, path="MEMORY.md", body_ref="agents-memory/x", expected_version=3)
    sql, params = repo.cur.calls[-1]
    assert "WHERE memory_files.version = %s" in sql and params[-1] == 3
    repo.upsert_memory_file(scope, path="MEMORY.md", body_ref="agents-memory/x") if False else None
    repo.cur.row = {"id": uuid4(), "workspace_ref": "acme", "path": "MEMORY.md", "body_ref": "r", "version": 1, "size_bytes": 1,
                    "updated_by": "user", "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc)}
    assert repo.upsert_memory_file(scope, path="MEMORY.md", body_ref="r").version == 1
    assert "WHERE memory_files.version" not in repo.cur.calls[-1][0]


def test_headless_repository_methods_sql_shape(repo, scope):
    rid = uuid4()
    repo.cur.row = {"workspace_ref": "acme", "service_account_id": rid, "api_key_enc": "gcm1:x", "created_by": None, "created_at": datetime.now(timezone.utc)}
    row = repo.create_agent_service_account(workspace_ref="acme", service_account_id=rid, api_key_enc="gcm1:x", created_by=None)
    sql, params = repo.cur.calls[-1]
    assert "ON CONFLICT (workspace_ref)" in sql and row.service_account_id == rid
    repo.get_agent_service_account("acme"); assert "WHERE workspace_ref = %s" in repo.cur.calls[-1][0]
    repo.get_agent_service_account_by_id(rid); assert "WHERE service_account_id = %s" in repo.cur.calls[-1][0]
    repo.cur.row = None
    assert repo.get_published_definition(uuid4()) is None
    assert "scope IN ('gallery', 'workspace') AND deprecated_at IS NULL" in repo.cur.calls[-1][0]
