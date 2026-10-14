"""access_level 'admin' migration on a real Postgres (CAT-195, ADR 0001 §7).

Runs only when ``AUTH_TEST_DATABASE_URL`` points at a disposable database
(e.g. postgres:15-alpine). It creates the pre-migration enum in a scratch
schema, applies the migration twice (idempotency), and proves the SQL order
none < reader < contributor < admin, so MAX()/GREATEST() max-merge agrees
with the Python AccessLevel order.
"""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import pytest

from models.auth import AccessLevel

DB = os.environ.get("AUTH_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

MIGRATION = Path(__file__).resolve().parents[2] / "docker/supabase/migrations/add_access_level_admin.sql"


@pytest.fixture
def cursor():
    import psycopg2

    schema = f"usf_b_{uuid4().hex[:8]}"
    conn = psycopg2.connect(DB)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute(f"CREATE SCHEMA {schema}")
    cur.execute(f"SET search_path TO {schema}")
    cur.execute("CREATE TYPE access_level AS ENUM ('none', 'reader', 'contributor')")
    cur.execute("CREATE TABLE grants (module TEXT, access access_level)")
    try:
        yield cur
    finally:
        cur.execute(f"DROP SCHEMA {schema} CASCADE")
        conn.close()


def test_migration_adds_admin_last_and_is_idempotent(cursor):
    sql = MIGRATION.read_text()
    cursor.execute(sql)
    cursor.execute(sql)  # re-run must be a no-op
    cursor.execute("SELECT unnest(enum_range(NULL::access_level))::text")
    order = [row[0] for row in cursor.fetchall()]
    assert order == [level.value for level in sorted(AccessLevel)]


def test_max_merge_matches_python(cursor):
    cursor.execute(MIGRATION.read_text())
    cursor.execute(
        "INSERT INTO grants VALUES ('catalog', 'reader'), ('catalog', 'admin'), ('catalog', 'contributor')"
    )
    cursor.execute("SELECT MAX(access)::text FROM grants WHERE module = 'catalog'")
    assert cursor.fetchone()[0] == max(AccessLevel).value
    cursor.execute("SELECT GREATEST('contributor'::access_level, 'admin'::access_level)::text")
    assert cursor.fetchone()[0] == "admin"
