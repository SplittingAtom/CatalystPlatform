"""GET /auth/directory/* (CAT-367): who may call, what a fault looks like, limits.

The answers themselves are proved on a real database in
tests/integration/test_directory_pg.py.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.middleware.auth as authmod
import api.middleware.permissions as permissions
import api.routes.directory as routes
from api.middleware.rate_limit import SlidingWindowRateLimiter
from core.directory_repository import InvalidCursorError, decode_cursor, encode_cursor
from core.module_registry import SEED_MODULES
from core.permissions import ANONYMOUS_USER, authorize
from models.auth import AccessLevel, AuditEventType, CurrentUser, PermissionMatrix
from models.directory import DirectoryGroup, DirectoryPerson

ROOT = Path(__file__).resolve().parents[2]
INIT = ROOT / "docker/supabase/init/27-service-directory.sql"
MIGRATION = ROOT / "docker/supabase/migrations/add_service_directory.sql"
DOC = ROOT / "docs/external-integration/service-directory.md"

PERSON_ID, GROUP_ID = uuid4(), uuid4()
PERSON = DirectoryPerson(id=PERSON_ID, display_name="Ada", email="ada@example.test", active=True,
                         groups=[DirectoryGroup(id=GROUP_ID, name="Analysts")])
PATHS = (f"/auth/directory/people/{PERSON_ID}", "/auth/directory/people?q=ada", "/auth/directory/groups?q=ana",
         f"/auth/directory/groups?id={GROUP_ID}")


def _user(grants=None, *, service=True, super_admin=False) -> CurrentUser:
    return CurrentUser(id=uuid4(), email="x@example.test", is_super_admin=super_admin, is_service_account=service,
                       effective_permissions=PermissionMatrix(grants or {}))


READER = _user({"directory": AccessLevel.READER})


class FakeRepository:
    def __init__(self, fault=None):
        self.fault, self.calls = fault, []

    def _call(self, name, caller, answer):
        self.calls.append((name, caller))
        if self.fault:
            raise self.fault
        return answer

    def find_person(self, person_id, caller):
        return self._call("person", caller, PERSON if person_id == PERSON_ID else None)

    def search_people(self, text, limit, cursor, caller):
        return self._call("people", caller, ([PERSON], None))

    def search_groups(self, text, limit, cursor, caller):
        return self._call("groups", caller, (PERSON.groups, "next"))

    def groups_by_id(self, ids, caller):
        self.ids = ids
        return self._call("ids", caller, PERSON.groups)


class Keys:
    """Resolves ``sk_live_<name>`` to a principal; ``boom`` is a database fault."""

    def __init__(self, principals):
        self.principals = principals

    def validate_api_key(self, key):
        if key.endswith("boom"):
            raise RuntimeError("database is down")
        return self.principals.get(key.removeprefix("sk_live_"))


@pytest.fixture
def env(monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "get_app_db_uri", lambda: None)  # registry serves the seed modules
    monkeypatch.setattr(permissions, "get_app_db_uri", lambda: None)  # no audit of refusals
    monkeypatch.setattr(authmod, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(permissions, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(authmod, "is_dev_super_admin_bypass", lambda: False)
    everything_else = {m.key: AccessLevel.ADMIN for m in SEED_MODULES if m.key != "directory"}
    keys = Keys({
        "reader": READER,
        "others": _user(everything_else),
        "nothing": _user(),
        "person": _user({"directory": AccessLevel.ADMIN}, service=False),
        "root": _user(service=False, super_admin=True),
    })
    monkeypatch.setattr(authmod.AuthMiddleware, "_get_auth_repository", lambda self: keys)
    monkeypatch.setattr(routes, "_directory_rate_limiter", SlidingWindowRateLimiter(1000, 10000))
    repo = FakeRepository()
    monkeypatch.setattr(routes, "_get_repository", lambda: repo)
    app = FastAPI()
    app.add_middleware(authmod.AuthMiddleware)
    app.include_router(routes.router)
    with TestClient(app, raise_server_exceptions=False) as client:
        client.repo = repo
        yield client


def _get(client, path, key="reader"):
    return client.get(path, headers={"X-API-Key": f"sk_live_{key}"} if key else {})


# -- who may call ------------------------------------------------------------


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("key,status", [
    ("reader", 200), ("root", 200), ("others", 403), ("nothing", 403), ("person", 403), ("unknown", 401), (None, 401)])
def test_only_a_service_account_with_the_permission_or_a_super_admin(env, path, key, status):
    r = _get(env, path, key)
    assert r.status_code == status
    assert bool(env.repo.calls) is (status == 200)


def test_a_bearer_service_key_works_too(env):
    assert env.get(PATHS[0], headers={"Authorization": "Bearer sk_live_reader"}).status_code == 200


@pytest.mark.parametrize("key,expected", [("nothing", 403), ("reader", 422)])
def test_refusal_comes_before_validation(env, key, expected):
    assert _get(env, "/auth/directory/people", key).status_code == expected


@pytest.mark.parametrize("level", [AccessLevel.READER, AccessLevel.CONTRIBUTOR, AccessLevel.ADMIN])
def test_the_permission_grants_nothing_else_at_any_level(env, level):
    user = _user({"directory": level})
    held = {f"{m.key}:{a}" for m in SEED_MODULES for a in ("read", "write", "manage")
            if authorize(user, f"{m.key}:{a}")}
    assert held == {"directory:read"}


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_the_directory_has_no_write(env, method):
    for path in PATHS:
        assert getattr(env, method)(path, headers={"X-API-Key": "sk_live_reader"}).status_code == 405


# -- answers -----------------------------------------------------------------


def test_shapes_are_exact(env):
    person = {"id": str(PERSON_ID), "display_name": "Ada", "email": "ada@example.test", "active": True,
              "groups": [{"id": str(GROUP_ID), "name": "Analysts"}]}
    r = _get(env, PATHS[0])
    assert r.json() == {"ver": "1", "person": person}
    assert r.headers["cache-control"] == "no-store"
    assert _get(env, PATHS[1]).json() == {"ver": "1", "people": [person], "next_cursor": None}
    assert _get(env, PATHS[2]).json() == {"ver": "1", "groups": person["groups"], "next_cursor": "next"}
    assert _get(env, PATHS[3]).json() == {"ver": "1", "groups": person["groups"], "next_cursor": None}


@pytest.mark.parametrize("person_id", [uuid4(), "not-an-id"])
def test_unknown_person_is_404(env, person_id):
    assert _get(env, f"/auth/directory/people/{person_id}").status_code == 404


@pytest.mark.parametrize("path", PATHS)
def test_a_fault_is_503_and_says_nothing(env, path, caplog):
    env.repo.fault = RuntimeError("LINE 1: ... lower('ada')")
    r = _get(env, path)
    assert r.status_code == 503
    assert r.json() == {"detail": "The directory is unavailable"}
    assert "'ada'" not in caplog.text


def test_no_database_configured_is_503(env, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(routes, "get_app_db_uri", lambda: None)
    with pytest.raises(routes.HTTPException) as e:
        routes._answer(lambda repo: repo)
    assert e.value.status_code == 503


def test_a_key_that_cannot_be_checked_is_503_here_and_401_elsewhere(env):
    assert _get(env, PATHS[0], "boom").status_code == 503
    assert _get(env, "/auth/me", "boom").status_code == 401
    assert not env.repo.calls


@pytest.mark.parametrize("path", [
    "people", "people?q=a", "people?q=" + "a" * 101, "people?q=a%00b", "people?q=ada&limit=0", "people?q=ada&limit=51",
    "people?q=ada&limit=x", "groups", "groups?q=a", f"groups?q=ana&id={GROUP_ID}", "groups?" + "&".join(["id=x"] * 51)])
def test_bad_requests_are_422(env, path):
    assert _get(env, f"/auth/directory/{path}").status_code == 422
    assert not env.repo.calls


@pytest.mark.parametrize("q", ["ad", "a" * 100])
def test_search_text_bounds(env, q):
    assert _get(env, f"/auth/directory/people?q={q}").status_code == 200


def test_ids_that_are_not_ids_are_left_out(env):
    assert _get(env, f"/auth/directory/groups?id=nope&id={GROUP_ID}").status_code == 200
    assert env.repo.ids == [GROUP_ID]


# -- rate limit, audit identity ----------------------------------------------


def test_rate_limit_is_per_caller(env, monkeypatch):
    monkeypatch.setattr(routes, "_directory_rate_limiter", SlidingWindowRateLimiter(2, 100))
    assert [_get(env, PATHS[0]).status_code for _ in range(3)] == [200, 200, 429]
    assert int(_get(env, PATHS[0]).headers["retry-after"]) >= 1
    assert _get(env, PATHS[0], "root").status_code == 200


def test_limiter_is_built_once_from_the_settings(monkeypatch):
    monkeypatch.setattr(routes, "_directory_rate_limiter", None)
    monkeypatch.setattr(routes, "create_rate_limiter", SlidingWindowRateLimiter)
    limiter = routes._rate_limiter()
    assert limiter is routes._rate_limiter()
    assert (limiter.requests_per_minute, limiter.requests_per_hour) == (300, 6000)


def test_caller_identity_for_the_audit(env):
    _get(env, PATHS[0])
    _get(env, PATHS[0], "root")
    (_, service), (_, admin) = env.repo.calls
    assert (service.service_account_id, service.user_id) == (READER.id, None)
    assert admin.service_account_id is None and admin.user_id is not None
    assert service.ip_address is None  # the test client's peer is not an address


def test_with_authentication_off_the_audit_names_nobody(env, monkeypatch):
    monkeypatch.setattr(permissions, "is_auth_enabled", lambda: False)
    monkeypatch.setattr(authmod, "is_auth_enabled", lambda: False)
    authmod.reset_auth_enabled_cache()
    assert _get(env, PATHS[0], None).status_code == 200
    caller = env.repo.calls[0][1]
    assert ANONYMOUS_USER.is_super_admin and (caller.user_id, caller.service_account_id) == (None, None)


# -- cursor ------------------------------------------------------------------


@pytest.mark.parametrize("key", ["ada", "é % _ ' \"", ""])
def test_cursor_round_trip(key):
    cursor = encode_cursor("people", key, PERSON_ID)
    assert re.fullmatch(r"[A-Za-z0-9_-]+", cursor)
    assert decode_cursor("people", cursor) == (key, str(PERSON_ID))


def _raw(value) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")


@pytest.mark.parametrize("cursor", [
    "", "%%%", "é", "abc", _raw(1), _raw({}), _raw(["people", "a"]), _raw(["people", 1, str(PERSON_ID)]),
    _raw(["people", "a", "x"]), _raw(["people", "a", 5]), _raw(["people", "a\x00", str(PERSON_ID)]),
    _raw(["people", "\ud800", str(PERSON_ID)]), encode_cursor("groups", "a", PERSON_ID)])
def test_foreign_cursor_is_refused(cursor):
    with pytest.raises(InvalidCursorError):
        decode_cursor("people", cursor)


# -- schema and document -----------------------------------------------------


def _body(path: Path) -> str:
    return path.read_text().split("-- " + "=" * 76 + "\n", 3)[3]


def test_init_and_migration_are_identical_and_match_the_code():
    sql = _body(MIGRATION)
    assert sql == _body(INIT)
    module = next(m for m in SEED_MODULES if m.key == "directory")
    assert f"('{module.key}', '{module.display_name}', '{module.description}', '[\"read\"]'::jsonb, TRUE)" in sql
    for event in (AuditEventType.DIRECTORY_PERSON_READ, AuditEventType.DIRECTORY_SEARCH):
        assert f"ADD VALUE IF NOT EXISTS '{event.value}'" in sql


def test_the_contract_is_documented_and_linked():
    doc = DOC.read_text()
    assert "**Contract version: 1**" in doc
    for needle in (routes.DIRECTORY_PERMISSION, "/auth/directory/people/{id}", "/auth/directory/people?q=",
                   "/auth/directory/groups?q=", "next_cursor", MIGRATION.name, "X-API-Key"):
        assert needle in doc
    assert DOC.name in (DOC.parent / "CATALYST_API_GUIDE.md").read_text()
