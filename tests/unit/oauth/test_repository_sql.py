"""SQL-shape assertions for the OAuth repository and its schema files (no
database): schema-qualified names, parameterised values, init == migration,
hashes only. The behaviour is proven on a real Postgres in
tests/integration/test_oauth_repository_pg.py."""

import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from core.oauth import tokens
from core.oauth.repository import OAuthRepository
from core.oauth.repository_grants import revoke_user_grants_in_tx
from models.auth import AuditEventType

ROOT = Path(__file__).resolve().parents[3]
INIT = ROOT / "docker/supabase/init/26-mcp-sign-in.sql"
MIGRATION = ROOT / "docker/supabase/migrations/add_mcp_sign_in.sql"
NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)
TABLES = ("oauth_resources", "oauth_clients", "oauth_grants", "oauth_authorization_codes", "oauth_tokens")


class RecordingCursor:
    def __init__(self, one):
        self.statements = []
        self._one = one
        self.rowcount = 1

    def execute(self, sql, params=None):
        self.statements.append((" ".join(sql.split()), params))

    def fetchone(self):
        return self._one

    def fetchall(self):
        return [self._one]


ROW = {
    "id": "11111111-1111-4111-8111-111111111111", "grant_id": "g", "family_id": "f", "user_id": "u",
    "oauth_client_id": "c", "client_id": "https://client.example/meta.json", "kind": "metadata_document",
    "client_name": "n", "client_uri": None, "redirect_uris": ["https://client.example/cb"], "metadata": {},
    "metadata_fetched_at": NOW, "metadata_expires_at": NOW, "blocked": False, "created_at": NOW,
    "last_used_at": None, "created": True, "slug": "catalyst-mcp", "resource": "https://api.example/mcp",
    "display_name": "d", "scopes": ["read", "write"], "service_account_id": None, "enabled": True,
    "scope": ["read"], "consented_at": NOW, "expires_at": NOW + timedelta(days=90), "revoked_at": None,
    "revoked_reason": None, "consumed_at": None, "grant_expires_at": NOW + timedelta(days=90),
    "grant_revoked_at": None, "is_active": True, "redirect_uri": "https://client.example/cb",
    "code_challenge": "x" * 43, "parent_id": None, "client_kind": "metadata_document",
    "client_blocked": False, "user_email": "a@b.co",
}


@pytest.fixture
def repo(monkeypatch):
    cursor = RecordingCursor(dict(ROW))
    repository = OAuthRepository("postgresql://unused", clock=lambda: NOW)

    @contextmanager
    def fake_cursor():
        yield cursor

    monkeypatch.setattr(repository, "_get_cursor", fake_cursor)
    monkeypatch.setattr("core.oauth.repository_base.record_audit_event", MagicMock())
    return repository, cursor


def _drive_everything(repository, cursor):
    """Call every public method once; returns the plain values handed out."""
    r = repository
    r.get_client("x"), r.get_client_by_id("x"), r.list_clients()
    r.save_metadata_client(client_id=ROW["client_id"], client_name="n", client_uri=None,
                           redirect_uris=["https://client.example/cb"], metadata={}, expires_at=NOW)
    r.create_registered_client(kind="pre_registered", client_name="n", redirect_uris=["http://127.0.0.1/cb"])
    r.set_client_blocked("c", True, actor_id="a"), r.delete_client("c")
    r.get_resource("x"), r.list_resources(), r.resource_kind_of("cmcp_rt_x")
    r.save_resource(slug="catalyst-mcp", resource="https://api.example/mcp", display_name="d")
    r.get_grant("g"), r.get_live_grant("u", "c", "x"), r.list_grants(user_id="u"), r.touch_grant("g")
    r.record_consent(user_id="u", oauth_client_id="c", resource="x", scope=["read"], lifetime_seconds=60)
    r.revoke_grant("g", reason="disconnected", owner_id="u"), r.revoke_user_grants("u", reason="deactivated")
    revoke_user_grants_in_tx(cursor, "u", reason="password_change", now=NOW)
    code = r.create_authorization_code(grant_id="g", redirect_uri="x", scope=["read"], code_challenge="y")
    r.redeem_authorization_code(code)
    issued = r.issue_tokens(grant_id="g", family_id="f", scope=["read"], access_ttl_seconds=60,
                            refresh_ttl_seconds=60)
    rotated = r.rotate_refresh_token(issued.refresh_token, client_id=ROW["client_id"],
                                     access_ttl_seconds=60, refresh_ttl_seconds=60)
    r.resolve_token(issued.access_token), r.revoke_token(issued.refresh_token, client_id=ROW["client_id"])
    r.purge_expired()
    r.audit(AuditEventType.OAUTH_REQUEST_REFUSED, details={"reason": "invalid_request"})
    return [code, issued.access_token, issued.refresh_token,
            rotated.tokens.access_token, rotated.tokens.refresh_token]


