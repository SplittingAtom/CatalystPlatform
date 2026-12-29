"""The service directory (CAT-367) on a real Postgres and the real application.

api.main's own app and middleware, real service account keys, the module
registry read from the database, the whole fresh-install schema. Runs only when
``AUTH_TEST_DATABASE_URL`` is set (see oauth_support.py).
"""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import api.middleware.auth as authmod
import api.middleware.permissions as permissions
import api.routes.directory as routes
import config.settings as settings
import core.db_pool as db_pool
from api.middleware.rate_limit import SlidingWindowRateLimiter
from core.auth_repository import AuthRepository
from core.module_registry import reset_module_registry
from models.auth import Permission, ServiceAccountCreate
from tests.integration.oauth_support import DB, ROOT, _connect, _run_script, fresh_database

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

MIGRATION = ROOT / "docker/supabase/migrations/add_service_directory.sql"
PEOPLE, GROUPS = "/auth/directory/people", "/auth/directory/groups"


def _pool(url: str) -> db_pool.ConnectionPoolManager:
    manager = db_pool.ConnectionPoolManager()
    manager._build_app_db_uri = lambda: url
    return manager


@pytest.fixture(scope="module")
def database():
    with fresh_database("directory_t") as url:
        yield url


@pytest.fixture
def sql(database):
    conn = _connect(database)
    cur = conn.cursor()
    yield cur
    cur.execute("DELETE FROM public.users")
    cur.execute("DELETE FROM public.groups WHERE id::text NOT LIKE 'b0000001-%%'")
    conn.close()


