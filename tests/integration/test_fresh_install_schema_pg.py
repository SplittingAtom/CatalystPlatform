"""A fresh install has what the migrations added since (CAT-409).

``docker/supabase/init`` is all a new database gets. A migration without its
counterpart there works on every database that exists and fails on every new one.
Runs with ``AUTH_TEST_DATABASE_URL`` (see oauth_support).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest

from tests.integration.oauth_support import DB, INIT_DIR, ROOT, _connect, _run_script, fresh_database

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL is not set")

MIGRATIONS = ROOT / "docker/supabase/migrations"
LATER = INIT_DIR / "32-later-migrations.sql"

# The serving service creates its own schema when it starts.
ELSEWHERE = {"deployments.access", "deployments.owner_id"}


@pytest.fixture(scope="module")
def cur():
    with fresh_database("fresh_t") as url:
        conn = _connect(url)
        yield conn.cursor()
        conn.close()


def _added(sql: str) -> set[str]:
    """Tables and ``table.column`` names a migration adds."""
    sql = re.sub(r"--[^\n]*", "", sql)
    name = r'(?:IF\s+(?:NOT\s+)?EXISTS\s+)?(?:ONLY\s+)?(?:\w+\.)?(\w+)'
    found = {m.group(1) for m in re.finditer(rf"CREATE\s+TABLE\s+{name}", sql, re.I)}
    for m in re.finditer(rf"ALTER\s+TABLE\s+{name}([^;]*);", sql, re.I):
        found |= {f"{m.group(1)}.{c}" for c in re.findall(
            r"ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)", m.group(2), re.I)}
    return found


def _names(cur) -> set[str]:
    cur.execute("SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema IN ('public', 'compute')")
    rows = cur.fetchall()
    return {t for t, _ in rows} | {f"{t}.{c}" for t, c in rows}


def test_every_table_and_column_of_a_migration_is_in_a_fresh_install(cur):
    have = _names(cur)
    missing = {path.name: sorted(_added(path.read_text()) - have - ELSEWHERE) for path in MIGRATIONS.glob("*.sql")}
    assert {name: names for name, names in missing.items() if names} == {}


def test_every_enum_value_of_a_migration_is_in_a_fresh_install(cur):
    cur.execute("SELECT t.typname || '.' || e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid")
    have = {row[0] for row in cur.fetchall()}
    wanted = {f"{m.group(1)}.{m.group(2)}" for path in MIGRATIONS.glob("*.sql") for m in re.finditer(
        r"ALTER\s+TYPE\s+(?:\w+\.)?(\w+)\s+ADD\s+VALUE\s+(?:IF\s+NOT\s+EXISTS\s+)?'([^']+)'", path.read_text(), re.I)}
    assert wanted - have == set()


def test_the_file_can_run_on_a_database_that_has_it_all(cur):
    before = _names(cur)
    _run_script(cur, LATER)
    assert _names(cur) == before


def test_storage_buckets_and_personal_keys_work(cur):
    """The two queries that failed: the bucket routing's and the key lookup's."""
    cur.execute("INSERT INTO public.storage_buckets (name, bucket_name, endpoint) VALUES ('b', 'b', 'http://s3') "
                "RETURNING category::text")
    assert cur.fetchone() == ("iceberg",)
    cur.execute("INSERT INTO public.users (email) VALUES ('person@example.com') RETURNING id")
    user = cur.fetchone()[0]
    for name, expires in (("limited", datetime.now(timezone.utc) + timedelta(days=1)), ("endless", None)):
        cur.execute("INSERT INTO public.user_api_keys (user_id, name, key_prefix, key_hash, expires_at) "
                    "VALUES (%s, %s, 'pk_live_x', 'h', %s) RETURNING table_scope, deploy_project", (user, name, expires))
        assert cur.fetchone() == (None, None)
