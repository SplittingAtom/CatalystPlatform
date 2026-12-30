"""The OAuth schema and repository on a real Postgres (CAT-354).

Runs only when ``AUTH_TEST_DATABASE_URL`` points at a disposable Postgres
server whose user may create databases (e.g. postgres:15-alpine). Each run
creates its own database, installs the whole fresh-install chain
(docker/supabase/init/*.sql) into it and drops it afterwards.

The database's search_path is ``auth, public`` as on supabase-db, and the
``auth`` schema holds decoy tables with the same names as ours (newer GoTrue
versions really do own ``auth.oauth_clients``), so an unqualified name in the
repository fails here.
"""

from __future__ import annotations

import threading
from datetime import timedelta
from uuid import uuid4

import pytest

from core.oauth import tokens
from core.oauth.repository import OAuthRepository
from core.oauth.repository_grants import revoke_user_grants_in_tx
from models.auth import AuditEventType
from tests.integration.oauth_support import (DB, INIT, MIGRATION, WEB_INIT, WEB_MIGRATION, TABLES, Clock, _connect, _init_files,
                                             _run_script, _snapshot, _swap_database, fresh_database)

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

RESOURCE = "https://catalyst-api.example.test/mcp"
OTHER_RESOURCE = "https://mcp.foundry.example.test/mcp"
CLIENT_URL = "https://client.example.test/oauth/client.json"
REDIRECT = "https://client.example.test/callback"
HOUR, DAY = 3600, 86400
ACCESS_TTL, REFRESH_TTL, GRANT_TTL = HOUR, 30 * DAY, 90 * DAY
@pytest.fixture(scope="module")
def database():
    with fresh_database() as url:
        yield url


@pytest.fixture
def sql(database):
    conn = _connect(database)
    cur = conn.cursor()
    cur.execute("SHOW search_path")
    assert cur.fetchone()[0] == "auth, public"
    yield cur
    conn.close()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def repo(database, clock, monkeypatch):
    monkeypatch.setattr("core.oauth.repository_base.record_audit_event", lambda *a, **k: None)
    return OAuthRepository(database, clock=clock, use_pool=False)


@pytest.fixture
def person(sql):
    def make(active: bool = True) -> str:
        sql.execute("INSERT INTO public.users (email, display_name, is_active) VALUES (%s, 'P', %s) RETURNING id",
                    (f"p-{uuid4().hex[:10]}@example.test", active))
        return str(sql.fetchone()[0])
    return make


@pytest.fixture
def client(repo):
    def make():
        found, _ = repo.save_metadata_client(
            client_id=f"https://client-{uuid4().hex[:8]}.example.test/client.json", client_name="Example",
            client_uri="https://client.example.test", redirect_uris=[REDIRECT],
            metadata={"client_name": "Example"}, expires_at=repo._now() + timedelta(hours=1))
        return found
    return make


def _connect_app(repo, user_id, client, scope=("read", "write"), resource=RESOURCE):
    """Consent, code, redemption, first tokens: what a completed sign-in leaves behind."""
    grant = repo.record_consent(user_id=user_id, oauth_client_id=client.id, resource=resource,
                                scope=scope, lifetime_seconds=GRANT_TTL)
    code = repo.create_authorization_code(grant_id=grant.id, redirect_uri=REDIRECT, scope=scope,
                                          code_challenge="c" * 43)
    redeemed = repo.redeem_authorization_code(code)
    assert redeemed.ok
    issued = repo.issue_tokens(grant_id=grant.id, family_id=redeemed.code.family_id, scope=scope,
                               access_ttl_seconds=ACCESS_TTL, refresh_ttl_seconds=REFRESH_TTL)
    return grant, code, issued


def _rotate(repo, refresh, client, **kwargs):
    return repo.rotate_refresh_token(refresh, client_id=client.client_id, access_ttl_seconds=ACCESS_TTL,
                                     refresh_ttl_seconds=REFRESH_TTL, **kwargs)


# -- ac-1: fresh install, migration, idempotency -------------------------------

def test_fresh_install_created_every_table_in_public(sql):
    sql.execute("SELECT schemaname, tablename FROM pg_tables WHERE tablename LIKE 'oauth\\_%' "
                "AND schemaname = 'public' ORDER BY 2")
    assert [r[1] for r in sql.fetchall()] == sorted(TABLES)


def test_migration_and_init_rerun_change_nothing(sql):
    before = _snapshot(sql)
    assert len(before) > 80
    for script in (MIGRATION, MIGRATION, INIT, INIT, WEB_MIGRATION, WEB_MIGRATION, WEB_INIT):
        _run_script(sql, script)
    assert _snapshot(sql) == before


def test_migration_applies_to_a_database_without_it(database):
    """The upgrade path: every earlier init file, then the migration (twice),
    gives the same schema as a fresh install."""
    name = f"oauth_u_{uuid4().hex[:10]}"
    admin = _connect(DB)
    admin.cursor().execute(f'CREATE DATABASE "{name}"')
    try:
        conn = _connect(_swap_database(DB, name))
        cur = conn.cursor()
        for path in _init_files():
            if path not in (INIT, WEB_INIT):
                _run_script(cur, path)
        cur.execute("SELECT count(*) FROM pg_tables WHERE tablename LIKE 'oauth\\_%'")
        assert cur.fetchone()[0] == 0
        _run_script(cur, MIGRATION)
        _run_script(cur, MIGRATION)
        _run_script(cur, WEB_MIGRATION)
        _run_script(cur, WEB_MIGRATION)
        upgraded = _snapshot(cur)
        conn.close()
        fresh = _connect(database)
        assert upgraded == _snapshot(fresh.cursor())
        fresh.close()
    finally:
        admin.cursor().execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.close()