@pytest.fixture
def app(database, monkeypatch):
    from api.main import app as application

    pool = _pool(database)
    monkeypatch.setattr(db_pool, "_pool_manager", pool)
    monkeypatch.setattr(settings, "_build_config_db_uri", lambda: database)
    for module in (authmod, permissions):
        monkeypatch.setattr(module, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(authmod, "is_dev_super_admin_bypass", lambda: False)
    monkeypatch.setattr(routes, "_directory_rate_limiter", SlidingWindowRateLimiter(10000, 100000))
    reset_module_registry()
    yield TestClient(application, raise_server_exceptions=False, client=("192.0.2.7", 5000))
    pool.close_all()
    reset_module_registry()


@pytest.fixture
def account(app, database):
    def make(**grants):
        return AuthRepository(database).create_service_account(ServiceAccountCreate(
            name=f"svc-{uuid4().hex[:10]}", permissions=[Permission(module=m, access=a) for m, a in grants.items()]))
    return make


@pytest.fixture
def hadron(account):
    return account(directory="reader")


@pytest.fixture
def get(app, hadron):
    def call(path, key=hadron.api_key, **params):
        return app.get(path, params=params, headers={"X-API-Key": key})
    return call


@pytest.fixture
def person(sql):
    def make(name="Ada", email=None, active=True, groups=()):
        sql.execute("INSERT INTO public.users (display_name, email, is_active) VALUES (%s, %s, %s) RETURNING id::text",
                    (name, email or f"{uuid4().hex}@example.test", active))
        user_id = sql.fetchone()[0]
        for group_id in groups:
            sql.execute("INSERT INTO public.user_groups (user_id, group_id) VALUES (%s, %s)", (user_id, group_id))
        return user_id
    return make


@pytest.fixture
def group(sql):
    def make(name):
        sql.execute("INSERT INTO public.groups (name) VALUES (%s) RETURNING id::text", (name,))
        return sql.fetchone()[0]
    return make


def _names(response):
    assert response.status_code == 200, response.text
    body = response.json()
    return [row.get("display_name", row.get("name")) for row in body.get("people", body.get("groups"))]


def _break_database(monkeypatch):
    def refuse():
        raise RuntimeError("connection refused")
    broken = db_pool.ConnectionPoolManager()
    monkeypatch.setattr(broken, "app_db_cursor", refuse)
    monkeypatch.setattr(db_pool, "_pool_manager", broken)


# -- (1), (3) the permission -------------------------------------------------


def test_no_seeded_role_group_or_account_holds_it_and_the_migration_is_idempotent(sql):
    _run_script(sql, MIGRATION)
    _run_script(sql, MIGRATION)
    sql.execute("SELECT actions, is_protected FROM public.modules WHERE key = 'directory'")
    assert sql.fetchall() == [(["read"], True)]
    for table in ("role_permissions", "group_permissions"):
        sql.execute(f"SELECT count(*) FROM public.{table} WHERE module = 'directory'")
        assert sql.fetchone()[0] == 0


def test_migration_on_a_database_from_before_it(sql):
    sql.execute("DELETE FROM public.modules WHERE key = 'directory'")
    _run_script(sql, MIGRATION)
    sql.execute("SELECT count(*) FROM public.modules WHERE key = 'directory'")
    assert sql.fetchone()[0] == 1


def test_without_it_403_and_without_a_credential_401(app, account, get, person):
    ada = person()
    everything_else = account(**{m: "admin" for m in (
        "catalog", "ingestion", "query", "logs", "scheduler", "configurations", "user_management", "shield",
        "workspaces", "compute", "agents", "features")})
    for path, params in ((f"{PEOPLE}/{ada}", {}), (PEOPLE, {"q": "ada"}), (GROUPS, {"q": "ada"}), (GROUPS, {"id": ada})):
        assert get(path, **params).status_code == 200
        assert get(path, key=everything_else.api_key, **params).status_code == 403
        assert get(path, key=account().api_key, **params).status_code == 403
        assert get(path, key="sk_live_" + "x" * 43, **params).status_code == 401
        assert app.get(path, params=params).status_code == 401


def test_it_changes_and_reads_nothing_elsewhere(app, hadron, person, group, sql):
    ada, team = person(), group("Team")
    key = {"X-API-Key": hadron.api_key}
    for method, path, body in (
        ("GET", "/users", None), ("GET", f"/users/{ada}", None), ("POST", "/users", {"email": "n@example.test"}),
        ("PUT", f"/users/{ada}", {"is_active": False}), ("DELETE", f"/users/{ada}", None),
        ("GET", "/groups", None), ("POST", "/groups", {"name": "New"}), ("PUT", f"/groups/{team}", {"name": "Other"}),
        ("DELETE", f"/groups/{team}", None), ("POST", f"/groups/{team}/members/{ada}", None),
        ("GET", "/roles", None), ("POST", "/roles", {"name": "New"}), ("GET", "/service-accounts", None),
        ("POST", "/service-accounts", {"name": "new"}), ("POST", f"/service-accounts/{hadron.id}/rotate", None),
        ("GET", "/scheduler/jobs", None), ("POST", "/scheduler/jobs", {}),
    ):
        r = app.request(method, path, json=body, headers=key)
        assert r.status_code == 403, (method, path, r.status_code, r.text)
    sql.execute("SELECT is_active FROM public.users WHERE id = %s", (ada,))
    assert sql.fetchone()[0] is True


# -- (2) unknown, deactivated, fault -----------------------------------------


def test_person_active_deactivated_unknown_and_fault(get, person, group, monkeypatch):
    team = group("Team")
    ada = person("Ada", "Ada@example.test", groups=[team])
    gone = person("Bob", "bob@example.test", active=False, groups=[team])
    assert get(f"{PEOPLE}/{ada}").json() == {"ver": "1", "person": {
        "id": ada, "display_name": "Ada", "email": "Ada@example.test", "active": True,
        "groups": [{"id": team, "name": "Team"}]}}
    r = get(f"{PEOPLE}/{gone}")
    assert (r.status_code, r.json()["person"]["active"], r.json()["person"]["groups"]) == (200, False, [])
    assert get(f"{PEOPLE}/{uuid4()}").status_code == 404
    assert get(f"{PEOPLE}/not-an-id").status_code == 404

    _break_database(monkeypatch)
    for path, params in ((f"{PEOPLE}/{ada}", {}), (f"{PEOPLE}/{uuid4()}", {}), (PEOPLE, {"q": "ada"}),
                         (GROUPS, {"q": "te"}), (GROUPS, {"id": team})):
        assert get(path, **params).status_code == 503


def test_fault_while_checking_the_key_is_503(get, hadron, monkeypatch):
    _break_database(monkeypatch)
    assert get(f"{PEOPLE}/{uuid4()}").status_code == 503  # this key was never resolved, so nothing is cached


def test_an_answer_that_cannot_be_audited_is_not_given(get, person, sql):
    ada = person()
    sql.execute("ALTER TABLE public.auth_audit_log RENAME TO audit_away")
    try:
        assert get(f"{PEOPLE}/{ada}").status_code == 503
    finally:
        sql.execute("ALTER TABLE public.audit_away RENAME TO auth_audit_log")


def test_service_accounts_are_not_people(get, hadron):
    assert get(f"{PEOPLE}/{hadron.id}").status_code == 404
    assert _names(get(PEOPLE, q="svc-")) == []


# -- (4) freshness -----------------------------------------------------------


def test_changes_show_on_the_next_request(get, person, group, sql):
    old, new = group("Old"), group("New")
    ada = person("Ada", groups=[old])
    assert [g["name"] for g in get(f"{PEOPLE}/{ada}").json()["person"]["groups"]] == ["Old"]
    sql.execute("UPDATE public.user_groups SET group_id = %s WHERE user_id = %s", (new, ada))
    assert [g["name"] for g in get(f"{PEOPLE}/{ada}").json()["person"]["groups"]] == ["New"]
    sql.execute("UPDATE public.users SET is_active = FALSE WHERE id = %s", (ada,))
    assert get(f"{PEOPLE}/{ada}").json()["person"]["active"] is False
    assert _names(get(PEOPLE, q="ada")) == []


def test_taking_the_permission_away_shows_within_30_seconds(get, hadron, sql):
    assert get(PEOPLE, q="ada").status_code == 200
    sql.execute("DELETE FROM public.service_account_permissions WHERE service_account_id = %s", (str(hadron.id),))
    authmod.get_credential_resolver()._auth_cache_advance_for_test(30.1)
    assert get(PEOPLE, q="ada").status_code == 403


# -- (5) search, paging, audit -----------------------------------------------


def test_people_search_matches_name_or_email_ignoring_case(get, person):
    person("Ada Lovelace", "countess@example.test")
    person("Grace", "GRACE.ADAMS@example.test")
    person(None, "nada@example.test")
    person("Adam Gone", active=False)
    person("Linus", "linus@example.test")
    assert _names(get(PEOPLE, q="aDa")) == ["Ada Lovelace", "Grace", None]


@pytest.mark.parametrize("q,expected", [
    ("0%", ["100% Ada"]), ("a_b", ["a_b"]), ("%%", []), ("__", []), ("\\%", []), ("o'", ["O'Brien"])])
def test_wildcards_are_literal(get, person, group, q, expected):
    for name in ("100% Ada", "100 Bob", "a_b", "axb", "O'Brien"):
        person(name)
        group(name)
    assert _names(get(PEOPLE, q=q)) == expected
    assert _names(get(GROUPS, q=q)) == expected


def _pages(get, path, **params):
    pages, cursor = [], None
    while True:
        r = get(path, **params, **({"cursor": cursor} if cursor else {}))
        pages.append(_names(r))
        cursor = r.json()["next_cursor"]
        if cursor is None:
            return pages


def test_paging_is_complete_ordered_and_without_repeats(get, person, group):
    names = ["zz b", "ZZ a", "zz c", "zz same", "zz same", "zz é", "zz d"]
    for name in names:
        person(name)
    for name in ("zz b", "ZZ a", "zz c", "zz d"):
        group(name)
    assert _pages(get, PEOPLE, q="zz", limit=3) == [
        ["ZZ a", "zz b", "zz c"], ["zz d", "zz same", "zz same"], ["zz é"]]
    assert _pages(get, PEOPLE, q="zz", limit=1) == [
        [n] for n in ["ZZ a", "zz b", "zz c", "zz d", "zz same", "zz same", "zz é"]]
    # A full last page has no next one.
    assert _pages(get, GROUPS, q="zz", limit=2) == [["ZZ a", "zz b"], ["zz c", "zz d"]]


def test_a_page_continues_after_its_last_row_is_gone(get, person, sql):
    for name in ("zz a", "zz b", "zz c"):
        person(name)
    cursor = get(PEOPLE, q="zz", limit=2).json()["next_cursor"]
    sql.execute("DELETE FROM public.users WHERE display_name = 'zz b'")
    assert _names(get(PEOPLE, q="zz", limit=2, cursor=cursor)) == ["zz c"]


def test_default_page_is_20_and_a_foreign_cursor_is_422(get, person, group):
    for i in range(21):
        person(f"zz {i:02}")
        group(f"zz {i:02}")
    people, groups = get(PEOPLE, q="zz").json(), get(GROUPS, q="zz").json()
    assert (len(people["people"]), len(groups["groups"])) == (20, 20)
    assert get(PEOPLE, q="zz", cursor=groups["next_cursor"]).status_code == 422
    assert get(GROUPS, q="zz", cursor="nonsense").status_code == 422


def test_groups_by_id_answers_all_that_exist(get, group):
    ids = [group(f"g {i:02}") for i in range(30)]
    r = get(GROUPS, id=[*ids, ids[0], str(uuid4()), "not-an-id"], limit=5)
    assert r.json()["next_cursor"] is None
    assert [g["id"] for g in r.json()["groups"]] == ids
    assert get(GROUPS, id=[str(uuid4())]).json() == {"ver": "1", "groups": [], "next_cursor": None}


def test_audit_says_who_and_never_what_was_searched(get, hadron, person, group, sql):
    ada, _ = person("Xylophone"), group("Xylophonists")
    get(PEOPLE, q="xyloph")
    get(GROUPS, q="xyloph")
    get(GROUPS, id=[str(uuid4())])
    get(f"{PEOPLE}/{ada}")
    get(PEOPLE, q="xyloph", cursor="xyloph")
    sql.execute("SELECT event_type::text, details, a::text FROM public.auth_audit_log a "
                "WHERE service_account_id = %s ORDER BY id", (str(hadron.id),))
    rows = sql.fetchall()
    who = {"caller_id": str(hadron.id)}
    assert [(event, details) for event, details, _ in rows] == [
        ("directory_search", {"kind": "people", "by": "text", "results": 1, **who}),
        ("directory_search", {"kind": "groups", "by": "text", "results": 1, **who}),
        ("directory_search", {"kind": "groups", "by": "id", "results": 0, **who}),
        ("directory_person_read", {"person_id": ada, "found": True, **who})]
    assert "xyloph" not in json.dumps([row[2] for row in rows]).lower()


def test_operator_steps_in_the_document_work(app, person, sql, monkeypatch):
    """A person with user_management creates the account and grants the permission over the API."""
    from models.auth import AccessLevel, CurrentUser, PermissionMatrix

    admin = CurrentUser(id=person("Operator"), email="op@example.test", is_super_admin=False, is_service_account=False,
                        effective_permissions=PermissionMatrix({"user_management": AccessLevel.CONTRIBUTOR}))

    async def session(self, token, request):
        return admin if token == "operator-session" else None

    monkeypatch.setattr(authmod.AuthMiddleware, "_validate_jwt", session)
    r = app.post("/service-accounts", headers={"Authorization": "Bearer operator-session"},
                 json={"name": f"hadron-{uuid4().hex[:6]}",
                       "permissions": [{"module": "directory", "access": "reader"}]})
    assert r.status_code == 200, r.text
    assert app.get(PEOPLE, params={"q": "operator"}, headers={"X-API-Key": r.json()["api_key"]}).status_code == 200
