"""SQL-shape assertions for the SSO repository (schema-qualified, parameterised,
manual rows never touched, first-user rule absent)."""

import re
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

from core.sso.repository import SsoRepository


class RecordingCursor:
    def __init__(self, rows=None, one=None, rowcount=1):
        self.statements = []
        self._rows = rows or []
        self._one = one
        self.rowcount = rowcount

    def execute(self, sql, params=None):
        self.statements.append((" ".join(sql.split()), params))

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._rows


@pytest.fixture
def repo_with(monkeypatch):
    def make(**cursor_kwargs):
        cursor = RecordingCursor(**cursor_kwargs)
        repo = SsoRepository("postgresql://unused")

        @contextmanager
        def fake_cursor():
            yield cursor

        monkeypatch.setattr(repo, "_get_cursor", fake_cursor)
        monkeypatch.setattr("core.sso.repository_base.record_audit_event", MagicMock())
        return repo, cursor
    return make


def test_every_statement_is_schema_qualified(repo_with):
    repo, cursor = repo_with(one={"id": "u1", "group_id": "g", "n": 0, "ok": True, "has_pw": True,
                                  "is_idp_managed": False, "supabase_id": "s1", "user_id": "u"})
    repo.create_jit_user(email="a@b.co", display_name="A", subject="oid")
    repo.add_managed_memberships("u1", "p1", ["g1"])
    repo.remove_managed_memberships("u1", "p1", ["g1"])
    repo.purge_sessions("user_provider", user_id="u1", provider_id="p1")
    repo.purge_user_gotrue_sessions("u1")
    repo.has_password("s1")
    assert cursor.statements
    for sql, _ in cursor.statements:
        for target in re.findall(r"\b(?:FROM|INTO|UPDATE|JOIN)\s+([\w.(]+)", sql):
            assert target.startswith(("public.", "auth.", "(")), sql


def test_jit_user_never_super_admin_and_no_role(repo_with):
    repo, cursor = repo_with(one={"id": "u1"})
    repo.create_jit_user(email="a@b.co", display_name="A", subject="oid")
    insert = cursor.statements[0][0]
    assert insert.startswith("INSERT INTO public.users")
    assert "VALUES (%s, %s, NULL, FALSE, 'entra', %s, TRUE)" in insert
    assert not any("COUNT(*)" in s for s, _ in cursor.statements)  # no first-user rule


def test_managed_insert_keeps_manual_rows(repo_with):
    repo, cursor = repo_with(one=None)
    assert repo.add_managed_memberships("u1", "p1", ["g1"]) == set()  # conflict -> nothing
    sql, params = cursor.statements[0]
    assert "ON CONFLICT (user_id, group_id) DO NOTHING" in sql and params[2] == "idp:p1"


def test_managed_delete_scoped_to_provider_marker(repo_with):
    repo, cursor = repo_with(rows=[{"group_id": "g1"}])
    repo.remove_managed_memberships("u1", "p1", ["g1"])
    sql, params = cursor.statements[0]
    assert "DELETE FROM public.user_groups" in sql and "added_via = %s" in sql
    assert params[1] == "idp:p1"


def test_purge_deletes_gotrue_sessions_then_rows(repo_with):
    repo, cursor = repo_with(rowcount=2)
    repo.purge_sessions("all", reason="kill_switch")
    sqls = [s for s, _ in cursor.statements]
    assert sqls[0].startswith("DELETE FROM auth.refresh_tokens")
    assert sqls[1].startswith("DELETE FROM auth.sessions WHERE id IN (SELECT gotrue_session_id FROM public.sso_sessions")
    assert sqls[2].startswith("DELETE FROM public.sso_sessions")
    assert "INSERT INTO public.auth_audit_log" in sqls[3]


def test_escalation_query_checks_role_and_group_overrides(repo_with):
    repo, cursor = repo_with(rows=[])
    repo.escalating_group_ids(["g1"])
    sql, params = cursor.statements[0]
    assert "public.role_permissions" in sql and "public.group_permissions" in sql
    assert params[1] == "user_management" and params[2] == ["contributor", "admin"]


def test_secret_provider_upsert_never_stores_secret(repo_with):
    repo, cursor = repo_with(one={"id": "p", "slug": "entra", "display_name": "M", "tenant_id": "t",
                                  "client_id": "c"})
    repo.upsert_secret_provider(slug="entra", display_name="M", tenant_id="t", client_id="c")
    sql, params = cursor.statements[0]
    assert "client_secret_enc = NULL" in sql and "'secret'" in sql
    assert len(params) == 4