def test_every_statement_is_schema_qualified(repo):
    repository, cursor = repo
    _drive_everything(repository, cursor)
    assert len(cursor.statements) > 40
    for sql, _ in cursor.statements:
        targets = re.findall(r"\b(?:FROM|INTO|UPDATE|JOIN)\s+([\w.(]+)", sql)
        targets = [t for t in targets if t not in ("OF", "SET")]  # FOR UPDATE OF / DO UPDATE SET
        for target in targets:
            assert target.startswith("public."), sql


def test_no_plain_code_or_token_reaches_sql(repo):
    """Parameters carry hashes; neither statements nor parameters carry a plain value."""
    repository, cursor = repo
    plain = _drive_everything(repository, cursor)
    assert all(tokens.kind_of(p) for p in plain)
    haystack = repr(cursor.statements)
    for value in plain:
        assert value not in haystack
        assert value.split("_", 2)[2] not in haystack  # the random part, without its prefix
        assert tokens.hash_value(value) in haystack


def test_values_are_parameters_never_interpolated(repo):
    repository, cursor = repo
    hostile = "x'; DROP TABLE public.users; --"
    repository.get_client(hostile)
    repository.get_resource(hostile)
    repository.get_live_grant(hostile, hostile, hostile)
    repository.revoke_grant(hostile, reason=hostile, actor_id=None, owner_id=hostile)
    repository.rotate_refresh_token(tokens.generate(tokens.REFRESH), client_id=hostile,
                                    access_ttl_seconds=1, refresh_ttl_seconds=1)
    for sql, params in cursor.statements:
        assert "DROP TABLE" not in sql
    assert any(hostile in (params or ()) for _, params in cursor.statements)


def test_malformed_values_never_reach_the_database(repo):
    repository, cursor = repo
    assert repository.redeem_authorization_code("nope").status == "unknown"
    assert repository.redeem_authorization_code(tokens.generate(tokens.ACCESS)).status == "unknown"
    assert repository.rotate_refresh_token(tokens.generate(tokens.ACCESS), client_id="c",
                                           access_ttl_seconds=1, refresh_ttl_seconds=1).status == "unknown"
    assert repository.resolve_token(tokens.generate(tokens.REFRESH)) is None
    assert repository.resolve_token(tokens.generate(tokens.ACCESS), tokens.REFRESH) is None
    assert repository.revoke_token(tokens.generate(tokens.CODE), client_id="c") is False
    assert repository.revoke_token(None, client_id="c") is False
    assert cursor.statements == []


def test_audit_failure_never_raises(monkeypatch):
    repository = OAuthRepository("postgresql://unused")

    @contextmanager
    def broken():
        raise RuntimeError("db down")
        yield

    monkeypatch.setattr(repository, "_get_cursor", broken)
    repository.audit(AuditEventType.OAUTH_REQUEST_REFUSED, details={"reason": "x"})


# -- the schema files ---------------------------------------------------------

def _body(path: Path) -> str:
    text = path.read_text()
    header_end = text.index("\n", text.rindex("-- ====")) + 1
    return text[header_end:]