@pytest.mark.parametrize("was_on", [True, False])
def test_the_web_switch_starts_where_the_one_switch_was(sql, was_on):
    """An upgrade changes nobody's access: with sign-in off, all of it stays off."""
    try:
        sql.execute("DELETE FROM public.feature_flags WHERE flag_key = 'web_sign_in_enabled'")
        sql.execute("UPDATE public.feature_flags SET enabled = %s WHERE flag_key = 'mcp_sign_in_enabled'", (was_on,))
        _run_script(sql, WEB_MIGRATION)
        sql.execute("SELECT flag_key, enabled FROM public.feature_flags WHERE flag_key LIKE '%%sign\\_in\\_enabled' "
                    "ORDER BY 1")
        assert sql.fetchall() == [("mcp_sign_in_enabled", was_on), ("web_sign_in_enabled", was_on)]
        # Run again after an administrator has changed it: theirs stands.
        sql.execute("UPDATE public.feature_flags SET enabled = %s WHERE flag_key = 'web_sign_in_enabled'",
                    (not was_on,))
        _run_script(sql, WEB_MIGRATION)
        sql.execute("SELECT enabled FROM public.feature_flags WHERE flag_key = 'web_sign_in_enabled'")
        assert sql.fetchone()[0] is (not was_on)
    finally:
        sql.execute("UPDATE public.feature_flags SET enabled = TRUE WHERE flag_key LIKE '%%sign\\_in\\_enabled'")


def test_a_resource_keeps_its_kind_unless_told_otherwise(repo):
    address = "https://desk.example.test"
    save = lambda **k: repo.save_resource(slug="desk", resource=address, display_name="Desk", **k).kind  # noqa: E731
    assert save() == "mcp"
    assert save(kind="web") == "web"
    assert save() == "web" and repo.get_resource(address).kind == "web"
    assert save(kind="mcp") == "mcp"


def test_rerun_never_overwrites_an_administrators_settings(sql):
    sql.execute("SELECT flag_key, enabled FROM public.feature_flags WHERE flag_key LIKE 'mcp\\_%%' "
                "AND flag_key <> 'mcp_enabled' ORDER BY 1")
    assert sql.fetchall() == [("mcp_dynamic_registration_enabled", False), ("mcp_sign_in_enabled", True)]
    sql.execute("SELECT config_key, config_value FROM public.app_config WHERE config_key LIKE 'mcp\\_sign%%' "
                "ORDER BY 1")
    assert sql.fetchall() == [("mcp_sign_in_max_days", 90), ("mcp_sign_in_refresh_days", 30)]
    try:
        sql.execute("UPDATE public.feature_flags SET enabled = FALSE WHERE flag_key = 'mcp_sign_in_enabled'")
        sql.execute("UPDATE public.app_config SET config_value = '14' WHERE config_key = 'mcp_sign_in_max_days'")
        _run_script(sql, MIGRATION)
        _run_script(sql, INIT)
        sql.execute("SELECT enabled FROM public.feature_flags WHERE flag_key = 'mcp_sign_in_enabled'")
        assert sql.fetchone()[0] is False
        sql.execute("SELECT config_value FROM public.app_config WHERE config_key = 'mcp_sign_in_max_days'")
        assert sql.fetchone()[0] == 14
    finally:
        sql.execute("UPDATE public.feature_flags SET enabled = TRUE WHERE flag_key = 'mcp_sign_in_enabled'")
        sql.execute("UPDATE public.app_config SET config_value = '90' WHERE config_key = 'mcp_sign_in_max_days'")


@pytest.mark.parametrize("address,stored", [
    ("unknown", None), ("testclient", None), ("", None), (None, None), ("10.1.2.3, 4.5.6.7", None),
    (" 203.0.113.9 ", "203.0.113.9"), ("2001:db8::1", "2001:db8::1"),
])
def test_an_unusable_client_address_never_fails_the_audited_action(repo, sql, address, stored):
    created = repo.create_registered_client(kind="pre_registered", client_name="x",
                                            redirect_uris=["http://127.0.0.1/cb"], ip_address=address,
                                            user_agent="agent\x00" + "a" * 400)
    sql.execute("SELECT host(ip_address), length(user_agent) FROM public.auth_audit_log "
                "WHERE details->>'oauth_client_id' = %s", (created.id,))
    assert sql.fetchone() == (stored, 300)


def test_every_python_audit_event_type_is_accepted(sql):
    sql.execute("SELECT unnest(enum_range(NULL::public.audit_event_type))::text")
    assert {e.value for e in AuditEventType} <= {r[0] for r in sql.fetchall()}


def test_the_decoy_tables_in_auth_are_never_touched(repo, person, client, sql):
    _connect_app(repo, person(), client())
    for table in TABLES:
        sql.execute(f"SELECT count(*) FROM auth.{table}")
        assert sql.fetchone()[0] == 0
        sql.execute(f"SELECT count(*) FROM public.{table}")


