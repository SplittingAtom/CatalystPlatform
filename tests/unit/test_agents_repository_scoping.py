"""Static tenancy guard + model checks for the Catalyst Agents repository (518a13c8).

The methods run against a recording cursor and the SQL shape is asserted, so a
scoping regression fails here before it can reach the real-Postgres probe in
tests/integration.
"""

from __future__ import annotations

import inspect
from contextlib import contextmanager
from uuid import uuid4

import pytest

from core.compute import agents_repository as ar
from models.agents import Principal, Scope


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


def test_rules_carry_the_tenant_predicate(repo, scope):
    repo.list_rules(scope)
    sql, params = repo.cur.calls[-1]
    assert ar._TENANT in sql
    assert scope.workspace_ref in params and str(scope.principal.id) in params


def test_only_published_definitions_can_be_read(repo):
    """No principal in scope, so a personal definition must never come back."""
    repo.get_published_definition(uuid4())
    assert "scope IN ('gallery', 'workspace') AND deprecated_at IS NULL" in repo.cur.calls[-1][0]


def test_the_saved_model_is_read_for_this_user_and_workspace_only(repo):
    user = uuid4()
    assert repo.stored_default_model(user, "acme") is None
    assert repo.cur.calls[-1][1] == (str(user), "acme", "acme")


def test_the_repository_holds_only_what_the_headless_path_needs():
    public = {n for n, _ in inspect.getmembers(ar.AgentsRepository, inspect.isfunction)
              if not n.startswith("_") and n not in ("health_check",)}
    assert public == {"list_rules", "stored_default_model", "get_published_definition", "get_agent_service_account",
                      "get_agent_service_account_by_id", "create_agent_service_account"}