def test_init_and_migration_are_identical_below_the_header():
    assert _body(INIT) == _body(MIGRATION)
    assert "CREATE TABLE" in _body(INIT)


def test_schema_file_qualifies_every_name():
    sql = re.sub(r"--[^\n]*", "", _body(MIGRATION))
    names = re.findall(
        r"\b(?:CREATE TABLE IF NOT EXISTS|ALTER TABLE|ALTER TYPE|REFERENCES|EXECUTE FUNCTION|INSERT INTO|"
        r"\bON(?! DELETE| UPDATE| CONFLICT))\s+([\w.]+)", sql)
    assert len(names) > 30
    for name in names:
        assert name.startswith("public."), name
    for table in TABLES:
        assert f"CREATE TABLE IF NOT EXISTS public.{table} (" in sql


def test_schema_file_is_written_to_be_rerun():
    sql = re.sub(r"--[^\n]*", "", _body(MIGRATION))
    for statement in re.findall(r"\bCREATE (?:UNIQUE )?(?:TABLE|INDEX)\b[^\n]*", sql):
        assert "IF NOT EXISTS" in statement, statement
    assert sql.count("ADD VALUE IF NOT EXISTS") == sql.count("ADD VALUE")
    assert sql.count("CREATE TRIGGER") == sql.count("DROP TRIGGER IF EXISTS")
    assert not re.search(r"\b(DROP TABLE|TRUNCATE|DELETE FROM|DO UPDATE)\b", sql)
    # Seed rows never overwrite what an administrator has set.
    assert sql.count("INSERT INTO") == sql.count("DO NOTHING") == 2


def test_seeded_settings_match_the_code_defaults():
    from core.oauth import settings

    sql = _body(MIGRATION)
    assert f"('{settings.FLAG_ENABLED}', TRUE," in sql
    assert f"('{settings.FLAG_DYNAMIC_REGISTRATION}', FALSE," in sql  # D3: off by default
    assert f"('{settings.KEY_REFRESH_DAYS}', '{settings.DEFAULT_REFRESH_DAYS}', 'production'," in sql
    assert f"('{settings.KEY_MAX_DAYS}', '{settings.DEFAULT_MAX_DAYS}', 'production'," in sql
    assert (settings.DEFAULT_REFRESH_DAYS, settings.DEFAULT_MAX_DAYS) == (30, 90)  # D6
    assert settings.ACCESS_TOKEN_TTL_SECONDS == 3600


def test_schema_has_no_column_for_a_plain_secret():
    sql = _body(MIGRATION)
    columns = re.findall(r"^\s{4}(\w+) [A-Z]", sql, flags=re.M)
    for column in columns:
        assert not re.fullmatch(r"(token|code|secret|client_secret|refresh_token|access_token|code_verifier)",
                                column), column
    assert "token_hash CHAR(64)" in sql and "code_hash CHAR(64)" in sql


def test_every_oauth_audit_event_type_is_in_the_schema_file():
    sql = _body(MIGRATION)
    ours = [e.value for e in AuditEventType if e.value.startswith("oauth_")]
    assert len(ours) == 9
    for value in ours:
        assert f"ADD VALUE IF NOT EXISTS '{value}'" in sql
    assert sql.count("ADD VALUE") == len(ours)


def test_web_switch_schema_is_the_same_for_new_and_existing_installs():
    from core.oauth import settings
    from core.oauth.models import RESOURCE_KINDS

    init = ROOT / "docker/supabase/init/30-web-sign-in-switch.sql"
    migration = ROOT / "docker/supabase/migrations/add_web_sign_in_switch.sql"
    assert _body(init) == _body(migration)
    sql = _body(migration)
    assert f"'{settings.FLAG_WEB_ENABLED}'" in sql and f"'{settings.FLAG_ENABLED}'" in sql
    assert f"CHECK (kind IN {RESOURCE_KINDS!r})" in sql
    assert "ON CONFLICT (flag_key) DO NOTHING" in sql