# -- ac-2: only hashes are stored ----------------------------------------------

def test_plain_values_are_not_recoverable_from_any_row(repo, person, client, sql):
    c = client()
    _, code, issued = _connect_app(repo, person(), c)
    rotated = _rotate(repo, issued.refresh_token, c).tokens
    plain = [code, issued.access_token, issued.refresh_token, rotated.access_token, rotated.refresh_token]

    dump = ""
    for table in TABLES + ("auth_audit_log",):
        sql.execute(f"SELECT coalesce(string_agg(row_to_json(t)::text, ' '), '') FROM public.{table} t")
        dump += sql.fetchone()[0]
    assert len(dump) > 1000
    for value in plain:
        secret = value.split("_", 2)[2]
        assert value not in dump and secret not in dump
        # No fragment of the random part either: nothing is kept for display.
        assert not any(secret[i:i + 12] in dump for i in range(0, len(secret) - 12))
        assert tokens.hash_value(value) in dump

    # What is stored is exactly the SHA-256, and nothing else in the row varies with the value.
    sql.execute("SELECT token_hash FROM public.oauth_tokens WHERE token_hash = %s",
                (tokens.hash_value(issued.access_token),))
    assert sql.fetchone() is not None
    sql.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name IN ('oauth_tokens', 'oauth_authorization_codes') ORDER BY 1")
    columns = {r[0] for r in sql.fetchall()}
    assert columns == {"id", "token_hash", "code_hash", "kind", "grant_id", "family_id", "parent_id", "scope",
                       "created_at", "expires_at", "consumed_at", "revoked_at", "redirect_uri",
                       "code_challenge", "code_challenge_method"}


def test_hash_columns_refuse_anything_but_a_sha256(repo, person, client, sql):
    import psycopg2

    grant, _, _ = _connect_app(repo, person(), client())
    plain = tokens.generate(tokens.ACCESS)
    with pytest.raises(psycopg2.errors.CheckViolation):
        sql.execute("INSERT INTO public.oauth_tokens (token_hash, kind, grant_id, family_id, scope, expires_at) "
                    "VALUES (%s, 'access', %s, gen_random_uuid(), '{read}', now())", (plain.ljust(64, "x"), grant.id))
    with pytest.raises(psycopg2.errors.CheckViolation):
        sql.execute("INSERT INTO public.oauth_authorization_codes (code_hash, grant_id, family_id, redirect_uri, "
                    "scope, code_challenge, code_challenge_method, expires_at) "
                    "VALUES (%s, %s, gen_random_uuid(), 'x', '{read}', 'y', 'plain', now())",
                    (tokens.hash_value("x"), grant.id))


# -- ac-3: codes ---------------------------------------------------------------

def test_code_works_once_and_returns_what_it_was_issued_for(repo, person, client):
    user, c = person(), client()
    grant = repo.record_consent(user_id=user, oauth_client_id=c.id, resource=RESOURCE, scope=["read"],
                                lifetime_seconds=GRANT_TTL)
    code = repo.create_authorization_code(grant_id=grant.id, redirect_uri=REDIRECT, scope=["read"],
                                          code_challenge="c" * 43)
    first = repo.redeem_authorization_code(code)
    assert first.ok
    assert (first.code.user_id, first.code.client_id, first.code.resource, first.code.redirect_uri,
            first.code.scope, first.code.code_challenge, first.code.grant_id) == (
        user, c.client_id, RESOURCE, REDIRECT, ("read",), "c" * 43, grant.id)
    second = repo.redeem_authorization_code(code)
    assert second.status == "reused" and second.code is None


def test_replayed_code_ends_the_tokens_the_first_use_produced(repo, person, client, sql):
    c = client()
    grant, code, issued = _connect_app(repo, person(), c)
    assert repo.resolve_token(issued.access_token) is not None
    assert repo.redeem_authorization_code(code).status == "reused"
    assert repo.resolve_token(issued.access_token) is None
    assert _rotate(repo, issued.refresh_token, c).status == "revoked"
    sql.execute("SELECT details FROM public.auth_audit_log WHERE event_type = 'oauth_request_refused' "
                "AND details->>'grant_id' = %s", (grant.id,))
    assert sql.fetchone()[0] == {"reason": "code_reused", "grant_id": grant.id, "tokens_revoked": 2}


def test_code_expires_after_sixty_seconds(repo, person, client, clock):
    grant = repo.record_consent(user_id=person(), oauth_client_id=client().id, resource=RESOURCE,
                                scope=["read"], lifetime_seconds=GRANT_TTL)
    def new_code():
        return repo.create_authorization_code(grant_id=grant.id, redirect_uri=REDIRECT, scope=["read"],
                                              code_challenge="c" * 43)
    code = new_code()
    clock.advance(59)
    assert repo.redeem_authorization_code(code).ok
    code = new_code()
    clock.advance(60)
    assert repo.redeem_authorization_code(code).status == "expired"
    assert repo.redeem_authorization_code(code).status == "expired"  # never became redeemable


def test_unknown_and_wrong_kind_codes(repo, person, client):
    _, _, issued = _connect_app(repo, person(), client())
    assert repo.redeem_authorization_code(tokens.generate(tokens.CODE)).status == "unknown"
    assert repo.redeem_authorization_code(issued.access_token).status == "unknown"
    assert repo.redeem_authorization_code("").status == "unknown"


def test_concurrent_redemption_of_one_code_succeeds_once(repo, person, client):
    grant = repo.record_consent(user_id=person(), oauth_client_id=client().id, resource=RESOURCE,
                                scope=["read"], lifetime_seconds=GRANT_TTL)
    code = repo.create_authorization_code(grant_id=grant.id, redirect_uri=REDIRECT, scope=["read"],
                                          code_challenge="c" * 43)
    results, barrier = [], threading.Barrier(8)

    def attempt():
        barrier.wait()
        results.append(repo.redeem_authorization_code(code).status)

    threads = [threading.Thread(target=attempt) for _ in range(8)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert sorted(results) == ["ok"] + ["reused"] * 7


def test_code_for_an_ended_grant_is_refused_and_stays_spent(repo, person, client):
    grant = repo.record_consent(user_id=person(), oauth_client_id=client().id, resource=RESOURCE,
                                scope=["read"], lifetime_seconds=GRANT_TTL)
    code = repo.create_authorization_code(grant_id=grant.id, redirect_uri=REDIRECT, scope=["read"],
                                          code_challenge="c" * 43)
    repo.revoke_grant(grant.id, reason="disconnected")
    assert repo.redeem_authorization_code(code).status == "inactive"
    assert repo.redeem_authorization_code(code).status == "reused"


# -- ac-3: rotation and reuse detection -----------------------------------------

def test_refresh_rotates_within_one_family(repo, person, client, sql):
    c = client()
    grant, _, first = _connect_app(repo, person(), c)
    result = _rotate(repo, first.refresh_token, c)
    assert result.ok and result.grant_id == grant.id
    second = result.tokens
    assert second.refresh_token != first.refresh_token and second.access_token != first.access_token
    assert repo.resolve_token(second.access_token).grant_id == grant.id
    sql.execute("SELECT count(DISTINCT family_id), count(*) FROM public.oauth_tokens WHERE grant_id = %s",
                (grant.id,))
    assert sql.fetchone() == (1, 4)
    sql.execute("SELECT consumed_at IS NOT NULL FROM public.oauth_tokens WHERE token_hash = %s",
                (tokens.hash_value(first.refresh_token),))
    assert sql.fetchone()[0] is True


def test_reuse_of_a_spent_refresh_token_ends_the_grant(repo, person, client, sql):
    c = client()
    grant, _, first = _connect_app(repo, person(), c)
    second = _rotate(repo, first.refresh_token, c).tokens
    third = _rotate(repo, second.refresh_token, c).tokens

    replay = _rotate(repo, first.refresh_token, c)  # two rotations back: still detected
    assert replay.status == "reused" and replay.tokens is None

    ended = repo.get_grant(grant.id)
    assert ended.revoked_at is not None and ended.revoked_reason == "refresh_reuse"
    assert repo.resolve_token(third.access_token) is None       # the newest access token is dead
    assert _rotate(repo, third.refresh_token, c).status == "revoked"  # and the newest refresh token
    assert _rotate(repo, first.refresh_token, c).status == "reused"   # replays keep failing
    sql.execute("SELECT count(*) FROM public.auth_audit_log WHERE event_type = 'oauth_access_revoked' "
                "AND details->>'grant_id' = %s AND details->>'reason' = 'refresh_reuse'", (grant.id,))
    assert sql.fetchone()[0] == 1


def test_concurrent_refresh_gives_one_winner_and_ends_the_grant(repo, person, client):
    c = client()
    grant, _, first = _connect_app(repo, person(), c)
    results, barrier = [], threading.Barrier(6)

    def attempt():
        barrier.wait()
        results.append(_rotate(repo, first.refresh_token, c).status)

    threads = [threading.Thread(target=attempt) for _ in range(6)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert sorted(results) == ["ok"] + ["reused"] * 5
    assert repo.get_grant(grant.id).revoked_reason == "refresh_reuse"


def test_refresh_by_another_client_changes_nothing(repo, person, client):
    c, other = client(), client()
    grant, _, first = _connect_app(repo, person(), c)
    assert repo.rotate_refresh_token(first.refresh_token, client_id=other.client_id,
                                     access_ttl_seconds=ACCESS_TTL,
                                     refresh_ttl_seconds=REFRESH_TTL).status == "client_mismatch"
    assert repo.get_grant(grant.id).revoked_at is None
    assert _rotate(repo, first.refresh_token, c).ok  # the rightful client was not locked out


def test_refresh_may_narrow_scope_but_never_widen(repo, person, client):
    c = client()
    _, _, first = _connect_app(repo, person(), c, scope=("read", "write"))
    narrowed = _rotate(repo, first.refresh_token, c, scope=["read"])
    assert narrowed.ok and narrowed.tokens.scope == ("read",)
    assert repo.resolve_token(narrowed.tokens.access_token).scope == ("read",)
    widened = _rotate(repo, narrowed.tokens.refresh_token, c, scope=["read", "write"])
    assert widened.status == "scope"
    assert _rotate(repo, narrowed.tokens.refresh_token, c).ok  # the refused request spent nothing


def test_issue_refuses_a_scope_the_grant_does_not_cover(repo, person, client):
    grant = repo.record_consent(user_id=person(), oauth_client_id=client().id, resource=RESOURCE,
                                scope=["read"], lifetime_seconds=GRANT_TTL)
    assert repo.issue_tokens(grant_id=grant.id, family_id=str(uuid4()), scope=["read", "write"],
                             access_ttl_seconds=ACCESS_TTL, refresh_ttl_seconds=REFRESH_TTL) is None


# -- ac-3: lifetimes -----------------------------------------------------------

def test_access_token_lives_one_hour(repo, person, client, clock):
    _, _, issued = _connect_app(repo, person(), client())
    assert issued.access_expires_at == clock.now + timedelta(seconds=ACCESS_TTL)
    clock.advance(ACCESS_TTL - 1)
    assert repo.resolve_token(issued.access_token) is not None
    clock.advance(1)
    assert repo.resolve_token(issued.access_token) is None


def test_refresh_slides_thirty_days_from_each_use(repo, person, client, clock):
    c = client()
    _, _, issued = _connect_app(repo, person(), c)
    clock.advance(29 * DAY)
    second = _rotate(repo, issued.refresh_token, c)
    assert second.ok and second.tokens.refresh_expires_at == clock.now + timedelta(days=30)
    clock.advance(29 * DAY)  # day 58: alive only because of the slide
    third = _rotate(repo, second.tokens.refresh_token, c)
    assert third.ok
    clock.advance(30 * DAY + 1)  # 30 idle days
    assert _rotate(repo, third.tokens.refresh_token, c).status == "expired"


def test_ninety_day_hard_limit_holds_however_often_it_is_refreshed(repo, person, client, clock):
    c = client()
    grant, _, issued = _connect_app(repo, person(), c)
    start, refresh = clock.now, issued.refresh_token
    for _ in range(8):  # every 10 days up to day 80
        clock.advance(10 * DAY)
        result = _rotate(repo, refresh, c)
        assert result.ok
        refresh = result.tokens.refresh_token
        assert result.tokens.refresh_expires_at <= start + timedelta(days=90)
    assert result.tokens.refresh_expires_at == start + timedelta(days=90)  # clamped, not day 110
    clock.advance(10 * DAY - 60)  # one minute before the limit
    last = _rotate(repo, refresh, c)
    assert last.ok
    assert last.tokens.access_expires_at == start + timedelta(days=90)  # the access token is clamped too
    assert repo.resolve_token(last.tokens.access_token) is not None
    clock.advance(60)
    assert repo.resolve_token(last.tokens.access_token) is None
    assert _rotate(repo, last.tokens.refresh_token, c).status == "expired"
    assert repo.get_live_grant(grant.user_id, c.id, RESOURCE) is None


def test_a_lowered_hard_limit_applies_to_existing_grants(repo, person, client, clock):
    c = client()
    _, _, issued = _connect_app(repo, person(), c)
    clock.advance(20 * DAY)
    result = _rotate(repo, issued.refresh_token, c, max_grant_age_seconds=30 * DAY)
    assert result.ok and result.tokens.refresh_expires_at == clock.now + timedelta(days=10)
    clock.advance(10 * DAY)
    assert _rotate(repo, result.tokens.refresh_token, c, max_grant_age_seconds=30 * DAY).status == "expired"


# -- ac-3: grants, consent, revocation ------------------------------------------

def test_consent_is_remembered_per_person_client_and_resource(repo, person, client):
    user, other_user, c, other_client = person(), person(), client(), client()
    grant = repo.record_consent(user_id=user, oauth_client_id=c.id, resource=RESOURCE, scope=["read"],
                                lifetime_seconds=GRANT_TTL)
    found = repo.get_live_grant(user, c.id, RESOURCE)
    assert found.id == grant.id and found.covers(["read"]) and not found.covers(["read", "write"])
    assert repo.get_live_grant(other_user, c.id, RESOURCE) is None
    assert repo.get_live_grant(user, other_client.id, RESOURCE) is None
    assert repo.get_live_grant(user, c.id, OTHER_RESOURCE) is None


def test_wider_consent_widens_the_same_grant_and_restarts_its_limit(repo, person, client, clock, sql):
    user, c = person(), client()
    grant, _, issued = _connect_app(repo, user, c, scope=("read",))
    clock.advance(10 * DAY)
    wider = repo.record_consent(user_id=user, oauth_client_id=c.id, resource=RESOURCE, scope=["write"],
                                lifetime_seconds=GRANT_TTL)
    assert wider.id == grant.id and wider.scope == ("read", "write")
    assert wider.expires_at == clock.now + timedelta(days=90)
    assert _rotate(repo, issued.refresh_token, c).ok  # the existing connection keeps working
    sql.execute("SELECT count(*) FROM public.oauth_grants WHERE user_id = %s", (user,))
    assert sql.fetchone()[0] == 1


def test_consent_after_the_hard_limit_starts_a_new_grant(repo, person, client, clock):
    user, c = person(), client()
    old = repo.record_consent(user_id=user, oauth_client_id=c.id, resource=RESOURCE, scope=["read", "write"],
                              lifetime_seconds=GRANT_TTL)
    clock.advance(GRANT_TTL)
    assert repo.get_live_grant(user, c.id, RESOURCE) is None
    new = repo.record_consent(user_id=user, oauth_client_id=c.id, resource=RESOURCE, scope=["read"],
                              lifetime_seconds=GRANT_TTL)
    assert new.id != old.id and new.scope == ("read",)  # the old, wider scope is not inherited
    assert repo.get_grant(old.id).revoked_reason == "expired"


def test_one_live_grant_per_person_client_and_resource(repo, person, client, sql):
    import psycopg2

    user, c = person(), client()
    repo.record_consent(user_id=user, oauth_client_id=c.id, resource=RESOURCE, scope=["read"],
                        lifetime_seconds=GRANT_TTL)
    with pytest.raises(psycopg2.errors.UniqueViolation):
        sql.execute("INSERT INTO public.oauth_grants (user_id, oauth_client_id, resource, scope, expires_at) "
                    "VALUES (%s, %s, %s, '{read}', now() + interval '1 day')", (user, c.id, RESOURCE))


def test_revoking_a_grant_ends_its_tokens_at_once(repo, person, client):
    user, c = person(), client()
    grant, _, issued = _connect_app(repo, user, c)
    assert repo.revoke_grant(grant.id, reason="disconnected", actor_id=user, owner_id=user).id == grant.id
    assert repo.resolve_token(issued.access_token) is None
    assert _rotate(repo, issued.refresh_token, c).status == "revoked"
    assert repo.get_live_grant(user, c.id, RESOURCE) is None
    assert repo.revoke_grant(grant.id, reason="disconnected") is None  # nothing left to end
    assert repo.list_grants(user_id=user) == []
    assert [v.grant.id for v in repo.list_grants(user_id=user, live_only=False)] == [grant.id]


def test_a_person_cannot_revoke_someone_elses_grant(repo, person, client):
    owner, intruder = person(), person()
    grant, _, issued = _connect_app(repo, owner, client())
    assert repo.revoke_grant(grant.id, reason="disconnected", actor_id=intruder, owner_id=intruder) is None
    assert repo.resolve_token(issued.access_token) is not None


def test_revoking_a_persons_grants_ends_all_of_theirs_only(repo, person, client, sql):
    user, bystander = person(), person()
    _, _, one = _connect_app(repo, user, client())
    _, _, two = _connect_app(repo, user, client(), resource=OTHER_RESOURCE)
    _, _, theirs = _connect_app(repo, bystander, client())
    assert repo.revoke_user_grants(user, reason="password_change") == 2
    assert repo.resolve_token(one.access_token) is None and repo.resolve_token(two.access_token) is None
    assert repo.resolve_token(theirs.access_token) is not None
    assert repo.revoke_user_grants(user, reason="password_change") == 0
    sql.execute("SELECT count(*) FROM public.auth_audit_log WHERE event_type = 'oauth_access_revoked' "
                "AND details->>'target_user_id' = %s", (user,))
    assert sql.fetchone()[0] == 1  # one row with a count; nothing for the no-op


def test_revocation_on_the_callers_transaction_rolls_back_with_it(repo, person, client, database, clock):
    import psycopg2
    from psycopg2.extras import RealDictCursor

    user = person()
    _, _, issued = _connect_app(repo, user, client())
    conn = psycopg2.connect(database)
    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        assert revoke_user_grants_in_tx(cursor, user, reason="deactivated", now=clock.now) == 1
    conn.rollback()
    conn.close()
    assert repo.resolve_token(issued.access_token) is not None


def test_deactivating_the_person_ends_access_without_any_revocation_call(repo, person, client, sql):
    user, c = person(), client()
    _, _, issued = _connect_app(repo, user, c)
    sql.execute("UPDATE public.users SET is_active = FALSE WHERE id = %s", (user,))
    assert repo.resolve_token(issued.access_token) is None
    assert _rotate(repo, issued.refresh_token, c).status == "inactive"
    assert repo.get_live_grant(user, c.id, RESOURCE) is None
    sql.execute("UPDATE public.users SET is_active = NULL WHERE id = %s", (user,))
    assert repo.resolve_token(issued.access_token) is None  # unknown state fails closed


def test_blocking_a_client_ends_its_grants_and_a_refetch_cannot_unblock_it(repo, person, client):
    admin, c, other = person(), client(), client()
    grant, _, issued = _connect_app(repo, person(), c)
    _, _, unrelated = _connect_app(repo, person(), other)
    blocked = repo.set_client_blocked(c.id, True, actor_id=admin)
    assert blocked.blocked
    assert repo.resolve_token(issued.access_token) is None
    assert repo.get_grant(grant.id).revoked_reason == "client_blocked"
    assert repo.resolve_token(unrelated.access_token) is not None

    again, created = repo.save_metadata_client(
        client_id=c.client_id, client_name="Renamed", client_uri=None, redirect_uris=[REDIRECT],
        metadata={}, expires_at=repo._now() + timedelta(hours=1))
    assert again.blocked and not created and again.client_name == "Renamed"

    # A grant that somehow exists for a blocked client is still dead.
    fresh = repo.record_consent(user_id=person(), oauth_client_id=c.id, resource=RESOURCE, scope=["read"],
                                lifetime_seconds=GRANT_TTL)
    assert repo.issue_tokens(grant_id=fresh.id, family_id=str(uuid4()), scope=["read"],
                             access_ttl_seconds=ACCESS_TTL, refresh_ttl_seconds=REFRESH_TTL) is None
    assert repo.set_client_blocked(c.id, False, actor_id=admin).blocked is False
    assert repo.resolve_token(issued.access_token) is None  # unblocking restores nothing


def test_client_revocation_of_a_refresh_token_ends_its_family_only(repo, person, client):
    user, c = person(), client()
    grant, _, first = _connect_app(repo, user, c)
    code = repo.create_authorization_code(grant_id=grant.id, redirect_uri=REDIRECT, scope=["read"],
                                          code_challenge="c" * 43)
    second = repo.issue_tokens(grant_id=grant.id, family_id=repo.redeem_authorization_code(code).code.family_id,
                               scope=["read"], access_ttl_seconds=ACCESS_TTL, refresh_ttl_seconds=REFRESH_TTL)
    assert repo.revoke_token(first.refresh_token, client_id="https://someone-else.example.test/c.json") is False
    assert repo.resolve_token(first.access_token) is not None
    assert repo.revoke_token(first.refresh_token, client_id=c.client_id) is True
    assert repo.resolve_token(first.access_token) is None
    assert _rotate(repo, first.refresh_token, c).status == "revoked"
    assert repo.resolve_token(second.access_token) is not None  # the other connection is untouched
    assert repo.get_grant(grant.id).revoked_at is None
    assert repo.revoke_token(second.access_token, client_id=c.client_id) is True
    assert repo.resolve_token(second.access_token) is None
    assert _rotate(repo, second.refresh_token, c).ok  # revoking an access token leaves its refresh token


def test_a_token_can_be_revoked_by_possession_alone(repo, person, client):
    _, _, issued = _connect_app(repo, person(), client())
    assert repo.revoke_token(tokens.generate(tokens.ACCESS), client_id=None) is False
    assert repo.revoke_token(issued.access_token, client_id=None) is True
    assert repo.resolve_token(issued.access_token) is None


def test_refresh_cannot_be_retargeted_to_another_resource(repo, person, client):
    c = client()
    grant, _, issued = _connect_app(repo, person(), c)
    assert _rotate(repo, issued.refresh_token, c, resource=OTHER_RESOURCE).status == "resource_mismatch"
    assert repo.get_grant(grant.id).revoked_at is None
    again = _rotate(repo, issued.refresh_token, c, resource=RESOURCE)  # nothing was spent
    assert again.ok and repo.resolve_token(again.tokens.access_token).resource == RESOURCE


def test_resolve_never_answers_for_a_refresh_token_or_another_kind(repo, person, client):
    _, _, issued = _connect_app(repo, person(), client())
    info = repo.resolve_token(issued.access_token)
    assert (info.kind, info.resource, info.scope) == ("access", RESOURCE, ("read", "write"))
    assert repo.resolve_token(issued.refresh_token) is None
    assert repo.resolve_token(issued.access_token, tokens.INTERNAL) is None
    assert repo.resolve_token(issued.refresh_token, tokens.REFRESH) is None


def test_an_internal_token_dies_with_the_access_token_it_stands_for(repo, person, client, sql, clock):
    c = client()
    grant, _, issued = _connect_app(repo, person(), c)
    parent = repo.resolve_token(issued.access_token)
    internal = tokens.generate(tokens.INTERNAL)
    sql.execute("INSERT INTO public.oauth_tokens (token_hash, kind, grant_id, family_id, parent_id, scope, "
                "created_at, expires_at) SELECT %s, 'internal', grant_id, family_id, id, scope, %s, %s "
                "FROM public.oauth_tokens WHERE id = %s",
                (tokens.hash_value(internal), clock.now, clock.now + timedelta(minutes=5), parent.token_id))
    found = repo.resolve_token(internal, tokens.INTERNAL)
    assert found.parent_id == parent.token_id and found.user_id == parent.user_id
    assert repo.resolve_token(internal) is None  # not an access token
    assert repo.revoke_token(issued.access_token, client_id=c.client_id)
    assert repo.resolve_token(internal, tokens.INTERNAL) is None
    import psycopg2
    with pytest.raises(psycopg2.errors.CheckViolation):  # an internal token always has a parent
        sql.execute("INSERT INTO public.oauth_tokens (token_hash, kind, grant_id, family_id, scope, expires_at) "
                    "VALUES (%s, 'internal', %s, gen_random_uuid(), '{read}', now())",
                    (tokens.hash_value("y"), grant.id))


# -- clients, resources, housekeeping, audit -------------------------------------

def test_metadata_client_first_sighting_is_audited_once(repo, sql):
    url = f"https://new-{uuid4().hex[:8]}.example.test/client.json"
    kwargs = dict(client_id=url, client_name="New", client_uri=None, redirect_uris=[REDIRECT],
                  metadata={"client_name": "New"}, expires_at=repo._now() + timedelta(hours=1))
    first, created = repo.save_metadata_client(**kwargs)
    second, created_again = repo.save_metadata_client(**kwargs)
    assert created and not created_again and first.id == second.id
    sql.execute("SELECT details FROM public.auth_audit_log WHERE event_type = 'oauth_client_registered' "
                "AND details->>'oauth_client_id' = %s", (first.id,))
    assert sql.fetchall() == [({"oauth_client_id": first.id, "kind": "metadata_document"},)]
    assert repo.get_client(url).id == first.id and repo.get_client_by_id(first.id).client_id == url


def test_registered_client_gets_a_generated_id_and_can_be_deleted(repo, person):
    admin = person()
    made = repo.create_registered_client(kind="pre_registered", client_name="Desk",
                                         redirect_uris=["http://127.0.0.1:8765/callback"], created_by=admin)
    assert made.client_id.startswith("cmcp_client_") and made.kind == "pre_registered"
    with pytest.raises(ValueError):
        repo.create_registered_client(kind="metadata_document", client_name="x", redirect_uris=[])
    with pytest.raises(ValueError):  # a document cannot take over a registered client's id
        repo.save_metadata_client(client_id=made.client_id, client_name="x", client_uri=None,
                                  redirect_uris=[], metadata={}, expires_at=repo._now())
    _, _, issued = _connect_app(repo, person(), made)
    assert repo.delete_client(made.id, actor_id=admin) is True
    assert repo.resolve_token(issued.access_token) is None and repo.get_client(made.client_id) is None
    assert repo.delete_client(made.id) is False


def test_resources_are_matched_exactly(repo, sql):
    import psycopg2

    slug = f"r-{uuid4().hex[:8]}"
    address = f"https://{slug}.example.test/mcp"
    saved = repo.save_resource(slug=slug, resource=address, display_name="R")
    assert saved.scopes == ("read", "write") and saved.enabled
    assert repo.get_resource(address).id == saved.id
    for near in (address + "/", address.upper(), address.replace("https", "http"), address + "?x=1"):
        assert repo.get_resource(near) is None
    updated = repo.save_resource(slug=slug, resource=address, display_name="R2", scopes=["read"], enabled=False)
    assert updated.id == saved.id and updated.scopes == ("read",) and not updated.enabled
    assert saved.id in [r.id for r in repo.list_resources()]
    for bad in ("ftp://x.example.test/mcp", "https://x.example.test/mcp#frag", "https://x.example .test/mcp"):
        with pytest.raises(psycopg2.errors.CheckViolation):
            sql.execute("INSERT INTO public.oauth_resources (slug, resource, display_name) VALUES (%s, %s, 'x')",
                        (f"b-{uuid4().hex[:8]}", bad))


def test_last_use_is_recorded_but_not_on_every_call(repo, person, client, clock):
    grant, _, _ = _connect_app(repo, person(), client())
    issued_at = repo.get_grant(grant.id).last_used_at
    assert issued_at == clock.now
    clock.advance(120)
    repo.touch_grant(grant.id)
    assert repo.get_grant(grant.id).last_used_at == issued_at
    clock.advance(240)
    repo.touch_grant(grant.id)
    assert repo.get_grant(grant.id).last_used_at == clock.now


def test_purge_removes_only_what_expired_long_ago(repo, person, client, clock, sql):
    c = client()
    grant, _, issued = _connect_app(repo, person(), c)
    rotated = _rotate(repo, issued.refresh_token, c).tokens
    clock.advance(ACCESS_TTL + 7 * DAY + 1)
    counts = repo.purge_expired()
    assert counts["codes"] >= 1 and counts["tokens"] >= 2  # the code and both access tokens
    sql.execute("SELECT kind, consumed_at IS NOT NULL FROM public.oauth_tokens WHERE grant_id = %s ORDER BY 2",
                (grant.id,))
    assert sql.fetchall() == [("refresh", False), ("refresh", True)]
    assert _rotate(repo, issued.refresh_token, c).status == "reused"  # the spent one is still recognised
    assert rotated.refresh_token


def test_audit_rows_carry_ids_and_codes_only(repo, person, client, sql):
    user, c = person(), client()
    grant, code, issued = _connect_app(repo, user, c)
    rotated = _rotate(repo, issued.refresh_token, c).tokens
    repo.revoke_token(rotated.refresh_token, client_id=c.client_id)
    repo.revoke_grant(grant.id, reason="disconnected", actor_id=user)
    repo.audit(AuditEventType.OAUTH_REQUEST_REFUSED, user_id=user, details={"reason": "invalid_grant"},
               ip_address="203.0.113.9", user_agent="pytest")
    repo.audit(AuditEventType.OAUTH_CONSENT_DENIED, user_id=user, details={"oauth_client_id": c.id})

    sql.execute("SELECT event_type::text, details FROM public.auth_audit_log "
                "WHERE details::text LIKE %s OR user_id = %s", (f"%{grant.id}%", user))
    rows = sql.fetchall()
    assert {r[0] for r in rows} >= {"oauth_consent_granted", "oauth_token_issued", "oauth_token_refreshed",
                                     "oauth_access_revoked", "oauth_request_refused", "oauth_consent_denied"}
    allowed = {"grant_id", "oauth_client_id", "resource", "scope", "new", "target", "reason", "count",
               "target_user_id", "tokens_revoked"}
    text = ""
    for _, details in rows:
        assert set(details) <= allowed, details
        text += repr(details)
    for value in (code, issued.access_token, issued.refresh_token, rotated.access_token, rotated.refresh_token):
        assert value not in text and value.split("_", 2)[2] not in text and tokens.hash_value(value) not in text
    assert "cmcp_" not in text and c.client_id not in text
